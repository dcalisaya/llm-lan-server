# Propuesta de onboarding — instalación totalmente nueva

- **Estado:** Propuesta; pendiente de aprobación del propietario. Candidata a
  promoverse a ADR-004.
- **Fecha:** 2026-12-27
- **Ámbito:** instalación desde cero en una máquina virgen, hasta dejar un
  servicio de inferencia privado operativo y verificado.
- **Relación:** reutiliza las decisiones de [ADR-001](adr/001-engine-platform-assistant.md)
  (resolvedor de motor, plataformas, asistente) y complementa el piloto
  [P0](ROADMAP.md) y las puertas de aceptación de
  [ADR-003](adr/003-product-first-operational-compatibility.md).

## Objetivo

Llevar una máquina completamente nueva a un **servicio de inferencia privado
operativo**, con un único punto de entrada guiado, **idempotente** y
**seguro**: sin descargas de pesos, sin aceptación de licencias, sin tokens
guardados y sin exposición LAN implícitas. Cada decisión que requiere control
de la persona (descargar, aceptar términos, abrir LAN, instalar motores del
sistema) se presenta y se espera; nada de eso se ejecuta en silencio.

## El viaje propuesto (pasos 0–9)

| # | Paso | Quién | Componente reutilizado |
| --- | --- | --- | --- |
| 0 | Clonar el repositorio desde GitHub | la persona | `git clone` (paso manual; ver «Entry point») |
| 1 | **Preflight**: plataforma, RAM, GPU, herramientas, motor existente; nombrar prerequisitos faltantes con comandos exactos | instalador | `detect_environment`, `detect_hardware`, `resolve_engine` |
| 2 | **Setup base**: venv + requirements + `.env` + `config/models.yaml` | instalador | `setup.sh --proxy-only` |
| 3 | **Motor**: resolver (env → registro → PATH → build); si no hay, presentar la opción de plataforma y compilar solo como último recurso explícito | instalador | `engine.py` + `setup.sh` |
| 4 | **Selección de modelo**: recomendar por presupuesto y entradas `role: setup` (texto vs visión); explicar términos Gemma; confirmar | asistente | `assistant.choose_setup_model` + recomendador |
| 5 | **Descarga explícita**: comandos exactos; la persona descarga con su propia sesión de HF | la persona | `download-model.sh` |
| 6 | **Registro local**: entrada `role: setup` con backup, idempotente | asistente | `assistant.update_local_registry` |
| 7 | **Arranque + verificación**: loopback, `/health` y `/v1/models` | asistente | `assistant.start_and_check_backend` |
| 8 | **Cliente**: endpoint + configuración (loopback por defecto; LAN opcional con host explícito + `LIVETOKENS_API_KEY`) | instalador + docs | `console.py status`, sección LAN de `operations.md` |
| 9 | **Resumen operativo**: `make smoke`, `make console`, `make lab`; siguiente paso | asistente + docs | `render_summary` |

Los pasos 4–9 ya los posee `scripts/assistant.py` (flujo guiado e idempotente).
El instalador propuesto cubre 0–3 y delega 4–9 en el asistente: **no duplica**
su lógica segura.

## El instalador propuesto: `scripts/install.sh`

Punto de entrada único tras el clone. Responsabilidades: preflight ligero
(solo stdlib, antes del venv), setup base, motor con presentación de opciones,
y traspaso al asistente. Boceto (diseño, aún no implementado):

