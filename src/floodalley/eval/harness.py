"""Evaluation harness: one entry point that scores any forecaster identically.

Every model — baselines, LightGBM, the ONNX-exported LSTM — is scored on the SAME
held-out years (models.features.TEST_YEARS: whole calendar years, so whole flood
events, never random rows) with the same events and metrics.

A predictor is `(site, engineered site frame) -> (p50 stage [n, H], P(> alarm) [n, H] |
None)`. Baselines produce no probabilities; quantile models do, which adds a Brier
score and a reliability table.

Logged to MLflow per run: params (model, test years, sites, rows), per-horizon
MAE/RMSE overall and inside event windows, median per-site NSE/KGE, POD/FAR/CSI and
median lead minutes at 1 h and 3 h, Brier at 1 h / 3 h; artifacts: per-event peak
errors and calibration tables as CSV.
"""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd

from floodalley.common.config import AoiConfig, Settings
from floodalley.eval import baselines, metrics
from floodalley.eval import events as events_mod
from floodalley.models import dataset
from floodalley.models import features as F
from floodalley.models.runtime import QuantileModel, forecast_rows

log = logging.getLogger(__name__)

HORIZONS: dict[int, str] = dict(zip(F.HORIZON_STEPS, F.HORIZON_LABELS, strict=True))
CROSSING_HORIZONS = (4, 12)  # alarm skill evaluated at 1 h and 3 h ahead

Predictor = Callable[[str, pd.DataFrame], tuple[np.ndarray, np.ndarray | None]]


def baseline_predictor(name: str) -> Predictor:
    fn = baselines.MODELS[name]

    def predict(site: str, f: pd.DataFrame) -> tuple[np.ndarray, None]:
        cols = [fn(f, k).to_numpy(dtype=float) for k in F.HORIZON_STEPS]
        return np.stack(cols, axis=1), None

    return predict


def quantile_predictor(model: QuantileModel, stats: dict[str, F.SiteStats]) -> Predictor:
    def predict(site: str, f: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        fc = forecast_rows(model, f, np.arange(len(f)), stats[site])
        return fc.stage_q[..., 1], fc.p_action

    return predict


def load_eval_frames(
    settings: Settings, aoi: AoiConfig, stats: dict[str, F.SiteStats], years: list[int]
) -> dict[str, pd.DataFrame]:
    per_site: dict[str, list[pd.DataFrame]] = {}
    for y in years:
        for site, f in dataset.load_year_frames(settings, y).items():
            per_site.setdefault(site, []).append(f)
    frames = {s: pd.concat(v, ignore_index=True) for s, v in per_site.items()}
    out = F.engineer(frames, stats, aoi)
    for f in out.values():
        f["stage_rise_1h_ft"] = f["stage_ft"] - f["stage_lag60m"]
    return out


def evaluate(
    settings: Settings,
    aoi: AoiConfig,
    model_name: str,
    predictor: Predictor,
    stats: dict[str, F.SiteStats],
    frames: dict[str, pd.DataFrame] | None = None,
    experiment: str = "floodalley-eval",
) -> dict[str, float]:
    years = sorted(F.TEST_YEARS)
    frames = frames if frames is not None else load_eval_frames(settings, aoi, stats, years)
    events = events_mod.load(settings)
    events = events[pd.to_datetime(events.peak_ts).dt.year.isin(years)]

    # predictions per site, then one long frame for scoring
    parts: list[pd.DataFrame] = []
    for site, f in frames.items():
        p50, p_act = predictor(site, f)
        cols: dict[str, object] = {
            "site": site,
            "ts": f["ts"].to_numpy(),
            "stage_ft": f["stage_ft"].to_numpy(),
            "threshold_ft": stats[site].threshold_ft,
        }
        for h, lab in enumerate(HORIZONS.values()):
            cols[f"target_{lab}"] = f[f"target_stage_{lab}"].to_numpy()
            cols[f"pred_{lab}"] = p50[:, h]
            if p_act is not None:
                cols[f"prob_{lab}"] = p_act[:, h]
        parts.append(pd.DataFrame(cols))
    df = pd.concat(parts, ignore_index=True).sort_values(["site", "ts"], ignore_index=True)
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
                "test_years": ",".join(map(str, years)),
                "sites": ",".join(sorted(df.site.unique())),
                "rows": len(df),
                "events": len(events),
            }
        )
        peak_tables: list[pd.DataFrame] = []
        calib_tables: list[pd.DataFrame] = []
        for k, lab in HORIZONS.items():
            y_true, y_pred = df[f"target_{lab}"], df[f"pred_{lab}"]
            overall = metrics.continuous(y_true, y_pred)
            in_ev = metrics.continuous(y_true[df.in_event], y_pred[df.in_event])
            results[f"mae_{lab}"] = overall["mae"]
            results[f"rmse_{lab}"] = overall["rmse"]
            results[f"mae_event_{lab}"] = in_ev["mae"]
            eff = [
                metrics.nse_kge(g[f"target_{lab}"], g[f"pred_{lab}"]) for _, g in df.groupby("site")
            ]
            results[f"nse_median_{lab}"] = float(np.nanmedian([e["nse"] for e in eff]))
            results[f"kge_median_{lab}"] = float(np.nanmedian([e["kge"] for e in eff]))

            if k in CROSSING_HORIZONS:
                hits = misses = false_runs = runs = 0
                leads: list[float] = []
                for site_key, g in df.assign(y_pred=y_pred).groupby("site", sort=True):
                    site = str(site_key)
                    site_events = events[events.site == site]
                    score = metrics.crossing(g, site_events)
                    hits += score.hits
                    misses += score.misses
                    false_runs += score.false_alarm_runs
                    runs += score.alarm_runs
                    leads += score.lead_minutes
                    peaks = metrics.peak_errors(g, site_events)
                    if not peaks.empty:
                        peak_tables.append(peaks.assign(horizon=lab, site=site))
                total = hits + misses
                results[f"pod_{lab}"] = hits / total if total else float("nan")
                results[f"far_{lab}"] = false_runs / runs if runs else float("nan")
                denom = hits + misses + false_runs
                results[f"csi_{lab}"] = hits / denom if denom else float("nan")
                results[f"lead_median_min_{lab}"] = (
                    float(pd.Series(leads).median()) if leads else float("nan")
                )
                if f"prob_{lab}" in df:
                    observed = (y_true > df.threshold_ft).where(y_true.notna())
                    results[f"brier_{lab}"] = metrics.brier(df[f"prob_{lab}"], observed)
                    calib_tables.append(
                        metrics.calibration(df[f"prob_{lab}"], observed).assign(horizon=lab)
                    )

        mlflow.log_metrics({k: v for k, v in results.items() if v == v})  # drop NaNs
        with tempfile.TemporaryDirectory() as tmp:
            if peak_tables:
                path = Path(tmp) / "peak_errors.csv"
                pd.concat(peak_tables, ignore_index=True).to_csv(path, index=False)
                mlflow.log_artifact(str(path))
            if calib_tables:
                path = Path(tmp) / "calibration.csv"
                pd.concat(calib_tables, ignore_index=True).to_csv(path, index=False)
                mlflow.log_artifact(str(path))
    log.info("evaluated %s: %s", model_name, {k: round(v, 3) for k, v in results.items()})
    return results
