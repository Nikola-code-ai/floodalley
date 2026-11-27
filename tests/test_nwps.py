"""NWPS parsing against the recorded WMBT2 (Blanco at Wimberley) detail response."""

import json

from floodalley.ingest.nwps import to_row

from .conftest import fixture_json


def test_to_row_wimberley() -> None:
    row = to_row(fixture_json("nwps_wmbt2.json"))
    assert row["lid"] == "WMBT2"
    assert row["usgs_id"] == "08171000"
    assert row["action_ft"] == 10.0
    assert row["minor_ft"] == 13.0  # NWS flood stage
    assert row["reach_id"]  # NWM crosswalk present
    json.loads(row["raw"])  # raw payload round-trips


def test_sentinel_becomes_none() -> None:
    detail = fixture_json("nwps_wmbt2.json")
    detail["flood"]["categories"]["action"]["stage"] = -9999
    assert to_row(detail)["action_ft"] is None
