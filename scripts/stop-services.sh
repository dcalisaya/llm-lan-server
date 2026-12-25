#!/usr/bin/env bash
set +e

bash "$(dirname "$0")/stop-api.sh"
api_status=$?
bash "$(dirname "$0")/stop-server.sh"
backend_status=$?

if [ "$api_status" -ne 0 ] || [ "$backend_status" -ne 0 ]; then
    exit 1
fi
