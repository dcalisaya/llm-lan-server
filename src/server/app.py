"""FastAPI application providing OpenAI-compatible API endpoints.

Proxies requests to the selected local inference backend.
"""

from contextlib import asynccontextmanager
import os
from pathlib import Path
import secrets
import time

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .adapters import get_adapter
from .config import (
    get_effective_profile,
    get_public_model_id,
    get_server_config,
    list_available_models,
)
from .logging_config import setup_logging

logger = setup_logging("llm_lan_server.api")
RUNTIME_SCHEMA_VERSION = 1
MODEL_CATALOG_TTL = 2.0


def _api_error(message, status_code, error_type="api_error", code=None):
    """Build the error envelope expected by OpenAI-compatible clients."""
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "message": str(message),
                "type": error_type,
                "param": None,
                "code": code,
            }
        },
    )


def _backend_error_response(resp: httpx.Response):
    """Preserve OpenAI-shaped backend errors and normalize other error bodies."""
    try:
        payload = resp.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        content = payload
    else:
        message = payload.get("detail") if isinstance(payload, dict) else None
        message = message or (resp.text.strip() or f"Backend returned HTTP {resp.status_code}")
        content = {
            "error": {
                "message": str(message),
                "type": "backend_error",
                "param": None,
                "code": str(resp.status_code),
            }
        }
    headers = {
        key: resp.headers[key]
        for key in ("x-request-id", "retry-after")
        if key in resp.headers
    }
    return JSONResponse(
        status_code=resp.status_code,
        content=content,
        headers=headers,
    )


async def _read_completion_body(request: Request):
    try:
        body = await request.json()
    except ValueError:
        return None, _api_error(
            "Request body must be valid JSON.", 400, "invalid_request_error", "invalid_json"
        )
    if not isinstance(body, dict):
        return None, _api_error(
            "Request body must be a JSON object.", 400, "invalid_request_error", "invalid_body"
        )
    return body, None


def _response_from_backend(resp: httpx.Response):
    content_type = resp.headers.get("content-type", "application/json")
    headers = {
        key: resp.headers[key]
        for key in ("x-request-id", "retry-after")
        if key in resp.headers
    }
    headers["content-type"] = content_type
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers=headers,
    )


def _llama_base_url() -> str:
    cfg = get_server_config()
    return f"http://{cfg['host']}:{cfg['port']}"


# Backends without llama.cpp's /props endpoint. The launcher scripts record
# BACKEND=<name> in logs/server.env; /runtime picks the matching adapter from
# that hint. An unknown or missing hint keeps the historical splash behaviour.
_CATALOG_BACKENDS = ("splash", "mirai", "ollama")
_STATE_PATH = Path(__file__).resolve().parents[2] / "logs" / "server.env"


