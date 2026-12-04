"""Data-freshness checks: is every source as current as its cadence promises?

Exit-code-friendly: `floodalley freshness` returns non-zero when anything is stale,
so the same command works as a K8s liveness-style CronJob alert later (M6).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from floodalley.common import db
from floodalley.common.config import Settings

#: (source, key, allowed age). Backfill watermarks are progress markers, not freshness.
EXPECTATIONS: list[tuple[str, str, timedelta]] = [
    ("usgs", "latest", timedelta(minutes=45)),
    ("nws", "alerts", timedelta(minutes=15)),
    ("nwps", "gauges", timedelta(days=8)),
    ("mrms", "preciprate", timedelta(minutes=30)),
    ("mrms", "qpe01h", timedelta(hours=3)),
    ("online", "features", timedelta(minutes=45)),  # model inputs behind the live map
]


@dataclass
class Freshness:
    source: str
    key: str
    watermark: datetime | None
    allowed: timedelta

    @property
    def age(self) -> timedelta | None:
        if self.watermark is None:
            return None
        return datetime.now(tz=UTC) - self.watermark

    @property
    def ok(self) -> bool:
        return self.age is not None and self.age <= self.allowed


def report(settings: Settings) -> list[Freshness]:
    with db.connect(settings) as conn:
        db.ensure_schema(conn)
        return [
            Freshness(source, key, db.get_watermark(conn, source, key), allowed)
            for source, key, allowed in EXPECTATIONS
        ]
