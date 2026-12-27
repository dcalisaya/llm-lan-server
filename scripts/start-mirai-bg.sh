#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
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

MODEL_DIR="${MIRAI_MODEL:-}"
SERVED_MODEL_NAME="${MIRAI_SERVED_MODEL_NAME:-}"
CONTEXT_PROFILE="${MIRAI_CONTEXT_PROFILE:-auto}"
PORT="${LLAMA_PORT:-8080}"
HOST="127.0.0.1"
PID_FILE="$PROJECT_DIR/logs/server.pid"
STATE_FILE="$PROJECT_DIR/logs/server.env"
LOG_FILE="$PROJECT_DIR/logs/server.log"

if [ -z "$MODEL_DIR" ]; then
    echo "Error: set MIRAI_MODEL to a local uzu-format model directory." >&2
    exit 2
fi
case "$MODEL_DIR" in
    /*) ;;
    *) MODEL_DIR="$PROJECT_DIR/${MODEL_DIR#./}" ;;
esac
if [ ! -f "$MODEL_DIR/model.safetensors" ] || [ ! -f "$MODEL_DIR/config.json" ]; then
    echo "Error: $MODEL_DIR is not a uzu model directory (model.safetensors/config.json missing)." >&2
    exit 2
fi
if ! command -v mirai >/dev/null 2>&1; then
    echo "Error: mirai is not installed or is not on PATH." >&2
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
    echo "Error: port $PORT is already occupied by a process not owned by LLM Lan Server." >&2
    exit 1
fi

MIRAI_BIN="$(command -v mirai)"
MIRAI_VERSION="$("$MIRAI_BIN" --version 2>/dev/null | head -n 1 || true)"
MIRAI_VERSION="${MIRAI_VERSION:-unknown}"
# mirai server exposes no context flag; the engine sizes the window itself.
ARGS=(server --model "$MODEL_DIR" --host "$HOST" --port "$PORT")
nohup "$MIRAI_BIN" "${ARGS[@]}" >"$LOG_FILE" 2>&1 < /dev/null &
PID=$!
echo "$PID" > "$PID_FILE"
{
    echo "BACKEND=mirai"
    echo "MODEL_NAME=${SERVED_MODEL_NAME:-$(basename "$MODEL_DIR")}"
    echo "MODEL_ALIAS=${SERVED_MODEL_NAME:-$(basename "$MODEL_DIR")}"
    echo "MIRAI_MODEL=$MODEL_DIR"
    echo "MIRAI_SERVED_MODEL_NAME=$SERVED_MODEL_NAME"
    echo "MIRAI_VERSION=$MIRAI_VERSION"
    echo "LLAMA_HOST=$HOST"
    echo "LLAMA_PORT=$PORT"
    echo "LLAMA_CTX_SIZE=auto"
    echo "CONTEXT_PROFILE=$CONTEXT_PROFILE"
    echo "LLAMA_BIN=$MIRAI_BIN"
} > "$STATE_FILE"

sleep 0.5
if ! kill -0 "$PID" 2>/dev/null; then
    echo "Error: mirai failed to start. Last log lines:" >&2
    tail -n 30 "$LOG_FILE" >&2 || true
    rm -f "$PID_FILE" "$STATE_FILE"
    exit 1
fi

echo "mirai started in background (PID $PID) on $HOST:$PORT."
echo "  Model:   $MODEL_DIR"
echo "  Context: auto (engine-managed; prefix cache enabled)"
echo "  Public API: configured LLM Lan Server proxy on port ${API_PORT:-8082}"
echo "Log: $LOG_FILE"
