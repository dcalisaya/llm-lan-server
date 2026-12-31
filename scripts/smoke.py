#!/usr/bin/env python3
"""End-to-end smoke tests for LLM LAN Server.

Covers:
  * backend and public API answer /health on their configured ports
  * /v1/models lists configured models
  * chat completion works in JSON mode and via SSE streaming

The optional --vision flag additionally sends a 1x1 PNG image to the active
model and requires HTTP 200 with a non-empty answer. It only passes for a
real vision model (declared ``vision: true`` with a valid ``mmproj``); a
text-only model must fail, never silently pass.

SSE streaming uses a single connection: the HTTP status, headers and the
``text/event-stream`` body are read together and validated (HTTP 200, correct
content-type, non-blank assistant text, terminated with ``data: [DONE]``).

Degradation mode (--degraded) stops the llama.cpp backend and asserts the public
API reports a degraded /health and returns HTTP 502 on /chat. Before stopping
anything it snapshots the running backend (active model key, alias, host, port
and PID) and restores *exactly* that model afterwards inside a ``finally``
block, so "SMOKE PASSED" is only printed once the backend is healthy again. The
backend is never started implicitly when it was already stopped.

Everything the test asserts on goes through small pure helpers so the logic can
be unit-tested without a running server (see tests/test_helpers.py).
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.server.config import get_server_config  # noqa: E402

_server_config = get_server_config()
BACKEND_PORT = int(os.getenv("SMOKE_BACKEND_PORT", _server_config["port"]))
API_PORT = int(os.getenv("SMOKE_API_PORT", _server_config["api_port"]))
DEFAULT_TIMEOUT = int(os.getenv("SMOKE_TIMEOUT", "120"))
BACKEND_BASE = os.getenv(
    "SMOKE_BACKEND_BASE", f"http://{_server_config['host']}:{BACKEND_PORT}"
)
API_BASE = os.getenv(
    "SMOKE_API_BASE",
    f"http://{os.getenv('API_HOST', '127.0.0.1')}:{API_PORT}",
)
API_KEY = os.getenv("LIVETOKENS_API_KEY", "")
V1 = API_BASE.rstrip("/") + "/v1"
SKIP_RESTART = os.getenv("SMOKE_SKIP_RESTART", "").lower() in ("1", "true", "yes")


# --- pure helpers (unit-tested) -------------------------------------------


def build_chat_body(model_id, prompt="Reply with exactly one word."):
    """Build the /v1/chat/completions request body."""
    return {
        "model": model_id,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }


# Minimal valid 1x1 PNG (single red pixel) used by --vision to exercise the
# image input path end to end without shipping binary test fixtures.
VISION_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def build_vision_body(model_id, prompt="Describe this image in one word.",
                      image_base64=VISION_PNG_BASE64):
    """Build a /v1/chat/completions request carrying a small inline image."""
    return {
        "model": model_id,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{image_base64}"},
                    },
                ],
            }
        ],
        "stream": False,
    }


def json_chat_status(status, body):
    """Require a usable text answer without logging response contents."""
    if status != 200:
        return f"unexpected status {status} (expected 200)"
    if not isinstance(body, dict) or body.get("error") is not None:
        return "invalid JSON chat response or API error"
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return "missing or invalid chat choices"
    message = choices[0].get("message")
    if not isinstance(message, dict) or message.get("role", "assistant") != "assistant":
        return "invalid assistant message"
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        return "missing or empty assistant text"
    return "ok"


def _sse_data(text):
    """Join data fields per SSE event, ignoring comments and keepalives."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    fields = []
    lines = text.split("\n")
    tail = lines.pop()  # A final unterminated line cannot dispatch an event.
    for line in lines:
        if not line:
            if fields:
                yield "\n".join(fields)
                fields.clear()
            continue
        field, _, value = line.partition(":")
        if field == "data":
            fields.append(value.removeprefix(" "))
        elif field == "event" and value.strip() == "error":
            raise ValueError("SSE error event")
    if fields or tail.partition(":")[0] == "data":
        raise ValueError("incomplete SSE event")


