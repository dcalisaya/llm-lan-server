"""Basic tests for scripts/install.sh (ADR-004 installer).

The full fresh-install flow needs a clean machine and is validated separately
(ADR-004 D5). These cover the safe, read-only and contract surfaces that run
anywhere: the --check preflight must diagnose without mutating, --help must
document the flags, and unknown flags must fail fast.
"""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "scripts" / "install.sh"


def run_install(*args):
    return subprocess.run(
        ["bash", str(INSTALL), *args],
        capture_output=True,
        text=True,
        timeout=90,
        cwd=str(ROOT),
    )


def test_install_check_is_read_only_and_exits_zero():
    result = run_install("--check")
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "Preflight" in out
    assert "no se modificó nada" in out
    # The --check branch returns before setup.sh, so it never creates the venv
    # nor touches .env / config/models.yaml (read-only by construction).


def test_install_help_documents_flags():
    result = run_install("--help")
    assert result.returncode == 0
    for flag in ("--check", "--proxy-only", "--yes"):
        assert flag in result.stdout
    # --yes must be documented as never compiling/installing/downloading/LAN.
    assert "NEVER" in result.stdout or "jamás" in result.stdout.lower()


def test_install_rejects_unknown_flag():
    result = run_install("--nope")
    assert result.returncode == 2
    assert "Unknown option" in result.stderr
