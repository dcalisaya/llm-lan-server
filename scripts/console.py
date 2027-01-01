#!/usr/bin/env python3
"""Interactive operations console for LLM LAN Server."""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.server.files import usable_file
from src.server.config import api_key as resolve_api_key, public_model_id
from src.server.engine import resolve_engine

CONFIG = ROOT / "config"
LOGS = ROOT / "logs"
VERSION_FILE = ROOT / "CONSOLE_VERSION"
CONSOLE_VERSION = VERSION_FILE.read_text().strip() if VERSION_FILE.exists() else "dev"


def load_yaml(name: str) -> dict:
    with (CONFIG / name).open() as handle:
        return yaml.safe_load(handle) or {}


def configured_models(runtime: str = "llama.cpp") -> list[tuple[str, dict, bool]]:
    models = load_yaml("models.yaml").get("models", {})
    splash_ready = shutil.which("splash") is not None
    mirai_ready = shutil.which("mirai") is not None

    def available(name: str, cfg: dict) -> bool:
        if runtime == "splash":
            if not cfg.get("splash_model") or not splash_ready:
                return False
            draft = cfg.get("splash_local_draft")
            if not draft:
                return True
            draft_dir = ROOT / draft
            return (
                usable_file(ROOT / cfg["path"])
                and (not cfg.get("ple_file") or usable_file(ROOT / cfg["ple_file"]))
                and (not cfg.get("mmproj") or usable_file(ROOT / cfg["mmproj"]))
                and usable_file(draft_dir / "config.json")
                and usable_file(draft_dir / "model.safetensors")
            )
        if runtime == "mirai":
            model_dir = ROOT / str(cfg.get("mirai_model", ""))
            return (
                mirai_ready
                and bool(cfg.get("mirai_model"))
                and usable_file(model_dir / "model.safetensors")
                and usable_file(model_dir / "config.json")
            )
        return (
            usable_file(ROOT / cfg["path"])
            and (not cfg.get("mmproj") or usable_file(ROOT / cfg["mmproj"]))
            and (not cfg.get("ple_file") or usable_file(ROOT / cfg["ple_file"]))
            # A speculative draft is part of the model's runtime bundle.
            and (not cfg.get("draft_model") or usable_file(ROOT / cfg["draft_model"]))
        )

    return [
        (name, cfg, available(name, cfg))
        for name, cfg in models.items()
        if cfg.get("runtime") != "remote"
        and (
            (runtime == "mirai" and cfg.get("mirai_model"))
            or (
                runtime != "mirai"
                and (
                    runtime == "splash"
                    or (
                        cfg.get("runtime") not in ("mirai", "splash")
                        and cfg.get("llama_cpp", True)
                    )
                )
                and (runtime != "splash" or cfg.get("splash_model"))
            )
        )
    ]


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value
    return values


def pid_running(name: str) -> tuple[bool, str]:
    path = LOGS / f"{name}.pid"
    if not path.exists():
        return False, "-"
    pid = path.read_text().strip()
    try:
        os.kill(int(pid), 0)
        return True, pid
    except (OSError, ValueError):
        return False, f"{pid} (stale)"


def http_json(
    url: str, api_key: str | None = None, timeout: float = 2
) -> dict | None:
    try:
        request = Request(url)
        if api_key:
            request.add_header("Authorization", f"Bearer {api_key}")
        with urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
            return payload if isinstance(payload, dict) else None
    except (OSError, URLError, ValueError):
        return None


def probe_backend(
    host: str, port: int, timeout: float = 2
) -> tuple[dict | None, dict | None]:
    base = f"http://{host}:{port}"
    health = http_json(f"{base}/health", timeout=timeout)
    if health is not None:
        return health, None
    catalog = http_json(f"{base}/v1/models", timeout=timeout)
    if catalog and catalog.get("data"):
        return {"status": "catalog available"}, catalog
    return None, None


def public_api_address() -> tuple[str, str]:
    server = load_yaml("server.yaml").get("server", {})
    env = read_env_file(ROOT / ".env")
    host = os.getenv("API_HOST") or env.get("API_HOST", "127.0.0.1")
    port = os.getenv("API_PORT") or env.get("API_PORT", str(server.get("api_port", 8082)))
    return host, port


