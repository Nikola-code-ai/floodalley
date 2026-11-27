"""MRMS listing/key logic against a recorded S3 listing. GRIB decode itself is
exercised in integration (live smoke in M2), not unit tests — a real GRIB2 fixture
would be megabytes for little assertion value."""

from datetime import UTC, datetime

import httpx
import respx
from httpx import Response

from floodalley.ingest.mrms import BUCKET_URL, key_timestamp, list_keys

from .conftest import fixture_text


def test_key_timestamp() -> None:
    ts = key_timestamp(
        "CONUS/PrecipRate_00.00/20261127/MRMS_PrecipRate_00.00_20261127-000200.grib2.gz"
    )
    assert ts == datetime(2026, 11, 27, 0, 2, 0, tzinfo=UTC)


TERMINAL_PAGE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
    "<IsTruncated>false</IsTruncated></ListBucketResult>"
)


@respx.mock
def test_list_keys_parses_s3_xml_and_follows_continuation() -> None:
    # the recorded listing is truncated (max-keys=5), so it carries a continuation
    # token; the client must follow it and stop at the terminal page
    route = respx.get(BUCKET_URL)
    route.side_effect = [
        Response(200, text=fixture_text("mrms_list.xml")),
        Response(200, text=TERMINAL_PAGE),
    ]
    with httpx.Client() as http:
        keys = list_keys("PrecipRate_00.00", datetime(2026, 11, 27, tzinfo=UTC), http)
    assert route.call_count == 2
    assert len(keys) == 5
    assert all(k.endswith(".grib2.gz") for k in keys)
    assert keys == sorted(keys)
