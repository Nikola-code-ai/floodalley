"""NWS active-alert sync for the AOI counties (api.weather.gov).

Fetches active alerts for Texas and keeps only those touching the active phases'
counties. Alerts live in Postgres (small, hot data); ones that disappear from the
feed are marked inactive, never deleted — the history feeds the replay mode later.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import httpx

from floodalley.common import db
from floodalley.common.config import AoiConfig, Settings

log = logging.getLogger(__name__)

ALERTS_URL = "https://api.weather.gov/alerts/active"


def fetch_active_tx(settings: Settings) -> list[dict[str, Any]]:
    resp = httpx.get(
        ALERTS_URL,
        params={"area": "TX"},
        headers={"User-Agent": settings.user_agent},
        timeout=30.0,
    )
    resp.raise_for_status()
    features: list[dict[str, Any]] = resp.json().get("features", [])
    return features


def filter_aoi(alerts: list[dict[str, Any]], aoi: AoiConfig) -> list[dict[str, Any]]:
    counties: set[str] = set()
    for phase in aoi.active_phases.values():
        counties.update(phase.counties or [])
    matched = []
    for a in alerts:
        area = (a.get("properties", {}).get("areaDesc") or "").lower()
        if any(c.lower() in area for c in counties):
            matched.append(a)
    return matched


def sync(settings: Settings, aoi: AoiConfig) -> tuple[int, int]:
    """Returns (active AOI alerts upserted, alerts newly deactivated)."""
    alerts = filter_aoi(fetch_active_tx(settings), aoi)
    with db.connect(settings) as conn:
        db.ensure_schema(conn)
        for a in alerts:
            db.upsert_alert(conn, a)
        gone = db.deactivate_missing_alerts(conn, [str(a["id"]) for a in alerts])
        db.set_watermark(conn, "nws", "alerts", datetime.now(tz=UTC))
    log.info("nws alerts: %d active in AOI, %d deactivated", len(alerts), gone)
    return len(alerts), gone
