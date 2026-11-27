"""Configuration: AOI file (configs/aoi.yaml) and runtime settings (env vars)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict


class GaugeConfig(BaseModel):
    site: str
    lid: str | None = None
    river: str
    name: str
    action: float | None = None  # NWS action stage, ft; None = not defined by NWPS
    flood: float | None = None  # NWS flood stage, ft


class PhaseConfig(BaseModel):
    name: str
    active: bool = False
    huc8: list[str]
    bbox: list[float] | None = None  # [w, s, e, n] WGS84
    counties: list[str] | None = None


class AoiConfig(BaseModel):
    project: str
    phases: dict[str, PhaseConfig]
    gauges: list[GaugeConfig]

    @property
    def active_phases(self) -> dict[str, PhaseConfig]:
        return {k: v for k, v in self.phases.items() if v.active}


def load_aoi(path: Path | str = Path("configs/aoi.yaml")) -> AoiConfig:
    """Load and validate the AOI config. Paths are relative to the repo root by default."""
    with Path(path).open() as f:
        return AoiConfig.model_validate(yaml.safe_load(f))


class Settings(BaseSettings):
    """Runtime settings. Override any field with a FLOODALLEY_-prefixed env var.

    Defaults match docker-compose.yml for local development. Real deployments
    (azure-dev) inject these from Key Vault — never commit secrets.
    """

    model_config = SettingsConfigDict(env_prefix="FLOODALLEY_", env_file=".env", extra="ignore")

    database_url: str = "postgresql://floodalley:floodalley@localhost:5432/floodalley"
    redis_url: str = "redis://localhost:6379/0"
    s3_endpoint_url: str = "http://localhost:9000"  # MinIO locally, unset for ADLS
    s3_access_key: str = "minio"
    s3_secret_key: str = "minio12345"  # local-dev default only
    raw_bucket: str = "raw"
    curated_bucket: str = "curated"
    mlflow_tracking_uri: str = "http://localhost:5000"
    aoi_path: Path = Path("configs/aoi.yaml")

    # polite identification on every outbound request (NWS requires it; USGS appreciates it)
    user_agent: str = "floodalley-student-project (nikolamarkovic.idea@gmail.com)"
    usgs_api_key: str | None = None  # free sign-up; raises USGS rate limits when set
