"""floodalley API: gauge status + nowcasts (ONNX), alerts, rain, events, assistant.

All data routes live under /api so the SPA and the API share one origin (the built web
app is served from / when web/dist exists — one Deployment on kind). /healthz stays at
the root as well: K8s probes depend on that exact path and shape.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
import s3fs
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from floodalley import DISCLAIMER, __version__
from floodalley.common.config import Settings, load_aoi
from floodalley.ingest import rawzone
from floodalley.serving.service import GaugeService

settings = Settings()
aoi = load_aoi(settings.aoi_path)
service = GaugeService(settings, aoi)

app = FastAPI(title="floodalley API", version=__version__, description=f"⚠️ {DISCLAIMER}")
api = APIRouter(prefix="/api")


def _health() -> dict[str, Any]:
    """Liveness/readiness. model_version is null when no model is deployed."""
    return {"status": "ok", "version": __version__, "model_version": service.model.version}


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return _health()


@api.get("/healthz")
def api_healthz() -> dict[str, Any]:
    return _health()


@api.get("/info")
def info() -> dict[str, Any]:
    phase = next(iter(aoi.active_phases.values()))
    return {
        "name": "floodalley",
        "version": __version__,
        "model_version": service.model.version,
        "disclaimer": DISCLAIMER,
        "aoi": {"name": phase.name, "bbox": phase.bbox},
    }


@api.get("/gauges")
def gauges() -> dict[str, Any]:
    return {
        "generated_at": datetime.now(tz=UTC).isoformat(),
        "model_version": service.model.version,
        "disclaimer": DISCLAIMER,
        "gauges": service.statuses(),
    }


@api.get("/gauges/{site}")
def gauge(site: str, hours: int = 24) -> dict[str, Any]:
    status = service.status(site)
    if status is None:
        raise HTTPException(404, f"unknown gauge {site}")
    return {**status, "history": service.history(site, min(hours, 72))}


@api.get("/alerts")
def alerts() -> dict[str, Any]:
    return {"alerts": service.alerts(), "source": "api.weather.gov"}


_rain_cache: tuple[float, dict[str, Any]] | None = None


@api.get("/rain/latest")
def rain_latest() -> dict[str, Any]:
    """Newest hourly MRMS QPE over the AOI, aggregated to 0.02 deg cells [lon, lat, mm]."""
    global _rain_cache
    if _rain_cache and time.monotonic() - _rain_cache[0] < 120:
        return _rain_cache[1]
    fs = s3fs.S3FileSystem(**rawzone.storage_options(settings))
    now = datetime.now(tz=UTC)
    paths: list[str] = []
    for day in (now, now - timedelta(days=1)):
        paths += fs.glob(f"{settings.raw_bucket}/mrms/qpe01h/date={day:%Y%m%d}/*.parquet")
    result: dict[str, Any] = {"ts": None, "cells": [], "units": "mm/h", "source": "NOAA MRMS"}
    if paths:
        newest = sorted(paths)[-1]
        df = pd.read_parquet(f"s3://{newest}", storage_options=rawzone.storage_options(settings))
        if not df.empty:
            df["lon"] = (df.longitude / 0.02).round() * 0.02
            df["lat"] = (df.latitude / 0.02).round() * 0.02
            agg = df.groupby(["lon", "lat"], as_index=False)["value"].mean()
            result["cells"] = agg.round(3).to_numpy().tolist()
            result["ts"] = pd.Timestamp(df.ts.iloc[0]).isoformat()
        else:
            result["ts"] = newest
    _rain_cache = (time.monotonic(), result)
    return result


@api.get("/events")
def events() -> dict[str, Any]:
    from floodalley.eval import events as events_mod

    try:
        df = events_mod.load(settings)
    except Exception as e:  # event library not built yet
        raise HTTPException(503, f"event library unavailable: {e}") from e
    df = df.assign(**{c: df[c].astype(str) for c in ("start", "first_crossing", "peak_ts", "end")})
    return {"events": df.to_dict(orient="records")}


class AskRequest(BaseModel):
    question: str
    site: str | None = None


@api.post("/assistant/ask")
def ask(req: AskRequest) -> dict[str, Any]:
    from floodalley.assistant.agent import answer

    if not req.question.strip():
        raise HTTPException(400, "empty question")
    return answer(req.question[:1000], settings, aoi, service, focus_site=req.site).to_dict()


app.include_router(api)

# built SPA (web/dist) at / — single origin with the API; dev uses Vite's proxy instead
if (settings.web_dist / "index.html").exists():
    app.mount("/assets", StaticFiles(directory=settings.web_dist / "assets"), name="assets")
    if (settings.web_dist / "replay").exists():
        app.mount("/replay", StaticFiles(directory=settings.web_dist / "replay"), name="replay")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        root = settings.web_dist.resolve()
        candidate = (root / path).resolve()
        if path and candidate.is_file() and root in candidate.parents:  # no ../ escapes
            return FileResponse(candidate)
        return FileResponse(settings.web_dist / "index.html")
else:

    @app.get("/")
    def root() -> dict[str, Any]:
        return {"name": "floodalley", "version": __version__, "disclaimer": DISCLAIMER,
                "docs": "/docs"}  # fmt: skip