def print_status() -> None:
    state = read_env_file(LOGS / "server.env")
    env = read_env_file(ROOT / ".env")
    backend_host, backend_port = configured_backend_address(state)
    api_host, api_port = public_api_address()
    api_model_id = public_model_id(
        api_host, os.getenv("API_MODEL_ID") or env.get("API_MODEL_ID", "")
    )
    server_up, server_pid = pid_running("server")
    api_up, api_pid = pid_running("api")
    backend_health, backend_catalog = probe_backend(backend_host, backend_port)
    health = http_json(f"http://{api_host}:{api_port}/health")
    api_key = resolve_api_key(env)
    runtime = http_json(f"http://{api_host}:{api_port}/runtime", api_key=api_key or None)
    server_up = server_up or backend_health is not None
    api_up = api_up or health is not None

    print(f"\nLLM LAN Server Console v{CONSOLE_VERSION} — status")
    print("─" * 64)
    backend = state.get("BACKEND") or (backend_health or {}).get("service", "backend")
    backend_pid = server_pid
    print(f"{backend:<10}: {'RUNNING' if server_up else 'STOPPED':8} PID {backend_pid}")
    print(f"API proxy: {'RUNNING' if api_up else 'STOPPED':8} PID {api_pid}")
    if not server_up:
        version = "not running"
    elif backend == "splash":
        version = f"Splash {state.get('SPLASH_VERSION', 'unknown')}"
    elif backend == "mirai":
        version = f"mirai {state.get('MIRAI_VERSION', 'unknown')}"
    else:
        version = (
            runtime.get("build_info")
            if runtime and runtime.get("build_info")
            else state.get("LLAMA_VERSION", "unknown")
        )
    if server_up and not state.get("MODEL_NAME") and not runtime and backend_catalog is None:
        backend_catalog = http_json(f"http://{backend_host}:{backend_port}/v1/models")
    catalog_models = (backend_catalog or {}).get("data", [])
    catalog_model = next(
        (item for item in catalog_models
         if isinstance(item, dict) and item.get("id") and not item.get("root")),
        {},
    )
    model = (
        runtime.get("model")
        if runtime and runtime.get("model")
        else catalog_model.get("id") or state.get("MODEL_NAME", "unknown")
    ) if server_up else "not running"
    model_alias = state.get("MODEL_ALIAS", model if server_up else "-") if server_up else "-"
    runtime_context = (runtime or {}).get("context") or catalog_model.get("context_length")
    context = runtime_context or state.get("LLAMA_CTX_SIZE", "unknown")
    context_source = "runtime" if runtime_context else "startup state"
    print(f"Version   : {version}")
    print(f"Model     : {model} ({model_alias})")
    print(f"Context   : {context} ({context_source}; "
          f"profile={state.get('CONTEXT_PROFILE', 'model default')})")
    print(f"Backend   : http://{backend_host}:{backend_port}/v1")
    print(f"Public API: http://{api_host}:{api_port}/v1")
    if api_model_id:
        print(f"API model : {api_model_id}")
    print(f"Backend OK: {backend_health or 'unreachable'}")
    print(f"Health    : {health or 'unreachable'}")
    print(f"Client    : Pi -> http://{api_host}:{api_port}/v1")
    print(f"CLI       : curl http://{api_host}:{api_port}/v1/models")


def show_models(runtime: str = "llama.cpp") -> list[tuple[str, dict, bool]]:
    entries = configured_models(runtime)
    active_model = load_yaml("server.yaml").get("server", {}).get("active_model")
    print(f"\nConfigured models ({runtime})")
    print("─" * 64)
    for index, (name, cfg, available) in enumerate(entries, 1):
        state = "available" if available else "missing"
        if runtime == "splash":
            suffix = f" splash={cfg.get('splash_model')}"
        elif runtime == "mirai":
            suffix = f" mirai={cfg.get('mirai_model')}"
        else:
            suffix = ""
        marker = " (startup default)" if name == active_model else ""
        modality = "vision" if cfg.get("vision") or cfg.get("mmproj") else "text-only"
        print(
            f"{index}. {name:<24} alias={cfg.get('alias', name):<14} "
            f"[{state}; {modality}]{marker}{suffix}"
        )
    return entries


