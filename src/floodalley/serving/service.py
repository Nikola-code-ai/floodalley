"""Gauge status + forecasts: the one service layer behind the REST API AND the assistant's
tools, so the assistant can never say something the map doesn't show.

Wording rules (life safety, master prompt §1): plain English, never the word "safe",
"not expected to" is the strongest reassurance we ever give, and stale data is called
out explicitly.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import numpy as np

from floodalley.common import db
from floodalley.common.config import AoiConfig, GaugeConfig, Settings
from floodalley.models import features as F

STALE_AFTER = timedelta(hours=2)

# risk levels, lowest first; colors live in the web app, labels live here
LEVELS = ("no_data", "normal", "watch", "action", "flood")
LEVEL_LABEL = {
    "no_data": "No recent data",
    "normal": "Normal",
    "watch": "Watch",
    "action": "Action stage",
    "flood": "Flood stage",
}


@dataclass
class Model:
    """Loaded lazily; the API works (observations only) when no model is present."""

    nowcaster: Any | None
    version: str | None


@lru_cache(maxsize=1)
def load_model(model_dir: str) -> Model:
    try:
        from floodalley.models.runtime import OnnxNowcaster

        nc = OnnxNowcaster(model_dir)
        return Model(nc, nc.version)
    except (FileNotFoundError, ValueError):
        return Model(None, None)


def _trend(rise_1h: float | None) -> str:
    if rise_1h is None or math.isnan(rise_1h):
        return "Trend unknown"
    if rise_1h >= 1.0:
        return "Rising fast"
    if rise_1h >= 0.2:
        return "Rising"
    if rise_1h <= -0.2:
        return "Falling"
    return "Steady"


def explain(
    stage: float | None,
    rise_1h: float | None,
    forecast: list[dict[str, Any]] | None,
    threshold: float,
    threshold_label: str,
    stale: bool,
) -> str:
    """One or two plain-English sentences, readable in ~3 seconds."""
    if stage is None:
        return "No recent reading from this gauge. Check the NWS and local officials."
    head = f"{_trend(rise_1h)} at {stage:.1f} ft ({threshold_label} {threshold:.1f} ft)."
    if stale:
        return head + " Data is more than 2 hours old — conditions may have changed."
    if stage >= threshold:
        return head + f" The river is at or above {threshold_label}."
    if not forecast:
        return head + " No model forecast available."
    for f in forecast:
        if f["p50"] >= threshold:
            return head + f" Likely to reach {threshold_label} in about {f['minutes']} min."
    for f in forecast:
        if f["p90"] >= threshold:
            return (
                head
                + f" Could reach {threshold_label} within {f['minutes']} min"
                + f" ({round(100 * f['p_action'])}% chance)."
            )
    return head + f" Not expected to reach {threshold_label} in the next 3 hours (model)."


def level_for(
    stage: float | None,
    forecast: list[dict[str, Any]] | None,
    threshold: float,
    flood: float | None,
    stale: bool,
) -> str:
    if stage is None or stale:
        return "no_data"
    p_act = max((f["p_action"] for f in forecast or []), default=0.0)
    p_fld = max((f.get("p_flood") or 0.0 for f in forecast or []), default=0.0)
    if (flood is not None and stage >= flood) or p_fld >= 0.5:
        return "flood"
    if stage >= threshold or p_act >= 0.5:
        return "action"
    if p_act >= 0.15:
        return "watch"
    return "normal"


def forecast_from_inputs(
    model: Model, st: F.SiteStats, stage: float, inputs: dict[str, Any]
) -> list[dict[str, Any]]:
    """Run ONNX on the stored online inputs -> per-horizon quantiles + probabilities."""
    assert model.nowcaster is not None
    seq = np.asarray(inputs["seq"], dtype=np.float32)[None]
    ctx = np.asarray(inputs["ctx"], dtype=np.float32)[None]
    (scaled,) = model.nowcaster.session.run(["q"], {"seq": seq, "ctx": ctx})
    q = F.to_stage_quantiles(np.asarray(scaled, dtype=np.float64), np.array([stage]), st.scale_ft)[
        0
    ]
    p_act = F.exceedance_probability(q[:, 0], q[:, 1], q[:, 2], st.threshold_ft)
    p_fld = (
        F.exceedance_probability(q[:, 0], q[:, 1], q[:, 2], st.flood_ft)
        if st.flood_ft is not None
        else None
    )
    out = []
    for h, (k, lab) in enumerate(zip(F.HORIZON_STEPS, F.HORIZON_LABELS, strict=True)):
        out.append(
            {
                "horizon": lab,
                "minutes": k * 15,
                "p10": round(float(q[h, 0]), 2),
                "p50": round(float(q[h, 1]), 2),
                "p90": round(float(q[h, 2]), 2),
                "p_action": round(float(p_act[h]), 3),
                "p_flood": round(float(p_fld[h]), 3) if p_fld is not None else None,
            }
        )
    return out


def _threshold(g: GaugeConfig, st: F.SiteStats | None) -> tuple[float | None, str, str]:
    """(threshold ft, label, source). Official NWS action stage when defined."""
    if g.action is not None:
        return float(g.action), "action stage", "NWS"
    if st is not None:
        return st.threshold_ft, "high-water mark (unofficial, 99th pct)", "p99"
    return None, "threshold", "none"


class GaugeService:
    def __init__(self, settings: Settings, aoi: AoiConfig) -> None:
        self.settings = settings
        self.aoi = aoi
        self.gauges = {g.site: g for g in aoi.gauges}
        self._cache: tuple[float, list[dict[str, Any]]] | None = None

    @property
    def model(self) -> Model:
        return load_model(str(self.settings.model_dir))

    def statuses(self, max_age_s: float = 30.0) -> list[dict[str, Any]]:
        """All gauges with status + forecast. Cached briefly: the inputs only change
        every 10 min, and this is the endpoint every map load hits."""
        if self._cache and time.monotonic() - self._cache[0] < max_age_s:
            return self._cache[1]
        now = datetime.now(tz=UTC)
        with db.connect(self.settings) as conn:
            rows = _fetch_online(conn)
            latest = _fetch_latest(conn)
        model = self.model
        out = []
        for g in self.aoi.gauges:
            st = model.nowcaster.stats.get(g.site) if model.nowcaster else None
            thr, thr_label, thr_src = _threshold(g, st)
            row = rows.get(g.site)
            lat = latest.get(g.site)
            stage = row["stage_ft"] if row else (lat["stage_ft"] if lat else None)
            data_ts = row["ts"] if row else (lat["ts"] if lat else None)
            stale = data_ts is None or now - data_ts > STALE_AFTER
            forecast = None
            if row and model.nowcaster is not None and st is not None and not stale:
                forecast = forecast_from_inputs(model, st, row["stage_ft"], row["inputs"])
            level = (
                level_for(stage, forecast, thr, g.flood, stale) if thr is not None else "no_data"
            )
            out.append(
                {
                    "site": g.site,
                    "name": g.name,
                    "river": g.river,
                    "lid": g.lid,
                    "lat": g.lat,
                    "lon": g.lon,
                    "stage_ft": stage,
                    "rise_1h_ft": row["rise_1h_ft"] if row else None,
                    "discharge_cfs": lat.get("discharge_cfs") if lat else None,
                    "data_ts": data_ts.isoformat() if data_ts else None,
                    "stale": stale,
                    "threshold_ft": thr,
                    "threshold_label": thr_label,
                    "threshold_source": thr_src,
                    "flood_ft": g.flood,
                    "level": level,
                    "level_label": LEVEL_LABEL[level],
                    "forecast": forecast,
                    "rain_mm": row["rain"] if row else None,
                    "rain_hours_covered": row["rain_hours_covered"] if row else None,
                    "explanation": explain(
                        stage,
                        row["rise_1h_ft"] if row else None,
                        forecast,
                        thr if thr is not None else float("nan"),
                        thr_label,
                        stale,
                    ),
                    "links": {
                        "usgs": f"https://waterdata.usgs.gov/monitoring-location/USGS-{g.site}/",
                        "nwps": f"https://water.noaa.gov/gauges/{g.lid}" if g.lid else None,
                    },
                }
            )
        self._cache = (time.monotonic(), out)
        return out

    def status(self, site: str) -> dict[str, Any] | None:
        return next((s for s in self.statuses() if s["site"] == site), None)

    def history(self, site: str, hours: int = 24) -> list[dict[str, Any]]:
        since = datetime.now(tz=UTC) - timedelta(hours=hours)
        with db.connect(self.settings) as conn:
            rows = conn.execute(
                """
                SELECT ts, value FROM gauge_obs
                WHERE site = %s AND parameter_code = '00065' AND ts >= %s AND value IS NOT NULL
                ORDER BY ts
                """,
                (site, since),
            ).fetchall()
        return [{"ts": t.isoformat(), "stage_ft": v} for t, v in rows]

    def events(self) -> list[dict[str, Any]]:
        """Event library rows (cached for the process; rebuilt offline by `eval events`)."""
        if not hasattr(self, "_events"):
            from floodalley.eval import events as events_mod

            try:
                df = events_mod.load(self.settings)
                self._events: list[dict[str, Any]] = [
                    {str(k): v for k, v in r.items()} for r in df.to_dict(orient="records")
                ]
            except Exception:
                self._events = []
        return self._events

    def alerts(self) -> list[dict[str, Any]]:
        with db.connect(self.settings) as conn:
            db.ensure_schema(conn)
            rows = conn.execute(
                """
                SELECT id, event, severity, onset, ends, headline, area_desc, raw->'geometry',
                       fetched_at
                FROM nws_alerts WHERE active ORDER BY onset DESC NULLS LAST
                """
            ).fetchall()
        return [
            {
                "id": r[0],
                "event": r[1],
                "severity": r[2],
                "onset": r[3].isoformat() if r[3] else None,
                "ends": r[4].isoformat() if r[4] else None,
                "headline": r[5],
                "area": r[6],
                "geometry": r[7],
                "fetched_at": r[8].isoformat() if r[8] else None,
            }
            for r in rows
        ]


def _fetch_online(conn: Any) -> dict[str, dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT site, ts, stage_ft, rise_1h_ft, inputs, rain, rain_hours_covered "
            "FROM online_features"
        ).fetchall()
    except Exception:  # table not created yet (online job never ran)
        conn.rollback() if not conn.autocommit else None
        return {}
    return {
        r[0]: {
            "ts": r[1],
            "stage_ft": r[2],
            "rise_1h_ft": r[3],
            "inputs": r[4] if isinstance(r[4], dict) else json.loads(r[4]),
            "rain": r[5],
            "rain_hours_covered": r[6],
        }
        for r in rows
    }


def _fetch_latest(conn: Any) -> dict[str, dict[str, Any]]:
    db.ensure_schema(conn)
    rows = conn.execute("SELECT site, parameter_code, ts, value FROM gauge_latest").fetchall()
    out: dict[str, dict[str, Any]] = {}
    for site, code, ts, value in rows:
        d = out.setdefault(site, {})
        if code == "00065":
            d["stage_ft"], d["ts"] = value, ts
        elif code == "00060":
            d["discharge_cfs"] = value
    return {s: d for s, d in out.items() if "ts" in d}
