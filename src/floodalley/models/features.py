"""Model features — ONE implementation shared by training, evaluation, replay and serving.

Everything a model sees is derived here from a "site frame": per-site 15-min rows with
the columns of the curated `training` table (stage, stage lags, basin rain windows).
Training reads that table; the online path (floodalley.serving.online) rebuilds the
same columns from live USGS + MRMS data and then calls the same functions, so
train/serve skew can only come from the inputs, never from feature code.

Two views per row:
  ctx  — tabular context at time t (what LightGBM sees; also the LSTM's side input)
  seq  — the last SEQ_LEN 15-min steps of a few channels (the LSTM's sequence input)

Targets are stage CHANGES scaled by a per-site "scale" (distance from the median stage
to the alarm threshold). A 3 ft rise means something very different at San Marcos
Springs and at Wimberley; scaling lets one pooled model serve all 15 gauges.

Split (event- and time-blocked, never random rows): whole calendar years are held out.
2015 holds the two flagship events (Memorial Day, Halloween) — the replay events — so
the demo always shows out-of-sample forecasts. 2025 is the most recent full year.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

from floodalley.common.config import AoiConfig

HORIZON_STEPS = (1, 2, 4, 8, 12)  # x 15 min
HORIZON_LABELS = ("15m", "30m", "60m", "120m", "180m")
QUANTILES = (0.1, 0.5, 0.9)
SEQ_LEN = 24  # 6 h of 15-min steps
LAG_LABELS = ("15m", "30m", "60m", "120m", "180m", "360m")
RAIN_COLS = (
    "rain_1h_mm",
    "max_cell_mm",
    "rain_3h_mm",
    "rain_6h_mm",
    "rain_24h_mm",
    "rain_3d_mm",
    "rain_7d_mm",
    "rain_30d_mm",
)
UP_RISE_SCALE_FT = 5.0  # upstream rises are fed in ft / 5 (keeps them O(1))

TEST_YEARS = frozenset({2015, 2025})
VAL_YEARS = frozenset({2021})

# raw columns a site frame must carry (= curated training table columns we use)
BASE_COLUMNS = [
    "site",
    "ts",
    "stage_ft",
    *(f"stage_lag{lab}" for lab in LAG_LABELS),
    *RAIN_COLS,
]
TARGET_COLUMNS = [f"target_stage_{lab}" for lab in HORIZON_LABELS]

CTX_FEATURES = [
    "stage_rel",
    *(f"d{lab}" for lab in LAG_LABELS),
    *(f"log_{c}" for c in RAIN_COLS),
    "sin_doy",
    "cos_doy",
    "up_rise_1h",
    "up_rise_3h",
    "up_rel",
    "has_up",
    "log_area",
]
SEQ_CHANNELS = ["stage_rel_now", "log_rain_1h", "log_max_cell", "up_rise_1h", "missing"]


@dataclass
class SiteStats:
    """Per-site normalization + alarm thresholds, saved with the model (model_meta.json)."""

    site: str
    p50_ft: float  # median stage over training years
    threshold_ft: float  # alarm threshold: NWS action stage, else p99 (unofficial)
    threshold_source: str  # "nws_action" | "p99"
    flood_ft: float | None  # NWS flood stage when defined
    scale_ft: float  # max(threshold - p50, 1 ft)
    log_area: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_site_stats(stage_by_site: dict[str, pd.Series], aoi: AoiConfig) -> dict[str, SiteStats]:
    """stage_by_site: training-years stage series per site (no test data!)."""
    gauges = {g.site: g for g in aoi.gauges}
    out: dict[str, SiteStats] = {}
    for site, stage in stage_by_site.items():
        stage = stage.dropna()
        if stage.empty:
            continue
        g = gauges.get(site)
        p50 = float(stage.median())
        if g is not None and g.action is not None:
            thr, src = float(g.action), "nws_action"
        else:
            thr, src = float(stage.quantile(0.99)), "p99"
        area = g.drainage_mi2 if g is not None else None
        out[site] = SiteStats(
            site=site,
            p50_ft=p50,
            threshold_ft=thr,
            threshold_source=src,
            flood_ft=float(g.flood) if g is not None and g.flood is not None else None,
            scale_ft=max(thr - p50, 1.0),
            log_area=math.log1p(area) / 7.0 if area else 0.0,
        )
    return out


def upstream_frame(frames: dict[str, pd.DataFrame], aoi: AoiConfig) -> dict[str, pd.DataFrame]:
    """Per site: max upstream 1 h / 3 h rise (ft) and max upstream relative stage.

    frames: site -> frame with ts, stage_ft, stage_lag60m, stage_lag180m, stage_rel.
    Returns site -> DataFrame(ts, up_rise_1h_ft, up_rise_3h_ft, up_rel) (empty if none).
    """
    out: dict[str, pd.DataFrame] = {}
    for g in aoi.gauges:
        parts = []
        for u in g.upstream:
            f = frames.get(u)
            if f is None or f.empty:
                continue
            parts.append(
                pd.DataFrame(
                    {
                        "ts": f["ts"].to_numpy(),
                        "r1": (f["stage_ft"] - f["stage_lag60m"]).to_numpy(),
                        "r3": (f["stage_ft"] - f["stage_lag180m"]).to_numpy(),
                        "rel": f["stage_rel"].to_numpy(),
                    }
                )
            )
        if not parts:
            out[g.site] = pd.DataFrame(columns=["ts", "up_rise_1h_ft", "up_rise_3h_ft", "up_rel"])
            continue
        agg = pd.concat(parts).groupby("ts", sort=True).max()
        out[g.site] = pd.DataFrame(
            {
                "ts": agg.index,
                "up_rise_1h_ft": agg["r1"].to_numpy(),
                "up_rise_3h_ft": agg["r3"].to_numpy(),
                "up_rel": agg["rel"].to_numpy(),
            }
        )
    return out


def engineer(
    frames: dict[str, pd.DataFrame], stats: dict[str, SiteStats], aoi: AoiConfig
) -> dict[str, pd.DataFrame]:
    """Add ctx features to every site frame (in place semantics, returns new frames).

    Sites without stats (never seen in training) are dropped: the model has no scale
    for them.
    """
    staged: dict[str, pd.DataFrame] = {}
    for site, f in frames.items():
        st = stats.get(site)
        if st is None or f.empty:
            continue
        f = f.sort_values("ts").reset_index(drop=True).copy()
        f["stage_rel"] = (f["stage_ft"] - st.p50_ft) / st.scale_ft
        staged[site] = f
    ups = upstream_frame(staged, aoi)
    out: dict[str, pd.DataFrame] = {}
    for site, f in staged.items():
        st = stats[site]
        for lab in LAG_LABELS:
            f[f"d{lab}"] = ((f["stage_ft"] - f[f"stage_lag{lab}"]) / st.scale_ft).fillna(0.0)
        for c in RAIN_COLS:
            f[f"log_{c}"] = np.log1p(f[c].fillna(0.0).clip(lower=0.0))
        doy = f["ts"].dt.dayofyear.to_numpy() * (2 * math.pi / 365.25)
        f["sin_doy"] = np.sin(doy)
        f["cos_doy"] = np.cos(doy)
        up = ups.get(site)
        if up is not None and not up.empty:
            f = f.merge(up, on="ts", how="left")
        else:
            f["up_rise_1h_ft"] = np.nan
            f["up_rise_3h_ft"] = np.nan
            f["up_rel"] = np.nan
        f["has_up"] = f["up_rise_1h_ft"].notna().astype("float32")
        f["up_rise_1h"] = (f["up_rise_1h_ft"] / UP_RISE_SCALE_FT).fillna(0.0)
        f["up_rise_3h"] = (f["up_rise_3h_ft"] / UP_RISE_SCALE_FT).fillna(0.0)
        f["up_rel"] = f["up_rel"].fillna(0.0)
        f["log_area"] = st.log_area
        out[site] = f
    return out


def ctx_matrix(f: pd.DataFrame) -> np.ndarray:
    return f[CTX_FEATURES].to_numpy(dtype=np.float32)


def seq_tensor(f: pd.DataFrame, rows: np.ndarray, stats: SiteStats) -> np.ndarray:
    """Sequences [len(rows), SEQ_LEN, len(SEQ_CHANNELS)] ending at f.iloc[rows].

    The site frame is laid on a complete 15-min grid first, so a window is always
    exactly SEQ_LEN real-time steps; holes (outages) become missing=1 with zeros.
    """
    ts = f["ts"]
    start, end = ts.iloc[0], ts.iloc[-1]
    grid_index = pd.date_range(start, end, freq="15min")
    g = (
        f.set_index("ts")[["stage_rel", "rain_1h_mm", "max_cell_mm", "up_rise_1h"]]
        .reindex(grid_index)
        .to_numpy(dtype=np.float32)
    )
    pos = ((ts.iloc[rows] - start) // pd.Timedelta(minutes=15)).to_numpy().astype(np.int64)
    n = len(rows)
    out = np.zeros((n, SEQ_LEN, len(SEQ_CHANNELS)), dtype=np.float32)
    offsets = np.arange(-SEQ_LEN + 1, 1)
    idx = pos[:, None] + offsets[None, :]  # [n, SEQ_LEN]
    valid = idx >= 0
    idx_c = np.clip(idx, 0, None)
    win = g[idx_c]  # [n, SEQ_LEN, 4]
    win[~valid] = np.nan
    now_rel = g[pos, 0][:, None]
    stage = win[..., 0] - now_rel
    missing = np.isnan(stage)
    out[..., 0] = np.where(missing, 0.0, stage)
    out[..., 1] = np.log1p(np.nan_to_num(np.clip(win[..., 1], 0, None)))
    out[..., 2] = np.log1p(np.nan_to_num(np.clip(win[..., 2], 0, None)))
    out[..., 3] = np.nan_to_num(win[..., 3])
    out[..., 4] = missing.astype(np.float32)
    return out


def scaled_targets(f: pd.DataFrame, stats: SiteStats) -> np.ndarray:
    """[n, n_horizons] (target stage - current stage) / scale; NaN where unknown."""
    cols = [(f[c] - f["stage_ft"]) / stats.scale_ft for c in TARGET_COLUMNS]
    return np.stack([c.to_numpy(dtype=np.float32) for c in cols], axis=1)


# ---------- turning scaled quantiles back into stage + exceedance probabilities ----------

_Z90 = 1.2815515655446004  # standard-normal quantile at 0.9


def _norm_sf(z: np.ndarray) -> np.ndarray:
    """Standard-normal survival function, vectorized, no scipy at serving time."""
    erfc = np.vectorize(math.erfc, otypes=[np.float64])
    return np.asarray(0.5 * erfc(z / math.sqrt(2.0)))


def exceedance_probability(
    p10: np.ndarray, p50: np.ndarray, p90: np.ndarray, threshold: float
) -> np.ndarray:
    """P(stage > threshold) from three quantiles via a split-normal fit.

    Lower half uses sigma = (p50 - p10)/z90, upper half (p90 - p50)/z90 — so a
    right-skewed forecast (fast rise possible) gets a fat upper tail. Crude but
    honest; calibration is checked in the model card.
    """
    sig_lo = np.maximum((p50 - p10) / _Z90, 1e-3)
    sig_hi = np.maximum((p90 - p50) / _Z90, 1e-3)
    above = threshold >= p50
    z = np.where(above, (threshold - p50) / sig_hi, (threshold - p50) / sig_lo)
    return np.asarray(np.clip(_norm_sf(z), 0.0, 1.0))


def to_stage_quantiles(scaled: np.ndarray, stage_now: np.ndarray, scale: float) -> np.ndarray:
    """scaled [n, H, Q] -> stage ft [n, H, Q], quantiles sorted (no crossing)."""
    q = np.sort(scaled, axis=-1)
    return np.asarray(stage_now[:, None, None] + q * scale)
