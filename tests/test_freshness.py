from datetime import UTC, datetime, timedelta

from floodalley.ingest.freshness import Freshness


def test_fresh_watermark_is_ok() -> None:
    f = Freshness("usgs", "latest", datetime.now(tz=UTC), timedelta(minutes=45))
    assert f.ok


def test_old_watermark_is_stale() -> None:
    f = Freshness(
        "usgs", "latest", datetime.now(tz=UTC) - timedelta(hours=2), timedelta(minutes=45)
    )
    assert not f.ok


def test_never_ran_is_stale() -> None:
    f = Freshness("mrms", "preciprate", None, timedelta(minutes=30))
    assert f.age is None
    assert not f.ok
