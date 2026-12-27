import os
from pathlib import Path
import subprocess

import pytest

from scripts import smoke
from scripts import status
from src.server import config
from src.server.app import choose_forward_model
from src.server.files import usable_file


@pytest.mark.parametrize(
    "requested,served,active,public,expected",
    [
        ("client-id", {"backend-model"}, "backend-model", "client-id", "backend-model"),
        ("unknown", {"backend-model"}, "backend-model", "client-id", "backend-model"),
        ("served-model", {"served-model", "active-model"}, "active-model", "client-id", None),
        (None, {"backend-model"}, "backend-model", "client-id", "backend-model"),
        ("anything", None, None, None, None),
    ],
)
def test_choose_forward_model(requested, served, active, public, expected):
    assert choose_forward_model(requested, served, active, public) == expected


def test_parse_sse_requires_single_stream_terminator():
    raw = 'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n'
    assert smoke.parse_sse(raw)["content"] == "ok"
    assert smoke.sse_stream_status(200, {"content-type": "text/event-stream"}, raw) == "ok"
    assert "did not terminate" in smoke.sse_stream_status(
        200, {"content-type": "text/event-stream"}, raw.replace("data: [DONE]\n\n", "")
    )


@pytest.mark.parametrize(
    "payload,expected",
    [({"status": "ok"}, "ok"), ({"status": "degraded"}, "degraded"), ({}, "unknown"), (None, "unknown")],
)
def test_classify_health(payload, expected):
    assert smoke.classify_health(payload) == expected


def test_runtime_state_backend_and_catalog_adapter(tmp_path, monkeypatch):
    """The /runtime fallback picks the adapter from the recorded BACKEND state."""
    from src.server import app as app_module

    state = tmp_path / "logs" / "server.env"
    state.parent.mkdir()
    monkeypatch.setattr(app_module, "_STATE_PATH", state)

    # Missing state keeps the historical splash fallback (compatibility).
    assert app_module._runtime_state_backend() == ""
    assert app_module._catalog_runtime_adapter().name == "splash"

    state.write_text("BACKEND=ollama\nLLAMA_PORT=8083\n")
    assert app_module._runtime_state_backend() == "ollama"
    assert app_module._catalog_runtime_adapter().name == "ollama"

    state.write_text("BACKEND=mirai\n")
    assert app_module._catalog_runtime_adapter().name == "mirai"

    # Unknown backend names never select an adapter silently.
    state.write_text("BACKEND=vllm\n")
    assert app_module._catalog_runtime_adapter().name == "splash"


@pytest.mark.parametrize(
    "status,payload,expected",
    [
        (200, {"data": [{"id": "m"}]}, True),
        (200, {"data": []}, False),
        (200, {}, False),
        (404, {"data": [{"id": "m"}]}, False),
        (200, None, False),
        (None, None, False),
    ],
)
def test_catalog_health_ok(status, payload, expected):
    """Engines without /health (e.g. Ollama) signal health via their catalog."""
    assert smoke.catalog_health_ok(status, payload) is expected


def test_resolve_active_model_id_uses_backend_and_refuses_ambiguity():
    public = {"data": [{"id": "local-model", "backend_model": "loaded"}]}
    assert smoke.resolve_active_model_id({"data": [{"id": "loaded"}]}, public) == ("loaded", None)
    model, error = smoke.resolve_active_model_id(
        {"data": [{"id": "a"}, {"id": "b"}]}, public
    )
    assert model is None
    assert "exactly one" in error


def test_usable_file_rejects_empty_files(tmp_path):
    empty = tmp_path / "empty.gguf"
    empty.touch()
    valid = tmp_path / "valid.gguf"
    valid.write_bytes(b"model")
    assert not usable_file(empty)
    assert usable_file(valid)
    assert not usable_file(tmp_path / "missing")


def test_list_available_models_rejects_empty_model_and_ple(monkeypatch, tmp_path):
    empty = tmp_path / "empty.gguf"
    empty.touch()
    valid = tmp_path / "valid.gguf"
    valid.write_bytes(b"weights")
    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(
        config,
        "list_models",
        lambda: {
            "empty": {"path": "empty.gguf"},
            "good": {"path": "valid.gguf"},
            "empty-ple": {"path": "valid.gguf", "ple_file": "empty.gguf"},
        },
    )
    assert list(config.list_available_models()) == ["good"]


