#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 2 ]; then
    echo "Usage: bash scripts/download-model.sh <hugging-face-repo> <filename>" >&2
    echo "The selected file is stored under models/. Configure its exact path in config/models.yaml." >&2
    exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
if ! command -v hf >/dev/null 2>&1; then
    echo "Error: install the Hugging Face CLI first (python3 -m pip install -U huggingface_hub)." >&2
    exit 1
fi
mkdir -p "$PROJECT_DIR/models"
hf download "$1" "$2" --local-dir "$PROJECT_DIR/models"
