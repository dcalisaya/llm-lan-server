#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_DIR"
# Explicit Uvicorn options retain the development workflow.
if [[ $# -eq 0 && -x bin/llm-lan && ${LLM_LAN_PROXY:-rust} != python ]]; then
    exec bin/llm-lan proxy
fi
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
source "$SCRIPT_DIR/api-host-guard.sh"
check_api_bind "${API_HOST:-127.0.0.1}" "${LLM_LAN_API_KEY:-${LIVETOKENS_API_KEY:-}}"

PYTHON="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then PYTHON="python3"; fi
exec "$PYTHON" -m uvicorn src.server.app:app \
    --host "${API_HOST:-127.0.0.1}" --port "${API_PORT:-8082}" "$@"