def test_list_available_models_requires_usable_mmproj(monkeypatch, tmp_path):
    """ADR-001: a vision model without a usable projector is never advertised."""
    weights = tmp_path / "model.gguf"
    weights.write_bytes(b"weights")
    projector = tmp_path / "mmproj.gguf"
    projector.write_bytes(b"projector")
    empty = tmp_path / "empty.gguf"
    empty.touch()
    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(
        config,
        "list_models",
        lambda: {
            "vision-no-mmproj": {"path": "model.gguf", "vision": True},
            "vision-empty-mmproj": {
                "path": "model.gguf", "vision": True, "mmproj": "empty.gguf",
            },
            "vision-missing-mmproj": {
                "path": "model.gguf", "vision": True, "mmproj": "missing.gguf",
            },
            "vision-ok": {
                "path": "model.gguf", "vision": True, "mmproj": "mmproj.gguf",
            },
            "text-mmproj-missing": {"path": "model.gguf", "mmproj": "missing.gguf"},
            "text": {"path": "model.gguf"},
        },
    )
    assert list(config.list_available_models()) == ["vision-ok", "text"]


def test_get_model_config_absolutizes_mmproj(monkeypatch, tmp_path):
    """ADR-001: mmproj follows the same relative-to-root rule as other assets."""
    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(
        config,
        "load_yaml",
        lambda filename: {
            "models": {"m": {"path": "models/a.gguf", "mmproj": "models/mm.gguf"}}
        },
    )
    cfg = config.get_model_config("m")
    assert cfg["path"] == str(tmp_path / "models/a.gguf")
    assert cfg["mmproj"] == str(tmp_path / "models/mm.gguf")

    monkeypatch.setattr(
        config,
        "load_yaml",
        lambda filename: {
            "models": {"m": {"path": "models/a.gguf", "mmproj": "/abs/mm.gguf"}}
        },
    )
    assert config.get_model_config("m")["mmproj"] == "/abs/mm.gguf"


def test_catalog_runtime_payload_pins_legacy_splash_shape():
    """The /runtime splash shape is public contract; the migration must not change it."""
    from src.server.adapters import RuntimeInfo
    from src.server.app import RUNTIME_SCHEMA_VERSION, _catalog_runtime_payload

    info = RuntimeInfo(
        backend="splash",
        source="/v1/models",
        model="unsloth/model:Q4",
        context=131072,
        build_info="Splash",
    )
    assert _catalog_runtime_payload(info) == {
        "schema_version": RUNTIME_SCHEMA_VERSION,
        "status": "ok",
        "backend": "splash",
        "source": "/v1/models",
        "model": "unsloth/model:Q4",
        "context": 131072,
        "slots": 1,
        "model_path": None,
        "build_info": "Splash",
    }
    # An unavailable context degrades to 0, never null (legacy shape).
    no_context = RuntimeInfo(
        backend="mirai", source="/v1/models", model="m", unavailable=("context",)
    )
    assert _catalog_runtime_payload(no_context)["context"] == 0


