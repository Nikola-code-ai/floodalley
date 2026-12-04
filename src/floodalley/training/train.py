"""`floodalley train`: baselines -> LightGBM -> LSTM, all scored by the same harness.

Steps (everything logs to MLflow; experiment "floodalley-eval" for scores,
"floodalley-train" for the training runs themselves):
  1. per-site scaling stats from TRAINING years only
  2. training + validation arrays (year-at-a-time, quiet rows subsampled)
  3. LightGBM quantile models   -> evaluated on the test years
  4. LSTM (PyTorch, pinball)    -> exported to ONNX -> the ONNX file is what gets
     evaluated (so the served artifact IS the scored artifact) -> registered in MLflow
  5. model_meta.json with stats, features, version and headline metrics
"""

from __future__ import annotations

import gc
import json
import logging
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import mlflow
import numpy as np
import yaml

from floodalley.common.config import AoiConfig, Settings
from floodalley.eval import harness
from floodalley.models import dataset
from floodalley.models import features as F

log = logging.getLogger(__name__)


def _git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "nogit"


def run(settings: Settings, aoi: AoiConfig, config_path: Path) -> dict[str, Any]:
    cfg = yaml.safe_load(config_path.read_text())
    years = dataset.available_years(settings)
    train_years = [y for y in years if y not in F.TEST_YEARS | F.VAL_YEARS]
    val_years = [y for y in years if y in F.VAL_YEARS]
    log.info("years: train %s | val %s | test %s", train_years, val_years, sorted(F.TEST_YEARS))

    stats = dataset.training_site_stats(settings, aoi, train_years)
    tr = dataset.build_arrays(settings, aoi, train_years, stats, subsample=True, seed=cfg["seed"])
    va = dataset.build_arrays(settings, aoi, val_years, stats, subsample=True, seed=cfg["seed"])
    ctx, seq, y, w = tr.stacked()
    val = va.stacked()
    del tr, va
    gc.collect()
    log.info("train rows %d, val rows %d", len(y), len(val[2]))

    eval_frames = harness.load_eval_frames(settings, aoi, stats, sorted(F.TEST_YEARS))
    summary: dict[str, Any] = {"baselines": {}, "train_rows": len(y), "val_rows": len(val[2])}
    for name in ("persistence", "rate_of_rise"):
        summary["baselines"][name] = harness.evaluate(
            settings, aoi, name, harness.baseline_predictor(name), stats, eval_frames
        )

    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    if cfg["lgbm"]["enabled"]:
        from floodalley.models.lgbm import PARAMS, LgbmQuantile

        PARAMS["num_threads"] = cfg["threads"]
        lg = LgbmQuantile()
        mlflow.set_experiment("floodalley-train")
        with mlflow.start_run(run_name="lgbm"):
            mlflow.log_params({"rounds": cfg["lgbm"]["rounds"], "train_rows": len(y)})
            mlflow.log_metrics(lg.fit(ctx, y, w, val[0], val[2], rounds=cfg["lgbm"]["rounds"]))
        summary["lgbm"] = harness.evaluate(
            settings, aoi, "lgbm", harness.quantile_predictor(lg, stats), stats, eval_frames
        )
        del lg
        gc.collect()

    from floodalley.models import lstm
    from floodalley.models.runtime import OnnxNowcaster

    lc = cfg["lstm"]
    mlflow.set_experiment("floodalley-train")
    out_dir = Path(cfg["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    with mlflow.start_run(run_name="lstm") as run_:
        mlflow.log_params({**lc, "train_rows": len(y), "seq_len": F.SEQ_LEN})
        model, history = lstm.train(
            ctx,
            seq,
            y,
            w,
            val,
            epochs=lc["epochs"],
            batch=lc["batch"],
            lr=lc["lr"],
            threads=cfg["threads"],
            seed=cfg["seed"],
            hidden=lc["hidden"],
        )
        for h in history:
            mlflow.log_metrics(
                {"train_loss": h["train_loss"], "val_loss": h["val_loss"]}, step=int(h["epoch"])
            )
        onnx_path = out_dir / "nowcast.onnx"
        lstm.export_onnx(model, ctx.shape[1], seq.shape[2], onnx_path)
        version = f"lstm-{datetime.now(tz=UTC):%Y%m%d}-{_git_sha()}"
        meta: dict[str, Any] = {
            "version": version,
            "trained_at": datetime.now(tz=UTC).isoformat(),
            "mlflow_run_id": run_.info.run_id,
            "train_years": train_years,
            "val_years": val_years,
            "test_years": sorted(F.TEST_YEARS),
            "horizons": list(F.HORIZON_LABELS),
            "quantiles": list(F.QUANTILES),
            "seq_len": F.SEQ_LEN,
            "ctx_features": F.CTX_FEATURES,
            "seq_channels": F.SEQ_CHANNELS,
            "site_stats": {s: st.to_dict() for s, st in stats.items()},
        }
        (out_dir / "model_meta.json").write_text(json.dumps(meta, indent=2))
        mlflow.log_artifacts(str(out_dir), artifact_path="nowcast")
        meta["registry_version"] = _register(cfg["registered_model"], onnx_path)

    del ctx, seq, y, w, val
    gc.collect()
    onnx_model = OnnxNowcaster(out_dir)
    summary["lstm"] = harness.evaluate(
        settings,
        aoi,
        "lstm_onnx",
        harness.quantile_predictor(onnx_model, stats),
        stats,
        eval_frames,
    )
    meta["test_metrics"] = {
        "lstm": summary["lstm"],
        "lgbm": summary.get("lgbm"),
        **summary["baselines"],
    }
    (out_dir / "model_meta.json").write_text(json.dumps(meta, indent=2, default=float))
    summary["version"] = version
    return summary


def _register(name: str, onnx_path: Path) -> int | None:
    """Log the ONNX model as an MLflow model and register a new version (call inside the
    active run). Best effort: the file on disk is what serving loads; the registry is
    the audit trail linking every served version to its run, params and metrics."""
    try:
        import mlflow.onnx
        import onnx

        info = mlflow.onnx.log_model(
            onnx.load(str(onnx_path)), name="model", registered_model_name=name
        )
        return int(info.registered_model_version) if info.registered_model_version else None
    except Exception as e:  # registry is optional locally — never fail training on it
        log.warning("model registry step skipped: %s", e)
        return None


def summary_table(summary: dict[str, Any]) -> str:
    rows = ["model            mae_ev_60m  mae_ev_180m  pod_60m  far_60m  lead_60m  csi_180m"]
    models = {**summary["baselines"], "lgbm": summary.get("lgbm"), "lstm": summary["lstm"]}
    for name, r in models.items():
        if not r:
            continue
        rows.append(
            f"{name:<16} {r['mae_event_60m']:>10.2f}  {r['mae_event_180m']:>11.2f}  "
            f"{r['pod_60m']:>7.2f}  {r['far_60m']:>7.2f}  {r['lead_median_min_60m']:>8.0f}  "
            f"{r['csi_180m']:>8.2f}"
        )
    return "\n".join(rows) + f"\n(np: {np.__version__})"
