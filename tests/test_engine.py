"""Tests for the shared engine resolver (ADR-001 D1).

Covers the resolution order (env -> registry -> PATH -> local build), the
reported source and reason, and the CLI surface consumed by the shell scripts.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from src.server import engine

ROOT = Path(__file__).resolve().parents[1]


def make_binary(path):
    """Create an executable placeholder file and return its path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def test_env_source_wins(tmp_path):
    binary = make_binary(tmp_path / "bin" / "llama-server")
    result = engine.resolve_engine(
        project_dir=tmp_path,
        env={"LLAMA_CPP_PATH": str(binary)},
        models={},
        which=lambda name: None,
    )
    assert result["source"] == "env"
    assert result["path"] == str(binary)
    assert "LLAMA_CPP_PATH" in result["reason"]


def test_env_relative_path_resolved_against_project_dir(tmp_path):
    binary = make_binary(tmp_path / "llama.cpp" / "build" / "bin" / "llama-server")
    result = engine.resolve_engine(
        project_dir=tmp_path,
        env={"LLAMA_CPP_PATH": "llama.cpp/build/bin/llama-server"},
        models={},
        which=lambda name: None,
    )
    assert result["source"] == "env"
    assert result["path"] == str(binary)


def test_unusable_env_falls_through_and_explains(tmp_path):
    on_path = make_binary(tmp_path / "homebrew-bin" / "llama-server")
    result = engine.resolve_engine(
        project_dir=tmp_path,
        env={"LLAMA_CPP_PATH": str(tmp_path / "missing")},
        models={},
        which=lambda name: str(on_path) if name == "llama-server" else None,
    )
    assert result["source"] == "path"
    assert result["path"] == str(on_path)
    # The skipped source is reported so the reason explains the selection.
    assert "not an executable" in result["reason"]


def test_registry_source_used_for_active_model(tmp_path):
    binary = make_binary(tmp_path / "custom" / "llama-server")
    other = make_binary(tmp_path / "other-bin")
    result = engine.resolve_engine(
        project_dir=tmp_path,
        env={},
        models={
            "active": {"llama_cpp_path": "custom/llama-server"},
            "other": {"llama_cpp_path": str(other)},
        },
        active_model="active",
        which=lambda name: None,
    )
    assert result["source"] == "registry"
    assert result["path"] == str(binary)
    assert "active" in result["reason"]


def test_registry_entry_without_executable_path_is_skipped(tmp_path):
    on_path = make_binary(tmp_path / "usr-bin" / "llama-server")
    result = engine.resolve_engine(
        project_dir=tmp_path,
        env={},
        models={"m": {"llama_cpp_path": "missing/llama-server"}},
        active_model="m",
        which=lambda name: str(on_path) if name == "llama-server" else None,
    )
    assert result["source"] == "path"
    assert "llama_cpp_path" in result["reason"]


def test_local_build_is_last_resort(tmp_path):
    binary = make_binary(tmp_path / "llama.cpp" / "build" / "bin" / "llama-server")
    result = engine.resolve_engine(
        project_dir=tmp_path,
        env={},
        models={},
        which=lambda name: None,
    )
    assert result["source"] == "local-build"
    assert result["path"] == str(binary)


def test_no_engine_reports_concrete_next_step(tmp_path):
    result = engine.resolve_engine(
        project_dir=tmp_path,
        env={},
        models={},
        which=lambda name: None,
    )
    assert result["path"] is None
    assert result["source"] is None
    assert "Next step" in result["reason"]
    assert "brew install llama.cpp" in result["reason"]


def test_priority_order_env_registry_path_local_build(tmp_path):
    env_bin = make_binary(tmp_path / "env-bin")
    reg_bin = make_binary(tmp_path / "reg-bin")
    make_binary(tmp_path / "llama.cpp" / "build" / "bin" / "llama-server")
    result = engine.resolve_engine(
        project_dir=tmp_path,
        env={"LLAMA_CPP_PATH": str(env_bin)},
        models={"m": {"llama_cpp_path": str(reg_bin)}},
        active_model="m",
        which=lambda name: "/usr/bin/llama-server",
    )
    assert result["source"] == "env"
    assert result["path"] == str(env_bin)


def test_cli_json_reports_resolved_engine(tmp_path):
    binary = make_binary(tmp_path / "cli-bin")
    result = subprocess.run(
        [sys.executable, str(ROOT / "src" / "server" / "engine.py"), "--json"],
        env={**os.environ, "LLAMA_CPP_PATH": str(binary)},
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["source"] == "env"
    assert payload["path"] == str(binary)


def test_cli_fields_emits_three_lines_for_shell(tmp_path):
    binary = make_binary(tmp_path / "cli-bin")
    result = subprocess.run(
        [sys.executable, str(ROOT / "src" / "server" / "engine.py"), "--fields"],
        env={**os.environ, "LLAMA_CPP_PATH": str(binary)},
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) >= 3
    assert lines[0] == str(binary)
    assert lines[1] == "env"