def configured_runtimes() -> list[str]:
    models = load_yaml("models.yaml").get("models", {})
    runtimes = []
    for cfg in models.values():
        runtime = cfg.get("runtime")
        if runtime == "remote":
            continue
        if runtime in ("mirai", "splash"):
            model_runtimes = [runtime]
        else:
            model_runtimes = ["llama.cpp"] if cfg.get("llama_cpp", True) else []
        if cfg.get("splash_model") and runtime not in ("mirai", "splash"):
            model_runtimes.append("splash")
        for runtime in model_runtimes:
            if runtime not in runtimes:
                runtimes.append(runtime)
    return runtimes


def list_models() -> None:
    runtimes = configured_runtimes()
    if not runtimes:
        print("No local inference models configured.")
    for runtime in runtimes:
        show_models(runtime)


def choose_runtime() -> str | None:
    runtimes = configured_runtimes()
    if len(runtimes) == 1:
        return runtimes[0]
    labels = {
        "llama.cpp": "llama.cpp (LLM LAN Server backend)",
        "splash": "Splash (through LLM LAN Server API)",
        "mirai": "mirai/uzu (through LLM LAN Server API)",
    }
    print("\nInference runtime")
    for index, runtime in enumerate(runtimes, 1):
        print(f"{index}. {labels.get(runtime, runtime)}")
    raw = input("Select runtime (Enter to cancel): ").strip()
    try:
        return runtimes[int(raw) - 1]
    except (ValueError, IndexError):
        return None


def choose_model(runtime: str = "llama.cpp") -> str | None:
    entries = show_models(runtime)
    active_model = load_yaml("server.yaml").get("server", {}).get("active_model")
    active_available = any(
        name == active_model and available for name, _, available in entries
    )
    default_hint = str(active_model) if active_available else "cancel"
    raw = input(f"Select model number (Enter = {default_hint}): ").strip()
    if not raw:
        return str(active_model) if active_available else None
    try:
        name, _, available = entries[int(raw) - 1]
    except (ValueError, IndexError):
        print("Invalid selection.")
        return None
    if not available:
        message = (
            "Splash is not installed or is not on PATH."
            if runtime == "splash"
            else "mirai is not installed or the model directory is incomplete."
            if runtime == "mirai"
            else f"Model '{name}' is configured but its GGUF file is missing."
        )
        print(message)
        return None
    return name


def choose_guided_model() -> tuple[str, str] | None:
    """Pick a model and its runtime in a single menu."""
    if not (CONFIG / "models.yaml").is_file():
        print("Ejecuta make setup-local para crear el registro de modelos.")
        return None

    entries = []
    for runtime in configured_runtimes():
        for name, cfg, available in configured_models(runtime):
            if runtime == "llama.cpp" and available:
                available = bool(model_engine(name, cfg)["path"])
            if runtime == "mirai" and available:
                available = usable_file(ROOT / cfg["mirai_model"] / "encoding.json")
            if available:
                entries.append((runtime, name, cfg))

    if not entries:
        print("No hay modelos listos. Revisa el motor y los archivos del modelo "
              "con make models. Para compilar llama.cpp, ejecuta bash scripts/setup.sh --build. "
              "mirai requiere encoding.json en el directorio local del modelo.")
        return None

    active = load_yaml("server.yaml").get("server", {}).get("active_model")
    default = next((i for i, (_, name, _) in enumerate(entries) if name == active), 0)
    for index, (runtime, name, cfg) in enumerate(entries, 1):
        suffix = " · puede descargar archivos de Hugging Face" if (
            runtime == "splash" and not cfg.get("splash_local_draft")
        ) else ""
        print(f"{index}. {name} ({runtime}){suffix}")

    try:
        raw = input(f"Elige un modelo [Enter: {default + 1}, 0: salir]: ").strip()
        selected = int(raw) if raw else default + 1
        if not 1 <= selected <= len(entries):
            if selected != 0:
                print("Selección no válida.")
            return None
        runtime, name, cfg = entries[selected - 1]
        if runtime == "splash" and not cfg.get("splash_local_draft"):
            print(f"Splash usará {cfg['splash_model']}. Si faltan archivos, "
                  "puede descargar el modelo, el proyector y el borrador desde Hugging Face.")
            if input("¿Continuar? [s/N]: ").strip().lower() != "s":
                return None
    except (EOFError, ValueError):
        return None
    return runtime, name


