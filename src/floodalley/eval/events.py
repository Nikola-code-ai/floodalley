"""Event library: contiguous flood episodes detected from the 15-min stage record.

Events anchor everything honest about evaluation: leakage-safe splits keep whole
events together, event-window metrics stop quiet periods from flattering a model,
and the replay UI (M7) plays these exact windows back.

Threshold per site: official NWPS action stage when defined, else the 99th
percentile of the site's stage record (per the project decision for gauges without
NWS categories).
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import timedelta
from typing import Any

import pandas as pd

from floodalley.common import db
from floodalley.common.config import Settings
from floodalley.eval.data import load_delta, write_curated_parquet

log = logging.getLogger(__name__)

EVENTS_PATH = "events/events.parquet"
BUFFER = timedelta(hours=24)  # context kept around each event
MERGE_GAP = timedelta(hours=48)  # crests closer than this are one episode
FALLBACK_QUANTILE = 0.99


@dataclass
class Event:
    site: str
    event_id: str
    start: pd.Timestamp  # includes the pre-event buffer
    first_crossing: pd.Timestamp
    peak_ts: pd.Timestamp
    end: pd.Timestamp
    peak_stage_ft: float
    threshold_ft: float
    max_rise_1h_ft: float


def detect_events(stage: pd.DataFrame, site: str, threshold: float) -> list[Event]:
    """stage: columns ts (sorted), stage_ft for one site."""
    s = stage.dropna(subset=["stage_ft"]).sort_values("ts")
    above = s[s.stage_ft >= threshold]
    if above.empty:
        return []
    events: list[Event] = []
    runs: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    run_start = prev = above.ts.iloc[0]
    for ts in above.ts.iloc[1:]:
        if ts - prev > MERGE_GAP:
            runs.append((run_start, prev))
            run_start = ts
        prev = ts
    runs.append((run_start, prev))
    for cross, last_above in runs:
        window = s[(s.ts >= cross - BUFFER) & (s.ts <= last_above + BUFFER)]
        peak = window.loc[window.stage_ft.idxmax()]  # type: ignore[call-overload]
        rise = window.stage_ft.diff(4)  # 4 x 15 min = 1 h
        events.append(
            Event(
                site=site,
                event_id=f"{site}-{cross:%Y%m%d%H%M}",
                start=window.ts.iloc[0],
                first_crossing=cross,
                peak_ts=peak.ts,
                end=window.ts.iloc[-1],
                peak_stage_ft=float(peak.stage_ft),
                threshold_ft=float(threshold),
                max_rise_1h_ft=float(rise.max()) if rise.notna().any() else 0.0,
            )
        )
    return events


def thresholds_from_db(settings: Settings) -> dict[str, float]:
    """site -> official action stage (ft), where NWPS defines one."""
    with db.connect(settings) as conn:
        rows = conn.execute(
            "SELECT usgs_id, action_ft FROM nwps_gauges WHERE usgs_id IS NOT NULL"
        ).fetchall()
    return {r[0]: float(r[1]) for r in rows if r[1] is not None}


def build(settings: Settings) -> pd.DataFrame:
    gauge = load_delta(settings, "gauge_15min", columns=["site", "ts", "stage_ft"])
    official = thresholds_from_db(settings)
    all_events: list[dict[str, Any]] = []
    for site, group in gauge.groupby("site"):
        stage = group.dropna(subset=["stage_ft"])
        if stage.empty:
            continue
        threshold = official.get(str(site))
        source = "nwps_action"
        if threshold is None:
            threshold = float(stage.stage_ft.quantile(FALLBACK_QUANTILE))
            source = f"p{int(FALLBACK_QUANTILE * 100)}"
        for ev in detect_events(group, str(site), threshold):
            all_events.append(asdict(ev) | {"threshold_source": source})
        log.info("events %s: threshold %.1f ft (%s)", site, threshold, source)
    df = pd.DataFrame(all_events).sort_values(["site", "start"], ignore_index=True)
    write_curated_parquet(df, EVENTS_PATH, settings)
    log.info("event library: %d events -> %s", len(df), EVENTS_PATH)
    return df


def load(settings: Settings) -> pd.DataFrame:
    from floodalley.eval.data import read_curated_parquet

    return read_curated_parquet(EVENTS_PATH, settings)
