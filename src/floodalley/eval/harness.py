"""Evaluation harness: one entry point that scores any forecaster identically.

A "model" here is any callable (df, steps_ahead) -> predicted stage series using
only current/past columns. M5's ML models plug into the same slot as the baselines,
so every MLflow run is comparable: same data, same events, same metrics.

Every run logs to MLflow: params (model, sites, rows), metrics per horizon
(mae/rmse overall + event windows, POD/FAR/CSI + median lead minutes at 1 h and
3 h), and a per-event peak-error table as a CSV artifact.
"""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from pathlib import Path

import mlflow
import pandas as pd

from floodalley.common.config import Settings
from floodalley.eval import baselines, metrics
from floodalley.eval import events as events_mod
from floodalley.eval.data import load_delta

log = logging.getLogger(__name__)

HORIZONS: dict[int, str] = {1: "15m", 2: "30m", 4: "60m", 8: "120m", 12: "180m"}
CROSSING_HORIZONS = (4, 12)  # alarm skill evaluated at 1 h and 3 h ahead

FEATURE_COLUMNS = [
    "site",
    "ts",
    "stage_ft",
    "stage_rise_1h_ft",
    *(f"target_stage_{label}" for label in HORIZONS.values()),
]

ModelFn = Callable[[pd.DataFrame, int], pd.Series]


def evaluate(
    settings: Settings,
    model_name: str,
    model_fn: ModelFn | None = None,
    experiment: str = "floodalley-eval",
) -> dict[str, float]:
    fn = model_fn or baselines.MODELS[model_name]
    df = (
        load_delta(settings, "training", columns=FEATURE_COLUMNS)
        .sort_values(["site", "ts"])
        .reset_index(drop=True)
    )
    events = events_mod.load(settings)

    # mark rows inside any event window (per site) for event-only metrics
    df["in_event"] = False
    for ev in events.itertuples():
        mask = (df.site == ev.site) & (df.ts >= ev.start) & (df.ts <= ev.end)
        df.loc[mask, "in_event"] = True

    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    mlflow.set_experiment(experiment)
    results: dict[str, float] = {}
    with mlflow.start_run(run_name=model_name):
        mlflow.log_params(
            {
                "model": model_name,
                "sites": ",".join(sorted(df.site.unique())),
                "rows": len(df),
                "events": len(events),
            }
        )
        peak_tables: list[pd.DataFrame] = []
        for k, label in HORIZONS.items():
            y_true = df[f"target_stage_{label}"]
            y_pred = fn(df, k)
            overall = metrics.continuous(y_true, y_pred)
            in_ev = metrics.continuous(y_true[df.in_event], y_pred[df.in_event])
            results[f"mae_{label}"] = overall["mae"]
            results[f"rmse_{label}"] = overall["rmse"]
            results[f"mae_event_{label}"] = in_ev["mae"]

            if k in CROSSING_HORIZONS:
                hits = misses = false_runs = runs = 0
                leads: list[float] = []
                for site, g in df.assign(y_pred=y_pred).groupby("site", sort=True):
                    site_events = events[events.site == site]
                    score = metrics.crossing(g, site_events)
                    hits += score.hits
                    misses += score.misses
                    false_runs += score.false_alarm_runs
                    runs += score.alarm_runs
                    leads += score.lead_minutes
                    peaks = metrics.peak_errors(g, site_events)
                    if not peaks.empty:
                        peak_tables.append(peaks.assign(horizon=label, site=site))
                total = hits + misses
                results[f"pod_{label}"] = hits / total if total else float("nan")
                results[f"far_{label}"] = false_runs / runs if runs else float("nan")
                denom = hits + misses + false_runs
                results[f"csi_{label}"] = hits / denom if denom else float("nan")
                results[f"lead_median_min_{label}"] = (
                    float(pd.Series(leads).median()) if leads else float("nan")
                )

        mlflow.log_metrics({k: v for k, v in results.items() if v == v})  # drop NaNs
        if peak_tables:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "peak_errors.csv"
                pd.concat(peak_tables, ignore_index=True).to_csv(path, index=False)
                mlflow.log_artifact(str(path))
    log.info("evaluated %s: %s", model_name, {k: round(v, 3) for k, v in results.items()})
    return results
