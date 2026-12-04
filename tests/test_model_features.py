"""Shared model-feature code: the functions both training and serving depend on."""

from datetime import UTC, datetime

import numpy as np
import pandas as pd

from floodalley.features.gauge_grid import resample_site, stage_lags
from floodalley.models import features as F
from floodalley.serving.online import rain_windows

ST = F.SiteStats("X", p50_ft=2.0, threshold_ft=10.0, threshold_source="nws_action",
                 flood_ft=13.0, scale_ft=8.0, log_area=0.5)  # fmt: skip


def test_exceedance_probability_is_monotone_and_bounded() -> None:
    p10, p50, p90 = np.array([5.0]), np.array([8.0]), np.array([12.0])
    probs = [float(F.exceedance_probability(p10, p50, p90, t)[0]) for t in (4, 8, 10, 12, 20)]
    assert probs == sorted(probs, reverse=True)
    assert abs(probs[1] - 0.5) < 1e-9  # threshold at the median -> 50 %
    assert abs(probs[3] - 0.1) < 1e-6  # threshold at p90 -> 10 %
    assert 0.0 <= probs[-1] < 0.01


def test_quantiles_are_sorted_back_to_stage() -> None:
    scaled = np.array([[[0.3, 0.1, 0.2]] * 5])  # crossing quantiles from the network
    q = F.to_stage_quantiles(scaled, np.array([4.0]), 8.0)
    assert (np.diff(q[0], axis=-1) >= 0).all()
    assert q[0, 0, 0] == 4.0 + 0.1 * 8.0


def _frame(n: int, hole_at: int | None = None) -> pd.DataFrame:
    ts = pd.date_range("2020-01-01", periods=n, freq="15min", tz="UTC")
    f = pd.DataFrame({"ts": ts, "stage_ft": np.linspace(2, 6, n), "rain_1h_mm": 1.0,
                      "max_cell_mm": 2.0, "up_rise_1h": 0.0})  # fmt: skip
    if hole_at is not None:
        f = f.drop(index=range(hole_at, hole_at + 4)).reset_index(drop=True)
    f["stage_rel"] = (f.stage_ft - ST.p50_ft) / ST.scale_ft
    return f


def test_seq_tensor_marks_outages_missing() -> None:
    f = _frame(60, hole_at=40)  # one-hour outage
    rows = np.array([len(f) - 1])
    seq = F.seq_tensor(f, rows, ST)
    assert seq.shape == (1, F.SEQ_LEN, len(F.SEQ_CHANNELS))
    assert seq[0, -1, 0] == 0.0  # stage relative to "now" is 0 at now
    missing = seq[0, :, 4]
    assert missing.sum() == 4  # exactly the 4 dropped 15-min steps
    assert (seq[0, missing == 1, 0] == 0).all()


def test_seq_tensor_pads_before_record_start() -> None:
    f = _frame(5)
    seq = F.seq_tensor(f, np.array([0]), ST)
    assert seq[0, :-1, 4].all() and seq[0, -1, 4] == 0


def test_stage_lags_use_timestamps_not_rows() -> None:
    g = pd.DataFrame({"site": "X", "ts": pd.date_range("2020-01-01", periods=8, freq="15min",
                      tz="UTC"), "stage_ft": np.arange(8.0)})  # fmt: skip
    g = g.drop(index=[3]).reset_index(drop=True)  # hole
    out = stage_lags(g, (1,))
    after_hole = out.set_index("ts").stage_lag15m
    assert np.isnan(after_hole.iloc[3])  # 01:00's 15-min lag fell in the hole -> null
    assert after_hole.iloc[4] == 4.0


def test_resample_site_buckets_and_bridges_short_gaps() -> None:
    ts = pd.date_range("2020-01-01", periods=12, freq="5min", tz="UTC")
    raw = pd.DataFrame({"site": "X", "parameter_code": "00065", "ts": ts,
                        "value": np.arange(12.0)})  # fmt: skip
    grid = resample_site(raw)
    assert list(grid.stage_ft) == [1.0, 4.0, 7.0, 10.0]  # 15-min bucket means


def test_rain_windows_are_trailing_sums_on_a_dense_clock() -> None:
    end = datetime(2020, 1, 2, 0, tzinfo=UTC)
    hourly = pd.DataFrame({"ts": pd.to_datetime([end - pd.Timedelta(hours=5), end], utc=True),
                           "rain_mm": [3.0, 1.0], "max_cell_mm": [9.0, 2.0]})  # fmt: skip
    w = rain_windows(hourly, end).set_index("hour_ts")
    assert w.loc[end, "rain_1h_mm"] == 1.0
    assert w.loc[end, "rain_3h_mm"] == 1.0  # the 3 mm hour is 5 h back
    assert w.loc[end, "rain_6h_mm"] == 4.0
    # the hour right after the rain: dry now, but antecedent windows remember it
    w2 = w.loc[end - pd.Timedelta(hours=4)]
    assert w2.rain_1h_mm == 0.0 and w2.rain_24h_mm == 3.0
