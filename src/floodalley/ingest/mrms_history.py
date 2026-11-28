"""Historical hourly MRMS precipitation from the dynamical.org Icechunk Zarr archive.

Dataset: noaa-mrms-conus-analysis-hourly — 0.01° CONUS, hourly, 2014-11-01 → present,
variable `precipitation_surface`, longitudes in -180..180. License CC BY 4.0;
attribution: "NOAA MRMS from dynamical.org" (carried in README and the model card).

Cloud-optimized: we read only the AOI's chunks, never CONUS. Backfill is resumable,
one Parquet file per month, watermark = last completed month.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import httpx
import icechunk
import pandas as pd
import xarray as xr

from floodalley.common import db
from floodalley.common.config import AoiConfig, Settings
from floodalley.ingest import rawzone

log = logging.getLogger(__name__)

STAC_CATALOG = "https://stac.dynamical.org/catalog.json"
COLLECTION = "noaa-mrms-conus-analysis-hourly"
VARIABLE = "precipitation_surface"
DATASET_START = "2014-11"


def _resolve_icechunk_href(settings: Settings) -> str:
    """Walk the dynamical.org STAC catalog to the collection's icechunk-https asset."""
    headers = {"User-Agent": settings.user_agent}
    catalog = httpx.get(STAC_CATALOG, headers=headers, timeout=30.0).raise_for_status().json()
    child_href = next(
        link["href"]
        for link in catalog.get("links", [])
        if link.get("rel") == "child" and COLLECTION in link.get("href", "")
    )
    child_href = httpx.URL(STAC_CATALOG).join(child_href).__str__()
    collection = httpx.get(child_href, headers=headers, timeout=30.0).raise_for_status().json()
    return str(collection["assets"]["icechunk-https"]["href"])


def open_dataset(settings: Settings) -> xr.Dataset:
    href = _resolve_icechunk_href(settings)
    log.info("opening icechunk repo: %s", href)
    repo = icechunk.Repository.open(icechunk.http_storage(href))
    session = repo.readonly_session("main")
    ds: xr.Dataset = xr.open_zarr(session.store, chunks=None)
    return ds


def _month_range(start: str, end: str) -> list[pd.Period]:
    return list(pd.period_range(start=start, end=end, freq="M"))


def backfill(
    settings: Settings,
    aoi: AoiConfig,
    start: str | None = None,
    end: str | None = None,
) -> dict[str, int]:
    """Backfill monthly AOI slices. start/end are 'YYYY-MM'; defaults: resume from
    the watermark (or dataset start) through last fully-complete month."""
    phase = next(iter(aoi.active_phases.values()))
    if phase.bbox is None:
        raise ValueError("active AOI phase has no bbox")
    west, south, east, north = phase.bbox

    now = pd.Timestamp.now(tz=UTC).tz_localize(None)  # Periods are tz-naive
    default_end = (now.to_period("M") - 1).strftime("%Y-%m")
    with db.connect(settings) as conn:
        db.ensure_schema(conn)
        wm = db.get_watermark(conn, "mrms-hist", "qpe01h")
    if start is None:
        start = (
            (pd.Period(wm.strftime("%Y-%m"), freq="M") + 1).strftime("%Y-%m")
            if wm
            else DATASET_START
        )
    end = end or default_end

    ds = open_dataset(settings)
    da = ds[VARIABLE]
    lat_desc = bool(da["latitude"].values[0] > da["latitude"].values[-1])
    lat_slice = slice(north, south) if lat_desc else slice(south, north)
    sub = da.sel(latitude=lat_slice, longitude=slice(west, east))

    totals: dict[str, int] = {}
    for period in _month_range(start, end):
        t0 = period.start_time.tz_localize("UTC")
        t1 = period.end_time.tz_localize("UTC")
        month = sub.sel(time=slice(t0.tz_localize(None), t1.tz_localize(None)))
        df_any: Any = month.to_dataframe().reset_index()
        df = df_any[df_any[VARIABLE] > 0]
        out = pd.DataFrame(
            {
                "ts": pd.to_datetime(df["time"], utc=True),
                "latitude": df["latitude"],
                "longitude": df["longitude"],
                # source units are kg m-2 s-1 (mm/s averaged over the hour);
                # store hourly accumulation in mm to match the real-time QPE product
                "value": (df[VARIABLE] * 3600.0).astype("float32"),
            }
        )
        path = f"mrms/qpe01h_hist/year={period.year}/month={period.month:02d}.parquet"
        rawzone.write_parquet(out, path, settings)
        with db.connect(settings) as conn:
            db.set_watermark(
                conn, "mrms-hist", "qpe01h", datetime(period.year, period.month, 28, tzinfo=UTC)
            )
        totals[str(period)] = len(out)
        log.info("mrms-hist %s: %d wet cells", period, len(out))
    return totals
