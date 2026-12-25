#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

if [ -f "$PROJECT_DIR/.env" ]; then
    source "$PROJECT_DIR/.env"
fi

echo "==> LiveTokens Setup"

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

if [ "${1:-}" = "--proxy-only" ]; then
    echo "Configuración local lista. Ejecuta make start para elegir un modelo."
    exit 0
fi

# llama.cpp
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

echo ""
echo "✓ Setup complete."
echo "  Next: download a model with  bash scripts/download-model.sh <hugging-face-repo> <filename>"
echo "  Then: make server && make api"
