#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_DIR"
# Explicit Uvicorn options retain the development workflow.
if [[ $# -eq 0 && -x bin/llm-lan && ${LLM_LAN_PROXY:-rust} != python ]]; then
    exec bin/llm-lan proxy
fi
. "$PROJECT_DIR/scripts/load-env.sh"
load_env_file "$PROJECT_DIR/.env"
source "$SCRIPT_DIR/api-host-guard.sh"
check_api_bind "${API_HOST:-127.0.0.1}" "${LLM_LAN_API_KEY:-${LIVETOKENS_API_KEY:-}}"

PYTHON="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then PYTHON="python3"; fi
exec "$PYTHON" -m uvicorn src.server.app:app \
    --host "${API_HOST:-127.0.0.1}" --port "${API_PORT:-8082}" "$@"
