#!/usr/bin/env bash
# Shared, side-effect-free listener probe for background launchers.
# Usage: source scripts/port-guard.sh; port_in_use <port>
# Returns 0 when the port is LISTENing, 1 when free or no probe tool exists.
port_in_use() {
    local port="${1:-}"
    [ -n "$port" ] || return 1
    if command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$port" -sTCP:LISTEN -t >/dev/null 2>&1
    elif command -v ss >/dev/null 2>&1; then
        ss -ltnH "sport = :$port" 2>/dev/null | grep -q LISTEN
    else
        return 1
    fi
}
