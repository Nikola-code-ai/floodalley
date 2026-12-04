"""LightGBM benchmark (model ladder rung 2): one quantile regressor per lead x quantile.

Same ctx features and scaled targets as the LSTM, so the comparison isolates what the
sequence encoder adds. Batch/eval only — never served.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

from floodalley.models import features as F

log = logging.getLogger(__name__)

PARAMS: dict[str, Any] = {
    "objective": "quantile",
    "learning_rate": 0.05,
    "num_leaves": 31,
    "min_data_in_leaf": 100,
    "feature_fraction": 0.9,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "num_threads": 2,  # laptop-friendly; see docs/learning-notes.md (resource caps)
    "verbose": -1,
}


class LgbmQuantile:
    def __init__(self) -> None:
        self.boosters: dict[tuple[int, int], Any] = {}  # (horizon idx, quantile idx)

    def fit(
        self,
        ctx: np.ndarray,
        y: np.ndarray,
        w: np.ndarray,
        val_ctx: np.ndarray,
        val_y: np.ndarray,
        rounds: int = 400,
    ) -> dict[str, float]:
        import lightgbm as lgb

        scores: dict[str, float] = {}
        for h, lab in enumerate(F.HORIZON_LABELS):
            m = ~np.isnan(y[:, h])
            vm = ~np.isnan(val_y[:, h])
            for qi, q in enumerate(F.QUANTILES):
                train = lgb.Dataset(ctx[m], y[m, h], weight=w[m], feature_name=F.CTX_FEATURES)
                val = lgb.Dataset(val_ctx[vm], val_y[vm, h], reference=train)
                booster = lgb.train(
                    {**PARAMS, "alpha": q},
                    train,
                    num_boost_round=rounds,
                    valid_sets=[val],
                    callbacks=[lgb.early_stopping(30, verbose=False)],
                )
                self.boosters[(h, qi)] = booster
                scores[f"lgbm_best_iter_{lab}_q{int(q * 100)}"] = float(booster.best_iteration)
            log.info("lgbm %s done", lab)
        return scores

    def predict_scaled(self, frame: pd.DataFrame, rows: np.ndarray, st: F.SiteStats) -> np.ndarray:
        ctx = F.ctx_matrix(frame.iloc[rows])
        out = np.zeros((len(rows), len(F.HORIZON_LABELS), len(F.QUANTILES)), dtype=np.float32)
        for (h, qi), b in self.boosters.items():
            out[:, h, qi] = b.predict(ctx, num_iteration=b.best_iteration)
        return out
