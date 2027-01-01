#!/usr/bin/env python3
"""Guided onboarding assistant for LLM LAN Server (ADR-001 D4).

Connects hardware detection -> recommended profile -> model registry -> file
availability -> first loopback start -> loopback proxy verification. The flow is
idempotent: re-running never duplicates registry entries or re-downloads
files that are already present.

Safety guarantees (ADR-001):
  * never accepts licenses, stores tokens or touches Hugging Face credentials;
    downloads stay under the user's control via ``scripts/download-model.sh``;
  * never exposes LAN access and never writes credentials;
  * never announces a model as loaded unless the backend ``/health`` is ok
    and the model appears in ``/v1/models``;
  * proxy HTTP errors (including 401) are reported as-is, never replaced by
    configured fallback values;
  * reports unknown hardware fields instead of guessing.

Usage:
    python scripts/assistant.py            # guided flow (terminal, Spanish)
    python scripts/assistant.py --check    # read-only diagnosis, no changes
    python scripts/assistant.py --json     # machine-readable stages (implies --check)
    python scripts/assistant.py --vision   # prefer the visual (4B+) setup entry
    python scripts/assistant.py --yes      # auto-confirm interactive prompts
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

import yaml

from src.lab.hardware import detect_hardware
from src.server.config import api_key, get_server_config
from dotenv import dotenv_values
from src.server.engine import resolve_engine as _resolve_engine
from src.server.files import usable_file

CONFIG_DIR = PROJECT_DIR / "config"
GEMMA_TERMS_URL = "https://ai.google.dev/gemma/terms"

# Initial budget estimates from ADR-001 (working estimates, not certified
# measurements; record the real file size and measure RSS/KV after loading).
SETUP_TEXT_BUDGET_GIB = (1.7, 2.5)     # Gemma 3 1B Q4_K_M at 4K context
SYSTEM_RESERVE_8GIB_GIB = 2.5          # kept for the OS on an 8 GiB profile
SETUP_VISION_BUDGET_GIB = (4.0, 6.0)   # Gemma 3 4B Q4_K_M + mmproj at 8K
BACKEND_READY_TIMEOUT = 120            # seconds to wait after the start script

_STAGE_MARKS = {"ok": "✓", "skipped": "-", "warning": "!", "missing": "x", "error": "x"}


def stage(status, details="", next_action=""):
    """Build the structured result every assistant stage returns."""
    return {"status": status, "details": details, "next_action": next_action}


def _gib(value):
    return None if value is None else round(value / 1024**3, 1)


# --- stage 1: environment detection ---------------------------------------


def detect_environment(project_dir=PROJECT_DIR):
    """Detect platform, memory, GPU and tool availability (read-only).

    Unknown fields are reported as unknown instead of being guessed. The
    stage carries an ``info`` payload for later stages and ``--json`` output.
    """
    hardware = detect_hardware(Path(project_dir))
    memory_gib = _gib(hardware.get("memory_bytes"))
    tools = {
        name: shutil.which(command)
        for name, command in {
            "python3": "python3",
            "make": "make",
            "cargo": "cargo",
            "brew": "brew",
            "cmake": "cmake",
            "hf": "hf",
            "llama-server": "llama-server",
        }.items()
    }
    engine = _resolve_engine(project_dir=project_dir)
    lines = [
        f"Sistema: {hardware.get('system', 'desconocido')} · {hardware.get('architecture', 'desconocido')}",
        f"Procesador: {hardware.get('cpu') or 'desconocido'}",
        f"Memoria: {f'{memory_gib} GiB' if memory_gib is not None else 'desconocida'}"
        + (" (compartida con GPU)" if hardware.get("memory_shared_with_gpu") else ""),
        f"GPU: {' / '.join(gpu.get('name', '?') for gpu in hardware.get('gpus', [])) or 'sin datos'}",
        "Herramientas: " + ", ".join(
            f"{name} {'✓' if path else '✗'}" for name, path in tools.items()
        ),
    ]
    if engine.get("path"):
        lines.append(f"Motor: {engine['source']}: {engine['path']}")
    else:
        lines.append("Motor: no encontrado")
    result = stage("ok", "\n".join(lines))
    result["info"] = {
        "memory_gib": memory_gib,
        "system": hardware.get("system"),
        "architecture": hardware.get("architecture"),
        "tools": {name: path for name, path in tools.items()},
        "engine": engine,
    }
    return result


# --- stage 2: engine resolution (shared resolver, no parallel rules) -------


def resolve_engine(model=None, project_dir=PROJECT_DIR):
    """Wrap the shared ADR-001 D1 resolver; never compiles anything."""
    result = _resolve_engine(project_dir=project_dir, active_model=model)
    if result.get("path"):
        wrapped = stage(
            "ok",
            f"{result['source']}: {result['path']}\n{result['reason']}",
        )
    else:
        wrapped = stage(
            "missing",
            result["reason"],
            "Instala un motor (en macOS: brew install llama.cpp), define "
            "LLAMA_CPP_PATH en .env, o ejecuta bash scripts/setup.sh.",
        )
    wrapped["path"] = result.get("path")
    wrapped["source"] = result.get("source")
    return wrapped


# --- stage 3: setup model choice -------------------------------------------


def _load_setup_entries(config_dir):
    """Collect ``role: setup`` entries from the local registry and example.

    The local registry wins over the shared example. Reading both keeps an
    outdated local registry usable without editing it by hand.
    """
    entries = {}
    for filename in ("models.yaml", "models.yaml.example"):
        path = Path(config_dir) / filename
        try:
            with open(path, encoding="utf-8") as handle:
                data = yaml.safe_load(handle) or {}
        except (OSError, ValueError):
            continue
        for name, entry in (data.get("models") or {}).items():
            if isinstance(entry, dict) and entry.get("role") == "setup":
                entries.setdefault(name, entry)
    return entries


def choose_setup_model(memory_gib=None, vision=False, project_dir=PROJECT_DIR):
    """Recommend the onboarding model: text 1B by default, vision 4B+ aside.

    Gemma 3 1B has no vision support and must never declare ``vision: true``;
    the visual option is a separate entry with its matched mmproj projector.
    """
    entries = _load_setup_entries(Path(project_dir) / "config")
    if not entries:
        return stage(
            "missing",
            "El registro local no tiene entradas role: setup.",
            "Copia config/models.yaml.example a config/models.yaml (make setup-local) y reintenta.",
        )
    text_entries = {n: e for n, e in entries.items() if not e.get("vision")}
    vision_entries = {n: e for n, e in entries.items() if e.get("vision")}

    if vision and vision_entries:
        name = next(iter(vision_entries))
        entry = vision_entries[name]
        low, high = SETUP_VISION_BUDGET_GIB
        details = (
            f"Opción visual: {name}\n"
            f"Estimación inicial: {low}–{high} GiB de uso (pesos + mmproj + runtime + KV).\n"
            "Requiere el proyector emparejado y un build con soporte de imagen (MTMD).\n"
            "Gemma 3 1B no admite visión; nunca declares vision: true en la entrada de texto."
        )
        status = "ok"
        if memory_gib is not None and memory_gib < low + SYSTEM_RESERVE_8GIB_GIB:
            status = "warning"
            details += (
                f"\nAviso: con {memory_gib} GiB la opción visual puede exceder el "
                "presupuesto junto a la reserva del sistema."
            )
        result = stage(status, details, "Verifica tamaño y arquitectura en Hugging Face antes de descargar.")
        result["entry_name"] = name
        result["entry"] = entry
        return result

    if not text_entries:
        return stage(
            "missing",
            "No hay entrada de texto role: setup en el registro.",
            "Actualiza config/models.yaml.example o elige otro modelo en config/models.yaml.",
        )
    name = next(iter(text_entries))
    entry = text_entries[name]
    low, high = SETUP_TEXT_BUDGET_GIB
    details = (
        f"Recomendado para onboarding: {name} (texto)\n"
        f"Presupuesto estimado (ADR-001): {low}–{high} GiB de uso del asistente.\n"
        f"El perfil de 8 GiB reserva {SYSTEM_RESERVE_8GIB_GIB} GiB para el sistema; "
        "la reserva no se suma al presupuesto del modelo."
    )
    status = "ok"
    if memory_gib is not None and memory_gib < high + SYSTEM_RESERVE_8GIB_GIB:
        status = "warning"
        details += (
            f"\nAviso: con {memory_gib} GiB el presupuesto puede quedar ajustado; "
            "reduce contexto o KV cache si el pico de carga excede la estimación."
        )
    if vision_entries and not vision:
        visual = next(iter(vision_entries))
        details += (
            f"\nOpción visual separada: {visual} (más costo; requiere mmproj emparejado)."
        )
    result = stage(status, details, "Confirma el modelo y continúa; la descarga queda bajo tu control.")
    result["entry_name"] = name
    result["entry"] = entry
    return result


# --- stage 4: model file checks --------------------------------------------


def download_commands(entry):
    """Return the exact download-model.sh commands for a registry entry.

    The optional destination name avoids collisions between identically named
    projectors (mmproj-model-f16.gguf) coming from different repositories.
    """
    source = entry.get("source", "")
    commands = []
    path = entry.get("path", "")
    if path:
        commands.append(f"bash scripts/download-model.sh {source} {os.path.basename(path)}")
    mmproj = entry.get("mmproj", "")
    if mmproj:
        commands.append(
            f"bash scripts/download-model.sh {source} mmproj-model-f16.gguf "
            f"{os.path.basename(mmproj)}"
        )
    return commands


def check_model_files(entry, project_dir=PROJECT_DIR):
    """Verify the entry's GGUF/mmproj files are present and non-empty."""
    if not entry:
        return stage("missing", "No hay entrada de modelo seleccionada.", "Elige un modelo de onboarding primero.")
    missing = []
    present = []
    for key in ("path", "mmproj"):
        rel = entry.get(key)
        if not rel:
            continue
        path = Path(rel)
        if not path.is_absolute():
            path = Path(project_dir) / path
        if usable_file(path):
            size_mib = round(path.stat().st_size / 1024**2, 1)
            present.append(f"{rel} ({size_mib} MiB)")
        else:
            missing.append(rel)
    commands = download_commands(entry)
    if not missing:
        return stage(
            "ok",
            "Archivos presentes y no vacíos:\n  " + "\n  ".join(present),
        )
    result = stage(
        "missing",
        "Faltan o están vacíos: " + ", ".join(missing)
        + ("\nComandos de descarga (usa tu propia sesión de Hugging Face):\n  "
           + "\n  ".join(commands) if commands else ""),
        "Descarga los archivos con los comandos mostrados y vuelve a ejecutar el asistente.",
    )
    result["commands"] = commands
    return result


