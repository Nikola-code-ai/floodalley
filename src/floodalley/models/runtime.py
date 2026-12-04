"""Model runtime: anything that maps an engineered site frame to scaled quantiles.

`OnnxNowcaster` is what serving, replay and evaluation run — the exported PyTorch model
through ONNX Runtime (ADR-0002), so the numbers on the map are produced by exactly the
artifact that was evaluated. No torch import here: the API image doesn't ship torch.

Model directory layout (written by `floodalley train`):
    nowcast.onnx       inputs seq [N, SEQ_LEN, C_seq], ctx [N, C_ctx]; output q [N, H, Q]
    model_meta.json    version, feature lists, quantiles, horizons, per-site stats, metrics
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import pandas as pd

from floodalley.models import features as F


class QuantileModel(Protocol):
    def predict_scaled(self, frame: pd.DataFrame, rows: np.ndarray, st: F.SiteStats) -> np.ndarray:
        """[len(rows), H, Q] scaled stage changes."""
        ...


@dataclass
class SiteForecast:
    """Stage quantiles + exceedance probabilities for rows of one site."""

    stage_q: np.ndarray  # [n, H, Q] ft, sorted
    p_action: np.ndarray  # [n, H] P(stage > alarm threshold)
    p_flood: np.ndarray | None  # [n, H] P(stage > NWS flood stage), if defined


def forecast_rows(
    model: QuantileModel, frame: pd.DataFrame, rows: np.ndarray, st: F.SiteStats
) -> SiteForecast:
    scaled = model.predict_scaled(frame, rows, st)
    stage_now = frame["stage_ft"].to_numpy(dtype=np.float64)[rows]
    q = F.to_stage_quantiles(scaled.astype(np.float64), stage_now, st.scale_ft)
    p10, p50, p90 = q[..., 0], q[..., 1], q[..., 2]
    p_action = F.exceedance_probability(p10, p50, p90, st.threshold_ft)
    p_flood = (
        F.exceedance_probability(p10, p50, p90, st.flood_ft) if st.flood_ft is not None else None
    )
    return SiteForecast(stage_q=q, p_action=p_action, p_flood=p_flood)


class OnnxNowcaster:
    def __init__(self, model_dir: Path | str) -> None:
        import onnxruntime as ort

        self.dir = Path(model_dir)
        self.meta: dict[str, Any] = json.loads((self.dir / "model_meta.json").read_text())
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2  # small model; don't fight the rest of the pod
        self.session = ort.InferenceSession(
            str(self.dir / "nowcast.onnx"), opts, providers=["CPUExecutionProvider"]
        )
        self.stats = {s: F.SiteStats(**d) for s, d in self.meta["site_stats"].items()}
        if self.meta["ctx_features"] != F.CTX_FEATURES:
            raise ValueError("model was trained with a different ctx feature list")

    @property
    def version(self) -> str:
        return str(self.meta["version"])

    def predict_scaled(self, frame: pd.DataFrame, rows: np.ndarray, st: F.SiteStats) -> np.ndarray:
        out: list[np.ndarray] = []
        for i in range(0, len(rows), 4096):
            r = rows[i : i + 4096]
            seq = F.seq_tensor(frame, r, st)
            ctx = F.ctx_matrix(frame.iloc[r])
            (q,) = self.session.run(["q"], {"seq": seq, "ctx": ctx})
            out.append(np.asarray(q))
        if not out:
            return np.zeros((0, len(F.HORIZON_STEPS), len(F.QUANTILES)), dtype=np.float32)
        return np.concatenate(out)
