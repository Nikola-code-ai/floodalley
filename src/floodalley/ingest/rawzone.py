"""Raw-zone writes: Parquet on S3-compatible object storage (MinIO locally, ADLS later).

Layout (bucket `raw`):
    usgs/iv/site=<site>/year=<YYYY>/data.parquet      gauge instantaneous values (native units)
    mrms/preciprate/date=<YYYYMMDD>/<HHMMSS>.parquet  2-min radar rate [mm/h], AOI, cells > 0
    mrms/qpe01h/date=<YYYYMMDD>/<HH>.parquet          hourly QPE Pass1 [mm], AOI, cells > 0
    mrms/qpe01h_hist/year=<YYYY>/month=<MM>.parquet   dynamical.org hourly archive [mm], AOI
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from floodalley.common.config import Settings


def storage_options(settings: Settings) -> dict[str, Any]:
    return {
        "key": settings.s3_access_key,
        "secret": settings.s3_secret_key,
        "client_kwargs": {"endpoint_url": settings.s3_endpoint_url},
    }


def write_parquet(df: pd.DataFrame, path: str, settings: Settings) -> str:
    """Write a DataFrame to `path` (relative to the raw bucket). Returns the full URI.

    Timestamps are coerced to microseconds: Spark rejects Parquet TIMESTAMP(NANOS),
    and xarray-derived frames carry nanosecond columns by default.
    """
    uri = f"s3://{settings.raw_bucket}/{path}"
    df.to_parquet(
        uri,
        index=False,
        coerce_timestamps="us",
        allow_truncated_timestamps=True,
        storage_options=storage_options(settings),
    )
    return uri


def read_parquet(path: str, settings: Settings) -> pd.DataFrame:
    uri = f"s3://{settings.raw_bucket}/{path}"
    return pd.read_parquet(uri, storage_options=storage_options(settings))
