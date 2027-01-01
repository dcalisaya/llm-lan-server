#!/usr/bin/env bash
# Canonical .env reader for shell launchers. Source this file, then:
#   load_env_file "$PROJECT_DIR/.env"
#
# Implementation of the shared env-file contract (ADR-005 D2), exercised
# against tests/fixtures/env_conformance.json alongside the Python
# (src/server/envfile.py) and Rust (local::parse_env) implementations:
#   - Blank lines, comments (first non-space character '#'), lines
#     without '=', and keys that are not valid identifiers
#     ([A-Za-z_][A-Za-z0-9_]*) are skipped.
#   - Whitespace around the key and value is trimmed; exactly one
#     matching pair of single or double quotes around the value is
#     removed.
#   - The last occurrence of a key wins; an empty value is "".
#   - A variable already set to a non-empty value in the caller's
#     environment wins over the file; an empty caller value may be
#     filled from the file.
#   - The file is only read, never executed: no shell code, no command
#     substitution, no interpolation.
#   - A missing file is a no-op.
load_env_file() {
    local file="${1:-}" line key value external
    [ -n "$file" ] && [ -f "$file" ] || return 0

    # First pass: record external keys with a non-empty value. Those
    # win over the file; two passes let the last file occurrence win
    # among file entries without clobbering the environment.
    external=""
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        line="${line#"${line%%[![:space:]]*}"}"
        line="${line%"${line##*[![:space:]]}"}"
        case "$line" in
            ''|'#'* ) continue ;;
            *=*) ;;
            *) continue ;;
        esac
        key="${line%%=*}"
        key="${key#"${key%%[![:space:]]*}"}"
        key="${key%"${key##*[![:space:]]}"}"
        case "$key" in
            [A-Za-z_]*[!0-9A-Za-z_]*|''|[0-9]*) continue ;;
        esac
        [[ "${!key:+set}" == set && -n "${!key}" ]] && external="$external $key"
    done < "$file"

    # Second pass: export file values, last occurrence wins.
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        line="${line#"${line%%[![:space:]]*}"}"
        line="${line%"${line##*[![:space:]]}"}"
        case "$line" in
            ''|'#'* ) continue ;;
            *=*) ;;
            *) continue ;;
        esac
        key="${line%%=*}"
        value="${line#*=}"
        key="${key#"${key%%[![:space:]]*}"}"
        key="${key%"${key##*[![:space:]]}"}"
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        case "$key" in
            ''|*[!A-Za-z0-9_]*) continue ;;
        esac
        case "$key" in
            [A-Za-z_]* ) ;;
            *) continue ;;
        esac
        # One matching pair of quotes around the value.
        case "$value" in
            \"*\") value="${value#\"}"; value="${value%\"}" ;;
            \'*\') value="${value#\'}"; value="${value%\'}" ;;
        esac
        case " $external " in
            *" $key "*) continue ;;
        esac
        export "$key=$value"
    done < "$file"
}