def choose_context_profile(
    model_name: str | None = None, runtime: str = "llama.cpp", *, guided: bool = False
) -> str | None:
    server_cfg = load_yaml("server.yaml").get("server", {})
    profiles = server_cfg.get("context_profiles", {})
    model_cfg = load_yaml("models.yaml").get("models", {}).get(model_name, {})
    default = model_cfg.get(
        "splash_context_profile" if runtime == "splash" else "context_profile",
        server_cfg.get("active_context_profile") or next(iter(profiles), None),
    )
    if (
        runtime == "splash"
        and not model_cfg.get("splash_context_profile")
        and "context-64k" in profiles
    ):
        default = "context-64k"
    model_ctx = model_cfg.get(
        "splash_ctx_size" if runtime == "splash" else "ctx_size",
        model_cfg.get("ctx_size"),
    )
    if model_ctx is not None:
        compatible = [
            name for name, size in profiles.items() if int(size) <= int(model_ctx)
        ]
        if not compatible:
            print(f"No hay perfiles de hasta {model_ctx} tokens. Revisa config/server.yaml.")
            return None
        if default not in compatible:
            default = max(compatible, key=lambda key: int(profiles[key]))
    if guided:
        return str(default)
    print("\nContext window (separate from reasoning)")
    for index, (name, size) in enumerate(profiles.items(), 1):
        marker = " [default]" if name == default else ""
        print(f"{index}. {name:<14} {int(size) // 1024}K{marker}")
    raw = input(f"Select context profile (Enter = {default}): ").strip()
    if not raw:
        return str(default)
    try:
        return list(profiles)[int(raw) - 1]
    except (ValueError, IndexError):
        print("Invalid context profile.")
        return None


def context_profile_size(profile_name: str) -> int | None:
    """Return the configured size for a named context profile."""
    profiles = load_yaml("server.yaml").get("server", {}).get("context_profiles", {})
    value = profiles.get(profile_name)
    return int(value) if value is not None else None


def choose_expert_memory(model_cfg: dict, *, guided: bool = False) -> str | None:
    """Choose an optional Splash expert-memory preset declared by a model."""
    options = model_cfg.get("splash_expert_memory_options", [])
    if not options:
        return ""
    default = str(model_cfg.get("splash_expert_memory_default", options[0]))
    if guided:
        return str(default)
    print("\nExpert memory (RAM reserved for routed experts)")
    for index, value in enumerate(options, 1):
        marker = " [default]" if str(value) == default else ""
        print(f"{index}. {value}{marker}")
    raw = input(f"Select expert-memory profile (Enter = {default}): ").strip()
    if not raw:
        return default
    try:
        return str(options[int(raw) - 1])
    except (ValueError, IndexError):
        print("Invalid expert-memory profile.")
        return None


def configured_backend_address(state: dict[str, str] | None = None) -> tuple[str, str]:
    """Resolve the backend address using the same .env overrides as launch scripts."""
    server_cfg = load_yaml("server.yaml").get("server", {})
    env = read_env_file(ROOT / ".env")
    state = state or read_env_file(LOGS / "server.env")
    host = state.get("LLAMA_HOST") or os.getenv("LLAMA_HOST") or env.get(
        "LLAMA_HOST", str(server_cfg.get("host", "127.0.0.1"))
    )
    port = state.get("LLAMA_PORT") or os.getenv("LLAMA_PORT") or env.get(
        "LLAMA_PORT", str(server_cfg.get("port", 8080))
    )
    return host, str(port)


