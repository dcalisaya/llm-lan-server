"""Simulated onboarding tests for scripts/assistant.py (ADR-001 D4).

These tests never download weights and never start a real engine: the start
stage receives stubbed starter/prober callables, and registry updates run
against temporary registries.
"""

import json

import yaml

from scripts import assistant
from src.server import config as server_config

SETUP_ENTRY = {
    "role": "setup",
    "runtime": "llama.cpp",
    "path": "models/gemma-3-1b-it-Q4_K_M.gguf",
    "alias": "gemma-3-1b-it-setup",
    "source": "ggml-org/gemma-3-1b-it-GGUF",
    "vision": False,
    "ctx_size": 4096,
}
VISION_ENTRY = {
    "role": "setup",
    "runtime": "llama.cpp",
    "path": "models/gemma-3-4b-it-Q4_K_M.gguf",
    "mmproj": "models/gemma-3-4b-mmproj-f16.gguf",
    "alias": "gemma-3-4b-it-setup-vision",
    "source": "ggml-org/gemma-3-4b-it-GGUF",
    "vision": True,
    "ctx_size": 8192,
}


def make_project(tmp_path, models_text=None):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    if models_text is None:
        models_text = "models:\n  existing:\n    runtime: llama.cpp\n    path: models/e.gguf\n"
    (config_dir / "models.yaml").write_text(models_text)
    return tmp_path


# --- registry updates -------------------------------------------------------


def test_update_local_registry_adds_entry_with_backup(tmp_path):
    root = make_project(tmp_path)
    result = assistant.update_local_registry("gemma-setup", SETUP_ENTRY, project_dir=root)
    assert result["status"] == "ok"
    data = yaml.safe_load((root / "config" / "models.yaml").read_text())
    assert data["models"]["gemma-setup"]["path"] == SETUP_ENTRY["path"]
    # The pre-existing model is preserved.
    assert data["models"]["existing"]["path"] == "models/e.gguf"
    backups = list((root / "config").glob("models.yaml.bak-*"))
    assert len(backups) == 1
    assert "existing" in backups[0].read_text()


def test_update_local_registry_is_idempotent(tmp_path):
    root = make_project(tmp_path)
    first = assistant.update_local_registry("gemma-setup", SETUP_ENTRY, project_dir=root)
    assert first["status"] == "ok"
    after_first = (root / "config" / "models.yaml").read_text()
    second = assistant.update_local_registry("gemma-setup", SETUP_ENTRY, project_dir=root)
    assert second["status"] == "skipped"
    assert "no se duplica" in second["details"]
    assert (root / "config" / "models.yaml").read_text() == after_first
    assert len(list((root / "config").glob("models.yaml.bak-*"))) == 1


def test_update_local_registry_never_overwrites_without_force(tmp_path):
    root = make_project(tmp_path)
    conflicting = dict(SETUP_ENTRY, path="models/other.gguf")
    result = assistant.update_local_registry("gemma-setup", conflicting, project_dir=root)
    # First write creates the entry.
    assert result["status"] == "ok"
    before = (root / "config" / "models.yaml").read_text()
    second = assistant.update_local_registry("gemma-setup", dict(SETUP_ENTRY), project_dir=root)
    assert second["status"] == "warning"
    assert "--force" in second["next_action"]
    assert (root / "config" / "models.yaml").read_text() == before
    forced = assistant.update_local_registry(
        "gemma-setup", dict(SETUP_ENTRY), project_dir=root, force=True
    )
    assert forced["status"] == "ok"


def test_update_local_registry_check_mode_does_not_write(tmp_path):
    root = make_project(tmp_path)
    before = (root / "config" / "models.yaml").read_text()
    result = assistant.update_local_registry(
        "gemma-setup", SETUP_ENTRY, project_dir=root, apply=False
    )
    assert result["status"] == "missing"
    assert (root / "config" / "models.yaml").read_text() == before
    assert not list((root / "config").glob("models.yaml.bak-*"))


# --- model choice and file checks -------------------------------------------


def write_setup_registry(tmp_path):
    root = tmp_path
    config_dir = root / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "models.yaml").write_text(
        yaml.safe_dump(
            {"models": {"gemma-3-1b-it-setup": SETUP_ENTRY,
                        "gemma-3-4b-it-setup-vision": VISION_ENTRY}},
            allow_unicode=True,
        )
    )
    return root


