"""Pandas access to curated Delta tables (no Spark session needed).

The deltalake library reads the Delta transaction log, so overwritten files are
excluded correctly — never read a Delta table as bare Parquet globs.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
from deltalake import DeltaTable

from floodalley.common.config import Settings


def _storage_options(settings: Settings) -> dict[str, str]:
    return {
        "AWS_ACCESS_KEY_ID": settings.s3_access_key,
        "AWS_SECRET_ACCESS_KEY": settings.s3_secret_key,
        "AWS_ENDPOINT_URL": settings.s3_endpoint_url,
        "AWS_REGION": "us-east-1",
        "AWS_ALLOW_HTTP": "true",  # MinIO over plain http locally
        "AWS_CONDITIONAL_PUT": "etag",
    }


def load_delta(
    settings: Settings,
    name: str,
    columns: list[str] | None = None,
    sites: list[str] | None = None,
    years: list[int] | None = None,
) -> pd.DataFrame:
    dt = DeltaTable(
        f"s3://{settings.curated_bucket}/{name}", storage_options=_storage_options(settings)
    )
    filters: list[tuple[str, str, Any]] = []
    if sites:
        filters.append(("site", "in", sites))
    if years:  # only for tables partitioned by year (gauge_15min, training)
        filters.append(("year", "in", [str(y) for y in years]))
    partitions = filters or None
    df: pd.DataFrame = dt.to_pandas(columns=columns, partitions=partitions)
    return df


def write_curated_parquet(df: pd.DataFrame, path: str, settings: Settings) -> str:
    """Small curated outputs (event library etc.) as single Parquet files."""
    uri = f"s3://{settings.curated_bucket}/{path}"
    df.to_parquet(
        uri,
        index=False,
        coerce_timestamps="us",
        allow_truncated_timestamps=True,
        storage_options={
            "key": settings.s3_access_key,
            "secret": settings.s3_secret_key,
            "client_kwargs": {"endpoint_url": settings.s3_endpoint_url},
        },
    )
    return uri


def read_curated_parquet(path: str, settings: Settings) -> pd.DataFrame:
    return pd.read_parquet(
        f"s3://{settings.curated_bucket}/{path}",
        storage_options={
            "key": settings.s3_access_key,
            "secret": settings.s3_secret_key,
            "client_kwargs": {"endpoint_url": settings.s3_endpoint_url},
        },
    )
