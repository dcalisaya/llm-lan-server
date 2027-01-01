#!/usr/bin/env bash
# Canonical .env reader for shell launchers. Source this file, then:
#   load_env_file "$PROJECT_DIR/.env"
#
# Semantics (the launchers' historical rule, made explicit):
#   - A variable already set to a non-empty value in the caller's
#     environment wins over the file; an empty caller value may be filled
#     from the file.
#   - Blank lines, lines starting with '#', lines without '=' and keys
#     that are not valid shell identifiers are skipped.
#   - Whitespace around the key and value is trimmed; one matching pair
#     of single or double quotes around the value is removed.
#   - The file is only read, never executed: no shell code, no command
#     substitution, no interpolation.
#   - A missing file is a no-op.
load_env_file() {
    local file="${1:-}" line key value
    [ -n "$file" ] && [ -f "$file" ] || return 0
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        # Trim leading/trailing whitespace.
        line="${line#"${line%%[![:space:]]*}"}"
        line="${line%"${line##*[![:space:]]}"}"
        case "$line" in
            ''|'#'*) continue ;;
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
        [[ "${!key:+set}" == set ]] && continue
        export "$key=$value"
    done < "$file"
}
