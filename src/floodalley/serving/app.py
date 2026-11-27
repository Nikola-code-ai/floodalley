"""floodalley inference/forecast API — M1 shell.

Real endpoints (gauge status, forecasts, SSE) arrive with M2/M6. The /healthz contract
is already final: K8s probes and the web app depend on its shape.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from floodalley import DISCLAIMER, __version__

app = FastAPI(
    title="floodalley API",
    version=__version__,
    description=f"⚠️ {DISCLAIMER}",
)


@app.get("/")
def root() -> dict[str, Any]:
    return {"name": "floodalley", "version": __version__, "disclaimer": DISCLAIMER, "docs": "/docs"}


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    """Liveness/readiness. model_version is null until a model is registered (M5+)."""
    return {"status": "ok", "version": __version__, "model_version": None}
