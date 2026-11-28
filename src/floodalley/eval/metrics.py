"""Lead-time-aware verification metrics.

Continuous: MAE/RMSE, overall and inside event windows (quiet rivers flatter MAE;
event-window numbers are the ones that matter).

Categorical (NWS-style): an *alarm* at time t means the forecast for t+h crosses the
event threshold. An event counts as detected (hit) when an alarm fires inside its
window at or before the actual first crossing — that alarm is real, actionable lead
time. Alarm runs that overlap no event window are false alarms. POD = hits/events,
FAR = false runs/alarm runs, CSI = hits / (events + false runs).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd


def continuous(y_true: pd.Series, y_pred: pd.Series) -> dict[str, float]:
    err = (y_pred - y_true).dropna()
    if err.empty:
        return {"mae": math.nan, "rmse": math.nan, "n": 0}
    return {
        "mae": float(err.abs().mean()),
        "rmse": float((err**2).mean() ** 0.5),
        "n": len(err),
    }


def _alarm_runs(alarm: pd.Series[bool], ts: pd.Series) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    runs: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    start: pd.Timestamp | None = None
    prev: pd.Timestamp | None = None
    for t, a in zip(ts, alarm, strict=True):
        if a and start is None:
            start = t
        elif not a and start is not None:
            assert prev is not None
            runs.append((start, prev))
            start = None
        prev = t
    if start is not None and prev is not None:
        runs.append((start, prev))
    return runs


@dataclass
class CrossingScore:
    hits: int
    misses: int
    false_alarm_runs: int
    alarm_runs: int
    lead_minutes: list[float]  # per hit: actual first crossing minus first alarm

    @property
    def pod(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else math.nan

    @property
    def far(self) -> float:
        return self.false_alarm_runs / self.alarm_runs if self.alarm_runs else math.nan

    @property
    def csi(self) -> float:
        denom = self.hits + self.misses + self.false_alarm_runs
        return self.hits / denom if denom else math.nan


def crossing(
    site_df: pd.DataFrame,  # one site: ts (sorted), y_pred
    events: pd.DataFrame,  # that site's events: start, first_crossing, end, threshold_ft
) -> CrossingScore:
    hits = misses = false_runs = 0
    leads: list[float] = []
    if events.empty:
        return CrossingScore(0, 0, 0, 0, [])
    threshold = float(events.threshold_ft.iloc[0])
    alarm = site_df["y_pred"] >= threshold
    runs = _alarm_runs(alarm, site_df["ts"])

    for ev in events.itertuples():
        ev_start, ev_end = pd.Timestamp(ev.start), pd.Timestamp(ev.end)  # type: ignore[arg-type]
        crossing_ts = pd.Timestamp(ev.first_crossing)  # type: ignore[arg-type]
        in_window = [(s, e) for s, e in runs if s <= ev_end and e >= ev_start and s <= crossing_ts]
        if in_window:
            hits += 1
            first_alarm = min(s for s, _ in in_window)
            leads.append((crossing_ts - first_alarm).total_seconds() / 60.0)
        else:
            misses += 1
    for s, e in runs:
        overlaps = ((events.start <= e) & (events.end >= s)).any()
        if not overlaps:
            false_runs += 1
    return CrossingScore(hits, misses, false_runs, len(runs), leads)


def peak_errors(
    site_df: pd.DataFrame,  # one site: ts, stage_ft, y_pred
    events: pd.DataFrame,
) -> pd.DataFrame:
    """Per event: predicted vs actual peak magnitude and timing."""
    rows = []
    for ev in events.itertuples():
        w = site_df[
            (site_df.ts >= pd.Timestamp(ev.start))  # type: ignore[arg-type]
            & (site_df.ts <= pd.Timestamp(ev.end))  # type: ignore[arg-type]
        ]
        if w.empty or w.stage_ft.isna().all() or w.y_pred.isna().all():
            continue
        pred_peak_ts = pd.Timestamp(w.loc[w.y_pred.idxmax(), "ts"])  # type: ignore[index,arg-type]
        actual_peak_ts = pd.Timestamp(w.loc[w.stage_ft.idxmax(), "ts"])  # type: ignore[index,arg-type]
        rows.append(
            {
                "event_id": ev.event_id,
                "peak_actual_ft": float(w.stage_ft.max()),
                "peak_pred_ft": float(w.y_pred.max()),
                "peak_mag_err_ft": float(w.y_pred.max() - w.stage_ft.max()),
                "peak_time_err_min": (pred_peak_ts - actual_peak_ts).total_seconds() / 60.0,
            }
        )
    return pd.DataFrame(rows)