# --- stage 5: local registry update (backup, idempotent) --------------------


_REGISTRY_KEYS = ("path", "mmproj", "alias", "role", "vision", "runtime", "ctx_size")


def update_local_registry(entry_name, entry, project_dir=PROJECT_DIR, force=False, apply=True):
    """Add a setup entry to the local git-ignored registry, backing up first.

    Text insertion preserves the rest of the file (including comments); the
    result is re-parsed to validate it before it is kept. Existing entries are
    never overwritten without ``force``.
    """
    if not entry_name or not entry:
        return stage("missing", "No hay entrada de modelo seleccionada.", "Elige un modelo de onboarding primero.")
    registry = Path(project_dir) / "config" / "models.yaml"
    example = Path(project_dir) / "config" / "models.yaml.example"
    if not registry.exists():
        if not example.exists():
            return stage("error", "No existe config/models.yaml ni el example.", "Ejecuta make setup-local primero.")
        registry.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")

    original = registry.read_text(encoding="utf-8")
    try:
        current = yaml.safe_load(original) or {}
    except ValueError as exc:
        return stage("error", f"config/models.yaml no es YAML válido: {exc}", "Corrige el archivo manualmente y reintenta.")
    models = current.get("models") or {}
    if entry_name in models:
        existing = models[entry_name] or {}
        same = all(existing.get(key) == entry.get(key) for key in _REGISTRY_KEYS)
        if same:
            return stage("skipped", f"La entrada '{entry_name}' ya existe con la misma configuración; no se duplica.")
        if not force:
            return stage(
                "warning",
                f"La entrada '{entry_name}' ya existe con valores distintos; no se sobrescribe.",
                "Revisa config/models.yaml manualmente o vuelve a ejecutar con --force.",
            )
    if not apply:
        return stage(
            "missing" if entry_name not in models else "skipped",
            f"La entrada '{entry_name}' {'no está' if entry_name not in models else 'ya está'} en el registro local.",
            "Ejecuta el asistente en modo interactivo para agregarla (con backup).",
        )

    block = yaml.safe_dump(
        {entry_name: entry},
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=1000,
    )
    indented = "\n".join("  " + line if line.strip() else line for line in block.splitlines())
    lines = original.splitlines()
    inserted = False
    for index, line in enumerate(lines):
        stripped = line.rstrip()
        if stripped == "models:" or stripped == "models: {}":
            lines[index] = "models:"
            lines.insert(index + 1, indented)
            inserted = True
            break
    if not inserted:
        return stage("error", "No se encontró la clave 'models:' en config/models.yaml.", "Corrige el archivo manualmente y reintenta.")
    candidate = "\n".join(lines) + "\n"
    try:
        parsed = yaml.safe_load(candidate) or {}
        if entry_name not in (parsed.get("models") or {}):
            raise ValueError("la entrada no aparece tras la inserción")
    except ValueError as exc:
        return stage("error", f"La inserción produjo YAML inválido: {exc}", "No se modificó el archivo; corrígelo manualmente.")

    backup = registry.with_name(
        f"models.yaml.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    )
    backup.write_text(original, encoding="utf-8")
    registry.write_text(candidate, encoding="utf-8")
    return stage(
        "ok",
        f"Entrada '{entry_name}' agregada a config/models.yaml (ignorado por Git).",
        f"Backup previo: {backup.name}",
    )


# --- stage 6: loopback start + health/catalog verification ------------------


def default_starter(model_name, project_dir=PROJECT_DIR):
    """Start the backend in the background; return the script exit code."""
    script = Path(project_dir) / "scripts" / "start-server-bg.sh"
    if not script.is_file():
        return 127
    env = {**os.environ, "MODEL_NAME": model_name}
    try:
        return subprocess.run(
            ["bash", str(script)], env=env, capture_output=True, text=True, timeout=600
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return 127


def default_prober(url, timeout=5, headers=None):
    """GET a URL; return (status_code, json_payload_or_None)."""
    try:
        with urlopen(Request(url, headers=headers or {}), timeout=timeout) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, None
    except (OSError, URLError, ValueError):
        return None, None


def _is_loopback_host(host):
    import ipaddress
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _read_api_key(project_dir=PROJECT_DIR):
    """Read the configured credential without logging it."""
    return api_key(dotenv_values(Path(project_dir) / ".env", interpolate=False))


def default_proxy_starter(api_host, api_port, project_dir=PROJECT_DIR):
    """Start the proxy in the background (loopback only); return exit code.

    The explicit API_HOST/API_PORT env vars win over .env inside
    start-api.sh, so a LAN entry in .env can never be exposed implicitly.
    """
    script = Path(project_dir) / "scripts" / "start-api.sh"
    if not script.is_file():
        return 127
    env = {**os.environ, "API_HOST": api_host, "API_PORT": str(api_port)}
    try:
        return subprocess.run(
            ["bash", str(script)], env=env, capture_output=True, text=True, timeout=120
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return 127


def start_and_check_proxy(
    starter=default_proxy_starter,
    prober=default_prober,
    timeout=30,
    poll_interval=1.0,
    project_dir=PROJECT_DIR,
    api_config=None,
    read_api_key=None,
):
    """Start (if needed) and verify the loopback proxy via its own endpoints.

    Only loopback hosts are started automatically; a non-loopback API_HOST
    in .env is reported as skipped, never exposed implicitly. The catalog
    is verified through the proxy (with the configured key, when any), so
    SERVICE_READY requires proxy health, not just a healthy backend.
    """
    try:
        cfg = api_config or get_api_config()
    except Exception:  # noqa: BLE001 - defaults are safe loopback values
        cfg = {"host": "127.0.0.1", "port": 8082}
    host, port = cfg.get("host", "127.0.0.1"), cfg.get("port", 8082)
    base = f"http://{host}:{port}"
    if not _is_loopback_host(host):
        return stage(
            "skipped",
            f"El proxy está configurado para {host} (no loopback); el asistente "
            "no lo expone implícitamente reutilizando .env.",
            "Confirma el acceso LAN explícitamente y arranca el proxy con "
            "`make api-bg` (requiere LLM_LAN_API_KEY).",
        )
    if prober(f"{base}/health")[0] in (200, 401):
        started_note = "Proxy ya activo."
    else:
        if starter(host, port) != 0:
            return stage(
                "error",
                "El arranque del proxy falló.",
                "Revisa `make logs`; no se anuncia servicio listo sin proxy.",
            )
        started_note = f"Proxy iniciado en {base}."
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if prober(f"{base}/health")[0] in (200, 401):
                break
            time.sleep(poll_interval)
        else:
            return stage(
                "error",
                "El proxy no respondió /health dentro del tiempo esperado.",
                "Revisa `make logs`; no se anuncia servicio listo sin proxy.",
            )
    key = (read_api_key or _read_api_key)(project_dir)
    headers = {"Authorization": f"Bearer {key}"} if key else None
    status, payload = prober(f"{base}/v1/models", headers=headers)
    if status == 401:
        return stage(
            "error",
            "El proxy respondió HTTP 401 al verificar /v1/models; la clave "
            "configurada no coincide con la del servidor.",
            "Ajusta LLM_LAN_API_KEY en .env y reintenta; no se sustituye "
            "por valores de configuración.",
        )
    ids = []
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        ids = [item.get("id") for item in payload["data"] if isinstance(item, dict)]
    if status != 200 or not ids:
        return stage(
            "error",
            f"El catálogo del proxy /v1/models no respondió con modelos (status={status}).",
            "Revisa `make logs`; no se anuncia servicio listo sin catálogo del proxy.",
        )
    result = stage("ok", f"{started_note} Catálogo del proxy verificado en {base}/v1.")
    result["api_base"] = base
    return result


def offer_working_model(assume_yes=False, runner=None, stdin_isatty=None):
    """Offer the guided console menu to pick a working model (first run).

    Only interactive TTY runs ask; --yes and non-TTY keep the setup model
    (ADR-004 D3: --yes never changes the active model). Cancelling the
    console menu is a legitimate choice, not an error.
    """
    if assume_yes or (stdin_isatty is None and not sys.stdin.isatty()) or (stdin_isatty is False):
        return stage(
            "skipped",
            "Modelo de trabajo sin cambios (modo --yes o sin terminal interactiva).",
            "Elige tu modelo de trabajo cuando quieras con `make console`.",
        )
    if not _confirm(
        "¿Quieres elegir ahora tu modelo de trabajo? (Gemma 3 1B quedará "
        "solo como modelo de onboarding)", assume_yes,
    ):
        return stage(
            "skipped",
            "Mantienes el modelo de onboarding. Puedes cambiarlo cuando quieras.",
            "Elige tu modelo de trabajo con `make console`.",
        )
    console = PROJECT_DIR / "scripts" / "console.py"
    runner = runner or (lambda argv, cwd: subprocess.run(
        argv, cwd=cwd, check=False).returncode)
    code = runner([sys.executable, str(console), "start"], cwd=str(PROJECT_DIR))
    if code != 0:
        return stage(
            "skipped",
            "Selección de modelo cancelada o sin cambios; el servicio sigue "
            "con el modelo anterior.",
            "Elige tu modelo de trabajo con `make console`.",
        )
    return stage("ok", "Modelo de trabajo elegido con el menú guiado de la consola.")


def print_client_card(api_base, model_id):
    """Plain-language client card: where to point apps, without secrets."""
    print("\nTu servicio está listo")
    print("======================")
    print(f"  Endpoint:  {api_base}/v1")
    print(f"  Modelo:    {model_id}")
    print("  Clave:     LLM_LAN_API_KEY en .env (no la compartas).")
    print("  Verificar: make smoke")


def start_and_check_backend(
    model_name,
    alias=None,
    starter=default_starter,
    prober=default_prober,
    timeout=BACKEND_READY_TIMEOUT,
    poll_interval=2.0,
    project_dir=PROJECT_DIR,
):
    """Start on loopback and verify /health + /v1/models before any success.

    Never declares a model loaded without a healthy backend and the model
    present in the catalog. Proxy 401s are reported as-is, never replaced by
    configured values.
    """
    try:
        server = get_server_config()
        host = server.get("host", "127.0.0.1")
        port = server.get("port", 8080)
        api_port = server.get("api_port", 8082)
    except Exception:  # noqa: BLE001 - defaults are safe loopback values
        host, port, api_port = "127.0.0.1", 8080, 8082
    backend_base = f"http://{host}:{port}"
    alias = alias or model_name

    exit_code = starter(model_name)
    if exit_code != 0:
        return stage(
            "error",
            f"El arranque del backend falló (código {exit_code}).",
            "Revisa los logs con `make logs` y reintenta; no se anuncia ningún modelo como cargado.",
        )

    deadline = time.monotonic() + timeout
    healthy = False
    while time.monotonic() < deadline:
        status, payload = prober(f"{backend_base}/health")
        if status == 200 and isinstance(payload, dict) and payload.get("status") == "ok":
            healthy = True
            break
        time.sleep(poll_interval)
    if not healthy:
        return stage(
            "error",
            "El backend no respondió /health ok dentro del tiempo esperado.",
            "Revisa `make logs`; el modelo puede seguir cargando o el motor puede fallar.",
        )

    status, payload = prober(f"{backend_base}/v1/models")
    ids = []
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        ids = [item.get("id") for item in payload["data"] if isinstance(item, dict)]
    if status != 200 or alias not in ids:
        return stage(
            "error",
            f"El catálogo /v1/models no anuncia '{alias}' (status={status}, ids={ids}).",
            "Verifica el alias en config/models.yaml y reinicia con `make down` y `make server`.",
        )

    proxy_note = ""
    proxy_status, _ = prober(f"http://127.0.0.1:{api_port}/health")
    if proxy_status == 401:
        proxy_note = " El proxy respondió HTTP 401; ajusta LLM_LAN_API_KEY (no se sustituye por valores de configuración)."
    elif proxy_status == 200:
        proxy_note = f" Cliente: http://127.0.0.1:{api_port}/v1 (proxy ya activo)."
    else:
        proxy_note = (
            f" El proxy no está activo; arráncalo con `make api` para conectar "
            f"clientes en http://127.0.0.1:{api_port}/v1."
        )
    return stage(
        "ok",
        f"Backend sano en {backend_base}; modelo '{alias}' anunciado en /v1/models.{proxy_note}",
        "Conecta tu cliente contra el proxy y ejecuta `make smoke` para verificar el contrato completo.",
    )


# --- summary and CLI ---------------------------------------------------------


def _print_stage(name, result):
    mark = _STAGE_MARKS.get(result.get("status"), "?")
    print(f"[{mark}] {name}: {result.get('status')}")
    details = result.get("details")
    if details:
        for line in str(details).splitlines():
            print(f"    {line}")
    if result.get("next_action"):
        print(f"    → {result['next_action']}")


def render_summary(results, out=print):
    """Render the structured results of all executed stages."""
    out("")
    out("Resumen del asistente")
    out("======================")
    for name, result in results:
        _print_stage(name, result)


def _confirm(prompt, assume_yes=False):
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        return False
    answer = input(f"{prompt} [s/N] ").strip().lower()
    return answer in ("s", "si", "sí", "y", "yes")


def run_assistant(check_only=False, assume_yes=False, vision=False, quiet=False):
    """Execute the onboarding flow; return ``(results, exit_code)``.

    ``quiet`` suppresses the per-stage human-readable output (used by the
    ``--json`` mode so stdout carries only the JSON document).
    """
    results = []

    def report(name, result):
        results.append((name, result))
        if not quiet:
            _print_stage(name, result)

    environment = detect_environment()
    report("Entorno", environment)
    memory_gib = (environment.get("info") or {}).get("memory_gib")

    engine = resolve_engine()
    report("Motor", engine)

    choice = choose_setup_model(memory_gib=memory_gib, vision=vision)
    report("Modelo de onboarding", choice)
    entry_name = choice.get("entry_name")
    entry = choice.get("entry")

    if check_only:
        if entry:
            report("Archivos", check_model_files(entry))
            report("Registro local", update_local_registry(entry_name, entry, apply=False))
        else:
            report("Archivos", stage("skipped", "Sin entrada de onboarding."))
            report("Registro local", stage("skipped", "Sin entrada de onboarding."))
        report("Arranque y verificación", stage("skipped", "Modo --check: no se arrancó nada."))
        if not quiet:
            render_summary(results)
        ok = all(r.get("status") in ("ok", "skipped") for _, r in results)
        return results, (0 if ok else 1)

    if not engine.get("path"):
        print("\nNo hay motor utilizable. Opciones (ADR-001 D2):")
        print("  macOS:     brew install llama.cpp")
        print("  Linux:     bash scripts/setup.sh (build CPU por defecto; CUDA solo opt-in)")
        print("  Cualquier plataforma: define LLAMA_CPP_PATH en .env si ya tienes un binario")
        if not _confirm("¿Continuar sin motor (solo preparación de archivos y registro)?", assume_yes):
            print("Cancelado. Instala un motor y vuelve a ejecutar el asistente.")
            render_summary(results)
            return results, 2

    print(f"\nTérminos de Gemma: {GEMMA_TERMS_URL}")
    print("El acceso en Hugging Face puede requerir aceptar la licencia con tu propia cuenta.")
    print("El asistente no acepta condiciones, no guarda tokens y no expone LAN.")
    if not _confirm("¿Leíste los términos y descargarás con tu propia sesión?", assume_yes):
        print("Cancelado antes de tocar archivos o el registro.")
        render_summary(results)
        return results, 2

    files = check_model_files(entry)
    report("Archivos", files)
    if files.get("status") != "ok":
        if not _confirm("¿Ya descargaste los archivos? (volveré a comprobarlos)", assume_yes):
            render_summary(results)
            return results, 2
        files = check_model_files(entry)
        report("Archivos (comprobación repetida)", files)
        if files.get("status") != "ok":
            print("Los archivos siguen faltando o vacíos; no se continúa.")
            render_summary(results)
            return results, 2

    registry = update_local_registry(entry_name, entry, force=False, apply=True)
    if registry.get("status") not in ("ok", "skipped", "warning"):
        report("Registro local", registry)
        render_summary(results)
        return results, 2
    report("Registro local", registry)

    if engine.get("path"):
        backend = start_and_check_backend(entry_name, alias=(entry or {}).get("alias", entry_name))
        report("Arranque y verificación", backend)
        if backend.get("status") != "ok":
            render_summary(results)
            return results, 2
        if vision:
            print("\nPara verificar imágenes del modelo visual: python scripts/smoke.py --vision")
        # First-run completion: verify the proxy itself (not only the
        # backend), then offer the guided menu to pick a working model.
        # A proxy error means no SERVICE_READY, so the run fails honestly.
        proxy = start_and_check_proxy()
        report("Proxy", proxy)
        if proxy.get("status") == "error":
            render_summary(results)
            return results, 2
        report("Modelo de trabajo", offer_working_model(assume_yes=assume_yes))
        if proxy.get("status") == "ok":
            print_client_card(proxy["api_base"], (entry or {}).get("alias", entry_name))
    else:
        report(
            "Arranque y verificación",
            stage("skipped", "Sin motor utilizable; no se arrancó nada.", "Instala el motor y vuelve a ejecutar el asistente."),
        )

    render_summary(results)
    return results, 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Asistente guiado de onboarding para LLM LAN Server (ADR-001 D4)."
    )
    parser.add_argument(
        "--check", action="store_true",
        help="diagnóstico de solo lectura; no modifica el registro ni arranca el backend",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="imprime las etapas como JSON (implica --check)",
    )
    parser.add_argument(
        "--vision", action="store_true",
        help="prefiere la entrada visual (4B+) en lugar del asistente de texto",
    )
    parser.add_argument(
        "--yes", action="store_true",
        help="acepta las confirmaciones interactivas (nunca acepta licencias ni descarga nada)",
    )
    args = parser.parse_args(argv)

    if args.json or args.check:
        results, exit_code = run_assistant(
            check_only=True, assume_yes=True, vision=args.vision, quiet=args.json
        )
        if args.json:
            print(json.dumps(
                [{"stage": name, **result} for name, result in results],
                ensure_ascii=False, indent=2,
            ))
        return exit_code
    _results, exit_code = run_assistant(assume_yes=args.yes, vision=args.vision)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