def test_props_runtime_payload_maps_backend_and_registry_fields():
    from src.server.adapters import RuntimeInfo
    from src.server.app import _props_runtime_payload

    info = RuntimeInfo(
        backend="llama.cpp",
        source="/props",
        model="gemma",
        context=4096,
        slots=2,
        model_path="/m/gemma.gguf",
        build_info="b13368",
    )
    profile = {
        "output_tokens": 512,
        "reasoning": True,
        "reasoning_effort": "low",
        "reasoning_budget": 100,
    }
    cfg = {"vision": True, "mmproj": "/m/mm.gguf"}
    payload = _props_runtime_payload(info, "gemma-key", cfg, profile, 8192)
    assert payload["backend"] == "llama.cpp"
    assert payload["source"] == "/props"
    assert payload["model"] == "gemma"
    assert payload["context"] == 4096
    assert payload["slots"] == 2
    assert payload["model_path"] == "/m/gemma.gguf"
    assert payload["build_info"] == "b13368"
    # Registry-derived fields.
    assert payload["max_output_tokens"] == 512
    assert payload["reasoning"] is True
    assert payload["reasoning_effort"] == "low"
    assert payload["reasoning_budget"] == 100
    assert payload["vision"] is True
    assert payload["model_name"] == "gemma-key"

    # Missing registry values fall back to the server defaults.
    fallback = _props_runtime_payload(info, None, {}, {}, 8192)
    assert fallback["max_output_tokens"] == 8192
    assert fallback["reasoning"] is False
    assert fallback["reasoning_effort"] is None
    assert fallback["vision"] is False
    assert fallback["model_name"] is None

    # Unavailable backend fields degrade to integers, never null.
    sparse = RuntimeInfo(
        backend="llama.cpp",
        source="/props",
        model="unknown",
        unavailable=("context", "slots", "model_path", "build_info"),
    )
    sparse_payload = _props_runtime_payload(sparse, None, {}, {}, 8192)
    assert sparse_payload["model"] == "unknown"
    assert sparse_payload["context"] == 0
    assert sparse_payload["slots"] == 0
    assert sparse_payload["model_path"] is None
    assert sparse_payload["build_info"] is None


def test_build_vision_body_embeds_valid_png():
    import base64

    body = smoke.build_vision_body("model-id")
    assert body["model"] == "model-id"
    assert body["stream"] is False
    content = body["messages"][0]["content"]
    assert content[0]["type"] == "text"
    url = content[1]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    raw = base64.b64decode(url.split(",", 1)[1])
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    assert raw[12:16] == b"IHDR"


def test_get_api_config_does_not_use_backend_host(monkeypatch):
    monkeypatch.setenv("LLAMA_HOST", "192.0.2.2")
    monkeypatch.setenv("API_HOST", "127.0.0.2")
    monkeypatch.setenv("API_PORT", "9191")
    assert config.get_api_config() == {"host": "127.0.0.2", "port": 9191}


def test_status_reports_401_without_fallback(monkeypatch, tmp_path, capsys):
    from src.server import config as server_config

    monkeypatch.setattr(status, "ROOT", tmp_path)
    monkeypatch.setattr(status, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(server_config, "get_server_config", lambda: {"host": "127.0.0.1", "port": 8080, "api_port": 8082, "active_model": "configured"})
    monkeypatch.setattr(server_config, "list_models", lambda: {})
    monkeypatch.setattr(status, "http_json", lambda url, api_key="": {"__http_status__": 401} if url.endswith("/runtime") else {"status": "ok"})
    monkeypatch.setattr(status, "llama_version", lambda: pytest.fail("must not use the llama.cpp fallback"))
    assert status.main() == 1
    output = capsys.readouterr().out
    assert "HTTP 401" in output
    assert "Model:      unavailable: API authentication failed (HTTP 401)" in output


def test_api_host_guard_rejects_public_bind_without_key():
    result = subprocess.run(
        ["bash", "scripts/api-host-guard.sh"],
        env={**os.environ, "API_HOST": "0.0.0.0", "LIVETOKENS_API_KEY": ""},
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "LIVETOKENS_API_KEY is required" in result.stderr


def test_download_model_optional_destination_name(tmp_path):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_hf = fake_bin / "hf"
    fake_hf.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        "mkdir -p \"$5\"\nprintf 'fake-weights' > \"$5/$3\"\n"
    )
    fake_hf.chmod(0o755)
    destination_name = f".test-mmproj-{tmp_path.name}.gguf"
    target = Path(status.ROOT) / "models" / destination_name
    result = subprocess.run(
        [
            "bash", "scripts/download-model.sh", "example/repo",
            "mmproj-model-f16.gguf", destination_name,
        ],
        env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
    )
    try:
        assert result.returncode == 0, result.stderr
        assert target.read_bytes() == b"fake-weights"
    finally:
        target.unlink(missing_ok=True)


def test_start_server_dry_run_does_not_require_binary_or_model():
    result = subprocess.run(
        ["bash", "scripts/start-server.sh"],
        env={**os.environ, "DRY_RUN": "true", "MODEL_NAME": "qwen3-4b-q4km", "LLAMA_CPP_PATH": "/missing/llama-server"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "# ARGS" in result.stdout
    assert "--model" in result.stdout

