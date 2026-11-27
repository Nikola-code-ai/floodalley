from pathlib import Path

from floodalley.common.config import load_aoi

REPO_ROOT = Path(__file__).parent.parent


def test_aoi_loads_and_validates() -> None:
    aoi = load_aoi(REPO_ROOT / "configs" / "aoi.yaml")
    assert aoi.project == "floodalley"
    assert list(aoi.active_phases) == ["A"]
    assert "12100203" in aoi.phases["A"].huc8


def test_phase_a_gauges() -> None:
    aoi = load_aoi(REPO_ROOT / "configs" / "aoi.yaml")
    by_site = {g.site: g for g in aoi.gauges}
    assert len(by_site) == 15
    wimberley = by_site["08171000"]
    assert wimberley.lid == "WMBT2"
    assert wimberley.action == 10
    assert wimberley.flood == 13
    # gauges without NWS categories stay None (percentile thresholds come later)
    assert by_site["08171300"].flood is None
