import pytest

from src.server.adapters import (
    ADAPTER_CONTRACT_VERSION,
    get_adapter,
    LlamaCppAdapter,
)


def test_catalog_active_is_first_non_alias():
    payload = {"data": [
        {"id": "alias", "root": "real"},
        {"id": "real"},
        {"id": "  "},
        "junk",
    ]}
    catalog = get_adapter("splash").parse_catalog(payload)
    assert catalog.active_id == "real"
    assert catalog.served_ids == {"alias", "real"}


@pytest.mark.parametrize("payload", [None, {}, {"data": []}, {"data": "x"}])
def test_catalog_empty_or_malformed(payload):
    catalog = get_adapter("mirai").parse_catalog(payload)
    assert catalog.active_id is None and not catalog.served_ids


def test_llama_runtime_reports_props():
    props = {
        "model_alias": "gemma",
        "total_slots": 2,
        "model_path": "/m/gemma.gguf",
        "build_info": "b1",
        "default_generation_settings": {"n_ctx": 4096},
    }
    info = LlamaCppAdapter().parse_runtime(props, None)
    assert (info.model, info.context, info.slots) == ("gemma", 4096, 2)
    assert info.unavailable == ()
    assert info.to_dict()["contract_version"] == ADAPTER_CONTRACT_VERSION


def test_llama_runtime_marks_missing_fields_unavailable():
    info = LlamaCppAdapter().parse_runtime({"model_path": "/m/x.gguf"}, None)
    assert info.model == "x"
    assert info.context is None
    assert "context" in info.unavailable and "slots" in info.unavailable


def test_catalog_adapter_never_invents_context():
    catalog = {"data": [{"id": "m1"}]}
    info = get_adapter("mirai").parse_runtime(None, catalog)
    assert info.model == "m1" and info.context is None
    assert "context" in info.unavailable and "model_path" in info.unavailable


def test_catalog_adapter_reads_context_and_build():
    catalog = {"data": [{"id": "m1", "max_model_len": 8192}]}
    info = get_adapter("splash").parse_runtime(None, catalog)
    assert info.context == 8192 and info.build_info == "Splash"


def test_catalog_adapter_empty_catalog_raises():
    with pytest.raises(ValueError):
        get_adapter("splash").parse_runtime(None, {"data": []})


def test_health_rules():
    assert get_adapter("llama.cpp").parse_health(200, {})
    assert not get_adapter("llama.cpp").parse_health(503, {})
    splash = get_adapter("splash")
    assert splash.parse_health(200, {"data": [{"id": "m"}]})
    assert not splash.parse_health(200, {"data": []})


def test_error_normalization_preserves_openai_shape():
    adapter = get_adapter("llama.cpp")
    original = {"error": {"message": "boom", "type": "x"}}
    assert adapter.normalize_error(500, original) is original
    wrapped = adapter.normalize_error(502, {"detail": "down"})
    assert wrapped["error"]["message"] == "down"
    assert wrapped["error"]["type"] == "backend_error"
    assert adapter.normalize_error(500, None)["error"]["code"] == 500


def test_unknown_backend_raises():
    # vLLM is excluded for v1 (ADR-001 D3); Ollama is registered since its
    # shapes were validated against a real daemon (Ollama 0.40.26).
    with pytest.raises(KeyError):
        get_adapter("vllm")


def test_get_adapter_defaults_to_llama_cpp():
    """Regression: the proxy catalog calls get_adapter() with no argument.

    A required parameter raised TypeError there, silently disabling the
    public-id -> active-model rewrite (masked by llama.cpp's lenient model
    ids, exposed by Ollama's strict ones).
    """
    assert get_adapter().name == "llama.cpp"
    assert get_adapter(None).name == "llama.cpp"


# --- Ollama (shapes captured from Ollama 0.40.26 on macOS) -----------------

