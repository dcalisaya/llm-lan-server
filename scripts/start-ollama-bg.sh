#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REQUESTED_MODEL_NAME="${MODEL_NAME:-}"
# Source .env without clobbering variables already set by the caller (same
# rule as start-server.sh), so LLAMA_PORT/LLAMA_HOST overrides survive.
if [ -f "$PROJECT_DIR/.env" ]; then
    while IFS='=' read -r key value; do
        [ -z "$key" ] && continue
        [[ "$key" == \#* ]] && continue
        [[ "${!key:+set}" == set ]] && continue
        export "$key=$value"
    done < "$PROJECT_DIR/.env"
fi
MODEL_NAME="${MODEL_NAME:-}"
if [ -n "$REQUESTED_MODEL_NAME" ]; then MODEL_NAME="$REQUESTED_MODEL_NAME"; fi

PID_FILE="$PROJECT_DIR/logs/server.pid"
STATE_FILE="$PROJECT_DIR/logs/server.env"
LOG_FILE="$PROJECT_DIR/logs/ollama.log"
mkdir -p "$PROJECT_DIR/logs"

if ! command -v ollama >/dev/null 2>&1; then
    echo "Error: the ollama CLI is not installed (console route: brew install ollama)." >&2
    exit 1
fi

# The daemon binds where the rest of the stack expects the backend, so the
# proxy, smoke and status keep working without extra configuration.
HOST="${LLAMA_HOST:-127.0.0.1}"
PORT="${LLAMA_PORT:-8080}"

# One backend owns the launch state at a time (project convention).
if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE" 2>/dev/null)" 2>/dev/null; then
    ACTIVE_BACKEND="$(sed -n 's/^BACKEND=//p' "$STATE_FILE" 2>/dev/null | head -n 1)"
    if [ "$ACTIVE_BACKEND" != ollama ]; then
        echo "Error: another inference backend is already running (PID $(cat "$PID_FILE"), BACKEND=${ACTIVE_BACKEND:-unknown})." >&2
        echo "Stop it first with scripts/stop-server.sh, or use a separate checkout." >&2
        exit 1
    fi
    echo "Ollama daemon already running (PID $(cat "$PID_FILE"))."
else
    rm -f "$PID_FILE" "$STATE_FILE"
    nohup env OLLAMA_HOST="${HOST}:${PORT}" ollama serve >"$LOG_FILE" 2>&1 < /dev/null &
    echo "$!" > "$PID_FILE"
    DAEMON_PID="$(cat "$PID_FILE")"
    echo -n "Loading Ollama daemon and waiting for http://${HOST}:${PORT}/api/version"
    ATTEMPT=0
    while [ "$ATTEMPT" -lt 60 ]; do
        if ! kill -0 "$DAEMON_PID" 2>/dev/null; then
            echo " failed"
            echo "Error: ollama serve exited during startup. Last log lines:" >&2
            tail -n 20 "$LOG_FILE" >&2 || true
            rm -f "$PID_FILE" "$STATE_FILE"
            exit 1
        fi
        if curl --fail --silent --max-time 1 "http://${HOST}:${PORT}/api/version" >/dev/null 2>&1; then
            echo " ready"
            break
        fi
        ATTEMPT=$((ATTEMPT + 1))
        if [ $((ATTEMPT % 10)) -eq 0 ]; then echo -n "."; fi
        sleep 0.5
    done
    if [ "$ATTEMPT" -ge 60 ]; then
        echo " timeout"
        echo "Error: the Ollama daemon did not become ready within 30 seconds (is port ${PORT} free?)." >&2
        kill "$DAEMON_PID" 2>/dev/null || true
        rm -f "$PID_FILE" "$STATE_FILE"
        exit 1
    fi
fi
DAEMON_PID="$(cat "$PID_FILE")"

# Model ownership stays with Ollama's own library: never download or pull
# automatically (permanent principle). Report the exact command instead.
if [ -n "$MODEL_NAME" ]; then
    if ! OLLAMA_HOST="${HOST}:${PORT}" ollama list 2>/dev/null |
        awk 'NR > 1 {print $1}' | grep -Fxq "$MODEL_NAME"; then
        echo "Error: model '$MODEL_NAME' is not in the local Ollama library." >&2
        echo "Download it yourself (the repository never downloads weights): ollama pull $MODEL_NAME" >&2
        exit 1
    fi
    echo "Model '$MODEL_NAME' is available; Ollama loads it on the first request."
fi

{
    echo "BACKEND=ollama"
    echo "MODEL_NAME=$MODEL_NAME"
    echo "MODEL_ALIAS=${MODEL_NAME:-ollama}"
    echo "LLAMA_HOST=$HOST"
    echo "LLAMA_PORT=$PORT"
} > "$STATE_FILE"

echo "Ollama started in background (PID $DAEMON_PID) on http://${HOST}:${PORT}."
echo "Log: $LOG_FILE"
