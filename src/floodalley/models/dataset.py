"""Training/evaluation arrays from the curated `training` Delta table.

Memory-conscious by design (this runs on a 15 GB laptop next to a kind cluster): the
table is read one YEAR at a time, features are float32, and quiet rows in training
years are subsampled — a flat river at 2 ft for months teaches the model nothing that
5% of those rows doesn't. Val/test years are never subsampled.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from floodalley.common.config import AoiConfig, Settings
from floodalley.eval.data import load_delta
from floodalley.models import features as F

log = logging.getLogger(__name__)

QUIET_KEEP_FRACTION = 0.05


def available_years(settings: Settings) -> list[int]:
    df = load_delta(settings, "training", columns=["year"])
    return sorted(int(y) for y in df["year"].unique())


def load_year_frames(
    settings: Settings, year: int, columns: list[str] | None = None
) -> dict[str, pd.DataFrame]:
    cols = columns or [*F.BASE_COLUMNS, *F.TARGET_COLUMNS]
    df = load_delta(settings, "training", columns=cols, years=[year])
    df["site"] = df["site"].astype(str)
    return {str(s): g.reset_index(drop=True) for s, g in df.groupby("site")}


def training_site_stats(
    settings: Settings, aoi: AoiConfig, train_years: list[int]
) -> dict[str, F.SiteStats]:
    """Median/p99 from TRAINING years only — test-year stages never leak into scaling."""
    parts: dict[str, list[pd.Series]] = {}
    for y in train_years:
        for site, f in load_year_frames(settings, y, ["site", "ts", "stage_ft"]).items():
            parts.setdefault(site, []).append(f["stage_ft"])
    return F.compute_site_stats({s: pd.concat(v) for s, v in parts.items()}, aoi)


@dataclass
class Arrays:
    ctx: list[np.ndarray] = field(default_factory=list)
    seq: list[np.ndarray] = field(default_factory=list)
    y: list[np.ndarray] = field(default_factory=list)
    w: list[np.ndarray] = field(default_factory=list)

    def stacked(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        return (
            np.concatenate(self.ctx),
            np.concatenate(self.seq),
            np.concatenate(self.y),
            np.concatenate(self.w),
        )


def _interesting(f: pd.DataFrame, y: np.ndarray) -> np.ndarray:
    rising = (f["stage_ft"] - f["stage_lag60m"]).abs().fillna(0).to_numpy() >= 0.1
    wet = f["rain_6h_mm"].fillna(0).to_numpy() >= 1.0
    high = f["stage_rel"].to_numpy() > 0.3
    moves = np.nan_to_num(np.abs(y)).max(axis=1) >= 0.05
    return np.asarray(rising | wet | high | moves)


def build_arrays(
    settings: Settings,
    aoi: AoiConfig,
    years: list[int],
    stats: dict[str, F.SiteStats],
    subsample: bool,
    seed: int = 0,
) -> Arrays:
    rng = np.random.default_rng(seed)
    out = Arrays()
    for year in years:
        frames = F.engineer(load_year_frames(settings, year), stats, aoi)
        n_year = 0
        for site, f in frames.items():
            st = stats[site]
            y = F.scaled_targets(f, st)
            has_target = ~np.isnan(y).all(axis=1)
            keep = has_target
            if subsample:
                keep = keep & (_interesting(f, y) | (rng.random(len(f)) < QUIET_KEEP_FRACTION))
            rows = np.flatnonzero(keep)
            if rows.size == 0:
                continue
            fy = y[rows]
            # weight the rows where the river actually moves: that's what we're for
            w = 1.0 + 4.0 * (np.nan_to_num(np.abs(fy)).max(axis=1) > 0.2)
            out.ctx.append(F.ctx_matrix(f.iloc[rows]))
            out.seq.append(F.seq_tensor(f, rows, st))
            out.y.append(fy)
            out.w.append(w.astype(np.float32))
            n_year += rows.size
        log.info("year %d: %d rows", year, n_year)
    return out