```bash
#!/usr/bin/env bash
# Fresh-install bootstrap for LLM LAN Server (proposal; ADR-004 candidate).
# Run inside the cloned repo:
#   git clone https://github.com/dcalisaya/llm-lan-server.git
#   cd llm-lan-server && bash scripts/install.sh
# Idempotent and safe: never downloads weights, accepts licenses, stores
# tokens, or exposes LAN without an explicit host + LIVETOKENS_API_KEY.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_DIR"

CHECK_ONLY=false; PROXY_ONLY=false; ASSUME_YES=false
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=true ;;
    --proxy-only) PROXY_ONLY=true ;;
    --yes) ASSUME_YES=true ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

# ── Stage 1: lightweight preflight (stdlib only; the venv may not exist yet).
#    Report; never install system packages automatically.
echo "==> Preflight"
echo "Platform: $(uname -s) $(uname -m)"
for tool in git python3; do
  command -v "$tool" >/dev/null 2>&1 || { echo "ERROR: $tool is required but missing." >&2; exit 1; }
done
command -v cmake >/dev/null 2>&1 || echo "note: cmake missing (only needed to build llama.cpp from source)."
command -v cargo >/dev/null 2>&1 || echo "note: cargo missing (optional: Rust recommender for the Lab)."
[ "$CHECK_ONLY" = true ] && { echo "Check-only: stopping before changes."; exit 0; }

# ── Stage 2: base setup (venv, .env, local registry). Idempotent.
bash scripts/setup.sh --proxy-only
PY_BIN=".venv/bin/python"

# ── Stage 3: engine. Resolve first; build only as an explicit last resort.
#    On macOS the fast path is Homebrew; on Linux the default is a CPU build
#    (CUDA opt-in via .env). The owner controls system-level installs.
if [ "$PROXY_ONLY" != true ]; then
  ENGINE_PATH=$("$PY_BIN" src/server/engine.py --fields 2>/dev/null | sed -n '1p')
  if [ -n "$ENGINE_PATH" ]; then
    echo "✓ Engine already available: $ENGINE_PATH"
  else
    case "$(uname -s)" in
      Darwin)
        echo "No engine found. On macOS the fast path is Homebrew:"
        echo "  brew install llama.cpp"
        echo "Then re-run this installer, or 'bash scripts/setup.sh --build' to compile."
        ;;
      Linux)
        echo "No engine found. Building llama.cpp (CPU by default; CUDA opt-in via .env)."
        bash scripts/setup.sh
        ;;
      *)
        echo "Unsupported platform for auto-install; see docs/operations.md (Windows -> WSL2)."
        ;;
    esac
  fi
fi

# ── Stages 4-9: guided model -> explicit download -> registry -> loopback
#    start -> /health + /v1/models verification. The assistant owns this safe,
#    idempotent flow; the installer does not duplicate it.
echo "==> Guided onboarding (model -> download -> start -> verify)"
"$PY_BIN" scripts/assistant.py ${ASSUME_YES:+--yes}

echo ""
echo "✓ Installation finished. Next: make smoke, make console, make lab."
echo "  Client endpoint and LAN setup: docs/operations.md."
```

### Flags

- `--check`: solo preflight/diagnóstico; no cambia nada (como `assistant.py --check`).
- `--proxy-only`: setup base sin motor (para nodos que ya tienen engine).
- `--yes`: auto-confirma las confirmaciones del asistente; **nunca** descarga,
  acepta licencias ni abre LAN (esos pasos siguen requiriendo a la persona).

## Entry point: ¿clone manual o one-liner?

- **Recomendado (por defecto):** `git clone` + `bash scripts/install.sh`. El
  clone manual deja el código revisable antes de ejecutar nada.
- **Opcional (con tradeoff):** one-liner `curl … | bash` que clona y ejecuta.
  Cómodo pero ejecuta código remoto sin revisión; si se ofrece, debe fijar
  revisión (tag/commit) y verificarse. Decisión abierta para el propietario.

## Qué existe vs qué es nuevo (análisis de brechas)

**Ya existe (se reutiliza, no se reimplementa):**

- `setup.sh`: venv + requirements + `.env` + registro + resolvedor de motor
  (con build como último recurso; `--proxy-only`, `--build`).
- `assistant.py`: flujo guiado e idempotente de los pasos 4–9 (detección,
  resolución de motor, selección de modelo, descarga explícita, registro con
  backup, arranque loopback, verificación `/health` + `/v1/models`); modos
  `--check`/`--json`/`--vision`/`--yes`.
- `engine.py`: resolvedor compartido (env → registro → PATH → build local).
- `download-model.sh`: contrato `<repo> <filename> [destination-name]`, sin
  sobrescribir, verifica archivo no vacío.
- Recomendador Rust (`--all-profiles`) y `hardware.py` (detección).
- `operations.md`: guía de operación, LAN y versiones de drivers/motores.

**Nuevo (propuesto):**

