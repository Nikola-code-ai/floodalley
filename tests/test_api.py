from fastapi.testclient import TestClient

from floodalley import __version__
from floodalley.serving.app import app

client = TestClient(app)


def test_healthz_contract() -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["model_version"] is None  # no model registered until M5


def test_root_carries_disclaimer() -> None:
    body = client.get("/").json()
    assert "not an official warning system" in body["disclaimer"]
    assert "Turn Around" in body["disclaimer"]