def _chunk_text(payload):
    """Return the first choice's text and finish flag, allowing usage events."""
    if not isinstance(payload, dict) or payload.get("error") is not None:
        raise ValueError("invalid SSE chunk or API error")
    choices = payload.get("choices")
    if choices == [] and isinstance(payload.get("usage"), dict):
        return "", False
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ValueError("invalid SSE choices")
    choice = choices[0]
    finish = choice.get("finish_reason")
    part = choice.get("delta")
    if part is None:
        part = choice.get("message")
    if part is None and finish:
        part = {}
    if not isinstance(part, dict) or part.get("role", "assistant") != "assistant":
        raise ValueError("invalid SSE message")
    content = part.get("content")
    if content is not None and not isinstance(content, str):
        raise ValueError("invalid SSE content")
    return content or "", bool(finish and finish != "streaming")


def parse_sse(text):
    """Summarize chat events. A finish reason alone never substitutes for [DONE]."""
    chunks = 0
    done = False
    seen_done = False
    parts = []
    error = None
    try:
        for data in _sse_data(text):
            if seen_done:
                raise ValueError("unexpected SSE data after [DONE]")
            if data.strip() == "[DONE]":
                done = seen_done = True
                continue
            try:
                payload = json.loads(data)
            except (ValueError, RecursionError) as exc:
                raise ValueError("invalid SSE JSON") from exc
            content, finished = _chunk_text(payload)
            chunks += 1
            parts.append(content)
            done = done or finished
    except ValueError as exc:
        error = str(exc)
    if not chunks and not seen_done and not error:
        error = "no SSE data observed"
    return {
        "chunks": chunks,
        "done": done,
        "seen_done": seen_done,
        "content": "".join(parts),
        "error": error,
    }


def classify_health(payload):
    """Classify a /health response payload as ok/degraded/unknown."""
    if not isinstance(payload, dict) or "status" not in payload:
        return "unknown"
    status = payload.get("status")
    if status == "ok":
        return "ok"
    if status == "degraded":
        return "degraded"
    return "unknown"


def degraded_health_payload():
    """Return the canonical degraded /health payload the proxy emits."""
    return {"status": "degraded", "backend": "down"}


