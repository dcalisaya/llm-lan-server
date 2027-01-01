"""Contract tests for the shared KEY=value reader (src/server/envfile.py).

The fixture in tests/fixtures/env_conformance.json is shared with the
Shell and Rust implementations; each language must parse every case
identically (ADR-005 D2).
"""

import json
import os
from pathlib import Path

import pytest

from src.server.envfile import inject_env_file, parse_env_text, read_env_file

FIXTURE = Path(__file__).parent / "fixtures" / "env_conformance.json"
CASES = json.loads(FIXTURE.read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_parse_env_text_matches_fixture(case):
    assert parse_env_text(case["input"]) == case["expected"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_read_env_file_matches_fixture(tmp_path, case):
    env = tmp_path / ".env"
    env.write_text(case["input"])
    assert read_env_file(env) == case["expected"]


def test_read_env_file_missing_is_empty(tmp_path):
    assert read_env_file(tmp_path / "absent.env") == {}


def test_inject_env_file_external_non_empty_wins(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=file\nB=file\n")
    monkeypatch.setenv("A", "external")
    monkeypatch.setenv("B", "")  # empty external counts as unset
    inject_env_file(env)
    assert os.environ["A"] == "external"
    assert os.environ["B"] == "file"
