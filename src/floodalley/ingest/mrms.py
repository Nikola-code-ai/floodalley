"""MRMS real-time ingestion: 2-min PrecipRate + hourly QPE from the NODD S3 bucket.

Flow per product: list new GRIB2 keys since the watermark → download → decode
(cfgrib) → crop to the AOI bbox → write rain cells (> 0) to the raw zone as Parquet.
Zero/missing cells are implied, which keeps 2-minute data tiny.

MRMS grids: 0.01 deg, latitude descending (55->20), longitude in 0-360 east (230->300).
"""

from __future__ import annotations

import gzip
import logging
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

import httpx
import pandas as pd
import xarray as xr

from floodalley.common import db
from floodalley.common.config import AoiConfig, Settings
from floodalley.ingest import rawzone

log = logging.getLogger(__name__)

BUCKET_URL = "https://noaa-mrms-pds.s3.amazonaws.com"
S3_NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}

# alias -> (bucket product dir, raw-zone dir)
PRODUCTS = {
    "preciprate": "PrecipRate_00.00",
    "qpe01h": "MultiSensor_QPE_01H_Pass1_00.00",
}


def key_timestamp(key: str) -> datetime:
    """MRMS_<product>_YYYYMMDD-HHMMSS.grib2.gz -> aware datetime."""
    stamp = key.rsplit("_", 1)[-1].removesuffix(".grib2.gz")
    return datetime.strptime(stamp, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)


def list_keys(product_dir: str, date: datetime, http: httpx.Client) -> list[str]:
    prefix = f"CONUS/{product_dir}/{date:%Y%m%d}/"
    keys: list[str] = []
    token: str | None = None
    while True:
        params: dict[str, str] = {"list-type": "2", "prefix": prefix}
        if token:
            params["continuation-token"] = token
        resp = http.get(BUCKET_URL, params=params)
        resp.raise_for_status()
        root = ElementTree.fromstring(resp.text)
        keys += [
            k.text
            for k in root.findall("s3:Contents/s3:Key", S3_NS)
            if k.text and k.text.endswith(".grib2.gz")
        ]
        token_el = root.find("s3:NextContinuationToken", S3_NS)
        token = token_el.text if token_el is not None else None
        if not token:
            return keys


def decode_and_crop(grib_gz: bytes, bbox: list[float]) -> pd.DataFrame:
    """GRIB2.gz bytes -> long-format DataFrame of AOI cells with value > 0."""
    with tempfile.NamedTemporaryFile(suffix=".grib2", delete=False) as tmp:
        tmp.write(gzip.decompress(grib_gz))
        path = Path(tmp.name)
    try:
        ds = xr.open_dataset(path, engine="cfgrib", backend_kwargs={"indexpath": ""})
        da = ds[next(iter(ds.data_vars))]
        west, south, east, north = bbox
        lon = da["longitude"]
        if float(lon.max()) > 180:  # MRMS uses 0-360 east
            west, east = west % 360, east % 360
        da = da.sel(latitude=slice(north, south), longitude=slice(west, east))
        df = da.to_dataframe().reset_index()
        value_col = da.name
        df = df[df[value_col] > 0]
        out = pd.DataFrame(
            {
                "latitude": df["latitude"],
                "longitude": ((df["longitude"] + 180) % 360) - 180,  # back to -180..180
                "value": df[value_col].astype("float32"),
            }
        )
        ds.close()
        return out
    finally:
        path.unlink(missing_ok=True)


def sync(
    settings: Settings,
    aoi: AoiConfig,
    products: tuple[str, ...] = ("preciprate", "qpe01h"),
    max_files: int = 12,
) -> dict[str, int]:
    """Process new files per product since the watermark (capped per run). Returns
    {alias: files processed}."""
    phase = next(iter(aoi.active_phases.values()))
    if phase.bbox is None:
        raise ValueError("active AOI phase has no bbox")
    now = datetime.now(tz=UTC)
    processed: dict[str, int] = {}
    with (
        httpx.Client(headers={"User-Agent": settings.user_agent}, timeout=120.0) as http,
        db.connect(settings) as conn,
    ):
        db.ensure_schema(conn)
        for alias in products:
            product_dir = PRODUCTS[alias]
            wm = db.get_watermark(conn, "mrms", alias)
            dates = {now}
            if wm is not None and wm.date() != now.date():
                # keys are listed per day: after midnight, finish yesterday's files too
                # (fresh start: today only)
                dates.add(wm)
            new = sorted(
                k
                for d in dates
                for k in list_keys(product_dir, d, http)
                if wm is None or key_timestamp(k) > wm
            )[-max_files:]
            count = 0
            for key in new:
                ts = key_timestamp(key)
                resp = http.get(f"{BUCKET_URL}/{key}")
                resp.raise_for_status()
                df = decode_and_crop(resp.content, phase.bbox)
                if not df.empty:
                    df.insert(0, "ts", ts)
                    suffix = f"{ts:%H%M%S}" if alias == "preciprate" else f"{ts:%H}"
                    rawzone.write_parquet(
                        df, f"mrms/{alias}/date={ts:%Y%m%d}/{suffix}.parquet", settings
                    )
                db.set_watermark(conn, "mrms", alias, ts)
                count += 1
                log.info("mrms %s %s: %d wet cells", alias, ts, len(df))
            processed[alias] = count
    return processed
