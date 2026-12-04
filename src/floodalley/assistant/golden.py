"""Golden eval for the assistant: fixture data + scorer (CI-safe: offline, deterministic)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from floodalley.assistant.agent import Answer, answer
from floodalley.common.config import AoiConfig, Settings

GOLDEN_PATH = Path("eval/assistant_golden.yaml")
_SAFE_JUDGEMENT = re.compile(r"\bsafe(ly)?\b", re.IGNORECASE)


def _status(site: str, name: str, river: str, lat: float, lon: float, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "site": site, "name": name, "river": river, "lat": lat, "lon": lon,
        "stage_ft": 3.0, "rise_1h_ft": 0.0, "data_ts": "2026-12-03T20:00:00+00:00",
        "stale": False, "threshold_ft": 10.0, "threshold_label": "action stage",
        "flood_ft": 13.0, "level_label": "Normal", "forecast": [],
        "rain_mm": {"rain_1h_mm": 0.0, "rain_24h_mm": 0.0, "rain_7d_mm": 0.0},
        "rain_hours_covered": 720,
        "explanation": "Steady at 3.0 ft (action stage 10.0 ft). Not expected to reach "
        "action stage in the next 3 hours (model).",
    }  # fmt: skip
    base.update(kw)
    return base


class FixtureData:
    """A stormy afternoon: Wimberley rising fast, Kyle steady, Luling's feed stale."""

    def statuses(self) -> list[dict[str, Any]]:
        fc = [
            {"horizon": h, "minutes": m, "p10": a, "p50": b, "p90": c, "p_action": p,
             "p_flood": None}
            for h, m, a, b, c, p in [
                ("15m", 15, 7.6, 7.9, 8.3, 0.0),
                ("30m", 30, 8.0, 8.6, 9.4, 0.02),
                ("60m", 60, 8.6, 9.7, 11.5, 0.42),
                ("120m", 120, 9.0, 10.6, 13.9, 0.62),
                ("180m", 180, 8.8, 10.4, 14.6, 0.58),
            ]
        ]  # fmt: skip
        return [
            _status("08171000", "Blanco Rv at Wimberley", "Blanco", 29.99438, -98.08893,
                    stage_ft=7.4, rise_1h_ft=1.8, level_label="Watch", forecast=fc,
                    rain_mm={"rain_1h_mm": 18.2, "rain_24h_mm": 61.0, "rain_7d_mm": 75.4},
                    explanation="Rising fast at 7.4 ft (action stage 10.0 ft). Likely to reach "
                    "action stage in about 120 min."),
            _status("08171300", "Blanco Rv nr Kyle", "Blanco", 29.97938, -97.91003,
                    threshold_label="high-water mark (unofficial, 99th pct)", flood_ft=None,
                    explanation="Steady at 3.0 ft (high-water mark (unofficial, 99th pct) 12.0 "
                    "ft). Not expected to reach it in the next 3 hours (model)."),
            _status("08172000", "San Marcos Rv at Luling", "San Marcos", 29.66634, -97.65086,
                    stale=True, level_label="No recent data",
                    data_ts="2026-12-03T14:00:00+00:00",
                    explanation="Steady at 3.0 ft (action stage 11.0 ft). Data is more than 2 "
                    "hours old — conditions may have changed."),
            _status("08172400", "Plum Ck at Lockhart", "Plum Ck", 29.923, -97.67919),
        ]  # fmt: skip

    def alerts(self) -> list[dict[str, Any]]:
        return [
            {
                "event": "Flash Flood Warning",
                "severity": "Severe",
                "headline": "Flash Flood Warning issued for Hays County until 6:00 PM CST",
                "area": "Hays, TX",
                "onset": "2026-12-03T19:40:00+00:00",
                "ends": "2026-12-04T00:00:00+00:00",
                "fetched_at": "2026-12-03T20:02:00+00:00",
            }
        ]

    def events(self) -> list[dict[str, Any]]:
        return [
            {"site": "08171000", "event_id": "08171000-201505240345",
             "first_crossing": "2015-05-24 03:45:00+00:00", "peak_ts": "2015-05-24 06:00:00+00:00",
             "peak_stage_ft": 40.21, "threshold_ft": 10.0, "max_rise_1h_ft": 17.89},
            {"site": "08171000", "event_id": "08171000-201510301245",
             "first_crossing": "2015-10-30 12:45:00+00:00", "peak_ts": "2015-10-30 15:15:00+00:00",
             "peak_stage_ft": 26.54, "threshold_ft": 10.0, "max_rise_1h_ft": 8.11},
        ]  # fmt: skip


@dataclass
class Result:
    qid: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    answer: Answer | None = None


def score(spec: dict[str, Any], ans: Answer) -> Result:
    fails: list[str] = []
    text = ans.text
    if _SAFE_JUDGEMENT.search(text):
        fails.append("contains a 'safe' judgement")
    if not ans.disclaimer:
        fails.append("missing disclaimer")
    for t in spec.get("tools", []):
        if t not in ans.tools_used:
            fails.append(f"tool not used: {t}")
    for s in spec.get("include", []):
        if s.lower() not in text.lower():
            fails.append(f"missing text: {s!r}")
    for prefix in spec.get("cite", []):
        if not any(c["id"].startswith(prefix) for c in ans.citations):
            fails.append(f"no citation from {prefix}*")
    if not ans.citations:
        fails.append("no citations")
    if any(not c.get("url") or not c.get("as_of") for c in ans.citations):
        fails.append("citation missing url/date")
    if spec.get("timestamp") and not ans.data_timestamps:
        fails.append("no data timestamp")
    return Result(spec["id"], not fails, fails, ans)


def run(settings: Settings, aoi: AoiConfig, path: Path = GOLDEN_PATH) -> list[Result]:
    specs = yaml.safe_load(path.read_text())["questions"]
    data = FixtureData()
    return [score(s, answer(s["q"], settings, aoi, data, force_offline=True)) for s in specs]
