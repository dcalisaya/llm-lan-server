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
    with pytest.raises(KeyError):
        get_adapter("ollama")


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
