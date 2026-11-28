"""Upstream drainage basins per gauge (USGS NLDI) and the MRMS-cell membership table.

One-time prep (`floodalley features basins`):
  1. fetch each gauge's upstream basin polygon from NLDI,
  2. store the GeoJSON in the raw zone (nldi/basins/<site>.geojson),
  3. rasterize membership onto the MRMS 0.01-degree grid -> curated static table
     (site, cell_lat_key, cell_lon_key) plus per-site cell counts, so Spark can turn
     sparse wet-cell rain into true basin means (sum of wet / total cells).

Cell keys are int(round(coord * 1000)) — exact for the x.xx5-degree cell centers and
immune to float-equality joins.
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any

import httpx
import pandas as pd
import s3fs
from shapely.geometry import Point, shape

from floodalley.common.config import AoiConfig, Settings
from floodalley.ingest.rawzone import storage_options

log = logging.getLogger(__name__)

NLDI_BASIN = "https://api.water.usgs.gov/nldi/linked-data/nwissite/USGS-{site}/basin"
GRID_STEP = 0.01
MEMBERSHIP_PATH = "static/cell_membership.parquet"  # in the curated bucket
BASIN_PREFIX = "nldi/basins"  # in the raw bucket


def cell_key(coord: float) -> int:
    return round(coord * 1000)


def fetch_basin(site: str, settings: Settings) -> dict[str, Any]:
    resp = httpx.get(
        NLDI_BASIN.format(site=site),
        headers={"User-Agent": settings.user_agent},
        timeout=60.0,
        follow_redirects=True,
    )
    resp.raise_for_status()
    return resp.json()  # type: ignore[no-any-return]


def grid_cells_in_polygon(geojson_geometry: dict[str, Any]) -> list[tuple[float, float]]:
    """All MRMS cell centers (lat, lon) whose center falls inside the polygon."""
    poly = shape(geojson_geometry)
    minx, miny, maxx, maxy = poly.bounds

    def centers(lo: float, hi: float) -> list[float]:
        # cell centers sit at k*0.01 + 0.005
        first = math.floor((lo - 0.005) / GRID_STEP) * GRID_STEP + 0.005
        out = []
        c = first
        while c <= hi + GRID_STEP:
            if lo <= c <= hi or (first <= c <= hi + GRID_STEP / 2):
                out.append(round(c, 3))
            c = round(c + GRID_STEP, 3)
        return out

    cells = [
        (lat, lon)
        for lat in centers(miny, maxy)
        for lon in centers(minx, maxx)
        if poly.contains(Point(lon, lat))
    ]
    return cells


def build(settings: Settings, aoi: AoiConfig) -> pd.DataFrame:
    """Fetch all basins, store GeoJSON, and write the membership table. Returns it."""
    fs = s3fs.S3FileSystem(
        key=settings.s3_access_key,
        secret=settings.s3_secret_key,
        client_kwargs={"endpoint_url": settings.s3_endpoint_url},
    )
    rows: list[dict[str, Any]] = []
    bounds: list[tuple[float, float, float, float]] = []
    for gauge in aoi.gauges:
        fc = fetch_basin(gauge.site, settings)
        geometry = fc["features"][0]["geometry"]
        with fs.open(f"{settings.raw_bucket}/{BASIN_PREFIX}/{gauge.site}.geojson", "w") as f:
            f.write(json.dumps(fc))
        poly = shape(geometry)
        bounds.append(poly.bounds)
        cells = grid_cells_in_polygon(geometry)
        rows += [
            {
                "site": gauge.site,
                "lat_key": cell_key(lat),
                "lon_key": cell_key(lon),
            }
            for lat, lon in cells
        ]
        log.info("basin %s (%s): %d cells", gauge.site, gauge.name, len(cells))

    df = pd.DataFrame(rows)
    counts = df.groupby("site").size().rename("n_cells")
    df = df.merge(counts, on="site")
    df.to_parquet(
        f"s3://{settings.curated_bucket}/{MEMBERSHIP_PATH}",
        index=False,
        storage_options=storage_options(settings),
    )
    union = (
        min(b[0] for b in bounds),
        min(b[1] for b in bounds),
        max(b[2] for b in bounds),
        max(b[3] for b in bounds),
    )
    log.info("membership: %d (site, cell) rows; basin union bounds %s", len(df), union)
    return df
