#!/usr/bin/env bash
# A port is evidence for checking a recorded PID, never a way to select one.
port_in_use() {
    if command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1
    else
        ss -ltnH "sport = :$PORT" 2>/dev/null | grep -q LISTEN
    fi
}

verify_listener() {
    local listeners
    if command -v lsof >/dev/null 2>&1; then
        listeners=$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | sort -u || true)
    else
        listeners=$(ss -ltnpH "sport = :$PORT" 2>/dev/null |
            grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u || true)
    fi
    if ! [[ "$PID" =~ ^[1-9][0-9]*$ && "$listeners" == "$PID" ]] ||
        [[ "$(cat "$PID_FILE" 2>/dev/null || true)" != "$PID" ]]; then
        echo "Refusing to signal a process without a matching recorded PID and listener on port $PORT." >&2
        return 1
    fi
}

if ! command -v lsof >/dev/null 2>&1 && ! command -v ss >/dev/null 2>&1; then
    echo "Cannot verify listener ownership without lsof or ss." >&2
    exit 1
fi
LISTENING_BEFORE=false
if port_in_use; then
    LISTENING_BEFORE=true
    verify_listener
elif [[ "$PID" =~ ^[1-9][0-9]*$ ]] && kill -0 "$PID" 2>/dev/null; then
    echo "Recorded process is not listening on port $PORT. No signal sent." >&2
    exit 1
else
    PID=""
fi