def run_make(
    *targets: str,
    model: str | None = None,
    engine_path: Path | None = None,
    context_profile: str | None = None,
    splash_model: str | None = None,
    splash_served_model_names: str | None = None,
    splash_context_size: int | None = None,
    splash_context_profile: str | None = None,
    splash_expert_memory: str | None = None,
    splash_language_only: bool = False,
    splash_max_memory: str | None = None,
    splash_max_concurrent_requests: int | None = None,
    splash_kv_format: str | None = None,
    mirai_model: str | None = None,
    mirai_served_model_name: str | None = None,
) -> int:
    command = ["make", *targets]
    if model:
        command.append(f"MODEL={model}")
    if context_profile:
        command.append(f"CONTEXT_PROFILE={context_profile}")
    if splash_model:
        command.append(f"SPLASH_MODEL={splash_model}")
    if splash_served_model_names:
        command.append(f"SPLASH_SERVED_MODEL_NAMES={splash_served_model_names}")
    if splash_context_size:
        command.append(f"SPLASH_CONTEXT_SIZE={splash_context_size}")
    if splash_context_profile:
        command.append(f"SPLASH_CONTEXT_PROFILE={splash_context_profile}")
    if splash_expert_memory:
        command.append(f"SPLASH_EXPERT_MEMORY={splash_expert_memory}")
    if splash_language_only:
        command.append("SPLASH_LANGUAGE_ONLY=1")
    if splash_max_memory:
        command.append(f"SPLASH_MAX_MEMORY={splash_max_memory}")
    if splash_max_concurrent_requests is not None:
        command.append(
            f"SPLASH_MAX_CONCURRENT_REQUESTS={splash_max_concurrent_requests}"
        )
    if splash_kv_format:
        command.append(f"SPLASH_KV_FORMAT={splash_kv_format}")
    if mirai_model:
        command.append(f"MIRAI_MODEL={mirai_model}")
    if mirai_served_model_name:
        command.append(f"MIRAI_SERVED_MODEL_NAME={mirai_served_model_name}")
    # Keep generated client configuration aligned with this installation's
    # .env overrides (notably API_HOST/API_PORT) without exporting secrets.
    child_env = os.environ.copy()
    for key, value in read_env_file(ROOT / ".env").items():
        child_env.setdefault(key, value)
    if engine_path:
        child_env["LLAMA_CPP_PATH"] = str(engine_path)
    return subprocess.run(command, cwd=ROOT, env=child_env, check=False).returncode


def wait_for_backend(timeout: int = 120) -> bool:
    state = read_env_file(LOGS / "server.env")
    host, port = configured_backend_address(state)
    backend = state.get("BACKEND", "llama.cpp")
    print(f"Waiting for {backend} model readiness on {host}:{port}", flush=True)
    deadline = time.monotonic() + timeout
    next_progress = time.monotonic() + 10
    while time.monotonic() < deadline:
        # A responding service is authoritative even if its PID file is absent
        # or stale (for example, after a manual runtime restart).
        health, _ = probe_backend(host, port, timeout=0.75)
        if health is not None:
            print("Backend ready.")
            return True

        server_up, _ = pid_running("server")
        if not server_up:
            print("Backend process is not running; inspect the backend log:")
            show_backend_log_tail()
            return False
        if time.monotonic() >= next_progress:
            elapsed = int(timeout - max(0, deadline - time.monotonic()))
            print(f"  still loading ({elapsed}s elapsed)", flush=True)
            next_progress = time.monotonic() + 10
        time.sleep(min(1, max(0, deadline - time.monotonic())))

    print(f"Timed out after {timeout}s waiting for {backend} at {host}:{port}.")
    show_backend_log_tail()
    return False


def show_backend_log_tail(lines: int = 20) -> None:
    path = LOGS / "server.log"
    if not path.exists():
        print(f"Backend log not found: {path}")
        return
    print(f"Last {lines} lines of {path}:")
    subprocess.run(["tail", "-n", str(lines), str(path)], check=False)


def verify_context_profile(profile_name: str) -> bool:
    """Ensure the running server honored the profile selected in the console."""
    expected = context_profile_size(profile_name)
    state = read_env_file(LOGS / "server.env")
    actual = state.get("LLAMA_CTX_SIZE")
    actual_profile = state.get("CONTEXT_PROFILE")
    if expected is None:
        print(f"Unknown context profile in startup state: {profile_name}")
        return False
    if actual_profile != profile_name or actual != str(expected):
        print(
            "Context mismatch: requested "
            f"{profile_name} ({expected} tokens), but server started with "
            f"{actual_profile or 'unknown'} ({actual or 'unknown'} tokens)."
        )
        return False
    print(f"Context verified: {profile_name} ({expected} tokens)")
    return True


