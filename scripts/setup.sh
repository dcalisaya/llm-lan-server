#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

if [ -f "$PROJECT_DIR/.env" ]; then
    source "$PROJECT_DIR/.env"
fi

echo "==> LLM Lan Server setup"

# Prefer Python 3.11+ for the project; some code uses the pipe operator in type hints.
PYTHON_BIN="python3"
for candidate in python3.11 python3.12 python3.13 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PYTHON_BIN="$candidate"
        break
    fi
done

# Python venv
if [ ! -d "$PROJECT_DIR/.venv" ]; then
    echo "Creating Python virtual environment with $PYTHON_BIN..."
    "$PYTHON_BIN" -m venv "$PROJECT_DIR/.venv"
fi
source "$PROJECT_DIR/.venv/bin/activate"
pip install -q --upgrade pip
pip install -q -r "$PROJECT_DIR/requirements.txt"

# .env file
if [ ! -f "$PROJECT_DIR/.env" ]; then
    cp "$PROJECT_DIR/.env.example" "$PROJECT_DIR/.env"
    echo "Created .env from .env.example — edit as needed."
fi

# Local model registry (git-ignored; bootstrapped from the shared example)
if [ ! -f "$PROJECT_DIR/config/models.yaml" ]; then
    cp "$PROJECT_DIR/config/models.yaml.example" "$PROJECT_DIR/config/models.yaml"
    echo "Created config/models.yaml from config/models.yaml.example — edit as needed."
fi

mkdir -p "$PROJECT_DIR/models" "$PROJECT_DIR/logs"

PROXY_ONLY=false
FORCE_BUILD=false
for arg in "$@"; do
    case "$arg" in
        --proxy-only) PROXY_ONLY=true ;;
        --build) FORCE_BUILD=true ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

if [ "$PROXY_ONLY" = true ]; then
    echo "Configuración local lista. Ejecuta make start para elegir un modelo."
    exit 0
fi

# llama.cpp — resolve an existing engine first and compile only as a last
# resort (ADR-001 D1). This is the same shared resolver used by
# start-server.sh, status.py and the Lab: env -> registry -> PATH -> build.
VENV_PYTHON="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$VENV_PYTHON" ]; then VENV_PYTHON="python3"; fi

ENGINE_OUT=""
if [ "$FORCE_BUILD" != true ]; then
    ENGINE_OUT=$("$VENV_PYTHON" "$PROJECT_DIR/src/server/engine.py" --fields 2>/dev/null || true)
fi
ENGINE_PATH=$(printf '%s\n' "$ENGINE_OUT" | sed -n '1p')
ENGINE_SOURCE=$(printf '%s\n' "$ENGINE_OUT" | sed -n '2p')
ENGINE_REASON=$(printf '%s\n' "$ENGINE_OUT" | sed -n '3p')

if [ -n "$ENGINE_PATH" ]; then
    echo "✓ Engine already available ($ENGINE_SOURCE): $ENGINE_PATH"
    echo "  Skipping llama.cpp clone/build. Use --build to force a local build."
else
    [ -n "$ENGINE_REASON" ] && echo "  $ENGINE_REASON"

    if [ ! -d "$PROJECT_DIR/llama.cpp" ]; then
        echo "Cloning llama.cpp..."
        git clone --depth 1 https://github.com/ggerganov/llama.cpp.git "$PROJECT_DIR/llama.cpp"
    fi

    if [ ! -f "$PROJECT_DIR/llama.cpp/build/bin/llama-server" ]; then
        echo "Building llama.cpp..."
        CMAKE_ARGS=(
            -B "$PROJECT_DIR/llama.cpp/build"
            -S "$PROJECT_DIR/llama.cpp"
            -DCMAKE_BUILD_TYPE=Release
            "-DGGML_CUDA=${GGML_CUDA:-OFF}"
        )
        if [ -n "${CMAKE_CUDA_ARCHITECTURES:-}" ]; then
            CMAKE_ARGS+=("-DCMAKE_CUDA_ARCHITECTURES=$CMAKE_CUDA_ARCHITECTURES")
        fi
        if [ -n "${CUDA_COMPILER:-}" ]; then
            CMAKE_ARGS+=("-DCMAKE_CUDA_COMPILER=$CUDA_COMPILER")
        fi
        if [ -n "${CUDA_TOOLKIT_ROOT:-}" ]; then
            CMAKE_ARGS+=("-DCUDAToolkit_ROOT=$CUDA_TOOLKIT_ROOT")
        fi
        cmake "${CMAKE_ARGS[@]}"
        cmake --build "$PROJECT_DIR/llama.cpp/build" --target llama-server -j "$(nproc 2>/dev/null || sysctl -n hw.ncpu)"
    fi
fi

echo ""
echo "✓ Setup complete."
echo "  Next: bash scripts/download-model.sh <repo> <filename> [destination-name]"
echo "  Then: make server && make api"
