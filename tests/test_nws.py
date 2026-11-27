from floodalley.common.config import AoiConfig
from floodalley.ingest.nws import filter_aoi


def _alert(area_desc: str) -> dict[str, object]:
    return {"id": f"test-{area_desc}", "properties": {"areaDesc": area_desc}}


def test_filter_keeps_only_aoi_counties(aoi: AoiConfig) -> None:
    alerts = [
        _alert("Hays, TX"),
        _alert("Comal; Guadalupe"),
        _alert("Travis, TX"),  # Austin: not in Phase A
        _alert("Harris, TX"),  # Houston: definitely not
    ]
    kept = filter_aoi(alerts, aoi)
    assert [a["id"] for a in kept] == ["test-Hays, TX", "test-Comal; Guadalupe"]


def test_filter_handles_missing_area(aoi: AoiConfig) -> None:
    assert filter_aoi([{"id": "x", "properties": {}}], aoi) == []
