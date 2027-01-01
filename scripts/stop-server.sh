#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$PROJECT_DIR/scripts/load-env.sh"
load_env_file "$PROJECT_DIR/.env"
PORT="${LLAMA_PORT:-8080}"
PID_FILE="$PROJECT_DIR/logs/server.pid"
PID=""
BACKEND="llama.cpp"
if [ -f "$PROJECT_DIR/logs/server.env" ]; then
    BACKEND=$(sed -n 's/^BACKEND=//p' "$PROJECT_DIR/logs/server.env" | head -n 1)
    BACKEND="${BACKEND:-llama.cpp}"
fi
if [ -f "$PID_FILE" ]; then PID=$(cat "$PID_FILE"); fi

source "$PROJECT_DIR/scripts/listener-guard.sh"

wait_for_stop() {
    local attempt=0
    while [ "$attempt" -lt 40 ]; do
        # Splash also reserves the port by PID. Its next launch can be
        # refused after the socket closes until macOS reaps the old PID.
        if ! kill -0 "$PID" 2>/dev/null; then
            if ! port_in_use; then return 0; fi
            return 1
        fi
        if [ "$BACKEND" != splash ] && [ "$LISTENING_BEFORE" = true ] && ! port_in_use; then
            return 0
        fi
        attempt=$((attempt + 1))
        sleep 0.25
    done
    return 1
}

if [ -z "$PID" ]; then
    if port_in_use; then
            echo "Error: port $PORT is occupied, but its process is not a verified LLM LAN Server backend." >&2
        exit 1
    fi
    echo "No LLM LAN Server $BACKEND process found on port $PORT."
else
    echo "Stopping $BACKEND server (PID $PID) on port $PORT..."
    kill -TERM "$PID"
    if wait_for_stop; then
        echo "✓ Stopped."
        rm -f "$PID_FILE" "$PROJECT_DIR/logs/server.env"
        exit 0
    fi

    if [ "$BACKEND" = splash ] && ! port_in_use &&
        [[ "$(ps -p "$PID" -o stat= 2>/dev/null || true)" =~ ^[[:space:]]*Z ]]; then
        echo "Splash closed port $PORT, but its old PID $PID has not been reaped. Retry the switch shortly." >&2
        exit 1
    fi
    echo "$BACKEND process $PID did not stop after 10 seconds; sending SIGKILL." >&2
    verify_listener
    kill -KILL "$PID" 2>/dev/null || true
    ATTEMPT=0
    while port_in_use && [ "$ATTEMPT" -lt 20 ]; do
        ATTEMPT=$((ATTEMPT + 1))
        sleep 0.25
    done
    if port_in_use; then
        echo "Error: port $PORT is still occupied after forcing backend shutdown." >&2
        exit 1
    fi
    echo "✓ Stopped (forced)."
fi
rm -f "$PID_FILE" "$PROJECT_DIR/logs/server.env"
