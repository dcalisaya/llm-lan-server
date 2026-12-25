#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
if [ -f "$PROJECT_DIR/.env" ]; then
    source "$PROJECT_DIR/.env"
fi
source "$SCRIPT_DIR/api-host-guard.sh"
check_api_bind "${API_HOST:-127.0.0.1}" "${LIVETOKENS_API_KEY:-}"

PYTHON="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then PYTHON="python3"; fi
exec "$PYTHON" -m uvicorn src.server.app:app \
    --host "${API_HOST:-127.0.0.1}" --port "${API_PORT:-8082}" "$@"