def model_ids(payload):
    """Return the non-empty model ids from an OpenAI /v1/models payload."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return []
    return [
        item["id"] for item in payload["data"]
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and item["id"].strip()
    ]


def resolve_active_model_id(backend_models, public_models):
    """Resolve the active alias from the backend's authoritative model list.

    llama.cpp serves one loaded model. Splash additionally advertises the
    served alias as an entry carrying a ``root`` field pointing at the loaded
    upstream id; those entries are aliases, not separate active models.
    Refuse to guess when the backend does not resolve to exactly one model,
    and require that id to be present in the public registry.
    Returns ``(model_id, error)``.
    """
    data = backend_models.get("data") if isinstance(backend_models, dict) else None
    entries = [
        item
        for item in (data if isinstance(data, list) else [])
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and item["id"].strip()
    ]
    active_ids = [item["id"] for item in entries if not item.get("root")]
    if len(active_ids) != 1:
        return None, (
            "backend /v1/models must report exactly one active model "
            f"(got {active_ids})"
        )
    active_id = active_ids[0]
    public_ids = set(model_ids(public_models))
    # The proxy may rewrite the public id to a stable client id; the backend
    # model is then advertised through the explicit backend_model field.
    public_data = public_models.get("data") if isinstance(public_models, dict) else None
    if isinstance(public_data, list):
        for item in public_data:
            if not isinstance(item, dict):
                continue
            candidates = [item.get("backend_model")]
            meta = item.get("meta")
            if isinstance(meta, dict):
                candidates.append(meta.get("backend_model"))
            for value in candidates:
                if isinstance(value, str) and value.strip():
                    public_ids.add(value)
    if active_id not in public_ids:
        return None, (
            f"active backend model '{active_id}' is not advertised by "
            "the public /v1/models registry"
        )
    return active_id, None


def catalog_health_ok(status, payload):
    """Health signal for backends without a /health endpoint.

    Ollama (and other OpenAI-only engines) expose their models through
    /v1/models instead; a non-empty catalog is their health signal — the same
    rule the proxy /health fallback, status.py and the adapter contract use.
    """
    return (
        status == 200
        and isinstance(payload, dict)
        and bool(payload.get("data"))
    )


def is_backend_up(host, port):
    """Return True if a TCP connection to host:port succeeds quickly."""
    try:
        socket.create_connection((host, port), timeout=0.5)
        return True
    except OSError:
        return False


def wait_port(host, port, up=True, timeout=None):
    """Wait until host:port is open (up=True) or closed (up=False)."""
    timeout = timeout if timeout is not None else DEFAULT_TIMEOUT
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_backend_up(host, port) == up:
            return True
        time.sleep(0.5)
    return is_backend_up(host, port) == up


def http_get(url, timeout=10):
    """GET url; return (status_code, headers, body_bytes)."""
    request = url if isinstance(url, urllib.request.Request) else urllib.request.Request(url)
    if API_KEY and request.full_url.startswith(API_BASE):
        request.add_header("Authorization", f"Bearer {API_KEY}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()
    except urllib.error.URLError:
        return None, {}, b""


def http_get_json(url, timeout=10):
    """GET url and decode JSON; return (status_code, dict|None)."""
    status, _, body = http_get(url, timeout=timeout)
    if status is None:
        return None, None
    try:
        return status, json.loads(body)
    except json.JSONDecodeError:
        return status, None


def http_post_json(url, payload, timeout=60):
    """POST a JSON payload; return (status_code, dict|None)."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"},
        method="POST",
    )
    status, _, body = http_get(req, timeout=timeout)
    if status is None:
        return None, None
    try:
        return status, json.loads(body)
    except (ValueError, RecursionError):
        return status, None


def http_post_stream(url, payload, timeout=120):
    """POST a JSON payload over a single streaming connection.

    Returns (status_code, headers, sse_text) read from exactly ONE connection so
    the status, headers and streamed body are observed together. The caller
    validates Content-Type and [DONE]; this function only reports the raw result.
    """
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"},
        method="POST",
    )
    if API_KEY and req.full_url.startswith(API_BASE):
        req.add_header("Authorization", f"Bearer {API_KEY}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            headers = dict(resp.headers)
            text = resp.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        return status, headers, ""
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), ""
    except urllib.error.URLError:
        return None, {}, ""
    return status, headers, text


def sse_stream_status(status, headers, text):
    """Validate a single SSE streaming response.

    Returns "ok" when the response is a single HTTP 200 over a
    text/event-stream connection that emitted non-blank assistant text and was
    terminated with ``data: [DONE]``. Otherwise returns a human-readable reason
    so the caller can fail the smoke test.
    """
    if status != 200:
        return f"unexpected status {status} (expected 200)"
    content_type = next(
        (v for k, v in headers.items() if k.lower() == "content-type"), ""
    )
    if content_type.partition(";")[0].strip().lower() != "text/event-stream":
        return "expected text/event-stream content-type"
    parsed = parse_sse(text)
    if parsed.get("error"):
        return parsed["error"]
    if not parsed["chunks"]:
        return "no valid SSE chunks"
    if not parsed["seen_done"]:
        return "stream did not terminate with data: [DONE]"
    if not parsed["content"].strip():
        return "stream returned no assistant text"
    return "ok"


# --- E2E flows ------------------------------------------------------------


