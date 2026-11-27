"""USGS client tests against recorded API responses (fixtures from 2026-11-27).

No live calls: respx intercepts httpx. Live behavior was verified once during M2
(see docs/learning-notes.md and the M2 report).
"""

from datetime import UTC, datetime

import respx
from httpx import Response

from floodalley.common.config import Settings
from floodalley.ingest.usgs import BASE, UsgsClient, _to_rows

from .conftest import fixture_json


@respx.mock
def test_latest_parses_recorded_response(settings: Settings) -> None:
    respx.get(f"{BASE}/collections/latest-continuous/items").mock(
        return_value=Response(200, json=fixture_json("usgs_latest.json"))
    )
    client = UsgsClient(settings)
    props = [p for p in client.latest("08171000") if p.get("parameter_code") in ("00065", "00060")]
    rows = _to_rows(props)
    assert rows, "expected at least one stage/discharge reading"
    site, pc, ts, value, unit = rows[0]
    assert site == "08171000"
    assert pc in ("00065", "00060")
    assert ts.tzinfo is not None
    assert isinstance(value, float)
    assert unit in ("ft", "ft^3/s")


@respx.mock
def test_iter_continuous_follows_next_link(settings: Settings) -> None:
    page1 = fixture_json("usgs_continuous_page.json")
    assert any(link["rel"] == "next" for link in page1["links"])
    page2 = {"features": [], "links": []}  # terminal page

    # first and next-link requests hit the same path; serve the pages in sequence
    route = respx.get(f"{BASE}/collections/continuous/items")
    route.side_effect = [Response(200, json=page1), Response(200, json=page2)]

    client = UsgsClient(settings)
    pages = list(
        client.iter_continuous(
            "08171000",
            "00065",
            datetime(2015, 5, 23, tzinfo=UTC),
            datetime(2015, 5, 24, tzinfo=UTC),
        )
    )
    assert len(pages) == 1  # empty terminal page yields nothing
    assert len(pages[0]) == 5
    assert route.call_count == 2, "client must follow the rel=next link"
    # Memorial Day flood data really is in the fixture
    assert all(p["parameter_code"] == "00065" for p in pages[0])


@respx.mock
def test_retry_on_429_honors_retry_after(settings: Settings) -> None:
    route = respx.get(f"{BASE}/collections/latest-continuous/items")
    route.side_effect = [
        Response(429, headers={"Retry-After": "0"}),
        Response(200, json=fixture_json("usgs_latest.json")),
    ]
    client = UsgsClient(settings)
    assert client.latest("08171000")
    assert route.call_count == 2