def start_services(*, guided: bool = False, trial: tuple[str, Path] | None = None) -> int:
    if trial:
        runtime, model = "llama.cpp", trial[0]
    elif guided:
        selection = choose_guided_model()
        if selection is None:
            return 1
        runtime, model = selection
    else:
        runtime = choose_runtime()
        if not runtime:
            return 1
        model = choose_model(runtime)
        if not model:
            return 1
    if runtime == "mirai":
        # uzu sizes the context window itself; there is no server flag for it.
        context_profile = "auto"
        if guided:
            print("mirai gestiona el contexto automáticamente.")
        else:
            print("Context: engine-managed (uzu; prefix cache enabled).")
    else:
        context_profile = choose_context_profile(model, runtime, guided=guided)
        if not context_profile:
            return 1
        selected_size = context_profile_size(context_profile)
        if selected_size is None:
            print(f"Perfil de contexto desconocido: {context_profile}")
            return 1
        if guided:
            print(f"Contexto del modelo: {selected_size} tokens.", flush=True)
        else:
            print(f"Selected context: {context_profile} ({selected_size} tokens)")
    splash_expert_memory = ""
    splash_language_only = False
    if runtime == "splash":
        model_cfg = load_yaml("models.yaml").get("models", {}).get(model, {})
        splash_expert_memory = choose_expert_memory(model_cfg, guided=guided)
        if splash_expert_memory is None:
            return 1
        splash_language_only = bool(model_cfg.get("splash_language_only", False))
    server_up, _ = pid_running("server")
    api_up, _ = pid_running("api")
    backend_host, backend_port = configured_backend_address()
    backend_health, _ = probe_backend(backend_host, backend_port)
    server_up = server_up or backend_health is not None
    api_host, api_port = public_api_address()
    api_up = api_up or http_json(f"http://{api_host}:{api_port}/health") is not None
    if server_up or api_up:
        if trial:
            print("Hay servicios activos. La prueba requiere detenerlos primero desde el menú.")
            return 1
        question = (
            "Ya hay servicios activos. ¿Detenerlos para cambiar de modelo? [s/N]: "
            if guided else "Services are running. Stop them before switching model? [y/N]: "
        )
        if input(question).strip().lower() != ("s" if guided else "y"):
            return 1
        if run_make("down") != 0:
            print("Could not stop all services; model switch cancelled.")
            print_status()
            return 1
    if runtime == "splash":
        model_cfg = load_yaml("models.yaml").get("models", {}).get(model, {})
        served_names = [model_cfg.get("alias", model)]
        served_names.extend(model_cfg.get("splash_model_aliases", []))
        served_names = list(dict.fromkeys(name for name in served_names if name))
        started = run_make(
            "splash-bg",
            splash_model=model_cfg.get("splash_model"),
            splash_served_model_names=",".join(served_names),
            splash_context_size=selected_size,
            splash_context_profile=context_profile,
            splash_expert_memory=splash_expert_memory,
            splash_language_only=splash_language_only,
            splash_max_memory=model_cfg.get("splash_max_memory"),
            splash_max_concurrent_requests=model_cfg.get(
                "splash_max_concurrent_requests"
            ),
            splash_kv_format=model_cfg.get("splash_kv_format"),
        )
        if started == 0:
            started = run_make("api-bg")
    elif runtime == "mirai":
        model_cfg = load_yaml("models.yaml").get("models", {}).get(model, {})
        started = run_make(
            "mirai-bg",
            mirai_model=model_cfg.get("mirai_model"),
            mirai_served_model_name=model_cfg.get("alias", model),
        )
        if started == 0:
            started = run_make("api-bg")
    else:
        started = run_make("up", model=model, context_profile=context_profile,
                           engine_path=trial[1] if trial else None)
    if started == 0:
        if runtime == "splash":
            timeout = 1800
        elif runtime == "mirai":
            timeout = 300
        else:
            timeout = 120
        ready = wait_for_backend(timeout=timeout)
        # mirai has no context flag; the engine-managed window is verified
        # only through backend readiness.
        if ready and runtime != "mirai" and not verify_context_profile(context_profile):
            print("Stopping the incorrectly configured services.")
            run_make("down")
            return 1
        if guided:
            url = f"http://{api_host}:{api_port}"
            if ready:
                for _ in range(5):
                    health = http_json(f"{url}/health", timeout=1)
                    if health and health.get("status") == "ok":
                        print(f"API lista para conectar tu cliente: {url}/v1")
                        return 0
                    time.sleep(0.25)
            print("La API local no está lista. Consulta make logs.")
            return 1
        print_status()
        return 0 if ready else 1
    return started


