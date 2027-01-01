"""Resolve a usable llama.cpp server binary without recompiling when possible.

ADR-001 (D1) defines one resolution order shared by ``scripts/setup.sh``,
``scripts/start-server.sh``, ``scripts/status.py`` and the Lab panel:

1. ``env``         — ``LLAMA_CPP_PATH`` from the environment (or ``.env``).
2. ``registry``    — ``llama_cpp_path`` declared by the active model entry.
3. ``path``        — ``llama-server`` found on ``PATH`` (includes Homebrew).
4. ``local-build`` — ``llama.cpp/build/bin/llama-server`` inside the checkout.

Compiling is only the last resort of the callers (``setup.sh``); this module
never builds anything. ``resolve_engine`` always returns a dict with ``path``,
``source`` and ``reason``; ``path`` is ``None`` when nothing usable was found
and ``reason`` explains the concrete next step instead of just "missing".

The module is importable as ``src.server.engine`` and also runnable directly
(``python src/server/engine.py --json``) so shell scripts can consume it
without assuming a working directory.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Mapping

# Relative location of the locally built binary (last resort, ADR-001 D1).
LOCAL_BUILD_RELPATH = Path("llama.cpp/build/bin/llama-server")

_dotenv_loaded = False


def _project_root() -> Path:
    """Return the repository root regardless of how this module is loaded."""
    return Path(__file__).resolve().parents[2]


def _ensure_dotenv() -> None:
    """Load ``.env`` into the environment once, without overriding real env.

    A non-empty value already set by the caller always wins; an empty
    external value counts as unset (ADR-005 D2).
    """
    global _dotenv_loaded
    if _dotenv_loaded:
        return
    _dotenv_loaded = True
    try:
        from src.server.envfile import inject_env_file

        inject_env_file(_project_root() / ".env")
    except ImportError:
        pass


def _is_executable(candidate: Path) -> bool:
    return candidate.is_file() and os.access(candidate, os.X_OK)


def _resolve_against(candidate: Path, project_dir: Path) -> Path:
    return candidate if candidate.is_absolute() else project_dir / candidate


def _with_notes(reason: str, notes: list[str]) -> str:
    """Append skipped-source diagnostics to a successful reason."""
    if not notes:
        return reason
    return reason + " Ignored: " + " ".join(notes)


def _registry_defaults() -> tuple[Any, Any]:
    """Best-effort ``(models, active_model)`` from the local registry.

    Returns ``(None, None)`` when the registry is absent or unreadable; the
    resolver simply skips the registry step in that case.
    """
    try:
        if __package__:
            from .config import get_server_config, list_models
        else:  # executed as a plain script (python src/server/engine.py)
            sys.path.insert(0, str(_project_root()))
            from src.server.config import get_server_config, list_models
        return list_models(), get_server_config().get("active_model")
    except Exception:  # noqa: BLE001 - registry is optional for resolution
        return None, None


def resolve_engine(
    project_dir: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    models: Mapping[str, Any] | None = None,
    active_model: str | None = None,
    which=shutil.which,
) -> dict[str, str | None]:
    """Resolve the llama.cpp binary following the ADR-001 D1 order.

    Every input is injectable for tests; defaults load the real environment
    (including ``.env``) and the local model registry. Returns
    ``{"path", "source", "reason"}`` where ``source`` is one of ``env``,
    ``registry``, ``path``, ``local-build`` or ``None`` when unresolved.
    """
    root = Path(project_dir) if project_dir is not None else _project_root()
    if env is None:
        _ensure_dotenv()
        env = os.environ
    notes: list[str] = []

    # 1. LLAMA_CPP_PATH from the environment (or .env).
    raw = (env.get("LLAMA_CPP_PATH") or "").strip()
    if raw:
        candidate = _resolve_against(Path(raw), root)
        if _is_executable(candidate):
            return {
                "path": str(candidate),
                "source": "env",
                "reason": _with_notes(
                    f"LLAMA_CPP_PATH points to an executable binary ({candidate}).",
                    notes,
                ),
            }
        notes.append(f"LLAMA_CPP_PATH is not an executable file: {candidate}")

    # 2. llama_cpp_path declared by the model being resolved.
    if models is None or active_model is None:
        default_models, default_active = _registry_defaults()
        if models is None:
            models = default_models
        if active_model is None:
            active_model = default_active
    entry = (models or {}).get(active_model) if active_model else None
    if isinstance(entry, dict):
        declared = str(entry.get("llama_cpp_path") or "").strip()
        if declared:
            candidate = _resolve_against(Path(declared), root)
            if _is_executable(candidate):
                return {
                    "path": str(candidate),
                    "source": "registry",
                    "reason": _with_notes(
                        f"Model '{active_model}' declares llama_cpp_path "
                        f"({candidate}).",
                        notes,
                    ),
                }
            notes.append(
                f"llama_cpp_path of '{active_model}' is not executable: {candidate}"
            )

    # 3. llama-server on PATH (package managers such as Homebrew).
    found = which("llama-server")
    if found and _is_executable(Path(found)):
        return {
            "path": str(found),
            "source": "path",
            "reason": _with_notes(
                "llama-server found on PATH (package manager or manual install).",
                notes,
            ),
        }

    # 4. Local build inside the checkout.
    candidate = root / LOCAL_BUILD_RELPATH
    if _is_executable(candidate):
        return {
            "path": str(candidate),
            "source": "local-build",
            "reason": _with_notes(
                f"Local build found at {LOCAL_BUILD_RELPATH}.", notes
            ),
        }

    reason = "No usable llama.cpp engine found."
    if notes:
        reason += " " + " ".join(notes)
    reason += (
        " Next step: install one with your platform package manager "
        "(e.g. `brew install llama.cpp` on macOS), set LLAMA_CPP_PATH to an "
        "existing binary, or run `bash scripts/setup.sh --build` to build from source."
    )
    return {"path": None, "source": None, "reason": reason}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Resolve the llama.cpp engine binary (ADR-001 D1)."
    )
    parser.add_argument(
        "--json", action="store_true", help="print the full result as JSON"
    )
    parser.add_argument(
        "--fields",
        action="store_true",
        help="print path, source and reason as three single lines (shell use)",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="registry model key for the llama_cpp_path lookup "
        "(defaults to server.active_model)",
    )
    args = parser.parse_args(argv)
    result = resolve_engine(active_model=args.model)
    if args.json:
        print(json.dumps(result))
    elif args.fields:
        # Line 1: path (may be empty). Line 2: source (may be empty).
        # Line 3: reason (single line, may be empty when resolved).
        print(result.get("path") or "")
        print(result.get("source") or "")
        print(str(result.get("reason") or "").replace("\n", " "))
    else:
        if result.get("path"):
            print(f"{result['source']}: {result['path']}")
        else:
            print(result["reason"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
