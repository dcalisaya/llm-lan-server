"""Canonical reader for simple ``KEY=value`` files (.env, server.env).

This is the Python implementation of the shared env-file contract
(ADR-005 D2), exercised against ``tests/fixtures/env_conformance.json``
alongside the Shell (``scripts/load-env.sh``) and Rust
(``rust/console/src/local.rs::parse_env``) implementations:

- Blank lines, comments (first non-space character ``#``), lines without
  ``=`` and keys that are not valid identifiers
  (``[A-Za-z_][A-Za-z0-9_]*``) are skipped.
- Whitespace around the key and value is trimmed; exactly one matching
  pair of single or double quotes around the value is removed.
- The last occurrence of a key wins; an empty value is ``""``.
- The file is only parsed, never executed.

Precedence: a non-empty value already present in the external
environment wins over the file; an empty external value counts as
unset. ``read_env_file`` is pure parsing; ``inject_env_file`` applies
that precedence when loading values into ``os.environ``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if not _KEY_RE.match(key):
            continue
        values[key] = _unquote(value)
    return values


def read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    return parse_env_text(path.read_text())


def inject_env_file(path: Path) -> None:
    """Load file values into ``os.environ`` without overriding a
    non-empty external value (an empty external value counts as unset)."""
    for key, value in read_env_file(path).items():
        if not os.environ.get(key):
            os.environ[key] = value
