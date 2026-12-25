from fastapi.testclient import TestClient

from src.server.app import app


def test_api_key_required_on_runtime_and_health_is_exempt(monkeypatch):
    monkeypatch.setenv("LIVETOKENS_API_KEY", "correct-secret")
    with TestClient(app) as client:
        assert client.get("/runtime").status_code == 401
        wrong = client.get("/runtime", headers={"Authorization": "Bearer wrong"})
        assert wrong.status_code == 401
        health = client.get("/health")
        assert health.status_code == 200
        authorized = client.get(
            "/runtime", headers={"Authorization": "Bearer correct-secret"}
        )
        assert authorized.status_code != 401
