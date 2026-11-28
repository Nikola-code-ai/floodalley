import pandas as pd

from floodalley.eval.events import detect_events


def _series(hours: int, stage: list[float] | None = None) -> pd.DataFrame:
    ts = pd.date_range("2015-05-20", periods=hours * 4, freq="15min", tz="UTC")
    df = pd.DataFrame({"ts": ts, "stage_ft": 5.0})
    if stage:
        df.loc[: len(stage) - 1, "stage_ft"] = stage
    return df


def test_no_events_below_threshold() -> None:
    assert detect_events(_series(100), "x", threshold=10.0) == []


def test_single_event_with_buffer_and_peak() -> None:
    df = _series(200)
    # crest: crosses 10 ft at index 400, peaks 22 ft at 410, recedes at 440
    df.loc[400:439, "stage_ft"] = 12.0
    df.loc[410, "stage_ft"] = 22.0
    events = detect_events(df, "x", threshold=10.0)
    assert len(events) == 1
    ev = events[0]
    assert ev.first_crossing == df.ts[400]
    assert ev.peak_ts == df.ts[410]
    assert ev.peak_stage_ft == 22.0
    assert ev.start == df.ts[400] - pd.Timedelta(hours=24)
    assert ev.end == df.ts[439] + pd.Timedelta(hours=24)
    assert ev.max_rise_1h_ft > 0


def test_nearby_crests_merge_into_one_event() -> None:
    df = _series(400)
    df.loc[400:410, "stage_ft"] = 12.0
    df.loc[500:510, "stage_ft"] = 14.0  # 22.5 h later: same episode (< 48 h gap)
    assert len(detect_events(df, "x", threshold=10.0)) == 1


def test_distant_crests_stay_separate() -> None:
    df = _series(600)
    df.loc[100:110, "stage_ft"] = 12.0
    df.loc[1200:1210, "stage_ft"] = 14.0  # 11+ days later
    assert len(detect_events(df, "x", threshold=10.0)) == 2
