"""Contract tests for the shared Shell .env reader (scripts/load-env.sh).

Runs every case of tests/fixtures/env_conformance.json through the
loader in a clean subprocess and compares the exported values, so the
Shell implementation is checked against the same fixture as Python
and Rust (ADR-005 D2).
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "env_conformance.json"
CASES = json.loads(FIXTURE.read_text())["cases"]


def _load(env_path: Path, extra_env: dict | None = None) -> dict[str, str]:
    # Unset every fixture key so the child starts clean, then load.
    keys = set()
    for case in CASES:
        keys.update(case["expected"])
    clean = {k: v for k, v in os.environ.items() if k not in keys}
    clean.update(extra_env or {})
    script = (
        f'source "{ROOT / "scripts" / "load-env.sh"}"\n'
        f'load_env_file "{env_path}"\n'
        + "".join(
            f'if [ "${{{k}+set}}" = set ]; then printf "%s\\t%s\\n" "{k}" "${{{k}}}"; else printf "%s\\t%s\\n" "{k}" "__UNSET__"; fi\n'
            for k in sorted(keys)
        )
    )
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=clean)
    assert result.returncode == 0, result.stderr
    return dict(line.split("\t") for line in result.stdout.splitlines())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_load_env_matches_fixture(tmp_path, case):
    env = tmp_path / ".env"
    env.write_text(case["input"])
    got = _load(env)
    for key, expected in case["expected"].items():
        assert got[key] == expected, f"{case['name']}: {key}"
    for key, value in got.items():
        if value != "__UNSET__":
            assert key in case["expected"], f"{case['name']}: unexpected {key}"


def test_missing_file_is_noop(tmp_path):
    assert _load(tmp_path / "absent.env") == {k: "__UNSET__" for k in _load_keys()}


def _load_keys():
    keys = set()
    for case in CASES:
        keys.update(case["expected"])
    return sorted(keys)


def test_external_non_empty_wins_and_empty_filled(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=file\nB=file\n")
    got = _load(env, {"A": "external", "B": ""})
    assert got["A"] == "external"
    assert got["B"] == "file"


def test_file_is_not_executed(tmp_path):
    env = tmp_path / ".env"
    env.write_text('A=$(touch MARKER)\nB=`touch MARKER`\n')
    _load(env)
    assert not (tmp_path / "MARKER").exists()
    assert not Path("MARKER").exists()
