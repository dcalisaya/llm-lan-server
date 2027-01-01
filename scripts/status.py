#!/usr/bin/env python3
"""Print services, runtime model, ports and public client configuration."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.server.adapters import get_adapter
from src.server.engine import resolve_engine
from src.server.files import usable_file
from src.server.config import api_key as resolve_api_key

LOGS = ROOT / "logs"


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key] = value
    return values


def http_json(url: str, api_key: str = "") -> dict | None:
    try:
        request = Request(url)
        if api_key:
            request.add_header("Authorization", f"Bearer {api_key}")
        with urlopen(request, timeout=2) as response:
            return json.loads(response.read())
    except HTTPError as exc:
        if exc.code == 401:
            return {"__http_status__": 401}
        return None
    except (OSError, URLError, ValueError):
        return None


def model_available(root: Path, model: dict) -> bool:
    assets = [
        model.get("path"),
        model.get("mmproj"),
        model.get("draft_model"),
        model.get("ple_file"),
    ]
    local_assets = any(usable_file(root / asset) for asset in assets if asset)
    local_assets = local_assets and all(
        not asset or usable_file(root / asset) for asset in assets
    )
    splash_available = bool(model.get("splash_model") and shutil.which("splash"))
    return local_assets or splash_available


def llama_version(binary: str | None = None) -> str:
    """Return the version banner of the resolved engine, or a status string.

    The binary defaults to the shared ADR-001 D1 resolver result so status
    never duplicates engine-discovery rules.
    """
    if binary is None:
        binary = resolve_engine().get("path")
    if not binary:
        return "not installed"
    try:
        result = subprocess.run(
            [str(binary), "--version"], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    output = (result.stdout or result.stderr).strip().splitlines()
    if result.returncode != 0 or not output:
        return "unavailable"
    # llama.cpp v0.5.0 logs an init line before the version banner.
    return next((line for line in output if line.startswith("version:")), output[0])


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from src.server.config import get_server_config, list_models

    server_cfg = get_server_config()
    state = read_env_file(LOGS / "server.env")
    env = read_env_file(ROOT / ".env")
    backend_host = state.get("LLAMA_HOST", str(server_cfg.get("host", "127.0.0.1")))
    backend_port = state.get("LLAMA_PORT", str(server_cfg.get("port", 8080)))
    api_host = os.getenv("API_HOST") or env.get("API_HOST", "127.0.0.1")
    api_port = os.getenv("API_PORT") or env.get(
        "API_PORT", str(server_cfg.get("api_port", 8082))
    )
    api_key = resolve_api_key(env)

    backend_url = f"http://{backend_host}:{backend_port}"
    public_url = f"http://{api_host}:{api_port}/v1"
    api_health = http_json(f"http://{api_host}:{api_port}/health", api_key)
    runtime = http_json(f"http://{api_host}:{api_port}/runtime", api_key)
    runtime_auth_error = (runtime or {}).get("__http_status__") == 401
    models = list_models()
    # Prefer the live answer from the proxy /runtime (authoritative about what
    # the backend actually is), then the launcher-recorded state.
    backend_kind = "unknown" if runtime_auth_error else (
        (runtime or {}).get("backend") or state.get("BACKEND") or "llama.cpp"
    )
    backend_health = http_json(f"{backend_url}/health")
    if backend_health is None and backend_kind == "ollama":
        # Ollama has no /health: its daemon answers /api/version (the
        # adapter health rule for Ollama).
        version = http_json(f"{backend_url}/api/version")
        backend_health = (
            {"status": "ok"}
            if isinstance(version, dict)
            and get_adapter("ollama").parse_health(200, version)
            else None
        )
    elif backend_health is None and backend_kind in ("splash", "mirai"):
        # Splash and mirai may expose the loaded model through the OpenAI
        # catalog instead of llama.cpp's /health endpoint. The adapter
        # contract defines that health rule: HTTP 200 plus a non-empty
        # catalog (never invented, never guessed).
        catalog = http_json(f"{backend_url}/v1/models")
        backend_health = (
            {"status": "ok"}
            if catalog is not None
            and get_adapter(backend_kind).parse_health(200, catalog)
            else None
        )

    selected = "unavailable: API authentication failed (HTTP 401)" if runtime_auth_error else (
        (runtime or {}).get("model")
        or state.get("MODEL_NAME")
        or server_cfg.get("active_model", "unknown")
    )
    backend_version = "unavailable (API authentication failed)" if runtime_auth_error else (
        f"Splash {state.get('SPLASH_VERSION', 'unknown')}"
        if backend_kind == "splash"
        else f"mirai {state.get('MIRAI_VERSION', 'unknown')}"
        if backend_kind == "mirai"
        else (runtime or {}).get("build_info") or state.get("LLAMA_VERSION") or "unknown"
    )
    print(f"Backend:    {'RUNNING' if backend_health else 'DOWN'} ({backend_host}:{backend_port})")
    print(f"API proxy:  {'RUNNING' if api_health else 'DOWN'} ({api_host}:{api_port})")
    if not runtime_auth_error and backend_kind == "llama.cpp" and backend_version == "unknown":
        backend_version = llama_version()
    if runtime_auth_error:
        print("Runtime:    unavailable (API returned HTTP 401; check LLM_LAN_API_KEY)")
    else:
        print(f"Runtime:    {backend_kind} ({backend_version})")
    # Engine resolution is reported independently of the proxy: the found
    # binary, its source and the reason (or the concrete next step when no
    # engine exists), per ADR-001 D1.
    engine = resolve_engine(active_model=state.get("MODEL_NAME") or None)
    if engine["path"]:
        print(f"Engine:     {engine['source']}: {engine['path']}")
    else:
        print(f"Engine:     {engine['reason']}")
    print(f"Model:      {selected}")
    print(f"API URL:    {public_url}")
    print(f"Models:     {len(models)} configured")
    for name, model in models.items():
        state_label = "available" if model_available(ROOT, model) else "missing"
        print(f"  {name}: {state_label}")
    return 1 if runtime_auth_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
