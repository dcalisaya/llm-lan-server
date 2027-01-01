"""Canonical reader for simple ``KEY=value`` state files (.env, server.env).

Shared by the Python launchers and consoles. The file is only parsed,
never executed: blank lines, comments, lines without ``=`` and empty
keys are skipped; whitespace around key and value is trimmed; one
matching pair of single or double quotes around the value is removed.
Later entries override earlier ones, matching dict semantics. For
shell launchers see ``scripts/load-env.sh`` (caller environment wins
there, since the values are exported).
"""

from __future__ import annotations

from pathlib import Path


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key] = value
    return values