def test_choose_setup_model_prefers_text_and_separates_vision(tmp_path):
    root = write_setup_registry(tmp_path)
    choice = assistant.choose_setup_model(memory_gib=36, project_dir=root)
    assert choice["status"] == "ok"
    assert choice["entry_name"] == "gemma-3-1b-it-setup"
    assert choice["entry"]["vision"] is False
    # The visual option is mentioned separately with its higher cost.
    assert "gemma-3-4b-it-setup-vision" in choice["details"]

    vision_choice = assistant.choose_setup_model(
        memory_gib=36, vision=True, project_dir=root
    )
    assert vision_choice["entry_name"] == "gemma-3-4b-it-setup-vision"
    assert vision_choice["entry"]["mmproj"] == VISION_ENTRY["mmproj"]


def test_choose_setup_model_warns_on_small_memory(tmp_path):
    root = write_setup_registry(tmp_path)
    choice = assistant.choose_setup_model(memory_gib=4, project_dir=root)
    assert choice["status"] == "warning"
    assert "Aviso" in choice["details"]


def test_download_commands_use_explicit_destination_for_mmproj():
    commands = assistant.download_commands(VISION_ENTRY)
    assert commands[0] == (
        "bash scripts/download-model.sh ggml-org/gemma-3-4b-it-GGUF "
        "gemma-3-4b-it-Q4_K_M.gguf"
    )
    assert commands[1] == (
        "bash scripts/download-model.sh ggml-org/gemma-3-4b-it-GGUF "
        "mmproj-model-f16.gguf gemma-3-4b-mmproj-f16.gguf"
    )
    # The text entry has no projector command.
    assert assistant.download_commands(SETUP_ENTRY) == [
        "bash scripts/download-model.sh ggml-org/gemma-3-1b-it-GGUF "
        "gemma-3-1b-it-Q4_K_M.gguf"
    ]


def test_check_model_files_reports_missing_then_ok(tmp_path):
    result = assistant.check_model_files(VISION_ENTRY, project_dir=tmp_path)
    assert result["status"] == "missing"
    assert result["commands"][1].endswith("gemma-3-4b-mmproj-f16.gguf")

    models = tmp_path / "models"
    models.mkdir()
    (models / "gemma-3-4b-it-Q4_K_M.gguf").write_bytes(b"weights")
    (models / "gemma-3-4b-mmproj-f16.gguf").write_bytes(b"projector")
    ok = assistant.check_model_files(VISION_ENTRY, project_dir=tmp_path)
    assert ok["status"] == "ok"

    # An empty projector must not count as present.
    (models / "gemma-3-4b-mmproj-f16.gguf").write_bytes(b"")
    empty = assistant.check_model_files(VISION_ENTRY, project_dir=tmp_path)
    assert empty["status"] == "missing"


# --- backend start + verification (stubbed) ---------------------------------


def test_start_and_check_backend_success_with_stubs():
    started = []

    def starter(name):
        started.append(name)
        return 0

    def prober(url):
        if url.endswith("/health"):
            return 200, {"status": "ok"}
        if url.endswith("/v1/models"):
            return 200, {"data": [{"id": "gemma-setup"}]}
        return None, None

    result = assistant.start_and_check_backend(
        "gemma-setup",
        alias="gemma-setup",
        starter=starter,
        prober=prober,
        timeout=1,
        poll_interval=0,
    )
    assert started == ["gemma-setup"]
    assert result["status"] == "ok"
    assert "gemma-setup" in result["details"]


def test_start_and_check_backend_fails_when_never_healthy():
    def prober(url):
        return None, None

    result = assistant.start_and_check_backend(
        "m", starter=lambda name: 0, prober=prober, timeout=0.05, poll_interval=0
    )
    assert result["status"] == "error"
    assert "no respondió" in result["details"]
    assert "no se anuncia" not in result["details"]


def test_start_and_check_backend_starter_failure():
    result = assistant.start_and_check_backend(
        "m", starter=lambda name: 1, prober=lambda url: (None, None),
        timeout=0.05, poll_interval=0,
    )
    assert result["status"] == "error"
    assert "código 1" in result["details"]


def test_start_and_check_backend_reports_401_as_is():
    api_port = server_config.get_server_config()["api_port"]

    def prober(url):
        if url == f"http://127.0.0.1:{api_port}/health":
            return 401, None
        if url.endswith("/health"):
            return 200, {"status": "ok"}
        if url.endswith("/v1/models"):
            return 200, {"data": [{"id": "m"}]}
        return None, None

    result = assistant.start_and_check_backend(
        "m", alias="m", starter=lambda name: 0, prober=prober,
        timeout=1, poll_interval=0,
    )
    assert result["status"] == "ok"
    assert "HTTP 401" in result["details"]
    # The 401 must never be replaced by a configured model/runtime value.
    assert "active_model" not in result["details"]


def test_start_and_check_backend_rejects_missing_alias_in_catalog():
    def prober(url):
        if url.endswith("/health"):
            return 200, {"status": "ok"}
        if url.endswith("/v1/models"):
            return 200, {"data": [{"id": "other-model"}]}
        return None, None

    result = assistant.start_and_check_backend(
        "m", alias="m", starter=lambda name: 0, prober=prober,
        timeout=1, poll_interval=0,
    )
    assert result["status"] == "error"
    assert "no anuncia" in result["details"]


