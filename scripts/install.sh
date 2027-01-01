#!/usr/bin/env bash
# Fresh-install bootstrap for LLM LAN Server (ADR-004).
#
# Run inside the cloned repo:
#   git clone https://github.com/dcalisaya/llm-lan-server.git
#   cd llm-lan-server && bash scripts/install.sh
#
# Stages (ADR-004 D3): DIAGNOSED -> CONFIGURED -> ENGINE_READY -> (assistant)
# MODEL_READY -> BACKEND_READY -> SERVICE_READY.
#
# Safe by construction: the preflight is read-only and runs before any venv,
# download, compilation or config change (D1); it reuses the shared stdlib
# probes (src/lab/hardware.py, src/server/engine.py) so setup/assistant/Lab do
# not duplicate detection rules. The installer never runs sudo, never installs
# system packages, never downloads weights, never accepts licenses, never
# exposes LAN, and --yes never triggers compilation, system install, licenses,
# downloads, active-model changes or LAN (D3). Engine compilation/install is
# always an explicit, presented action; the guided model->download->start->
# verify flow is delegated to scripts/assistant.py, which owns it.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_DIR"

CHECK_ONLY=false
PROXY_ONLY=false
ASSUME_YES=false
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=true ;;
    --proxy-only) PROXY_ONLY=true ;;
    --yes) ASSUME_YES=true ;;
    -h|--help)
      cat <<'HELP'
Usage: bash scripts/install.sh [--check] [--proxy-only] [--yes]

  --check       read-only preflight; detects and reports, changes nothing
  --proxy-only  base setup only (venv, .env, local registry); no engine, no assistant
  --yes         auto-confirm routine low-risk prompts only. NEVER compiles,
                installs system packages, downloads weights, accepts licenses,
                changes the active model, or exposes LAN (those stay explicit).

Flow: preflight (read-only) -> base setup -> engine (platform-aware, presented)
-> guided assistant (model -> explicit download -> registry -> loopback start ->
/health + /v1/models verification). See docs/adr/004-onboarding-fresh-install.md.
HELP
      exit 0 ;;
    *) echo "Unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

# A python for the stdlib probes; works before the venv exists.
PY_BIN="python3"
for c in python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1; then PY_BIN="$c"; break; fi
done

echo "==> LLM LAN Server installer (ADR-004)"

# ── Stage DIAGNOSED: read-only preflight (stdlib probes; no venv, no changes).
echo "-- Preflight (read-only, sin venv) --"
"$PY_BIN" -B - "$PROJECT_DIR" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
root = sys.argv[1]
try:
    from src.lab.hardware import detect_hardware
    hw = detect_hardware(root)
    mem = hw.get("memory_bytes")
    gib = round(mem / 1024**3, 1) if mem else None
    version = hw.get('os_version')
    print(f"  Sistema:   {hw.get('system')} {hw.get('architecture')}"
          + (f" {version}" if version else ""))
    print(f"  CPU:       {hw.get('cpu') or 'desconocido'}")
    print(f"  RAM:       {str(gib) + ' GiB' if gib is not None else 'desconocida'}"
          + (" (unificada con GPU)" if hw.get("memory_shared_with_gpu") else ""))
    avail = hw.get("memory_available_bytes")
    if avail is not None:
        print(f"  RAM disponible: ~{round(avail / 1024**3, 1)} GiB")
    if hw.get("metal_support"):
        print(f"  Metal:     {hw['metal_support']} (aceleración por comprobar con inferencia real)")
    if hw.get("rosetta"):
        print("  Nota:      ejecutando bajo Rosetta (x86_64 traducido); la ruta nativa es arm64")
    gpus = hw.get("gpus") or []
    gpu_txt = " / ".join(g.get("name", "?") for g in gpus) if gpus else "sin GPU dedicada detectada"
    print(f"  GPU:       {gpu_txt}")
    for gpu in gpus:
        if "memory_total_mib" in gpu:
            free = gpu.get("memory_free_mib")
            total = gpu.get("memory_total_mib")
            print(f"    {gpu['name']} · VRAM disponible/total (MiB): "
                  f"{free if free is not None else '?'} / {total if total is not None else '?'}")
    disk = hw.get("disk_free_bytes")
    print(f"  Disco:     {str(round(disk / 1024**3, 1)) + ' GiB libres' if disk else 'desconocido'}")
except Exception as exc:  # detection must never hard-fail the installer
    print(f"  (hardware no detectado: {exc})")
try:
    from src.server.engine import resolve_engine
    eng = resolve_engine(project_dir=root, models={}, active_model="")
    if eng.get("path"):
        print(f"  Motor:     {eng['source']}: {eng['path']}")
    else:
        print("  Motor:     no encontrado")
except Exception as exc:
    print(f"  (motor no resuelto: {exc})")
# WSL2 detection (ADR-004 D1: real environment, not assumed). Rosetta is
# reported by the shared probe above (hardware.rosetta).
import platform, subprocess
def _out(*cmd):
    try:
        return subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL, timeout=3).strip()
    except Exception:
        return ""
if platform.system() == "Linux":
    ver = _out("uname", "-r").lower() + _out("cat", "/proc/version").lower()
    if "microsoft" in ver or "wsl" in ver:
        print("  Nota:      entorno WSL2 (ruta Linux dentro de WSL2; Windows nativo fuera de v1)")
import os
from pathlib import Path
directory = Path(os.environ.get("LLM_MODELS_DIR") or "models")
print(f"  Inventario GGUF: {directory}")
def report_error(error):
    print(f"    Inventario incompleto: {error}")

