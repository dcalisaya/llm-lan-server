#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REQUESTED_MODEL_NAME="${MODEL_NAME:-}"
REQUESTED_CONTEXT_PROFILE="${CONTEXT_PROFILE:-}"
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
PID_FILE="$PROJECT_DIR/logs/server.pid"
STATE_FILE="$PROJECT_DIR/logs/server.env"
LOG_FILE="$PROJECT_DIR/logs/server.log"
MODEL_NAME="${MODEL_NAME:-}"
CONTEXT_PROFILE="${CONTEXT_PROFILE:-}"
if [ -n "$REQUESTED_MODEL_NAME" ]; then MODEL_NAME="$REQUESTED_MODEL_NAME"; fi
if [ -n "$REQUESTED_CONTEXT_PROFILE" ]; then CONTEXT_PROFILE="$REQUESTED_CONTEXT_PROFILE"; fi
mkdir -p "$PROJECT_DIR/logs"

if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    ACTIVE_BACKEND="$(sed -n 's/^BACKEND=//p' "$STATE_FILE" 2>/dev/null | head -n 1)"
    ACTIVE_BACKEND="${ACTIVE_BACKEND:-llama.cpp}"
    echo "$ACTIVE_BACKEND already running (PID $(cat "$PID_FILE"))."
    exit 0
fi
rm -f "$PID_FILE" "$STATE_FILE"

PORT="${LLAMA_PORT:-8080}"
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
    echo "Error: port $PORT is already occupied by a process not owned by this LLM Lan Server instance." >&2
    exit 1
fi

nohup env MODEL_NAME="$MODEL_NAME" CONTEXT_PROFILE="$CONTEXT_PROFILE" \
    bash "$PROJECT_DIR/scripts/start-server.sh" \
    >"$LOG_FILE" 2>&1 < /dev/null &
PID=$!
echo "$PID" > "$PID_FILE"

# Configuration failures happen immediately; first wait for published state.
ATTEMPT=0
while [ "$ATTEMPT" -lt 20 ]; do
    if ! kill -0 "$PID" 2>/dev/null; then
        echo "Error: llama.cpp failed to start. Last log lines:" >&2
        tail -n 20 "$LOG_FILE" >&2 || true
        rm -f "$PID_FILE" "$STATE_FILE"
        exit 1
    fi
    if [ -f "$STATE_FILE" ]; then break; fi
    ATTEMPT=$((ATTEMPT + 1))
    sleep 0.25
done

if [ ! -f "$STATE_FILE" ]; then
    echo "Error: llama.cpp did not publish startup state." >&2
    kill "$PID" 2>/dev/null || true
    rm -f "$PID_FILE"
    exit 1
fi

HOST=$(sed -n 's/^LLAMA_HOST=//p' "$STATE_FILE")
PORT=$(sed -n 's/^LLAMA_PORT=//p' "$STATE_FILE")
echo -n "Loading model and waiting for http://$HOST:$PORT/health"
ATTEMPT=0
while [ "$ATTEMPT" -lt 600 ]; do
    if ! kill -0 "$PID" 2>/dev/null; then
        echo " failed"
        echo "Error: llama.cpp exited during model loading. Last log lines:" >&2
        tail -n 30 "$LOG_FILE" >&2 || true
        rm -f "$PID_FILE" "$STATE_FILE"
        exit 1
    fi
    if curl --fail --silent --max-time 1 "http://$HOST:$PORT/health" >/dev/null 2>&1; then
        echo " ready"
        break
    fi
    ATTEMPT=$((ATTEMPT + 1))
    if [ $((ATTEMPT % 10)) -eq 0 ]; then echo -n "."; fi
    sleep 0.5
done

if [ "$ATTEMPT" -ge 600 ]; then
    echo " timeout"
    echo "Error: llama.cpp process is alive but did not become ready within 5 minutes." >&2
    exit 1
fi

echo "llama.cpp started in background (PID $PID)."
sed -n 's/^LLAMA_VERSION=/Version: /p; s/^MODEL_NAME=/Model: /p; s/^MODEL_ALIAS=/Alias: /p; s/^LLAMA_HOST=/Host: /p; s/^LLAMA_PORT=/Port: /p' "$STATE_FILE"
echo "Log: $LOG_FILE"
