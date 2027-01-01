import pytest
from scripts import console


def test_guided_context_respects_model_limit(monkeypatch):
    config = {"server.yaml": {"server": {"active_context_profile": "large",
              "context_profiles": {"small": 2048, "large": 8192}}},
              "models.yaml": {"models": {"text": {"ctx_size": 2048}}}}
    monkeypatch.setattr(console, "load_yaml", config.get)
    assert console.choose_context_profile("text", guided=True) == "small"
    config["models.yaml"]["models"]["text"]["ctx_size"] = 1024
    assert console.choose_context_profile("text", guided=True) is None


def test_trial_engine_only_in_child(monkeypatch, tmp_path):
    monkeypatch.setenv("LLAMA_CPP_PATH", "original")
    captured = {}
    def run(command, **kwargs):
        captured.update(kwargs["env"])
        return console.subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(console.subprocess, "run", run)
    console.run_make("up", engine_path=tmp_path / "trial")
    assert captured["LLAMA_CPP_PATH"] == str(tmp_path / "trial")
    assert console.os.environ["LLAMA_CPP_PATH"] == "original"


def test_decline_download(monkeypatch, tmp_path):
    monkeypatch.setattr(console, "ROOT", tmp_path)
    monkeypatch.setattr(console, "configured_models", lambda: [])
    monkeypatch.setattr(console.platform, "system", lambda: "Linux")
    monkeypatch.setattr(console.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(console.shutil, "which", lambda name: name)
    answers = iter(["3", "", "0"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr(console.subprocess, "run", lambda *a, **k: pytest.fail("unexpected download"))
    console.engine_menu()


def test_snapshot_does_not_contact_lan_or_export_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(console, "CONFIG", tmp_path)
    monkeypatch.setattr(console, "public_api_address", lambda: ("example.invalid", "8082"))
    monkeypatch.setattr(console, "http_json", lambda *a, **k: pytest.fail("unexpected request"))
    monkeypatch.setenv("LIVETOKENS_API_KEY", "fixture-secret")
    data = console.console_snapshot()
    assert data["schema_version"] == 1
    assert data["proxy"] == "sin verificar"
    assert "fixture-secret" not in str(data)


def test_snapshot_distinguishes_degraded_proxy(monkeypatch, tmp_path):
    monkeypatch.setattr(console, "CONFIG", tmp_path)
    monkeypatch.setattr(console, "public_api_address", lambda: ("127.0.0.1", "8082"))
    monkeypatch.setattr(console, "http_json", lambda *a, **k: {"backend": "down"})
    data = console.console_snapshot()
    assert data["proxy"] == "responde"
    assert data["backend"] == "sin conexión"
