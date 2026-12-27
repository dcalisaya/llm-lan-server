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


ADAPTERS: dict[str, BackendAdapter] = {
    "llama.cpp": LlamaCppAdapter(),
    "splash": OpenAICatalogAdapter("splash", "Splash"),
    "mirai": OpenAICatalogAdapter("mirai"),
}


def get_adapter(name: str | None) -> BackendAdapter:
    """Return the adapter for a backend name; unknown names raise KeyError."""
    return ADAPTERS[name or "llama.cpp"]
