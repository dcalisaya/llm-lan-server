"""Backend adapter contract (version 1).

An adapter translates the native HTTP surface of an inference engine into the
neutral structures the proxy, ``status.py`` and the Lab consume. Adapters are
pure: they parse payloads that the caller already fetched and never perform
I/O, so they are testable without a running engine. The proxy keeps owning
transport, authentication, and JSON/SSE pass-through.

See ``docs/adapter-contract.md`` for the normative description.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

ADAPTER_CONTRACT_VERSION = 1

# Fields an adapter may report as unavailable instead of guessing a value.
OPTIONAL_RUNTIME_FIELDS = ("context", "slots", "model_path", "build_info")


@dataclass(frozen=True)
class Catalog:
    """Models served by the backend and which one is active."""

    served_ids: frozenset[str]
    active_id: str | None


@dataclass(frozen=True)
class RuntimeInfo:
    """Neutral view of the model currently loaded by a backend."""

    backend: str
    source: str
    model: str
    context: int | None = None
    slots: int | None = None
    model_path: str | None = None
    build_info: str | None = None
    unavailable: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": ADAPTER_CONTRACT_VERSION,
            "backend": self.backend,
            "source": self.source,
            "model": self.model,
            "context": self.context,
            "slots": self.slots,
            "model_path": self.model_path,
            "build_info": self.build_info,
            "unavailable": list(self.unavailable),
        }


class BackendAdapter:
    """Base contract. Subclasses override the parsing hooks they need."""

    name = "base"
    health_path = "/health"
    runtime_path: str | None = None
    catalog_path = "/v1/models"

    # ── Health ────────────────────────────────────────────────────────
    def parse_health(self, status_code: int, payload: Any) -> bool:
        return status_code == 200

    # ── Catalog ───────────────────────────────────────────────────────
    def parse_catalog(self, payload: Any) -> Catalog:
        """Parse an OpenAI ``/v1/models`` payload.

        Entries with a ``root`` field are served aliases; the first entry
        without ``root`` is the active model. Malformed entries are ignored.
        """
        data = payload.get("data") if isinstance(payload, dict) else None
        entries = [
            item
            for item in (data if isinstance(data, list) else [])
            if isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"].strip()
        ]
        if not entries:
            return Catalog(frozenset(), None)
        canonical = [item["id"] for item in entries if not item.get("root")]
        active = (canonical or [item["id"] for item in entries])[0]
        return Catalog(frozenset(item["id"] for item in entries), active)

    # ── Runtime ───────────────────────────────────────────────────────
    def parse_runtime(self, runtime_payload: Any, catalog_payload: Any) -> RuntimeInfo:
        raise NotImplementedError

    # ── Errors ────────────────────────────────────────────────────────
    def normalize_error(self, status_code: int, payload: Any) -> dict[str, Any]:
        """Return an OpenAI-shaped error body for a backend error response."""
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            return payload
        message = None
        if isinstance(payload, dict):
            message = payload.get("detail") or payload.get("message")
            if isinstance(message, dict):
                message = message.get("message")
        return {
            "error": {
                "message": str(message or f"Backend error (HTTP {status_code})."),
                "type": "backend_error",
                "code": status_code,
            }
        }


def _positive_int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


class LlamaCppAdapter(BackendAdapter):
    """llama.cpp server: ``/health`` and ``/props``."""

    name = "llama.cpp"
    runtime_path = "/props"

    def parse_runtime(self, runtime_payload: Any, catalog_payload: Any) -> RuntimeInfo:
        props = runtime_payload if isinstance(runtime_payload, dict) else {}
        settings = props.get("default_generation_settings") or {}
        model = props.get("model_alias") or props.get("model")
        if not model:
            catalog = self.parse_catalog(catalog_payload)
            if len(catalog.served_ids) == 1:
                model = catalog.active_id
        if not model and props.get("model_path"):
            model = str(props["model_path"]).rsplit("/", 1)[-1].rsplit(".", 1)[0]
        info = {
            "context": _positive_int(settings.get("n_ctx")),
            "slots": _positive_int(props.get("total_slots")),
            "model_path": props.get("model_path") or None,
            "build_info": props.get("build_info") or None,
        }
        return RuntimeInfo(
            backend=self.name,
            source="/props",
            model=model or "unknown",
            unavailable=tuple(k for k in OPTIONAL_RUNTIME_FIELDS if info[k] is None),
            **info,
        )


class OpenAICatalogAdapter(BackendAdapter):
    """Engines without ``/props``: metadata comes from ``/v1/models`` only.

    Used by Splash and mirai/uzu. Fields the catalog does not expose are
    reported as unavailable rather than invented.
    """

    runtime_path = None

    def __init__(self, name: str, build_info: str | None = None):
        self.name = name
        self._build_info = build_info
        # These engines have no dedicated health endpoint; a non-empty
        # catalog is the health signal.
        self.health_path = "/v1/models"

    def parse_health(self, status_code: int, payload: Any) -> bool:
        return status_code == 200 and bool(self.parse_catalog(payload).served_ids)

    def parse_runtime(self, runtime_payload: Any, catalog_payload: Any) -> RuntimeInfo:
        data = catalog_payload.get("data") if isinstance(catalog_payload, dict) else None
        entries = [i for i in (data or []) if isinstance(i, dict) and i.get("id")]
        if not entries:
            raise ValueError("backend returned an empty model catalog")
        active_id = self.parse_catalog(catalog_payload).active_id
        entry = next(i for i in entries if i["id"] == active_id)
        context = _positive_int(
            entry.get("max_model_len")
            or entry.get("context_length")
            or entry.get("max_context_length")
        )
        info = {
            "context": context,
            "slots": None,
            "model_path": None,
            "build_info": self._build_info,
        }
        return RuntimeInfo(
            backend=self.name,
            source="/v1/models",
            model=entry["id"],
            unavailable=tuple(k for k in OPTIONAL_RUNTIME_FIELDS if info[k] is None),
            **info,
        )


class OllamaAdapter(BackendAdapter):
    """Ollama: OpenAI-compatible surface plus native /api/ps and /api/show.

    Resolves the ADR-001 D3 frictions (see docs/adapter-contract.md):

    1. Active model comes from ``/api/ps`` (the loaded models). The public
       ``/v1/models`` lists *installed* models, not loaded ones, so it can
       never select the active model on its own. Zero or several loaded
       models report ``active_id=None`` — the proxy refuses to guess, like
       the E2E smoke.
    2. No ``/props``: the context comes from the ``/api/ps`` entry
       (``context_length``, the effective runtime context) or, as a
       fallback, from ``/api/show`` ``model_info`` (``<arch>.context_length``,
       the model maximum). ``/api/show`` is POST-only (GET returns 405).
       Absent everywhere, the field is declared unavailable.
    3. Ownership stays with Ollama's own model library (``ollama pull``/``rm``);
       this adapter and the proxy never download or delete models.

    Payloads are injected by the caller (the adapter performs no I/O):
    ``/api/version`` for health, ``/v1/models`` + ``/api/ps`` for the
    catalog, ``/api/ps`` + ``/api/show`` for the runtime. Shapes validated
    against Ollama 0.40.26 on macOS (see the contract doc).
    """

    name = "ollama"
    health_path = "/api/version"
    runtime_path = "/api/ps"

    def parse_health(self, status_code: int, payload: Any) -> bool:
        return (
            status_code == 200
            and isinstance(payload, dict)
            and bool(payload.get("version"))
        )

    def parse_catalog(self, payload: Any, loaded_payload: Any = None) -> Catalog:
        """Catalog from installed models; active only from the loaded list.

        ``payload`` is ``/v1/models`` (installed models). The base parser's
        active-id guess is ignored here: installed is not loaded. ``active_id``
        is set only when ``/api/ps`` reports exactly one loaded model.
        """
        served = super().parse_catalog(payload).served_ids
        loaded = (
            loaded_payload.get("models") if isinstance(loaded_payload, dict) else None
        )
        names = [
            entry["name"]
            for entry in (loaded if isinstance(loaded, list) else [])
            if isinstance(entry, dict)
            and isinstance(entry.get("name"), str)
            and entry["name"].strip()
        ]
        active = names[0] if len(names) == 1 else None
        return Catalog(served, active)

    def parse_runtime(
        self, runtime_payload: Any, catalog_payload: Any = None
    ) -> RuntimeInfo:
        """Build RuntimeInfo from ``/api/ps`` (+ optional ``/api/show``).

        ``runtime_payload`` is the ``/api/ps`` payload; ``catalog_payload`` is
        an optional ``/api/show`` payload used only as the context fallback.
        Raises ValueError unless exactly one model is loaded.
        """
        models = (
            runtime_payload.get("models")
            if isinstance(runtime_payload, dict)
            else None
        )
        entries = [
            entry
            for entry in (models if isinstance(models, list) else [])
            if isinstance(entry, dict) and isinstance(entry.get("name"), str)
        ]
        if len(entries) != 1:
            raise ValueError(
                "ollama /api/ps must report exactly one loaded model "
                f"(got {len(entries)})"
            )
        entry = entries[0]
        context = _positive_int(entry.get("context_length"))
        if context is None and isinstance(catalog_payload, dict):
            model_info = catalog_payload.get("model_info")
            if isinstance(model_info, dict):
                for key, value in model_info.items():
                    if isinstance(key, str) and key.endswith(".context_length"):
                        context = _positive_int(value)
                        if context is not None:
                            break
        info = {
            "context": context,
            "slots": None,
            "model_path": None,
            "build_info": None,
        }
        return RuntimeInfo(
            backend=self.name,
            source="/api/ps",
            model=str(entry["name"]),
            unavailable=tuple(k for k in OPTIONAL_RUNTIME_FIELDS if info[k] is None),
            **info,
        )


ADAPTERS: dict[str, BackendAdapter] = {
    "llama.cpp": LlamaCppAdapter(),
    "splash": OpenAICatalogAdapter("splash", "Splash"),
    "mirai": OpenAICatalogAdapter("mirai"),
    "ollama": OllamaAdapter(),
}


def get_adapter(name: str | None = None) -> BackendAdapter:
    """Return the adapter for a backend name; unknown names raise KeyError.

    Omitted or None names resolve to llama.cpp, the base engine. (The
    parameter must stay optional: callers such as the proxy catalog use the
    default adapter for the universal OpenAI-shaped /v1/models parsing.)
    """
    return ADAPTERS[name or "llama.cpp"]
