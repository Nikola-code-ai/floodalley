"""Assistant tools — thin wrappers over the SAME service layer as the map, so an answer can
never disagree with what the UI shows. Each result carries its data timestamp and source.

Tool names/semantics follow master prompt §6: get_gauge_status, get_forecast,
get_active_alerts, get_rainfall_summary, find_gauges_near(place), get_event_history(gauge).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any, Protocol


class DataSource(Protocol):
    """What the tools need. GaugeService implements it; tests use a fixture."""

    def statuses(self) -> list[dict[str, Any]]: ...
    def alerts(self) -> list[dict[str, Any]]: ...
    def events(self) -> list[dict[str, Any]]: ...


# approximate town centers (WGS84) — only used to find the nearest gauges
PLACES: dict[str, tuple[float, float]] = {
    "wimberley": (29.9974, -98.0986),
    "blanco": (30.0980, -98.4214),
    "fischer": (29.9760, -98.2640),
    "san marcos": (29.8833, -97.9414),
    "texas state": (29.8889, -97.9384),
    "kyle": (29.9891, -97.8772),
    "buda": (30.0852, -97.8403),
    "martindale": (29.8455, -97.8408),
    "lockhart": (29.8849, -97.6700),
    "luling": (29.6805, -97.6475),
    "dripping springs": (30.1902, -98.0867),
    "johnson city": (30.2769, -98.4120),
}


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p = math.pi / 180
    a = (
        math.sin((lat2 - lat1) * p / 2) ** 2
        + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(a))


def _brief(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "site": s["site"],
        "name": s["name"],
        "river": s["river"],
        "stage_ft": s["stage_ft"],
        "rise_1h_ft": s.get("rise_1h_ft"),
        "level": s["level_label"],
        "threshold_ft": s["threshold_ft"],
        "threshold_label": s["threshold_label"],
        "flood_ft": s.get("flood_ft"),
        "data_ts": s["data_ts"],
        "stale": s["stale"],
        "summary": s["explanation"],
        "source": "USGS gauge via floodalley API",
    }


class Toolbox:
    def __init__(self, data: DataSource) -> None:
        self.data = data

    # ---- helpers
    def _status(self, site: str) -> dict[str, Any] | None:
        return next((s for s in self.data.statuses() if s["site"] == site), None)

    def resolve_site(self, text: str) -> str | None:
        """Site number, gauge name fragment, or a town name -> nearest gauge."""
        t = text.lower()
        m = re.search(r"\b0?8\d{6}\b", t)
        statuses = self.data.statuses()
        if m:
            num = m.group(0).zfill(8)
            if any(s["site"] == num for s in statuses):
                return num
        for s in statuses:  # explicit gauge-name match ("at Wimberley", "nr Kyle")
            place = s["name"].lower().split(" at ")[-1].split(" nr ")[-1]
            if place and place in t:
                return str(s["site"])
        for place in sorted(PLACES, key=len, reverse=True):
            if place in t:
                near = self.find_gauges_near(place)
                if near["gauges"]:
                    return str(near["gauges"][0]["site"])
        return None

    # ---- tools
    def get_gauge_status(self, site: str) -> dict[str, Any]:
        s = self._status(site)
        if s is None:
            return {"error": f"unknown gauge {site}"}
        return _brief(s)

    def get_forecast(self, site: str) -> dict[str, Any]:
        s = self._status(site)
        if s is None:
            return {"error": f"unknown gauge {site}"}
        return {
            **_brief(s),
            "forecast": s["forecast"],
            "note": "p10/p50/p90 = low / middle / high case stage (ft); p_action = chance of "
            "reaching the alarm threshold. No forecast when data is stale or no model.",
        }

    def get_active_alerts(self) -> dict[str, Any]:
        alerts = self.data.alerts()
        return {
            "alerts": [
                {k: a.get(k) for k in ("event", "severity", "headline", "area", "onset", "ends")}
                for a in alerts
            ],
            "count": len(alerts),
            "data_ts": max((a.get("fetched_at") or "" for a in alerts), default=None),
            "source": "NWS api.weather.gov (AOI counties)",
        }

    def get_rainfall_summary(self, site: str) -> dict[str, Any]:
        s = self._status(site)
        if s is None:
            return {"error": f"unknown gauge {site}"}
        return {
            "site": site,
            "name": s["name"],
            "basin_rain_mm": s.get("rain_mm"),
            "hours_of_30d_window_observed": s.get("rain_hours_covered"),
            "data_ts": s["data_ts"],
            "source": "NOAA MRMS radar QPE averaged over the gauge's upstream basin",
        }

    def find_gauges_near(self, place: str) -> dict[str, Any]:
        key = place.lower().strip()
        loc = PLACES.get(key)
        if loc is None:
            match = next((p for p in PLACES if p in key or key in p), None)
            loc = PLACES.get(match) if match else None
        if loc is None:
            return {"error": f"unknown place '{place}'", "known_places": sorted(PLACES)}
        ranked = sorted(
            (
                (_km(loc[0], loc[1], s["lat"], s["lon"]), s)
                for s in self.data.statuses()
                if s.get("lat") is not None
            ),
            key=lambda x: x[0],
        )
        return {
            "place": place,
            "gauges": [
                {"site": s["site"], "name": s["name"], "km": round(d, 1)} for d, s in ranked[:3]
            ],
        }

    def get_event_history(self, site: str) -> dict[str, Any]:
        evs = [e for e in self.data.events() if str(e["site"]) == site]
        return {
            "site": site,
            "events": [
                {
                    "peak_ts": str(e["peak_ts"]),
                    "peak_stage_ft": round(float(e["peak_stage_ft"]), 2),
                    "max_rise_1h_ft": round(float(e["max_rise_1h_ft"]), 2),
                    "threshold_ft": float(e["threshold_ft"]),
                }
                for e in evs
            ],
            "source": "floodalley event library (USGS 15-min record, 2014-2025)",
        }

    def registry(self) -> dict[str, Callable[..., dict[str, Any]]]:
        return {
            "get_gauge_status": self.get_gauge_status,
            "get_forecast": self.get_forecast,
            "get_active_alerts": self.get_active_alerts,
            "get_rainfall_summary": self.get_rainfall_summary,
            "find_gauges_near": self.find_gauges_near,
            "get_event_history": self.get_event_history,
        }


_SITE = {
    "type": "object",
    "properties": {
        "site": {"type": "string", "description": "8-digit USGS site number, e.g. 08171000"}
    },
    "required": ["site"],
}

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_gauge_status",
        "description": "Current stage, trend, threshold and status of one USGS gauge. "
        "Includes the data timestamp and whether the data is stale.",
        "input_schema": _SITE,
    },
    {
        "name": "get_forecast",
        "description": "Model nowcast for one gauge: low/middle/high stage at +15/30/60/120/180 "
        "minutes and the chance of reaching the alarm threshold.",
        "input_schema": _SITE,
    },
    {
        "name": "get_active_alerts",
        "description": "Active NWS flood-related alerts for the project's counties.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_rainfall_summary",
        "description": "Radar rainfall over a gauge's upstream basin: last 1h/3h/6h/24h and "
        "3/7/30-day totals in mm.",
        "input_schema": _SITE,
    },
    {
        "name": "find_gauges_near",
        "description": "Nearest gauges to a town or place in the San Marcos / Blanco basins.",
        "input_schema": {
            "type": "object",
            "properties": {"place": {"type": "string", "description": "e.g. Wimberley"}},
            "required": ["place"],
        },
    },
    {
        "name": "get_event_history",
        "description": "Past floods at a gauge from the event library: crest, time, fastest "
        "one-hour rise.",
        "input_schema": _SITE,
    },
]
