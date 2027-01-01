#!/usr/bin/env bash

check_api_bind() {
    local host="${1:-127.0.0.1}"
    local key="${2:-}"
    case "$host" in
        127.0.0.1|localhost|::1) return 0 ;;
    esac
    if [[ -z "${key//[[:space:]]/}" ]]; then
        echo "Error: LLM_LAN_API_KEY is required when API_HOST is not loopback." >&2
        return 1
    fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    check_api_bind "${API_HOST:-127.0.0.1}" "${LLM_LAN_API_KEY:-${LIVETOKENS_API_KEY:-}}"
fi
