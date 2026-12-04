from fastapi.testclient import TestClient

from floodalley import __version__
from floodalley.serving.app import app

client = TestClient(app)


def test_healthz_contract() -> None:
    for path in ("/healthz", "/api/healthz"):  # probes use the root path, the SPA /api
        r = client.get(path)
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["version"] == __version__
        # the committed ONNX model is loaded when present; null otherwise
        assert body["model_version"] is None or body["model_version"].startswith("lstm-")


def test_info_carries_disclaimer() -> None:
    body = client.get("/api/info").json()
    assert "not an official warning system" in body["disclaimer"]
    assert "Turn Around" in body["disclaimer"]


def test_spa_path_traversal_blocked() -> None:
    r = client.get("/..%2f..%2fpyproject.toml")
    assert "hatchling" not in r.text