def _wait_backend_ready():
    """Wait until the backend is ready. Return True/False.

    Ready means a healthy /health (llama.cpp) or, for engines without that
    endpoint such as Ollama, a non-empty /v1/models catalog.
    """
    deadline = time.monotonic() + DEFAULT_TIMEOUT
    while time.monotonic() < deadline:
        status, payload = http_get_json(
            f"{BACKEND_BASE}/health", timeout=5
        )
        if status == 200 and classify_health(payload) == "ok":
            return True
        cat_status, cat_payload = http_get_json(
            f"{BACKEND_BASE}/v1/models", timeout=5
        )
        if catalog_health_ok(cat_status, cat_payload):
            return True
        time.sleep(0.5)
    return False


def run_happy_path(vision=False):
    """Verify backend+API health, /v1/models and chat (JSON + SSE [+ image])."""
    failures = []

    print(f"Checking public API health ({API_PORT}/health)...")
    api_status, api_health = http_get_json(f"{API_BASE}/health")
    if api_status != 200 or classify_health(api_health) != "ok":
        failures.append(f"API /health not ok (status={api_status})")
        print("  FAIL:", failures[-1])
    else:
        print("  API /health ok")

    print(f"Waiting for backend to be ready ({BACKEND_PORT}/health)...")
    if not _wait_backend_ready():
        print(
            "  FAIL: backend never became ready. Start it with "
            "`make up` (or `make server`) before running the smoke test."
        )
        return 1

    print("Checking /v1/models...")
    models_status, models = http_get_json(f"{V1}/models")
    if models_status != 200 or not (isinstance(models, dict) and models.get("data")):
        failures.append("/v1/models did not return a model list")
        print("  FAIL:", failures[-1])
    else:
        print(f"  {len(models['data'])} model(s) available")

    print("Resolving the active model from backend /v1/models...")
    backend_models_status, backend_models = http_get_json(
        f"{BACKEND_BASE}/v1/models"
    )
    model_id = None
    if backend_models_status != 200:
        failures.append(
            "backend /v1/models did not return HTTP 200 "
            f"(status={backend_models_status})"
        )
        print("  FAIL:", failures[-1])
    else:
        model_id, model_error = resolve_active_model_id(backend_models, models)
        if model_error:
            failures.append(model_error)
            print("  FAIL:", failures[-1])
        else:
            print(f"  active model: {model_id}")

    if model_id:
        print(f"Sending non-streaming chat (model={model_id})...")
        status, body = http_post_json(
            f"{V1}/chat/completions", build_chat_body(model_id)
        )
        result = json_chat_status(status, body)
        if result == "ok":
            print("  chat (JSON) ok")
        else:
            failures.append(f"non-streaming chat failed: {result}")
            print("  FAIL:", failures[-1])

        print("Sending streaming chat (SSE)...")
        stream_status, stream_headers, stream_text = http_post_stream(
            f"{V1}/chat/completions",
            {**build_chat_body(model_id), "stream": True},
        )
        sse_result = sse_stream_status(
            stream_status, stream_headers, stream_text
        )
        if sse_result == "ok":
            print("  chat (SSE) ok: one connection, text/event-stream")
        else:
            failures.append(f"SSE chat failed: {sse_result}")
            print("  FAIL:", failures[-1])

        if vision:
            print("Sending vision chat (1x1 image)...")
            status, body = http_post_json(
                f"{V1}/chat/completions", build_vision_body(model_id)
            )
            result = json_chat_status(status, body)
            if result == "ok":
                print("  chat (vision) ok")
            else:
                failures.append(f"vision chat failed: {result}")
                print("  FAIL:", failures[-1])
    elif not any("active model" in failure for failure in failures):
        failures.append("no active model id available for chat")

    if failures:
        print("\nSMOKE FAILED")
        return 1
    print("\nSMOKE PASSED")
    return 0


