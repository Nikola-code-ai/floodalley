"""Raw gauge readings -> regular 15-min grid. Pure pandas, no Spark import, because it is
shared: the Spark job applies it per site-year (applyInPandas) and the online path
applies it to the last ~30 h of live readings. One definition = no train/serve skew.
"""

from __future__ import annotations

import pandas as pd

PARAM_COLUMNS = (("00065", "stage_ft"), ("00060", "discharge_cfs"))


def resample_site(pdf: pd.DataFrame) -> pd.DataFrame:
    """pdf: one site's long readings (site, parameter_code, ts, value).

    Bucket mean absorbs 5-min sites and odd offsets; forward-fill bridges short
    telemetry gaps (max 1 h) and never crosses real outages.
    """
    site = pdf["site"].iloc[0]
    out = {}
    for code, col in PARAM_COLUMNS:
        series = (
            pdf[pdf.parameter_code == code]
            .set_index("ts")["value"]
            .sort_index()
            .resample("15min")
            .mean()
        )
        out[col] = series.ffill(limit=4)
    res = pd.DataFrame(out)
    res = res.dropna(how="all")
    res.index.name = "ts"
    res = res.reset_index()
    res.insert(0, "site", site)
    return res[["site", "ts", "stage_ft", "discharge_cfs"]]


def stage_lags(grid: pd.DataFrame, steps: tuple[int, ...]) -> pd.DataFrame:
    """Add stage_lag{k*15}m columns using TIMESTAMPS, not row offsets (the grid has holes;
    same rule as the Spark job: an off-grid lag is null, never a stale reading)."""
    g = grid.set_index("ts")
    for k in steps:
        g[f"stage_lag{k * 15}m"] = (
            g["stage_ft"]
            .reindex(pd.DatetimeIndex(g.index) - pd.Timedelta(minutes=15 * k))
            .to_numpy()
        )
    return g.reset_index()