def _runtime_state_backend() -> str:
    """Return the BACKEND recorded by the launcher scripts ('' when unknown)."""
    try:
        for line in _STATE_PATH.read_text().splitlines():
            if line.startswith("BACKEND="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def _catalog_runtime_adapter():
    """Pick the adapter for backends reached through the /props fallback."""
    hint = _runtime_state_backend()
    if hint in _CATALOG_BACKENDS:
        return get_adapter(hint)
    return get_adapter("splash")


def _effective_runtime_model(runtime_model=None):
    """Resolve runtime metadata against the local model registry."""
    models = list_available_models()
    selected = next(
        (
            name
            for name, cfg in models.items()
            if runtime_model
            and runtime_model in {
                name,
                cfg.get("alias"),
                cfg.get("path"),
                cfg.get("splash_model"),
            }
        ),
        None,
    )
    if selected is None:
        active = get_server_config().get("active_model")
        selected = active if active in models else None
    if selected is None:
        return None, {}, {}
    cfg = models[selected]
    try:
        profile = get_effective_profile(selected)
    except (KeyError, FileNotFoundError):
        profile = {}
    return selected, cfg, profile


def choose_forward_model(requested, backend_ids, active_id, public_id=None):
    """Pick the model id to forward to the backend.

    The public API is model-agnostic: clients keep a stable public ID while
    the loaded model changes underneath. That ID always resolves to the active
    backend model, even if a backend happens to serve an alias with the same
    name. Other backend IDs are honored; unknown or missing IDs route to the
    active model. Returns None when the backend catalog is unknown.
    """
    if active_id is None:
        return None
    if public_id and requested == public_id:
        return active_id
    if requested and backend_ids and requested in backend_ids:
        return None
    return active_id


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: initialize HTTP client."""
    app.state.http = httpx.AsyncClient(
        base_url=_llama_base_url(), timeout=httpx.Timeout(600.0, connect=10.0)
    )
    app.state.model_catalog = None
    logger.info("API proxy started — forwarding to %s", _llama_base_url())
    yield
    await app.state.http.aclose()
    logger.info("API proxy shut down")


app = FastAPI(
    title="LLM LAN Server API",
    description="OpenAI-compatible proxy for local inference models",
    version="0.1.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def require_api_key(request: Request, call_next):
    """Require a bearer token when LIVETOKENS_API_KEY is configured."""
    expected = os.getenv("LIVETOKENS_API_KEY", "")
    if expected and request.url.path != "/health":
        scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(supplied, expected):
            return _api_error(
                "Invalid or missing API key.",
                401,
                "authentication_error",
                "invalid_api_key",
            )
    return await call_next(request)


# ── Health ─────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    """Health check — verifies the configured inference backend is reachable."""
    try:
        resp = await app.state.http.get("/health")
        backend_ok = resp.status_code == 200
    except httpx.RequestError:
        backend_ok = False
    if not backend_ok:
        # Splash exposes its loaded model through the OpenAI catalog instead
        # of llama.cpp's /health endpoint.
        try:
            resp = await app.state.http.get("/v1/models")
            resp.raise_for_status()
            backend_ok = bool(resp.json().get("data"))
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError):
            backend_ok = False
    return {
        "status": "ok" if backend_ok else "degraded",
        "backend": "up" if backend_ok else "down",
    }


def _catalog_runtime_payload(info):
    """Map a catalog-only RuntimeInfo to the /runtime shape Splash reports.

    The legacy shape is part of the public contract and must not change:
    Splash reports a single slot and an integer context (0 when the catalog
    does not declare one), and ``build_info`` carries the engine label.
    """
    return {
        "schema_version": RUNTIME_SCHEMA_VERSION,
        "status": "ok",
        "backend": info.backend,
        "source": info.source,
        "model": info.model or "unknown",
        "context": int(info.context or 0),
        "slots": 1,
        "model_path": None,
        "build_info": info.build_info,
    }


def _props_runtime_payload(info, model_name, model_cfg, profile, default_output_tokens):
    """Map a /props RuntimeInfo to the /runtime shape llama.cpp reports.

    Registry-derived fields (max_output_tokens, reasoning, vision, model_name)
    come from the local model registry, not from the backend; the backend
    fields come from the adapter's neutral RuntimeInfo.
    """
    return {
        "schema_version": RUNTIME_SCHEMA_VERSION,
        "status": "ok",
        "backend": info.backend,
        "source": info.source,
        "model": info.model or "unknown",
        "context": int(info.context or 0),
        "max_output_tokens": int(
            profile.get("output_tokens", default_output_tokens)
        ),
        "reasoning": bool(profile.get("reasoning", False)),
        "reasoning_effort": profile.get("reasoning_effort"),
        "reasoning_budget": profile.get("reasoning_budget"),
        "vision": bool(model_cfg.get("vision") or model_cfg.get("mmproj")),
        "slots": int(info.slots or 0),
        "model_name": model_name,
        "model_path": info.model_path,
        "build_info": info.build_info,
    }


@app.get("/runtime")
async def runtime():
    """Report the model and context loaded by the active inference backend.

    Backend payloads are interpreted through the adapter contract
    (``get_adapter``); the response shapes below are the historical ones and
    must stay byte-identical for clients.
    """
    info = None
    try:
        resp = await app.state.http.get("/props")
        resp.raise_for_status()
        props = resp.json()
        catalog_payload = None
        if not (props.get("model_alias") or props.get("model")):
            # /props may omit the alias; a single catalog entry names it.
            try:
                models_resp = await app.state.http.get("/v1/models")
                models_resp.raise_for_status()
                catalog_payload = models_resp.json()
            except (httpx.RequestError, httpx.HTTPStatusError, ValueError):
                catalog_payload = None
        info = get_adapter("llama.cpp").parse_runtime(props, catalog_payload)
    except (httpx.RequestError, httpx.HTTPStatusError):
        info = None

    if info is not None:
        model = info.model if info.model != "unknown" else None
        model_name, model_cfg, profile = _effective_runtime_model(model)
        return _props_runtime_payload(
            info,
            model_name,
            model_cfg,
            profile,
            get_server_config()["defaults"]["output_tokens"],
        )

    # Backends without llama.cpp's /props endpoint report through their own
    # surface: Splash/mirai via the OpenAI catalog, Ollama via /api/ps (the
    # loaded model, on-demand). The launcher-recorded BACKEND state selects
    # the adapter; an unknown hint keeps the historical splash behaviour.
    # Ollama with no model loaded yet answers /api/ps empty -> 503, which is
    # honest: nothing is loaded until the first request.
    adapter = _catalog_runtime_adapter()
    try:
        if adapter.name == "ollama":
            ps_resp = await app.state.http.get("/api/ps")
            ps_resp.raise_for_status()
            info = adapter.parse_runtime(ps_resp.json(), None)
        else:
            models_resp = await app.state.http.get("/v1/models")
            models_resp.raise_for_status()
            info = adapter.parse_runtime(None, models_resp.json())
    except (httpx.RequestError, httpx.HTTPStatusError, ValueError, TypeError) as fallback_exc:
        logger.error("Could not read inference runtime properties: %s", fallback_exc)
        raise HTTPException(
            status_code=503,
            detail="Inference runtime properties unavailable",
        ) from fallback_exc
    return _catalog_runtime_payload(info)


# ── Models ─────────────────────────────────────────────────────────────

@app.get("/v1/models")
async def v1_models():
    """Advertise the model and context currently loaded by the backend.

    Some clients use this endpoint for model discovery. Pi custom models are
    declared in its local models.json, so its contextWindow, maxTokens, and
    capability metadata do not update from this response. Advertise only the
    model loaded by the current backend, never files that merely exist on disk.
    """
    models = list_available_models()
    runtime_model = None
    runtime_context = 0
    try:
        props_resp = await app.state.http.get("/props")
        props_resp.raise_for_status()
        props = props_resp.json()
        runtime_model = props.get("model_alias") or props.get("model")
        runtime_context = int(
            (props.get("default_generation_settings") or {}).get("n_ctx", 0)
        )
    except (httpx.RequestError, httpx.HTTPStatusError, ValueError, TypeError):
        # Preserve Splash's actual model ID and context through the public
        # LLM LAN Server API instead of substituting the llama.cpp registry entry.
        try:
            splash_resp = await app.state.http.get("/v1/models")
            splash_resp.raise_for_status()
            splash_models = splash_resp.json()
            if splash_models.get("data"):
                entries = [
                    item for item in splash_models["data"]
                    if isinstance(item, dict) and isinstance(item.get("id"), str)
                ]
                canonical = next(
                    (item for item in entries if not item.get("root")),
                    entries[0] if entries else None,
                )
                if canonical:
                    selected_name, model_cfg, profile = _effective_runtime_model(
                        canonical.get("id")
                    )
                    existing_meta = canonical.get("meta")
                    existing_meta = existing_meta if isinstance(existing_meta, dict) else {}
                    context = int(
                        canonical.get("context_length")
                        or canonical.get("max_context_length")
                        or existing_meta.get("context_length")
                        or profile.get("ctx_size", 0)
                    )
                    output_tokens = int(profile.get("output_tokens", 0))
                    reasoning = bool(profile.get("reasoning", False))
                    vision = bool(model_cfg.get("vision") or model_cfg.get("mmproj"))
                    metadata = {
                        "context": context,
                        "context_length": context,
                        "max_context_length": context,
                        "max_output_tokens": output_tokens,
                        "reasoning": reasoning,
                        "reasoning_effort": profile.get("reasoning_effort"),
                        "reasoning_budget": profile.get("reasoning_budget"),
                        "vision": vision,
                    }
                    public_id = get_public_model_id()
                    if public_id:
                        backend_model_id = canonical.get("id")
                        canonical = {
                            **canonical,
                            "id": public_id,
                            "object": "model",
                            "owned_by": canonical.get("owned_by", "local"),
                            "created": int(time.time()),
                            "backend_model": backend_model_id,
                            **metadata,
                            "meta": {
                                **existing_meta,
                                "name": selected_name or existing_meta.get("name"),
                                "backend_model": backend_model_id,
                                **metadata,
                            },
                        }
                        splash_models = {**splash_models, "data": [canonical]}
                    return JSONResponse(content=splash_models)
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError, TypeError):
            pass
        # Keep discovery useful during startup/tests, while still exposing only
        # the configured active model as a single entry.
        pass

    selected_name = next(
        (
            name for name, cfg in models.items()
            if runtime_model
            and runtime_model in {
                name,
                cfg.get("alias"),
                cfg.get("path"),
                cfg.get("splash_model"),
            }
        ),
        None,
    )
    if selected_name is None:
        active_name = get_server_config().get("active_model")
        selected_name = active_name if active_name in models else next(iter(models), None)
    if not selected_name:
        return {"object": "list", "data": []}

    cfg = models[selected_name]
    profile = get_effective_profile(selected_name)
    context = runtime_context or int(profile.get("ctx_size", 0))
    output_tokens = int(profile.get("output_tokens", 0))
    reasoning = bool(profile.get("reasoning", False))
    vision = bool(cfg.get("vision") or cfg.get("mmproj"))
    model_id = get_public_model_id() or runtime_model or cfg.get("alias", selected_name)
    backend_model_id = runtime_model or cfg.get("alias") or selected_name
    return {
        "object": "list",
        "data": [{
            "id": model_id,
            "object": "model",
            "created": int(time.time()),
            "owned_by": "local",
            "backend_model": backend_model_id,
            "context_length": context,
            "max_context_length": context,
            "max_output_tokens": output_tokens,
            "reasoning": reasoning,
            "vision": vision,
            "meta": {
                "name": selected_name,
                "backend_model": backend_model_id,
                "description": cfg.get("description", ""),
                "tags": cfg.get("tags", []),
                "context": context,
                "context_length": context,
                "max_context_length": context,
                "max_output_tokens": output_tokens,
                "reasoning": reasoning,
                "reasoning_effort": profile.get("reasoning_effort"),
                "reasoning_budget": profile.get("reasoning_budget"),
                "vision": vision,
            },
        }],
    }


# ── Chat Completions ──────────────────────────────────────────────────

async def _backend_model_catalog():
    """Return (served ids, active id) from the backend /v1/models.

    Splash lists the loaded upstream id plus served aliases (entries with a
    ``root`` field); the adapter contract resolves the active model as the
    first entry without ``root``. Failures are not cached so a backend
    restart is picked up immediately.
    """
    now = time.monotonic()
    cached = app.state.model_catalog
    if cached is not None and now < cached[2]:
        return cached[0], cached[1]
    try:
        resp = await app.state.http.get("/v1/models")
        resp.raise_for_status()
        catalog = get_adapter().parse_catalog(resp.json())
    except (httpx.RequestError, httpx.HTTPStatusError, ValueError, TypeError):
        return None, None
    app.state.model_catalog = (
        catalog.served_ids,
        catalog.active_id,
        now + MODEL_CATALOG_TTL,
    )
    return catalog.served_ids, catalog.active_id


async def _normalize_model(body: dict) -> None:
    """Route the request to the backend's active model when needed."""
    requested = body.get("model")
    served, active = await _backend_model_catalog()
    forward = choose_forward_model(
        requested, served, active, public_id=get_public_model_id()
    )
    if forward is not None:
        logger.info(
            "routing model %s -> %s (active backend model)",
            requested or "(none)",
            forward,
        )
        body["model"] = forward


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    """Proxy chat completion requests to the active inference backend."""
    body, error = await _read_completion_body(request)
    if error:
        return error
    await _normalize_model(body)
    logger.info("chat/completions — model=%s", body.get("model", "default"))
    try:
        if body.get("stream") is True:
            return await _stream_backend("/v1/chat/completions", body)
        resp = await app.state.http.post("/v1/chat/completions", json=body)
        if resp.is_error:
            return _backend_error_response(resp)
        return _response_from_backend(resp)
    except httpx.RequestError as exc:
        logger.error("Backend request failed: %s", exc)
        return _api_error(
            "Inference backend unreachable.", 502, "api_error", "backend_unreachable"
        )


# ── Text Completions ──────────────────────────────────────────────────

@app.post("/v1/completions")
async def completions(request: Request):
    """Proxy text completion requests to the active inference backend."""
    body, error = await _read_completion_body(request)
    if error:
        return error
    await _normalize_model(body)
    logger.info("completions — model=%s", body.get("model", "default"))
    try:
        if body.get("stream") is True:
            return await _stream_backend("/v1/completions", body)
        resp = await app.state.http.post("/v1/completions", json=body)
        if resp.is_error:
            return _backend_error_response(resp)
        return _response_from_backend(resp)
    except httpx.RequestError as exc:
        logger.error("Backend request failed: %s", exc)
        return _api_error(
            "Inference backend unreachable.", 502, "api_error", "backend_unreachable"
        )


async def _stream_backend(path: str, body: dict):
    """Stream backend SSE bytes through the public API."""
    resp = await app.state.http.send(
        app.state.http.build_request("POST", path, json=body), stream=True
    )
    if resp.is_error:
        await resp.aread()
        await resp.aclose()
        return _backend_error_response(resp)

    content_type = resp.headers.get("content-type", "")
    if "text/event-stream" not in content_type.lower():
        await resp.aread()
        await resp.aclose()
        return _response_from_backend(resp)

    async def body_iterator():
        try:
            async for chunk in resp.aiter_bytes():
                yield chunk
        finally:
            await resp.aclose()

    return StreamingResponse(
        body_iterator(),
        status_code=resp.status_code,
        media_type=content_type,
        headers={"Cache-Control": "no-cache"},
    )
