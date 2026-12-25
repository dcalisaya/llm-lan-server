"""Shared checks for local model assets."""

from pathlib import Path


def usable_file(path: str | Path | None) -> bool:
    """Return true only when a path is a readable, non-empty regular file."""
    if not path:
        return False
    try:
        candidate = Path(path)
        return candidate.is_file() and candidate.stat().st_size > 0
    except (OSError, TypeError, ValueError):
        return False