# --- proxy start + verification (stubbed) ------------------------------------


def _proxy_prober(health_sequence, models_status=200):
    state = {"health_calls": 0}

    def prober(url, headers=None):
        if url.endswith("/health"):
            idx = min(state["health_calls"], len(health_sequence) - 1)
            state["health_calls"] += 1
            return health_sequence[idx], None
        if url.endswith("/v1/models"):
            if models_status == 200:
                return 200, {"data": [{"id": "gemma-setup"}]}
            return models_status, None
        return None, None
    return prober


def test_start_and_check_proxy_uses_existing_proxy_without_starting():
    calls = []
    result = assistant.start_and_check_proxy(
        starter=lambda host, port: calls.append((host, port)) or 0,
        prober=_proxy_prober([200]),
        api_config={"host": "127.0.0.1", "port": 8082},
        read_api_key=lambda project_dir: "",
    )
    assert result["status"] == "ok"
    assert calls == []


def test_start_and_check_proxy_starts_loopback_and_verifies_catalog():
    result = assistant.start_and_check_proxy(
        starter=lambda host, port: 0,
        prober=_proxy_prober([None, 200]),
        timeout=1, poll_interval=0,
        api_config={"host": "127.0.0.1", "port": 8082},
        read_api_key=lambda project_dir: "test-key",
    )
    assert result["status"] == "ok"
    assert result["api_base"] == "http://127.0.0.1:8082"


def test_start_and_check_proxy_never_exposes_non_loopback_host():
    calls = []
    result = assistant.start_and_check_proxy(
        starter=lambda host, port: calls.append((host, port)) or 0,
        prober=_proxy_prober([None]),
        api_config={"host": "192.0.2.18", "port": 8081},
        read_api_key=lambda project_dir: "",
    )
    assert result["status"] == "skipped"
    assert calls == []


def test_start_and_check_proxy_reports_401_as_error():
    result = assistant.start_and_check_proxy(
        starter=lambda host, port: 0,
        prober=_proxy_prober([200], models_status=401),
        api_config={"host": "127.0.0.1", "port": 8082},
        read_api_key=lambda project_dir: "wrong-key",
    )
    assert result["status"] == "error"
    assert "401" in result["details"]


# --- working-model offer -------------------------------------------------------


def test_offer_working_model_yes_never_changes_active_model():
    calls = []
    result = assistant.offer_working_model(
        assume_yes=True, runner=lambda argv, cwd: calls.append(argv) or 0,
        stdin_isatty=True,
    )
    assert result["status"] == "skipped"
    assert calls == []


def test_offer_working_model_non_tty_skips():
    result = assistant.offer_working_model(
        assume_yes=False, runner=lambda argv, cwd: 0, stdin_isatty=False,
    )
    assert result["status"] == "skipped"


def test_offer_working_model_tty_yes_launches_console_start(monkeypatch):
    monkeypatch.setattr(assistant, "_confirm", lambda prompt, assume_yes: True)
    calls = []
    result = assistant.offer_working_model(
        assume_yes=False,
        runner=lambda argv, cwd: calls.append(argv) or 0,
        stdin_isatty=True,
    )
    assert result["status"] == "ok"
    assert calls[0][-1] == "start"
    assert "console.py" in calls[0][1]


# --- end-to-end check mode ----------------------------------------------------


def test_run_assistant_check_mode_reports_all_stages_without_writing():
    config_dir = assistant.PROJECT_DIR / "config"
    backups_before = set(config_dir.glob("models.yaml.bak-*"))
    registry = config_dir / "models.yaml"
    registry_before = registry.read_text() if registry.exists() else None
    results, code = assistant.run_assistant(check_only=True)
    names = [name for name, _ in results]
    assert names == [
        "Entorno",
        "Motor",
        "Modelo de onboarding",
        "Archivos",
        "Registro local",
        "Arranque y verificación",
    ]
    assert code in (0, 1)
    # Check mode is read-only: it creates no new backups and never modifies
    # the local registry (pre-existing backups from real runs are fine).
    assert set(config_dir.glob("models.yaml.bak-*")) == backups_before
    if registry_before is not None:
        assert registry.read_text() == registry_before


def test_main_json_mode_emits_structured_stages(capsys):
    code = assistant.main(["--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code in (0, 1)
    assert isinstance(payload, list)
    assert {item["stage"] for item in payload} >= {
        "Entorno", "Motor", "Modelo de onboarding"
    }
    assert all({"status", "details", "next_action"} <= set(item) for item in payload)