def show_logs() -> None:
    choice = input("Logs: 1=backend (llama.cpp/Splash/mirai) 2=api 3=both: ").strip()
    names = {"1": ["server"], "2": ["api"], "3": ["server", "api"]}.get(choice)
    if not names:
        print("Invalid selection.")
        return
    for name in names:
        path = LOGS / f"{name}.log"
        print(f"\n--- {path} ---")
        if path.exists():
            subprocess.run(["tail", "-n", "60", str(path)], check=False)
        else:
            print("No log file yet.")


def stop_services() -> int:
    """Stop both services and surface any listener that could not be closed."""
    code = run_make("down")
    if code != 0:
        print("Service shutdown reported an error; check the ports and logs.")
    print_status()
    return code


def start_proxy() -> int:
    """Start only the public proxy and report whether it can reach the backend."""
    host, port = public_api_address()
    url = f"http://{host}:{port}/health"
    health = http_json(url)
    if health is None:
        if run_make("api-bg") != 0:
            print("Could not start the API proxy. Check logs/api.log.")
            return 1
        for _ in range(5):
            health = http_json(url)
            if health is not None:
                break
            time.sleep(0.25)
    if health is None:
        print(f"API proxy did not respond at {url}. Check logs/api.log.")
        return 1
    backend = health.get("backend", "unknown")
    print(f"API proxy: http://{host}:{port}/v1, backend: {backend}")
    return 0 if backend == "up" else 1


CUDA_RELEASES = {"b13368": "v1.2.0", "b13865": "v1.3.0"}


def model_engine(name, cfg):
    return resolve_engine(project_dir=ROOT, models={name: cfg}, active_model=name,
                          env={**read_env_file(ROOT / ".env"), **os.environ})


def engine_menu():
    entries = [(name, cfg) for name, cfg, ready in configured_models() if ready]
    if len(entries) > 1:
        for index, (name, _) in enumerate(entries, 1):
            print(f"{index}. {name}")
        choice = input("Modelo para consultar el motor [0 vuelve]: ").strip()
        if choice not in map(str, range(1, len(entries) + 1)):
            return
        entries = [entries[int(choice) - 1]]
    name, cfg = entries[0] if entries else (None, {})
    cuda = platform.system() == "Linux" and platform.machine() == "x86_64" and shutil.which("nvidia-smi")
    while True:
        print(f"\nllama.cpp · {name or 'Sin modelos locales'}")
        configured = model_engine(name, cfg)["path"] if name else None
        if name:
            print(f"Próximo inicio normal · {configured or 'sin motor'}")
        print("1. Consultar versiones en GitHub")
        if cuda:
            for index, (build, version) in enumerate(CUDA_RELEASES.items(), 2):
                binary = ROOT / ".engines" / f"{build}-cuda12.8" / "llama-server"
                status = "instalada" if binary.is_file() else "descargar · 800 MiB"
                if configured and Path(configured).resolve() == binary.resolve():
                    status = "configurada"
                print(f"{index}. {version} ({build}) · {status}")
        action = input("Elige una opción [0 vuelve]: ").strip()
        if action in ("", "0"):
            return
        if action == "1":
            env = dict(os.environ, MODEL_NAME=name or "")
            subprocess.run([sys.executable, "-m", "src.server.engine_updates"], cwd=ROOT, env=env)
            continue
        builds = dict(enumerate(CUDA_RELEASES, 2))
        if not cuda or action not in map(str, builds):
            print("Selección no válida.")
            continue
        build = builds[int(action)]
        binary = ROOT / ".engines" / f"{build}-cuda12.8" / "llama-server"
        if not binary.exists() and input("¿Descargar y verificar el motor CUDA? [s/N] ").strip().lower() != "s":
            continue
        if subprocess.run(["bash", "scripts/prepare-cuda.sh", build], cwd=ROOT).returncode:
            print("No se pudo verificar el motor. Se conserva la configuración.")
            continue
        if name:
            print("El registro se conserva. Para volver, detén los servicios e inicia normalmente.")
            if input(f"¿Iniciar {name} con {build} esta vez? [s/N] ").strip().lower() == "s":
                start_services(guided=True, trial=(name, binary))
                return