- `scripts/install.sh`: entry point de instalación nueva = preflight de
  prerequisitos del sistema + setup base + presentación de motor + traspaso al
  asistente. Hoy esos pasos existen pero **desacoplados** (clone manual →
  `make setup-local` → decidir motor → `assistant.py`); el instalador los
  orquesta en un flujo solo y añade la guía de prerequisitos del sistema.
- Documentación del viaje (este documento) y, si se aprueba, ADR-004.

**Brechas reales que el instalador cierra:**

1. No hay un solo comando «de cero a operativo» tras el clone.
2. Los prerequisitos del sistema (git/python/cmake/cargo/brew) se descubren
   tarde o por prueba y error; el preflight los nombra con comandos exactos.
3. La presentación del motor en macOS (brew primero) vs build no está unificada
   en un entry point.

## Matriz de plataformas (coherente con ADR-001 D2)

| Plataforma | Ruta de motor en la instalación nueva |
| --- | --- |
| macOS Apple Silicon | Homebrew primero (`brew install llama.cpp`); build desde código solo como último recurso explícito. |
| Linux CPU | Build local por defecto (`setup.sh`, `GGML_CUDA=OFF`). |
| Linux NVIDIA | CUDA opt-in (`GGML_CUDA=ON` + `CMAKE_CUDA_ARCHITECTURES` + toolkit) vía `.env`. |
| Windows | WSL2 (el instalador corre dentro de Linux); nativo fuera de v1. |
| RX 580 / Hackintosh | No certificado: el instalador reporta y no promete soporte (política «reportar, no adivinar»). |

## Principios de seguridad (permanentes, ya vigentes)

- Nunca descargar ni borrar pesos sin petición explícita; la descarga y la
  aceptación de licencias quedan bajo control de la persona (su sesión de HF).
- No guardar tokens; no versionar `.env`, registros locales, backups ni logs.
- Loopback por defecto; LAN solo con host explícito + `LIVETOKENS_API_KEY`
  (el guard de bind lo exige).
- Reportar hardware/prerequisitos desconocidos en vez de adivinar.
- Idempotente: re-ejecutar el instalador no duplica registro ni re-descarga.
- Ante un fallo, conservar el estado anterior y mostrar la acción concreta.

## Verificación y aceptación

- `/health` + `/v1/models` tras el arranque (lo verifica el asistente).
- `make smoke` E2E (JSON + SSE) como prueba de contrato.
- **Tiempo a primer servicio**: métrica del piloto (ADR-003 D1); en máquina
  limpia se mide con este flujo (hoy pendiente: requiere instalación limpia
  dedicada — ítem v0.3).
- Recuperación: `stop`/`start` deja el servicio sano (ya verificado en el nodo
  de desarrollo).
- Puerta de cierre: las cinco jornadas del piloto P0 + ADR-003 D5.

## Decisiones abiertas para el propietario

1. **Entry point**: ¿`scripts/install.sh` dedicado (propuesto), o documentar
   `make setup-local && python scripts/assistant.py` como flujo de instalación
   nueva sin script nuevo?
2. **One-liner**: ¿ofrecer `curl … | bash` (con revisión fijada) o solo
   clone-then-run?
3. **Motor en macOS sin brew**: ¿el instalador compila automáticamente como
   último recurso, o solo presenta `brew install llama.cpp` y espera?
4. **Rust/cargo**: ¿incluir el recomendador (build de `recommender/`) en la
   instalación por defecto, o dejarlo opcional (el Lab avisa sin él)?
5. **Modelo por defecto del onboarding**: ¿confirmar Gemma 3 1B (texto) como
   entrada `role: setup` por defecto, con la opción visual 4B+ separada?
6. **ADR-004**: ¿promover esta propuesta a decisión arquitectónica registrada?

## Siguiente paso (tras aprobación)

1. Implementar `scripts/install.sh` (boceto de arriba) + probarlo en una
   máquina/VM limpia (cierra el ítem v0.3 «instalación limpia dedicada»).
2. Enlazar este documento desde `operations.md` y el ROADMAP.
3. Promover a ADR-004 si el propietario lo desea.
4. Medir «tiempo a primer servicio» en la instalación limpia (dato del piloto).
