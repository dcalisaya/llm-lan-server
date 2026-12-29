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
"$PY_BIN" - "$PROJECT_DIR" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
root = sys.argv[1]
try:
    from src.lab.hardware import detect_hardware
    hw = detect_hardware(root)
    mem = hw.get("memory_bytes")
    gib = round(mem / 1024**3, 1) if mem else None
    print(f"  Sistema:   {hw.get('system')} {hw.get('architecture')}")
    print(f"  CPU:       {hw.get('cpu') or 'desconocido'}")
    print(f"  RAM:       {str(gib) + ' GiB' if gib is not None else 'desconocida'}"
          + (" (unificada con GPU)" if hw.get("memory_shared_with_gpu") else ""))
    gpus = hw.get("gpus") or []
    gpu_txt = " / ".join(g.get("name", "?") for g in gpus) if gpus else "sin GPU dedicada detectada"
    print(f"  GPU:       {gpu_txt}")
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
# Rosetta / WSL2 detection (ADR-004 D1: real architecture, not assumed).
import os, platform, subprocess
def _out(*cmd):
    try:
        return subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL, timeout=3).strip()
    except Exception:
        return ""
if platform.system() == "Darwin":
    if _out("sysctl", "-n", "sysctl.proc_translated") == "1":
        print("  Nota:      ejecutando bajo Rosetta (x86_64 traducido); la ruta nativa es arm64")
elif platform.system() == "Linux":
    ver = _out("uname", "-r").lower() + _out("cat", "/proc/version").lower()
    if "microsoft" in ver or "wsl" in ver:
        print("  Nota:      entorno WSL2 (ruta Linux dentro de WSL2; Windows nativo fuera de v1)")
PY

# Required tools (hard stop) + optional tools (report only; never auto-install).
missing=""
for t in git python3; do command -v "$t" >/dev/null 2>&1 || missing="$missing $t"; done
if [ -n "$missing" ]; then
  echo "ERROR: faltan requisitos obligatorios:$missing" >&2
  echo "Instálalos y reintenta (ver docs/operations.md, matriz de plataformas)." >&2
  exit 1
fi
echo "  Herramientas obligatorias: ok (git, python3)"
for t in make cmake cargo brew hf; do
  command -v "$t" >/dev/null 2>&1 || echo "  nota: '$t' no encontrado — opcional según plataforma (docs/operations.md)"
done
# Known local models (report; the assistant owns download/registry).
shopt -s nullglob
ggufs=(models/*.gguf)
echo "  Modelos locales: ${#ggufs[@]} GGUF en models/"
shopt -u nullglob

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

# ── Stages MODEL_READY -> SERVICE_READY: guided flow via the assistant.
# The assistant owns the safe, idempotent flow: detect -> resolve engine ->
# model choice -> explicit download -> registry (backup) -> loopback start ->
# /health + /v1/models verification. It reports the concrete next step on failure.
echo "==> Asistente guiado (modelo -> descarga explícita -> arranque -> verificación)"
"$VENV_PY" scripts/assistant.py ${ASSUME_YES:+--yes}

echo ""
echo "✓ Instalación finalizada. Siguiente: make smoke, make console, make lab."
echo "  Endpoint de cliente y acceso LAN: docs/operations.md."