def show_recommendations():
    from src.lab.recommendations import recommendations
    from src.lab.hardware import detect_hardware

    result = recommendations(ROOT)
    if result is None:
        hw = detect_hardware(ROOT)
        print(f"Diagnóstico limitado · {hw['system']} {hw['architecture']}")
        for gpu in hw["gpus"]:
            print(gpu["name"])
        print("Falta el recomendador Rust. Si tienes Cargo, ejecuta make recommend.")
        return
    if result.get("error") or result.get("schema_version") != 1:
        print("No se pudo leer la recomendación. Revisa la versión del recomendador.")
        return
    profile = result["profile"]
    print(f"{profile['label']} · reserva del sistema {profile['system_reserve_gib']} GiB")
    print("Estimaciones del catálogo con pesos, motor y caché KV. No verifican los archivos locales.")
    for item in result["recommendations"]:
        print(f"  {item['model_key']} · {item['runtime']} · {item['context_tokens']} tokens"
              f" · {item['estimated_total_gib']:.2f} GiB")
    if not result["recommendations"]:
        print("Ningún candidato del catálogo cabe en el presupuesto estimado.")


def console_snapshot():
    """Local, secret-free view for the terminal UI. Never query release servers."""
    host, port = public_api_address()
    state = read_env_file(LOGS / "server.env")
    health = None
    if host in ("127.0.0.1", "localhost", "::1"):
        host = "[::1]" if host == "::1" else host
        health = http_json(f"http://{host}:{port}/health", timeout=0.6)
    models = []
    if (CONFIG / "models.yaml").is_file():
        for runtime in configured_runtimes():
            for name, cfg, available in configured_models(runtime):
                if available:
                    models.append(f"{name} · {runtime}")
    return {
        "schema_version": 1,
        "endpoint": f"http://{host}:{port}/v1",
        "proxy": "responde" if health else "sin verificar",
        "backend": {"up": "conectado", "down": "sin conexión"}.get(
            (health or {}).get("backend"), "sin verificar"),
        "model": state.get("MODEL_NAME") if pid_running("server")[0] else None,
        "models": models,
        "engines": [f"{version} ({build})" for build, version in CUDA_RELEASES.items()
                    if (ROOT / ".engines" / f"{build}-cuda12.8/llama-server").is_file()],
    }


def main() -> int:
    actions = {
        "start": lambda: start_services(guided=True), "stop": stop_services,
        "status": print_status, "logs": show_logs, "models": list_models,
        "proxy": start_proxy, "engines": engine_menu, "advanced": start_services,
        "recommend": show_recommendations,
    }
    if len(sys.argv) > 1:
        if sys.argv[1] == "snapshot":
            print(json.dumps(console_snapshot()))
            return 0
        if sys.argv[1] not in actions:
            return 2
        try:
            return actions[sys.argv[1]]() or 0
        except (EOFError, KeyboardInterrupt):
            return 130
        except (OSError, yaml.YAMLError) as exc:
            print(f"Revisa la configuración local ({type(exc).__name__}).")
            return 1
    while True:
        try:
            print(f"\nLLM LAN Server · {CONSOLE_VERSION}")
            running = [label for key, label in (("server", "motor"), ("api", "proxy")) if pid_running(key)[0]]
            print("Procesos locales · " + (", ".join(running) or "ninguno registrado"))
            print("1. Iniciar con un modelo disponible")
            print("2. Detener servicios")
            print("3. Estado y conexión de clientes")
            print("4. Ver registros")
            print("5. Modelos")
            print("6. Iniciar o comprobar el proxy")
            print("7. Motores y actualizaciones · llama.cpp")
            print("8. Inicio avanzado · motor y contexto")
            print("9. Recomendaciones según el hardware")
            print("0. Salir sin detener servicios")
            choice = input("Opción: ").strip()
            if choice == "0":
                return 0
            if choice in map(str, range(1, len(actions) + 1)):
                list(actions.values())[int(choice) - 1]()
            else:
                print("Selección no válida.")
        except EOFError:
            return 0
        except (OSError, yaml.YAMLError) as exc:
            print(f"Revisa la instalación y la configuración local ({type(exc).__name__}).")


if __name__ == "__main__":
    raise SystemExit(main())
