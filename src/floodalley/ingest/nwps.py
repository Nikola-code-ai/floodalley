"""NWPS gauge-metadata sync: official flood categories, NWM reach ids, river topology.

Runs daily — thresholds change rarely. The gauge *list* endpoint omits usgsId, so we
hit the per-LID detail endpoint for each configured gauge (15 calls, paced).
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from floodalley.common import db
from floodalley.common.config import AoiConfig, Settings

log = logging.getLogger(__name__)

BASE = "https://api.water.noaa.gov/nwps/v1"
SENTINEL = -9999  # NWPS for "category not defined"


def _stage(categories: dict[str, Any], name: str) -> float | None:
    v = (categories.get(name) or {}).get("stage")
    if v is None or v == SENTINEL:
        return None
    return float(v)


def fetch_gauge(lid: str, settings: Settings) -> dict[str, Any]:
    resp = httpx.get(
        f"{BASE}/gauges/{lid}", headers={"User-Agent": settings.user_agent}, timeout=30.0
    )
    resp.raise_for_status()
    return resp.json()  # type: ignore[no-any-return]


def to_row(detail: dict[str, Any]) -> dict[str, Any]:
    cats = (detail.get("flood") or {}).get("categories") or {}
    return {
        "lid": detail["lid"],
        "usgs_id": (detail.get("usgsId") or "").strip() or None,
        "name": detail.get("name"),
        "latitude": detail.get("latitude"),
        "longitude": detail.get("longitude"),
        "reach_id": str(detail.get("reachId") or "") or None,
        "upstream_lid": (detail.get("upstreamLid") or "").strip() or None,
        "downstream_lid": (detail.get("downstreamLid") or "").strip() or None,
        "action_ft": _stage(cats, "action"),
        "minor_ft": _stage(cats, "minor"),
        "moderate_ft": _stage(cats, "moderate"),
        "major_ft": _stage(cats, "major"),
        "raw": json.dumps(detail),
    }


def sync(settings: Settings, aoi: AoiConfig) -> int:
    lids = [g.lid for g in aoi.gauges if g.lid]
    n = 0
    with db.connect(settings) as conn:
        db.ensure_schema(conn)
        for lid in lids:
            try:
                db.upsert_nwps_gauge(conn, to_row(fetch_gauge(lid, settings)))
                n += 1
            except httpx.HTTPStatusError as e:
                log.warning("nwps %s: %s", lid, e)
            time.sleep(0.2)
        db.set_watermark(conn, "nwps", "gauges", datetime.now(tz=UTC))
    log.info("nwps: synced %d/%d gauges", n, len(lids))
    return n
