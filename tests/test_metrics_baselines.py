import pandas as pd

from floodalley.eval.baselines import persistence, rate_of_rise
from floodalley.eval.metrics import continuous, crossing, peak_errors


def test_continuous_mae_rmse() -> None:
    m = continuous(pd.Series([1.0, 2.0, 3.0]), pd.Series([1.0, 2.0, 5.0]))
    assert m["mae"] == 2.0 / 3
    assert m["n"] == 3


def test_persistence_is_current_stage() -> None:
    df = pd.DataFrame({"stage_ft": [3.0, 4.0]})
    assert persistence(df, 12).tolist() == [3.0, 4.0]


def test_rate_of_rise_extrapolates_linearly() -> None:
    df = pd.DataFrame({"stage_ft": [10.0], "stage_rise_1h_ft": [2.0]})
    # +2 ft/h trend, 4 steps (1 h) ahead -> 12 ft
    assert rate_of_rise(df, 4).tolist() == [12.0]


def _event_frame() -> tuple[pd.DataFrame, pd.DataFrame]:
    ts = pd.date_range("2015-05-23", periods=400, freq="15min", tz="UTC")
    stage = pd.Series(5.0, index=range(400))
    stage[200:240] = 15.0  # actual crossing at index 200
    events = pd.DataFrame(
        {
            "event_id": ["e1"],
            "start": [ts[150]],
            "first_crossing": [ts[200]],
            "end": [ts[280]],
            "threshold_ft": [10.0],
        }
    )
    return pd.DataFrame({"ts": ts, "stage_ft": stage}), events


def test_crossing_hit_with_lead() -> None:
    df, events = _event_frame()
    df["y_pred"] = 5.0
    df.loc[192:240, "y_pred"] = 15.0  # alarm 8 steps (120 min) before actual crossing
    score = crossing(df, events)
    assert (score.hits, score.misses, score.false_alarm_runs) == (1, 0, 0)
    assert score.pod == 1.0 and score.csi == 1.0
    assert score.lead_minutes == [120.0]


def test_crossing_miss_and_false_alarm() -> None:
    df, events = _event_frame()
    df["y_pred"] = 5.0
    df.loc[350:360, "y_pred"] = 15.0  # alarm far outside the event window
    score = crossing(df, events)
    assert (score.hits, score.misses, score.false_alarm_runs) == (0, 1, 1)
    assert score.pod == 0.0 and score.far == 1.0


def test_peak_errors() -> None:
    df, events = _event_frame()
    df["y_pred"] = df["stage_ft"] + 1.0
    peaks = peak_errors(df, events)
    assert len(peaks) == 1
    assert peaks.peak_mag_err_ft.iloc[0] == 1.0
    assert peaks.peak_time_err_min.iloc[0] == 0.0
