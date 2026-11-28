"""Baselines every ML model must beat. Both use only current/past feature columns
from the training table — same information a real-time forecaster would have.

- persistence: the river stays where it is. Surprisingly strong at short horizons.
- rate of rise: linear extrapolation of the last hour's trend. The classic
  flash-flood heuristic ("it rose 2 ft in the last hour...").
"""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd


def persistence(df: pd.DataFrame, steps_ahead: int) -> pd.Series:
    return df["stage_ft"].copy()


def rate_of_rise(df: pd.DataFrame, steps_ahead: int) -> pd.Series:
    slope_per_step = df["stage_rise_1h_ft"] / 4.0  # rise over the last 4 x 15-min steps
    return df["stage_ft"] + slope_per_step.fillna(0.0) * steps_ahead


MODELS: dict[str, Callable[[pd.DataFrame, int], pd.Series]] = {
    "persistence": persistence,
    "rate_of_rise": rate_of_rise,
}
