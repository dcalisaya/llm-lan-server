#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
_CALLER_EXTRA_SET="${SPLASH_EXTRA_ARGS+set}"
_CALLER_EXTRA_VAL="${SPLASH_EXTRA_ARGS:-}"
# Source .env without clobbering variables already set by the caller (same
# rule as start-server.sh), so port/host overrides survive.
if [ -f "$PROJECT_DIR/.env" ]; then
    while IFS='=' read -r key value; do
        [ -z "$key" ] && continue
        [[ "$key" == \#* ]] && continue
        [[ "${!key:+set}" == set ]] && continue
        export "$key=$value"
    done < "$PROJECT_DIR/.env"
fi
if [ "$_CALLER_EXTRA_SET" = set ]; then
    SPLASH_EXTRA_ARGS="$_CALLER_EXTRA_VAL"
fi

MODEL="${SPLASH_MODEL:-}"
SERVED_MODEL_NAMES="${SPLASH_SERVED_MODEL_NAMES:-}"
CONTEXT_SIZE="${SPLASH_CONTEXT_SIZE:-65536}"
CONTEXT_PROFILE="${SPLASH_CONTEXT_PROFILE:-context-64k}"
EXPERT_MEMORY="${SPLASH_EXPERT_MEMORY:-}"
LANGUAGE_ONLY="${SPLASH_LANGUAGE_ONLY:-0}"
MAX_MEMORY="${SPLASH_MAX_MEMORY:-}"
MAX_CONCURRENT_REQUESTS="${SPLASH_MAX_CONCURRENT_REQUESTS:-}"
KV_FORMAT="${SPLASH_KV_FORMAT:-}"
STARTUP_TIMEOUT="${SPLASH_STARTUP_TIMEOUT:-1800}"
# Space-separated extra Splash flags, e.g.
# SPLASH_EXTRA_ARGS="--sampling-default repetition_penalty=1.05" (loop
# mitigation for low-bit quantizations).
SPLASH_EXTRA_ARGS="${SPLASH_EXTRA_ARGS:-}"
EXTRA=()
if [ -n "$SPLASH_EXTRA_ARGS" ]; then
    # Intentional word splitting: the value is a space-separated flag list.
    # shellcheck disable=SC2206
    EXTRA=( $SPLASH_EXTRA_ARGS )
fi
PORT="${LLAMA_PORT:-8080}"
HOST="127.0.0.1"
PID_FILE="$PROJECT_DIR/logs/server.pid"
STATE_FILE="$PROJECT_DIR/logs/server.env"
LOG_FILE="$PROJECT_DIR/logs/server.log"

if [ -z "$MODEL" ]; then
    echo "Error: set SPLASH_MODEL to an upstream Splash-compatible model ID." >&2
    exit 2
fi
if ! [[ "$CONTEXT_SIZE" =~ ^[0-9]+$ ]]; then
    echo "Error: SPLASH_CONTEXT_SIZE must be a positive token count." >&2
    exit 2
fi
if ! [[ "$STARTUP_TIMEOUT" =~ ^[0-9]+$ ]] || [ "$STARTUP_TIMEOUT" -le 0 ]; then
    echo "Error: SPLASH_STARTUP_TIMEOUT must be a positive number of seconds." >&2
    exit 2
fi
if [ -n "$EXPERT_MEMORY" ] && [ "$EXPERT_MEMORY" != "12G" ] && [ "$EXPERT_MEMORY" != "14G" ]; then
    echo "Error: SPLASH_EXPERT_MEMORY must be 12G or 14G." >&2
    exit 2
fi
if [ "$LANGUAGE_ONLY" != "0" ] && [ "$LANGUAGE_ONLY" != "1" ]; then
    echo "Error: SPLASH_LANGUAGE_ONLY must be 0 or 1." >&2
    exit 2
fi
if [ -n "$MAX_MEMORY" ] && ! [[ "$MAX_MEMORY" =~ ^[1-9][0-9]*([KMG])?$ ]]; then
    echo "Error: SPLASH_MAX_MEMORY must be a positive size such as 24G." >&2
    exit 2
fi
if [ -n "$MAX_CONCURRENT_REQUESTS" ] && ! [[ "$MAX_CONCURRENT_REQUESTS" =~ ^[1-8]$ ]]; then
    echo "Error: SPLASH_MAX_CONCURRENT_REQUESTS must be an integer from 1 to 8." >&2
    exit 2
fi
if [ -n "$KV_FORMAT" ] && [ "$KV_FORMAT" != "int8" ] && [ "$KV_FORMAT" != "bf16" ] && [ "$KV_FORMAT" != "nvfp4" ]; then
    echo "Error: SPLASH_KV_FORMAT must be int8, bf16, or nvfp4." >&2
    exit 2
fi
if ! command -v splash >/dev/null 2>&1; then
    echo "Error: Splash is not installed or is not on PATH." >&2
    exit 1
fi

mkdir -p "$PROJECT_DIR/logs"
if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    echo "An inference backend is already running (PID $(cat "$PID_FILE"))." >&2
    exit 1
fi
rm -f "$PID_FILE" "$STATE_FILE"

port_in_use() {
    if command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$1" -sTCP:LISTEN -t >/dev/null 2>&1
    elif command -v ss >/dev/null 2>&1; then
        ss -ltnH "sport = :$1" 2>/dev/null | grep -q LISTEN
    else
        return 1
    fi
}

if port_in_use "$PORT"; then
    echo "Error: port $PORT is already occupied by a process not owned by LLM LAN Server." >&2
    exit 1
fi

SPLASH_BIN="$(command -v splash)"
SPLASH_VERSION="$(brew list --versions splash 2>/dev/null | awk '{print $2}' || true)"
SPLASH_VERSION="${SPLASH_VERSION:-unknown}"
ARGS=(serve --model "$MODEL" --host "$HOST" --port "$PORT" --max-context "$CONTEXT_SIZE")
if [ -n "$EXPERT_MEMORY" ]; then
    ARGS+=(--expert-memory "$EXPERT_MEMORY")
fi
if [ -n "$MAX_MEMORY" ]; then
    ARGS+=(--max-memory "$MAX_MEMORY")
fi
if [ -n "$MAX_CONCURRENT_REQUESTS" ]; then
    ARGS+=(--max-concurrent-requests "$MAX_CONCURRENT_REQUESTS")
fi
if [ -n "$KV_FORMAT" ]; then
    ARGS+=(--kv-format "$KV_FORMAT")
fi
if [ "$LANGUAGE_ONLY" = "1" ]; then
    ARGS+=(--language-only)
fi
PRIMARY_ALIAS="$MODEL"
if [ -n "$SERVED_MODEL_NAMES" ]; then
    IFS=',' read -r -a ALIASES <<< "$SERVED_MODEL_NAMES"
    for alias in "${ALIASES[@]}"; do
        [ -n "$alias" ] || continue
        ARGS+=(--served-model-name "$alias")
    done
    PRIMARY_ALIAS="${ALIASES[0]}"
fi
# Explicit local Splash bundles use the same registry when launched or restored.
PYTHON="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then PYTHON=python3; fi
LOCAL_ASSETS=$("$PYTHON" - "$PROJECT_DIR/config/models.yaml" "$MODEL" "$PRIMARY_ALIAS" <<'PYTHON_CODE'
from pathlib import Path
import sys

import yaml

registry = Path(sys.argv[1])
if registry.is_file():
    models = (yaml.safe_load(registry.read_text()) or {}).get("models", {})
    matches = [
        cfg for key, cfg in models.items()
        if cfg.get("splash_model") == sys.argv[2] and cfg.get("splash_local_draft")
        and sys.argv[3] in (sys.argv[2], cfg.get("alias", key))
    ]
    if len(matches) > 1:
        sys.exit("Multiple local Splash profiles match this model. Specify a served alias.")
    if matches:
        model = matches[0]
        root = registry.parent.parent
        weights = root / model["path"]
        draft = root / model["splash_local_draft"]
        projector = root / model["mmproj"] if model.get("mmproj") else None
        required = [weights, draft / "config.json", draft / "model.safetensors"]
        if model.get("ple_file"):
            required.append(root / model["ple_file"])
        if projector:
            required.append(projector)
        missing = [str(path) for path in required if not path.is_file() or not path.stat().st_size]
        if missing:
            sys.exit("Missing local Splash assets: " + ", ".join(missing))
        # Local MLX directories are registered via their config.json so generic
        # file checks work; Splash expects the directory itself for --model-dir.
        if weights.name == "config.json":
            model_dir = weights.parent
            if not any(model_dir.glob("*.safetensors")):
                sys.exit(f"Missing local Splash MLX safetensors in: {model_dir}")
        else:
            model_dir = weights
        print("--model-dir", model_dir, "--draft-model", draft, "--offline", sep="\n")
        if projector:
            print("--mmproj", projector, sep="\n")
PYTHON_CODE
)
if [ -n "$LOCAL_ASSETS" ]; then
    while IFS= read -r arg; do ARGS+=("$arg"); done <<< "$LOCAL_ASSETS"
fi
if [ ${#EXTRA[@]} -gt 0 ]; then
    ARGS+=("${EXTRA[@]}")
fi
nohup "$SPLASH_BIN" "${ARGS[@]}" >"$LOG_FILE" 2>&1 < /dev/null &
PID=$!
echo "$PID" > "$PID_FILE"
{
    echo "BACKEND=splash"
    echo "MODEL_NAME=$MODEL"
    echo "MODEL_ALIAS=$PRIMARY_ALIAS"
    echo "SPLASH_MODEL=$MODEL"
    echo "SPLASH_SERVED_MODEL_NAMES=$SERVED_MODEL_NAMES"
    echo "SPLASH_EXPERT_MEMORY=$EXPERT_MEMORY"
    echo "SPLASH_LANGUAGE_ONLY=$LANGUAGE_ONLY"
    echo "SPLASH_MAX_MEMORY=$MAX_MEMORY"
    echo "SPLASH_MAX_CONCURRENT_REQUESTS=$MAX_CONCURRENT_REQUESTS"
    echo "SPLASH_KV_FORMAT=$KV_FORMAT"
    echo "SPLASH_VERSION=$SPLASH_VERSION"
    echo "SPLASH_EXTRA_ARGS=$SPLASH_EXTRA_ARGS"
    echo "LLAMA_HOST=$HOST"
    echo "LLAMA_PORT=$PORT"
    echo "LLAMA_CTX_SIZE=$CONTEXT_SIZE"
    echo "CONTEXT_PROFILE=$CONTEXT_PROFILE"
    echo "LLAMA_BIN=$SPLASH_BIN"
} > "$STATE_FILE"

echo -n "Loading Splash model and waiting for http://$HOST:$PORT/ready"
ATTEMPT=0
while [ "$ATTEMPT" -lt "$STARTUP_TIMEOUT" ]; do
    if ! kill -0 "$PID" 2>/dev/null; then
        echo " failed"
        echo "Error: Splash exited before becoming ready. Last log lines:" >&2
        tail -n 40 "$LOG_FILE" >&2 || true
        rm -f "$PID_FILE" "$STATE_FILE"
        exit 1
    fi
    if curl --fail --silent --max-time 2 "http://$HOST:$PORT/ready" >/dev/null 2>&1; then
        echo " ready"
        break
    fi
    ATTEMPT=$((ATTEMPT + 1))
    if [ $((ATTEMPT % 10)) -eq 0 ]; then echo -n "."; fi
    sleep 1
done

if [ "$ATTEMPT" -ge "$STARTUP_TIMEOUT" ]; then
    echo " timeout"
    echo "Error: Splash stayed alive but did not become ready within ${STARTUP_TIMEOUT}s. Last log lines:" >&2
    tail -n 40 "$LOG_FILE" >&2 || true
    kill -TERM "$PID" 2>/dev/null || true
    rm -f "$PID_FILE" "$STATE_FILE"
    exit 1
fi

echo "Splash started in background (PID $PID) on $HOST:$PORT."
echo "  Model:   $MODEL"
echo "  Context: $CONTEXT_SIZE"
if [ -n "$MAX_MEMORY" ]; then echo "  Memory:  $MAX_MEMORY"; fi
if [ -n "$MAX_CONCURRENT_REQUESTS" ]; then echo "  Concurrent requests: $MAX_CONCURRENT_REQUESTS"; fi
if [ -n "$KV_FORMAT" ]; then echo "  KV format: $KV_FORMAT"; fi
echo "  Public API: configured LLM LAN Server proxy on port ${API_PORT:-8082}"
echo "Log: $LOG_FILE"
