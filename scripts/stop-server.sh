#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$PROJECT_DIR/.env" 2>/dev/null || true
PORT="${LLAMA_PORT:-8080}"
PID_FILE="$PROJECT_DIR/logs/server.pid"
PID=""
BACKEND="llama.cpp"
if [ -f "$PROJECT_DIR/logs/server.env" ]; then
    BACKEND=$(sed -n 's/^BACKEND=//p' "$PROJECT_DIR/logs/server.env" | head -n 1)
    BACKEND="${BACKEND:-llama.cpp}"
fi
if [ -f "$PID_FILE" ]; then PID=$(cat "$PID_FILE"); fi

SERVER_BIN="${LLAMA_CPP_PATH:-$PROJECT_DIR/llama.cpp/build/bin/llama-server}"
case "$SERVER_BIN" in
    /*) ;;
    *) SERVER_BIN="$PROJECT_DIR/${SERVER_BIN#./}" ;;
esac

port_in_use() {
    if command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1
    elif command -v ss >/dev/null 2>&1; then
        ss -ltnH "sport = :$PORT" 2>/dev/null | grep -q LISTEN
    else
        return 1
    fi
}

# Listener PIDs for the port, via lsof or an ss fallback (lsof may be absent).
listener_pids() {
    if command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | sort -u
    elif command -v ss >/dev/null 2>&1; then
        ss -ltnpH "sport = :$PORT" 2>/dev/null |
            grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u
    fi
}

STATE_BACKEND="$(sed -n 's/^BACKEND=//p' "$PROJECT_DIR/logs/server.env" 2>/dev/null | head -n 1 || true)"

LISTENING_BEFORE=false
if port_in_use; then LISTENING_BEFORE=true; fi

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

# Recover a listener after missing or stale launch metadata. A Splash worker
# runs as Python, so require both this checkout and its Splash command line.
is_local_splash() {
    local listener="$1" cwd command_line
    cwd=$(lsof -a -p "$listener" -d cwd -Fn 2>/dev/null |
        sed -n 's/^n//p' || true)
    [ "$cwd" = "$PROJECT_DIR" ] || return 1
    command_line=$(ps -ww -p "$listener" -o command= 2>/dev/null) || return 1
    case "$command_line" in
        */splash/*/libexec/python/bin/python3*" -m server.server "*" --binary "*/splash/*/libexec/engine/splash*)
            return 0 ;;
        *) return 1 ;;
    esac
}

if ! [[ "$PID" =~ ^[1-9][0-9]*$ ]] || ! kill -0 "$PID" 2>/dev/null; then
    PID=""
fi
if [ "$LISTENING_BEFORE" = true ]; then
    LISTENER_PID=$(listener_pids)
    if ! [[ "$LISTENER_PID" =~ ^[1-9][0-9]*$ ]]; then
        PID=""
    elif [ "$PID" != "$LISTENER_PID" ]; then
        PID=""
        if is_local_splash "$LISTENER_PID"; then
            BACKEND=splash
            PID="$LISTENER_PID"
        elif [ "$BACKEND" = ollama ] &&
            ps -ww -p "$LISTENER_PID" -o command= 2>/dev/null | grep -q "ollama serve"; then
            # Ollama daemon started by start-ollama-bg.sh (state says so and
            # the listener is its own `ollama serve` process).
            PID="$LISTENER_PID"
        elif lsof -a -p "$LISTENER_PID" -d txt -Fn 2>/dev/null |
            grep -Fqx "n$SERVER_BIN"; then
            BACKEND=llama.cpp
            PID="$LISTENER_PID"
        fi
    fi
fi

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