OLLAMA_INSTALLED = {
    "object": "list",
    "data": [{"id": "qwen3:0.6b", "object": "model", "owned_by": "library"}],
}
OLLAMA_LOADED = {
    "models": [
        {
            "name": "qwen3:0.6b",
            "model": "qwen3:0.6b",
            "size": 4179519078,
            "digest": "7df6b6e0",
            "details": {"format": "gguf", "family": "qwen3"},
            "expires_at": "2026-12-27T10:37:46.622969-05:00",
            "size_vram": 4179519078,
            "context_length": 32768,
            "runner": "llamacpp",
        }
    ]
}
OLLAMA_SHOW = {"model_info": {"qwen3.context_length": 40960}}


def test_ollama_health_requires_version_payload():
    adapter = get_adapter("ollama")
    assert adapter.parse_health(200, {"version": "0.40.26"})
    assert not adapter.parse_health(200, {})
    assert not adapter.parse_health(500, {"version": "0.40.26"})


def test_ollama_catalog_active_comes_only_from_loaded_payload():
    adapter = get_adapter("ollama")
    catalog = adapter.parse_catalog(OLLAMA_INSTALLED, OLLAMA_LOADED)
    assert catalog.served_ids == {"qwen3:0.6b"}
    assert catalog.active_id == "qwen3:0.6b"
    # Installed models never select the active one by themselves.
    assert adapter.parse_catalog(OLLAMA_INSTALLED).active_id is None


def test_ollama_catalog_refuses_zero_or_several_loaded():
    adapter = get_adapter("ollama")
    empty = adapter.parse_catalog(OLLAMA_INSTALLED, {"models": []})
    assert empty.active_id is None
    several = adapter.parse_catalog(
        OLLAMA_INSTALLED,
        {"models": [{"name": "a"}, {"name": "b"}]},
    )
    assert several.active_id is None
    assert several.served_ids == {"qwen3:0.6b"}


def test_ollama_runtime_prefers_ps_context_over_show():
    info = get_adapter("ollama").parse_runtime(OLLAMA_LOADED, OLLAMA_SHOW)
    assert info.model == "qwen3:0.6b"
    assert info.source == "/api/ps"
    assert info.context == 32768  # effective runtime context wins
    assert "slots" in info.unavailable and "model_path" in info.unavailable
    assert "build_info" in info.unavailable


def test_ollama_runtime_falls_back_to_show_model_info():
    ps_without_context = {"models": [{"name": "qwen3:0.6b"}]}
    info = get_adapter("ollama").parse_runtime(ps_without_context, OLLAMA_SHOW)
    assert info.context == 40960  # model maximum from /api/show


def test_ollama_runtime_declares_context_unavailable_when_absent():
    ps_without_context = {"models": [{"name": "qwen3:0.6b"}]}
    info = get_adapter("ollama").parse_runtime(ps_without_context, None)
    assert info.context is None
    assert "context" in info.unavailable


@pytest.mark.parametrize("payload", [{"models": []}, {"models": [{"name": "a"}, {"name": "b"}]}])
def test_ollama_runtime_rejects_zero_or_many_loaded(payload):
    with pytest.raises(ValueError):
        get_adapter("ollama").parse_runtime(payload, None)


def test_get_adapter_defaults_to_llama_cpp():
    assert get_adapter(None).name == "llama.cpp"
    assert get_adapter("").name == "llama.cpp"


def test_llama_runtime_falls_back_to_single_catalog_entry():
    """llama.cpp /props may not expose the alias; the catalog names it."""
    props = {"total_slots": 1, "default_generation_settings": {"n_ctx": 2048}}
    info = LlamaCppAdapter().parse_runtime(
        props, {"data": [{"id": "mi-alias"}]}
    )
    assert info.model == "mi-alias"
    assert info.context == 2048
    assert "model_path" in info.unavailable


def test_normalize_error_stringifies_non_dict_detail():
    wrapped = get_adapter("llama.cpp").normalize_error(
        422, {"detail": [{"loc": ["body"], "msg": "err"}]}
    )
    assert wrapped["error"]["code"] == 422
    assert isinstance(wrapped["error"]["message"], str)
    assert wrapped["error"]["message"]  # never empty, never a raw crash
