"""Contract tests for the shared KEY=value reader (src/server/envfile.py)."""

from src.server.envfile import read_env_file


def test_read_env_file_skips_comments_and_trims(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# comment\n\n  A =  one  \nB=\"two\"\nC='three'\nNO_EQUALS\n")
    assert read_env_file(env) == {"A": "one", "B": "two", "C": "three"}


def test_read_env_file_last_entry_wins_and_missing_is_empty(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=first\nA=second\n")
    assert read_env_file(env) == {"A": "second"}
    assert read_env_file(tmp_path / "absent.env") == {}
