#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "Usage: bash scripts/download-model.sh <hugging-face-repo> <filename> [destination-name]" >&2
    echo "The optional destination-name must be a filename and must not already exist under models/." >&2
    exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
REPOSITORY="$1"
FILENAME="$2"
if [ -z "$REPOSITORY" ] || [ -z "$FILENAME" ] || [[ "$FILENAME" = /* ]] \
    || [[ "/$FILENAME/" == *"/../"* ]]; then
    echo "Error: repository and a relative filename without '..' are required." >&2
    exit 2
fi

if [ "$#" -eq 3 ]; then
    DESTINATION_NAME="$3"
    if [ -z "$DESTINATION_NAME" ] || [ "$DESTINATION_NAME" != "$(basename "$DESTINATION_NAME")" ] \
        || [ "$DESTINATION_NAME" = "." ] || [ "$DESTINATION_NAME" = ".." ]; then
        echo "Error: destination-name must be a non-empty filename without directories." >&2
        exit 2
    fi
    DESTINATION="$PROJECT_DIR/models/$DESTINATION_NAME"
    if [ -e "$DESTINATION" ]; then
        echo "Error: refusing to overwrite existing file: $DESTINATION" >&2
        exit 1
    fi
fi

if ! command -v hf >/dev/null 2>&1; then
    echo "Error: install the Hugging Face CLI first (python3 -m pip install -U huggingface_hub)." >&2
    exit 1
fi
mkdir -p "$PROJECT_DIR/models"

if [ "$#" -eq 2 ]; then
    hf download "$REPOSITORY" "$FILENAME" --local-dir "$PROJECT_DIR/models"
    exit $?
fi

DOWNLOAD_DIR="$(mktemp -d "$PROJECT_DIR/models/.download.XXXXXX")"
trap 'rm -rf "$DOWNLOAD_DIR"' EXIT
hf download "$REPOSITORY" "$FILENAME" --local-dir "$DOWNLOAD_DIR"
SOURCE="$DOWNLOAD_DIR/$FILENAME"
if [ ! -s "$SOURCE" ]; then
    echo "Error: downloaded file is missing or empty: $FILENAME" >&2
    exit 1
fi
mv "$SOURCE" "$DESTINATION"
echo "$DESTINATION"