for folder, _, files in os.walk(directory, onerror=report_error):
    for name in sorted(files):
        if not name.lower().endswith(".gguf"):
            continue
        path = Path(folder) / name
        try:
            if path.is_file():
                kind = "Proyector" if "mmproj" in name.lower() else "Pesos"
                print(f"    {kind} · {path.relative_to(directory)} · {path.stat().st_size / 2**30:.2f} GiB")
        except OSError as error:
            report_error(error)
print("    Clasificación por nombre. Compatibilidad y memoria de ejecución sin verificar.")
PY

# Git is only needed to clone sources.
for t in make git cmake cargo; do
  command -v "$t" >/dev/null 2>&1 || echo "  '$t' no encontrado en PATH (ver docs/operations.md)"
done
if [ "$(uname -s)" = Linux ] && command -v nvidia-smi >/dev/null; then
  nvidia-smi --query-gpu=driver_version --format=csv || echo "Driver NVIDIA desconocido"
  if command -v nvcc >/dev/null; then
    nvcc --version | tail -1 || echo "  Versión de nvcc desconocida"
  else
    echo "  nvcc ausente en PATH. Para compilar con CUDA, verifica el toolkit."
  fi
fi

if [ "$CHECK_ONLY" = true ]; then
  echo "--check: diagnóstico de solo lectura completado; no se modificó nada."
  exit 0
fi

# ── Stage CONFIGURED: base setup (venv, .env, local registry). Idempotent.
bash scripts/setup.sh --proxy-only

if [ "$PROXY_ONLY" = true ]; then
  echo "--proxy-only: base lista (venv, .env, registro). Sin motor ni asistente."
  exit 0
fi

VENV_PY="$PROJECT_DIR/.venv/bin/python"
[ -x "$VENV_PY" ] || VENV_PY="$PY_BIN"

# ── Stage ENGINE_READY: resolve; platform-aware; never compile/install silently.
ENGINE_PATH=$("$VENV_PY" src/server/engine.py --fields 2>/dev/null | sed -n '1p' || true)
if [ -n "$ENGINE_PATH" ]; then
  echo "✓ Motor disponible: $ENGINE_PATH"
else
  echo "-- Sin motor utilizable. Acción explícita requerida (no se compila/instala en silencio):"
  case "$(uname -s)" in
    Darwin)
      if command -v brew >/dev/null 2>&1; then
        echo "     macOS (Homebrew primero):  brew install llama.cpp"
        echo "     Último recurso (build Metal explícito):  bash scripts/setup.sh --build"
      else
        echo "     Instala Homebrew (https://brew.sh) y luego:  brew install llama.cpp"
        echo "     O compila (último recurso):  bash scripts/setup.sh --build"
      fi
      ;;
    Linux)
      if command -v nvidia-smi >/dev/null && [ "$(uname -m)" = x86_64 ]; then
        echo "     Ubuntu NVIDIA: bash scripts/prepare-cuda.sh (candidato aislado, descarga ~800 MiB)."
      fi
      echo "     Linux CPU (build por defecto):  bash scripts/setup.sh --build"
      echo "     CUDA opt-in: define GGML_CUDA=ON + CMAKE_CUDA_ARCHITECTURES + CUDA_TOOLKIT_ROOT en .env, luego build."
      # Compilation needs explicit consent; --yes never compiles (ADR-004 D3).
      if [ "$ASSUME_YES" != true ] && [ -t 0 ]; then
        read -r -p "     ¿Compilar llama.cpp ahora? [s/N] " ans
        case "$ans" in
          s|S|si|sí|y|yes) bash scripts/setup.sh --build ;;
          *) echo "     Omitido. Ejecuta 'bash scripts/setup.sh --build' cuando quieras el motor." ;;
        esac
      else
        echo "     (sin --yes ni TTY: no se compila; ejecuta 'bash scripts/setup.sh --build' explícitamente)"
      fi
      ;;
    *)
      echo "     Plataforma no soportada para auto-guía; ver docs/operations.md (Windows -> WSL2)."
      ;;
  esac
fi

# No engine after the platform-aware step: stop with a concrete next action
# instead of letting the assistant claim progress without a backend.
ENGINE_PATH=$("$VENV_PY" src/server/engine.py --fields 2>/dev/null | sed -n '1p' || true)
if [ -z "$ENGINE_PATH" ]; then
  echo "ERROR: no hay motor utilizable. Instala uno con el comando de arriba y reintenta." >&2
  exit 1
fi

# ── Stages MODEL_READY -> SERVICE_READY: guided flow via the assistant.
# The assistant owns the safe, idempotent flow: detect -> resolve engine ->
# model choice -> explicit download -> registry (backup) -> loopback start ->
# /health + /v1/models verification. It reports the concrete next step on failure.
# --yes only when ASSUME_YES is literally true; ${VAR:+--yes} would expand
# even for ASSUME_YES=false (non-empty), auto-confirming sensitive prompts.
# Conditional invocation (not an array) keeps this safe on macOS bash 3.2.
echo "==> Asistente guiado (modelo -> descarga explícita -> arranque -> verificación)"
if [ "$ASSUME_YES" = true ]; then
  "$VENV_PY" scripts/assistant.py --yes
else
  "$VENV_PY" scripts/assistant.py
fi

echo ""
echo "✓ Instalación finalizada. Siguiente: make smoke, make console, make lab."
echo "  Endpoint de cliente y acceso LAN: docs/operations.md."
