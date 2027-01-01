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


def test_install_never_expands_yes_unconditionally():
    # ADR-004 P0 regression: ${ASSUME_YES:+--yes} expands even when
    # ASSUME_YES=false (non-empty), auto-confirming sensitive prompts.
    source = INSTALL.read_text()
    assert "${ASSUME_YES:+" not in source
    assert 'if [ "$ASSUME_YES" = true ]; then' in source


def test_setup_rejects_unknown_flag_before_side_effects():
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "setup.sh"), "--nope"],
        capture_output=True, text=True, timeout=30, cwd=str(ROOT),
    )
    assert result.returncode == 2
    assert "Unknown option" in result.stderr


def test_setup_rejects_proxy_only_with_build():
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "setup.sh"), "--proxy-only", "--build"],
        capture_output=True, text=True, timeout=30, cwd=str(ROOT),
    )
    assert result.returncode == 2
    assert "incompatible" in result.stderr


def test_check_external_inventory(monkeypatch, tmp_path):
    folder = tmp_path / "nested folder"
    folder.mkdir()
    for name in ("weights.gguf", "mmproj-test.gguf", "ignored.txt"):
        (folder / name).touch()
    monkeypatch.setenv("LLM_MODELS_DIR", str(tmp_path))
    result = run_install("--check")
    assert result.returncode == 0, result.stderr
    assert "Pesos · nested folder/weights.gguf" in result.stdout
    assert "Proyector · nested folder/mmproj-test.gguf" in result.stdout
    assert "ignored.txt" not in result.stdout