def _stop_backend():
    """Stop the inference backend listener (llama.cpp or Splash) and wait."""
    proj = ROOT_DIR
    stop_script = os.path.join(proj, "scripts", "stop-server.sh")
    if os.path.exists(stop_script):
        try:
            subprocess.run(
                ["bash", stop_script], check=False,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass
    wait_port("127.0.0.1", BACKEND_PORT, up=False, timeout=DEFAULT_TIMEOUT)


def _read_server_env():
    """Parse logs/server.env (written by start-server.sh) into a dict.

    Contains the resolved MODEL_NAME, MODEL_ALIAS, LLAMA_HOST and LLAMA_PORT so
    the exact active model can be restored. Returns {} when absent/unreadable.
    """
    path = os.path.join(ROOT_DIR, "logs", "server.env")
    result = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if "=" in line:
                    key, value = line.split("=", 1)
                    result[key.strip()] = value.strip()
    except OSError:
        return {}
    return result


def _backend_pid():
    """Return the PID currently listening on BACKEND_PORT, or None."""
    try:
        out = subprocess.check_output(
            ["lsof", "-nP", f"-iTCP:{BACKEND_PORT}", "-sTCP:LISTEN", "-t"],
            stderr=subprocess.DEVNULL,
        )
        tokens = out.strip().decode().split()
        return int(tokens[0]) if tokens else None
    except (subprocess.CalledProcessError, OSError, ValueError):
        return None


def capture_backend_state():
    """Snapshot the running backend so it can be restored exactly.

    Returns a dict with the live listener flag, the captured PID, the resolved
    model key/alias, host/port and whether restart was explicitly skipped.
    """
    env = _read_server_env()
    up = is_backend_up("127.0.0.1", BACKEND_PORT)
    port = env.get("LLAMA_PORT", str(BACKEND_PORT))
    try:
        port = int(port)
    except ValueError:
        port = BACKEND_PORT
    if not 0 < port < 65536:
        port = BACKEND_PORT
    return {
        "up": up,
        "was_up": up,
        "pid": _backend_pid(),
        "backend": env.get("BACKEND", "llama.cpp"),
        "model_name": env.get("MODEL_NAME"),
        "model_alias": env.get("MODEL_ALIAS"),
        "host": env.get("LLAMA_HOST", "127.0.0.1"),
        "port": port,
        "skip_restart": SKIP_RESTART,
        "splash_model": env.get("SPLASH_MODEL"),
        "splash_served_names": env.get("SPLASH_SERVED_MODEL_NAMES")
        or env.get("MODEL_ALIAS"),
        "splash_context_size": env.get("LLAMA_CTX_SIZE"),
        "splash_context_profile": env.get("CONTEXT_PROFILE"),
        "splash_expert_memory": env.get("SPLASH_EXPERT_MEMORY"),
        "splash_language_only": env.get("SPLASH_LANGUAGE_ONLY"),
        "splash_max_memory": env.get("SPLASH_MAX_MEMORY"),
        "splash_max_concurrent_requests": env.get(
            "SPLASH_MAX_CONCURRENT_REQUESTS"
        ),
        "splash_kv_format": env.get("SPLASH_KV_FORMAT"),
    }


def _wait_backend_healthy(timeout=None):
    """Wait until backend /health reports ok (not merely an open port)."""
    deadline = time.monotonic() + (
        timeout if timeout is not None else DEFAULT_TIMEOUT
    )
    while time.monotonic() < deadline:
        status, payload = http_get_json(
            f"{BACKEND_BASE}/health", timeout=5
        )
        if status == 200 and classify_health(payload) == "ok":
            return True
        time.sleep(0.5)
    return False


def _restart_backend_named(model_name):
    """Restart the backend with a specific MODEL_NAME; return its exit code."""
    start_script = os.path.join(ROOT_DIR, "scripts", "start-server-bg.sh")
    if not os.path.exists(start_script):
        print("Could not locate start-server-bg.sh; cannot restart backend.")
        return 127
    env = dict(os.environ)
    env["MODEL_NAME"] = model_name
    try:
        proc = subprocess.run(
            ["bash", start_script], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError:
        return 127
    return proc.returncode


def _restart_splash_backend(state):
    """Restart Splash with the captured serve parameters; return exit code."""
    splash_model = state.get("splash_model")
    script = os.path.join(ROOT_DIR, "scripts", "start-splash-bg.sh")
    if not splash_model:
        print("Captured state has no SPLASH_MODEL; cannot restore Splash.")
        return 1
    if not os.path.exists(script):
        print("Could not locate start-splash-bg.sh; cannot restore Splash.")
        return 127
    env = dict(os.environ)
    env["SPLASH_MODEL"] = splash_model
    env["SPLASH_SERVED_MODEL_NAMES"] = (
        state.get("splash_served_names") or state.get("model_alias") or ""
    )
    if state.get("splash_context_size"):
        env["SPLASH_CONTEXT_SIZE"] = str(state["splash_context_size"])
    if state.get("splash_context_profile"):
        env["SPLASH_CONTEXT_PROFILE"] = str(state["splash_context_profile"])
    env["SPLASH_EXPERT_MEMORY"] = str(state.get("splash_expert_memory") or "")
    env["SPLASH_LANGUAGE_ONLY"] = str(state.get("splash_language_only") or "0")
    env["SPLASH_MAX_MEMORY"] = str(state.get("splash_max_memory") or "")
    env["SPLASH_MAX_CONCURRENT_REQUESTS"] = str(
        state.get("splash_max_concurrent_requests") or ""
    )
    env["SPLASH_KV_FORMAT"] = str(state.get("splash_kv_format") or "")
    try:
        proc = subprocess.run(
            ["bash", script], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError:
        return 127
    return proc.returncode


def _restart_captured_backend(state):
    """Restart whichever backend kind the captured state describes."""
    if state.get("backend") == "splash":
        return _restart_splash_backend(state)
    return _restart_backend_named(state.get("model_name"))


def restore_backend(state, restart_fn, wait_ready_fn, timeout=None,
                    logger=print):
    """Restore the backend to exactly the captured state.

    ``restart_fn(model_name)`` returns an int exit code (0 == success);
    ``wait_ready_fn()`` returns bool healthy. This function never raises for
    restart/wait failures — it reports them via ``(ok, reason)``.

    Rules:
      * SMOKE_SKIP_RESTART leaves the backend stopped (explicit request) with a
        clear warning.
      * A backend that was already down is left down — never started implicitly.
      * Otherwise the captured ``model_name`` is restored exactly; guessing
        server.active_model is refused when it is unknown.
    """
    if state.get("skip_restart"):
        logger(
            "WARNING: SMOKE_SKIP_RESTART set — leaving the backend stopped "
            "(this was requested explicitly)."
        )
        return True, None
    if not state.get("up"):
        logger("Backend was not running before the smoke test; leaving it down.")
        return True, None
    model_name = state.get("model_name")
    if not model_name:
        return False, (
            "could not determine the active model from logs/server.env; "
            "refusing to guess server.active_model"
        )
    exit_code = restart_fn(model_name)
    if exit_code != 0:
        return False, f"restart exited with code {exit_code}"
    if not wait_ready_fn(timeout):
        return False, "backend did not become healthy after restart"
    return True, None


def run_degraded():
    """Stop the backend, assert clean degradation, then restore exactly.

    The pre-stop backend state is captured first. A ``finally`` block always
    handles restoration of the captured model. ``SMOKE PASSED`` is printed only
    when the degradation assertions pass and the backend is either healthy
    again or was explicitly left down with ``SMOKE_SKIP_RESTART``. A backend
    that was already down is never started implicitly.
    """
    state = capture_backend_state()
    print(
        "Backend snapshot: up=%s model=%s alias=%s host=%s port=%s pid=%s"
        % (
            state.get("up"), state.get("model_name"),
            state.get("model_alias"), state.get("host"),
            state.get("port"), state.get("pid"),
        )
    )

    if not state["up"] and not state["skip_restart"]:
        print(
            "FAIL: backend must be running to test degradation. "
            "Start it with `make up` first."
        )
        return 1

    # Decide the model identifier before we take anything down. A missing key
    # means neither an exact restore nor a safe degraded request is possible, so
    # refuse to guess -- never fall back to a specific model such as Ornith.
    request_model = state.get("model_name")
    if not request_model:
        print(
            "FAIL: could not determine the active model from "
            "logs/server.env; refusing to guess server.active_model."
        )
        return 1

    degraded_ok = False
    caught = None
    restored_ok = False
    restore_reason = None
    try:
        print("Stopping backend to simulate a llama.cpp failure...")
        _stop_backend()
        if is_backend_up("127.0.0.1", BACKEND_PORT):
            print("FAIL: backend still listening after stop.")
        else:
            print("  backend stopped")
            print("Checking API /health reports degraded...")
            status, health = http_get_json(f"{API_BASE}/health", timeout=10)
            if status != 200 or classify_health(health) != "degraded":
                print(
                    f"FAIL: API /health is not degraded "
                    f"(status={status}, payload={health})"
                )
            else:
                print("  API /health degraded as expected")
                print("Checking degraded /chat returns HTTP 502...")
                chat_status, _ = http_post_json(
                    f"{V1}/chat/completions",
                    build_chat_body(request_model),
                )
                if chat_status != 502:
                    print(
                        f"FAIL: /chat returned status={chat_status} "
                        f"(expected 502)"
                    )
                else:
                    print("  /chat returned 502 as expected")
                    degraded_ok = True
    except Exception as exc:  # noqa: BLE001 - restore then re-raise
        caught = exc
    finally:
        restored_ok, restore_reason = restore_backend(
            state, lambda _name: _restart_captured_backend(state),
            _wait_backend_healthy,
        )

    # Classify the restore outcome before deciding anything, so a restore
    # failure that follows a failing assertion is never hidden by an early
    # return from the try block.
    if not restored_ok:
        restore_status = "restore_failed"
    elif state.get("skip_restart") or not state.get("up"):
        restore_status = "intentionally_left_down"
    else:
        restore_status = "restored"

    # A finally block that returns would swallow this exception; re-raise so a
    # backend that blows up mid-smoke is never reported as a pass.
    if caught is not None:
        if not restored_ok:
            print(f"ERROR during restore: {restore_reason}")
        raise caught

    # Single decision point after the backend has reached its final state.
    if not degraded_ok:
        if restore_status == "restore_failed":
            print(
                f"FAIL: degradation assertion did not hold and backend could "
                f"not be restored: {restore_reason}."
            )
        else:
            where = (
                "left down as requested"
                if restore_status == "intentionally_left_down"
                else "restored"
            )
            print(
                f"FAIL: degradation assertion did not hold "
                f"(backend {where})."
            )
        return 1

    if restore_status == "restore_failed":
        print(f"FAIL: backend could not be restored: {restore_reason}.")
        return 1
    if restore_status == "intentionally_left_down":
        print(
            "\nSMOKE PASSED (degradation handled, "
            "backend intentionally left down)."
        )
        return 0
    print("\nSMOKE PASSED (degradation handled, backend restored).")
    return 0


def main(argv=None):
    global DEFAULT_TIMEOUT
    parser = argparse.ArgumentParser(description="LLM LAN Server E2E smoke tests")
    parser.add_argument(
        "--degraded",
        action="store_true",
        help="stop the backend and verify the API degrades cleanly",
    )
    parser.add_argument(
        "--vision",
        action="store_true",
        help="also send a 1x1 image to the active model and require a "
        "non-empty answer (only meaningful for vision models with mmproj)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help=f"seconds to wait for services (env SMOKE_TIMEOUT, default "
        f"{DEFAULT_TIMEOUT})",
    )
    args = parser.parse_args(argv)
    DEFAULT_TIMEOUT = args.timeout

    if args.degraded:
        return run_degraded()
    return run_happy_path(vision=args.vision)


if __name__ == "__main__":
    sys.exit(main())
