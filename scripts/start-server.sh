#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

source "$PROJECT_DIR/.venv/bin/activate" 2>/dev/null || true
# Source .env without clobbering variables already set by the caller; empty
# .env entries (e.g. LLAMA_N_CPU_MOE=) must not override an explicit value.
if [ -f "$PROJECT_DIR/.env" ]; then
    while IFS='=' read -r key value; do
        [ -z "$key" ] && continue
        [[ "$key" == \#* ]] && continue
        [[ "${!key:+set}" == set ]] && continue
        export "$key=$value"
    done < "$PROJECT_DIR/.env"
fi

# Optional model key override. Without it, server.active_model is used.
MODEL_NAME="${MODEL_NAME:-${LLAMA_MODEL_NAME:-${1:-}}}"
export MODEL_NAME
CONTEXT_PROFILE="${CONTEXT_PROFILE:-}"
export CONTEXT_PROFILE

# Load active model from config without shell interpolation in Python source.
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON_BIN" ]; then PYTHON_BIN="python3"; fi
if ! ACTIVE_MODEL=$("$PYTHON_BIN" - <<'PY'
import os
from src.server.config import get_effective_profile, get_model_config, get_server_config
# One effective profile drives every llama.cpp argument so config, the server,
# and this script stay in sync (see src/server/config.py::get_effective_profile).
profile = get_effective_profile(os.getenv('MODEL_NAME') or None)
model_cfg = get_model_config(os.getenv('MODEL_NAME') or None)
scfg = get_server_config()
print(model_cfg['path'])
print(model_cfg.get('alias', model_cfg['name']))
print(profile['ctx_size'])
print(profile['n_gpu_layers'])
print(scfg['host'])
print(scfg['port'])
print(profile['threads'])
print(profile['batch_size'])
print(profile['ubatch_size'])
print(profile['parallel'])
print(str(profile['flash_attn']).lower())
print(profile['cache_type_k'])
print(profile['cache_type_v'])
print(str(profile['reasoning']).lower())
print(profile['reasoning_effort'])
print(profile['reasoning_budget'])
print(str(profile['reasoning_preserve']).lower())
print(profile['n_cpu_moe'])
print(profile['spec_type'])
print(profile['spec_draft_n_max'])
print(profile['override_tensor'])
print(str(scfg.get('metrics', False)).lower())
print(str(profile['vision']).lower())
print(profile['mmproj'])
print(model_cfg['name'])
print(scfg['api_port'])
print(model_cfg.get('llama_cpp_path', ''))
print(profile['draft_model'])
print(profile['ple_file'])
PY
); then
    echo "Error: could not load model config" >&2
    exit 1
fi

MODEL_PATH=$(echo "$ACTIVE_MODEL" | sed -n '1p')
MODEL_ALIAS=$(echo "$ACTIVE_MODEL" | sed -n '2p')
CTX_SIZE=$(echo "$ACTIVE_MODEL" | sed -n '3p')
N_GPU_LAYERS=$(echo "$ACTIVE_MODEL" | sed -n '4p')
HOST=$(echo "$ACTIVE_MODEL" | sed -n '5p')
PORT=$(echo "$ACTIVE_MODEL" | sed -n '6p')
THREADS=$(echo "$ACTIVE_MODEL" | sed -n '7p')
BATCH_SIZE=$(echo "$ACTIVE_MODEL" | sed -n '8p')
UBATCH_SIZE=$(echo "$ACTIVE_MODEL" | sed -n '9p')
PARALLEL=$(echo "$ACTIVE_MODEL" | sed -n '10p')
FLASH_ATTN=$(echo "$ACTIVE_MODEL" | sed -n '11p')
CACHE_TYPE_K=$(echo "$ACTIVE_MODEL" | sed -n '12p')
CACHE_TYPE_V=$(echo "$ACTIVE_MODEL" | sed -n '13p')
REASONING=$(echo "$ACTIVE_MODEL" | sed -n '14p')
REASONING_EFFORT=$(echo "$ACTIVE_MODEL" | sed -n '15p')
REASONING_BUDGET=$(echo "$ACTIVE_MODEL" | sed -n '16p')
REASONING_PRESERVE=$(echo "$ACTIVE_MODEL" | sed -n '17p')
N_CPU_MOE=$(echo "$ACTIVE_MODEL" | sed -n '18p')
SPEC_TYPE=$(echo "$ACTIVE_MODEL" | sed -n '19p')
SPEC_DRAFT_N_MAX=$(echo "$ACTIVE_MODEL" | sed -n '20p')
OVERRIDE_TENSOR=$(echo "$ACTIVE_MODEL" | sed -n '21p')
METRICS=$(echo "$ACTIVE_MODEL" | sed -n '22p')
VISION=$(echo "$ACTIVE_MODEL" | sed -n '23p')
MMPROJ=$(echo "$ACTIVE_MODEL" | sed -n '24p')
RESOLVED_MODEL_NAME=$(echo "$ACTIVE_MODEL" | sed -n '25p')
API_PORT=$(echo "$ACTIVE_MODEL" | sed -n '26p')
MODEL_LLAMA_CPP_PATH=$(echo "$ACTIVE_MODEL" | sed -n '27p')
DRAFT_MODEL_PATH=$(echo "$ACTIVE_MODEL" | sed -n '28p')
PLE_FILE=$(echo "$ACTIVE_MODEL" | sed -n '29p')

if [ -n "$CONTEXT_PROFILE" ]; then
    CONTEXT_PROFILE_LABEL="$CONTEXT_PROFILE"
else
    CONTEXT_PROFILE_LABEL="ctx-${CTX_SIZE}"
fi

# Resolve the engine with the shared resolver (ADR-001 D1): environment ->
# model registry -> PATH -> local build. No duplicated Bash rules here; the
# same module backs setup.sh, status.py and the Lab panel.
ENGINE_ARGS=(--fields)
if [ -n "$MODEL_NAME" ]; then ENGINE_ARGS+=(--model "$MODEL_NAME"); fi
ENGINE_OUT=$("$PYTHON_BIN" "$PROJECT_DIR/src/server/engine.py" "${ENGINE_ARGS[@]}" 2>/dev/null || true)
LLAMA_BIN=$(printf '%s\n' "$ENGINE_OUT" | sed -n '1p')
ENGINE_SOURCE=$(printf '%s\n' "$ENGINE_OUT" | sed -n '2p')
ENGINE_REASON=$(printf '%s\n' "$ENGINE_OUT" | sed -n '3p')

if [ -z "$LLAMA_BIN" ]; then
    if [ "${DRY_RUN:-false}" = true ]; then
        # A dry run only emits resolved arguments; keep a placeholder path.
        LLAMA_BIN="$PROJECT_DIR/llama.cpp/build/bin/llama-server"
        ENGINE_SOURCE="unresolved"
        ENGINE_REASON="no usable engine found (dry run)"
    else
        echo "Error: no usable llama.cpp engine found." >&2
        [ -n "$ENGINE_REASON" ] && echo "$ENGINE_REASON" >&2
        echo "Install one (e.g. brew install llama.cpp), point LLAMA_CPP_PATH" >&2
        echo "at an existing binary, or run bash scripts/setup.sh to build." >&2
        exit 1
    fi
fi

if [ "${DRY_RUN:-false}" = true ]; then
    LLAMA_VERSION="dry-run"
else
    if [ ! -x "$LLAMA_BIN" ]; then
        echo "Error: llama-server binary not executable: $LLAMA_BIN"
        exit 1
    fi

    if [ ! -f "$MODEL_PATH" ]; then
        echo "Error: Model file not found: $MODEL_PATH"
        echo "Download the artifact with: bash scripts/download-model.sh <repo> <filename>"
        exit 1
    fi

    LLAMA_VERSION_OUTPUT=$("$LLAMA_BIN" --version 2>&1)
    # llama.cpp may print an init line before its version banner.
    LLAMA_VERSION=$(echo "$LLAMA_VERSION_OUTPUT" | sed -n 's/^\(version: .*\)$/\1/p' | head -n 1)
    if [ -z "$LLAMA_VERSION" ]; then
        LLAMA_VERSION=$(echo "$LLAMA_VERSION_OUTPUT" | sed -n '1p')
    fi
fi

mkdir -p "$PROJECT_DIR/logs"

# Publish startup state only for a real start; a dry run must not touch the
# running backend's recorded state (logs/server.env).
if [ "${DRY_RUN:-false}" != true ]; then
    {
        echo "BACKEND=llama.cpp"
        echo "MODEL_NAME=$RESOLVED_MODEL_NAME"
        echo "MODEL_ALIAS=$MODEL_ALIAS"
        echo "MODEL_PATH=$MODEL_PATH"
        echo "LLAMA_HOST=$HOST"
        echo "LLAMA_PORT=$PORT"
        echo "LLAMA_VERSION=$LLAMA_VERSION"
        echo "LLAMA_BIN=$LLAMA_BIN"
        echo "LLAMA_ENGINE_SOURCE=$ENGINE_SOURCE"
        echo "LLAMA_CTX_SIZE=$CTX_SIZE"
        echo "CONTEXT_PROFILE=$CONTEXT_PROFILE_LABEL"
        echo "PLE_FILE=$PLE_FILE"
    } > "$PROJECT_DIR/logs/server.env"
fi

print_server_summary() {
    echo "Starting llama.cpp server..."
    echo "  Version: $LLAMA_VERSION"
    echo "  Binary:  $LLAMA_BIN ($ENGINE_SOURCE)"
    echo "  Model:   $MODEL_ALIAS ($MODEL_PATH)"
    echo "  Address: $HOST:$PORT"
    echo "  Context: $CTX_SIZE | GPU layers: $N_GPU_LAYERS | Threads: $THREADS"
    echo "  Context profile: $CONTEXT_PROFILE_LABEL"
    echo "  Batch: $BATCH_SIZE/$UBATCH_SIZE | Slots: $PARALLEL | Flash Attention: $FLASH_ATTN"
    if [ "$SPEC_TYPE" = none ] || [ -z "$SPEC_TYPE" ]; then
        echo "  Decode: standard"
    else
        echo "  Speculative: $SPEC_TYPE (draft max $SPEC_DRAFT_N_MAX)"
        if [ -n "$DRAFT_MODEL_PATH" ] && [ "$DRAFT_MODEL_PATH" != "$MODEL_PATH" ]; then
            echo "  Draft model: $DRAFT_MODEL_PATH"
        fi
    fi
    if [ -n "$PLE_FILE" ]; then
        echo "  PLE:     $PLE_FILE"
    fi
    echo "  Vision: $([ "$VISION" = true ] && echo on || echo off) | mmproj: $([ -n "$MMPROJ" ] && echo "$MMPROJ" || echo 'disabled')"
    echo "  Backend: http://$HOST:$PORT/v1"
    echo "  Public:  http://127.0.0.1:$API_PORT/v1 (after API proxy starts)"
    echo "  Client:  provider=llm-lan-server model=llm-lan-server/$MODEL_ALIAS"
    echo ""
}

ARGS=( \
    --model "$MODEL_PATH" \
    --alias "$MODEL_ALIAS" \
    --host "$HOST" \
    --port "$PORT" \
    --ctx-size "$CTX_SIZE" \
    --n-gpu-layers "$N_GPU_LAYERS" \
    --threads "$THREADS" \
    --batch-size "$BATCH_SIZE" \
    --ubatch-size "$UBATCH_SIZE" \
    --parallel "$PARALLEL" \
    --flash-attn "$([ "$FLASH_ATTN" = true ] && echo on || echo off)" \
    --cache-type-k "$CACHE_TYPE_K" \
    --cache-type-v "$CACHE_TYPE_V" \
    --reasoning "$([ "$REASONING" = true ] && echo on || echo off)" \
    --reasoning-effort "$REASONING_EFFORT" \
    --reasoning-budget "$REASONING_BUDGET"
)

if [ -n "$PLE_FILE" ]; then
    if [ ! -s "$PLE_FILE" ]; then
        echo "Error: PLE file not found or empty: $PLE_FILE" >&2
        exit 1
    fi
    ARGS+=(--ple "$PLE_FILE")
fi

# (draft_model equal to the target model is skipped). External-draft types such
# as draft-dflash require --spec-draft-model and fail fast when the file is
# missing instead of letting llama-server abort after model load.
if [ "$SPEC_TYPE" != none ] && [ -n "$SPEC_TYPE" ]; then
    ARGS+=(--spec-type "$SPEC_TYPE" --spec-draft-n-max "$SPEC_DRAFT_N_MAX")
    if [ -n "$DRAFT_MODEL_PATH" ] && [ "$DRAFT_MODEL_PATH" != "$MODEL_PATH" ]; then
        if [ ! -f "$DRAFT_MODEL_PATH" ]; then
            echo "Error: draft model file not found: $DRAFT_MODEL_PATH" >&2
            exit 1
        fi
        ARGS+=(--spec-draft-model "$DRAFT_MODEL_PATH")
    fi
fi

if [ -n "$OVERRIDE_TENSOR" ]; then
    ARGS+=(--override-tensor "$OVERRIDE_TENSOR")
fi

# Vision support requires the companion mmproj projector file. It is emitted
# only when the model declares one and the file is present; otherwise images
# are rejected so clients fail fast instead of silently getting text output.
if [ "$VISION" = true ]; then
    if [ -n "$MMPROJ" ] && [ -s "$MMPROJ" ]; then
        ARGS+=(--mmproj "$MMPROJ")
    else
        echo "Warning: vision requested but a valid mmproj was not loaded: $MMPROJ" >&2
    fi
fi

if [ "$N_CPU_MOE" -gt 0 ]; then
    ARGS+=(--n-cpu-moe "$N_CPU_MOE")
fi

# --reasoning-preserve is a boolean toggle (on/off via --no-reasoning-preserve),
# not a value flag, so emit the bare flag only when the profile requests it.
if [ "$REASONING_PRESERVE" = true ]; then
    ARGS+=(--reasoning-preserve)
else
    ARGS+=(--no-reasoning-preserve)
fi

if [ "$METRICS" = true ]; then
    ARGS+=(--metrics)
fi

if [ "${DRY_RUN:-false}" = true ]; then
    # Human summary to stderr; the resolved llama.cpp arguments one per line to
    # stdout (machine-readable) so tests compare them as tokens, not substrings.
    print_server_summary >&2
    echo "# ARGS"
    for _arg in "${ARGS[@]}"; do
        printf '%s\n' "$_arg"
    done
    exit 0
fi

print_server_summary

exec "$LLAMA_BIN" "${ARGS[@]}"
