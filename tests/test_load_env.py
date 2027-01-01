"""Contract tests for the canonical shell .env reader (scripts/load-env.sh)."""

import subprocess

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
LOADER = ROOT / "scripts" / "load-env.sh"


def run_loader(env_file, preset=None, extra_lines=""):
    script = (
        f'set -u; . "{LOADER}"; load_env_file "$1"; '
        'printf "%s|%s|%s|%s\\n" "${LLM_LAN_TEST_A-unset}" "${LLM_LAN_TEST_B-unset}"'
        ' "${LLM_LAN_TEST_C-unset}" "${LLM_LAN_TEST_D-unset}"; '
        f'{extra_lines}'
    )
    env = {"PATH": __import__("os").environ["PATH"], **(preset or {})}
    result = subprocess.run(
        ["bash", "-c", script, "bash", str(env_file)],
        capture_output=True, text=True, env=env, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[0].split("|")


def test_load_env_trims_quotes_and_skips_comments(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\n\n"
        "LLM_LAN_TEST_A =  value with spaces  \n"
        'LLM_LAN_TEST_B="quoted value"\n'
        "LLM_LAN_TEST_C='single'\n"
        "NO_EQUALS_LINE\n"
        "1BAD=ignored\n"
    )
    assert run_loader(env_file) == ["value with spaces", "quoted value", "single", "unset"]


def test_load_env_caller_wins_and_empty_caller_can_be_filled(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LLM_LAN_TEST_A=from-file\nLLM_LAN_TEST_B=from-file\n")
    assert run_loader(env_file, preset={"LLM_LAN_TEST_A": "from-caller", "LLM_LAN_TEST_B": ""}) == [
        "from-caller", "from-file", "unset", "unset",
    ]


def test_load_env_missing_file_is_noop(tmp_path):
    assert run_loader(tmp_path / "absent.env") == ["unset"] * 4


def test_load_env_does_not_execute_shell_code(tmp_path):
    env_file = tmp_path / ".env"
    marker = tmp_path / "executed"
    env_file.write_text(f'LLM_LAN_TEST_A=$(touch {marker})\n')
    run_loader(env_file)
    assert not marker.exists()
