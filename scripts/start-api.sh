#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
source "$PROJECT_DIR/.venv/bin/activate" 2>/dev/null || true
# Source .env without clobbering variables already set by the caller (same
# rule as start-server.sh), so API_HOST/API_PORT overrides survive.
if [ -f "$PROJECT_DIR/.env" ]; then
    while IFS='=' read -r key value; do
        [ -z "$key" ] && continue
        [[ "$key" == \#* ]] && continue
        [[ "${!key:+set}" == set ]] && continue
        export "$key=$value"
    done < "$PROJECT_DIR/.env"
fi

HOST="${API_HOST:-127.0.0.1}"
PORT="${API_PORT:-8082}"
source "$SCRIPT_DIR/api-host-guard.sh"
check_api_bind "$HOST" "${LIVETOKENS_API_KEY:-}"
PID_FILE="$PROJECT_DIR/logs/api.pid"
LOG_FILE="$PROJECT_DIR/logs/api.log"
mkdir -p "$PROJECT_DIR/logs"

if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    echo "LLM LAN Server API already running (PID $(cat "$PID_FILE"))."
    exit 0
fi
rm -f "$PID_FILE"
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
    echo "Error: port $PORT is already occupied by a process not owned by this LLM LAN Server instance." >&2
    exit 1
fi
PYTHON="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then PYTHON="python3"; fi

nohup "$PYTHON" -m uvicorn src.server.app:app --host "$HOST" --port "$PORT" \
    >"$LOG_FILE" 2>&1 < /dev/null &
PID=$!
echo "$PID" > "$PID_FILE"
sleep 0.5
if ! kill -0 "$PID" 2>/dev/null; then
    echo "Error: LLM LAN Server API failed to start. Last log lines:" >&2
    tail -n 20 "$LOG_FILE" >&2 || true
    rm -f "$PID_FILE"
    exit 1
fi
echo "LLM LAN Server API started in background (PID $(cat "$PID_FILE")) on $HOST:$PORT."
echo "Log: $LOG_FILE"
