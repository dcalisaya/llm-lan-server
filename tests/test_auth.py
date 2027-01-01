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


def test_canonical_key_and_public_id(monkeypatch):
    from src.server.config import api_key, get_public_model_id

    monkeypatch.setenv("LIVETOKENS_API_KEY", "legacy")
    assert api_key() == "legacy"
    monkeypatch.setenv("LLM_LAN_API_KEY", "current")
    assert api_key() == "current"
    assert get_public_model_id() == "llm-lan-local"
    monkeypatch.setenv("API_HOST", "10.0.0.42")
    assert get_public_model_id() == "llm-lan-42"
    monkeypatch.setenv("API_MODEL_ID", "custom")
    assert get_public_model_id() == "custom"
