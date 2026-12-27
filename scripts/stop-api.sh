#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Source .env without clobbering variables already set by the caller.
if [ -f "$PROJECT_DIR/.env" ]; then
    while IFS='=' read -r key value; do
        [ -z "$key" ] && continue
        [[ "$key" == \#* ]] && continue
        [[ "${!key:+set}" == set ]] && continue
        export "$key=$value"
    done < "$PROJECT_DIR/.env"
fi
PID_FILE="$PROJECT_DIR/logs/api.pid"
PORT="${API_PORT:-8082}"
PID=""
if [ -f "$PID_FILE" ]; then PID=$(cat "$PID_FILE"); fi

port_in_use() {
    if command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1
    elif command -v ss >/dev/null 2>&1; then
        ss -ltnH "sport = :$PORT" 2>/dev/null | grep -q LISTEN
    else
        return 1
    fi
}

LISTENING_BEFORE=false
if port_in_use; then LISTENING_BEFORE=true; fi

wait_for_stop() {
    local attempt=0
    while [ "$attempt" -lt 40 ]; do
        # Once an already-listening service releases its port, it is stopped
        # from the client's perspective even if macOS briefly retains a
        # zombie PID after shutdown.
        if ! kill -0 "$PID" 2>/dev/null; then
            if ! port_in_use; then return 0; fi
            return 1
        fi
        if [ "$LISTENING_BEFORE" = true ] && ! port_in_use; then return 0; fi
        attempt=$((attempt + 1))
        sleep 0.25
    done
    return 1
}

# Recover a missing or stale PID file only when the listener's working
# directory identifies this LLM Lan Server checkout. Never kill an arbitrary
# process merely because it owns the configured port.
if [ -n "$PID" ] && ! kill -0 "$PID" 2>/dev/null; then
    PID=""
fi
if [ -z "$PID" ] && port_in_use && command -v lsof >/dev/null 2>&1; then
    LISTENER_PID=$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -n 1 || true)
    if [ -n "$LISTENER_PID" ] && lsof -a -p "$LISTENER_PID" -d cwd -Fn 2>/dev/null \
        | grep -Fqx "n$PROJECT_DIR"; then
        PID="$LISTENER_PID"
    fi
fi

if [ -z "$PID" ]; then
    if port_in_use; then
        echo "Error: port $PORT is occupied, but its process is not a verified LLM Lan Server API." >&2
        exit 1
    fi
    echo "No LLM Lan Server API found on port $PORT."
    rm -f "$PID_FILE"
    exit 0
fi

if ! kill -0 "$PID" 2>/dev/null; then
    echo "API process $PID is not running."
    if port_in_use; then
        echo "Error: port $PORT is still occupied after the recorded process exited." >&2
        exit 1
    fi
    rm -f "$PID_FILE"
    exit 0
fi

echo "Stopping LLM Lan Server API (PID $PID) on port $PORT..."
kill -TERM "$PID"
if wait_for_stop; then
    echo "✓ Stopped."
    rm -f "$PID_FILE"
    exit 0
fi

echo "API process $PID did not stop after 10 seconds; sending SIGKILL." >&2
kill -KILL "$PID" 2>/dev/null || true
ATTEMPT=0
while port_in_use && [ "$ATTEMPT" -lt 20 ]; do
    ATTEMPT=$((ATTEMPT + 1))
    sleep 0.25
done
if port_in_use; then
    echo "Error: port $PORT is still occupied after forcing API shutdown." >&2
    exit 1
fi
echo "✓ Stopped (forced)."
rm -f "$PID_FILE"
