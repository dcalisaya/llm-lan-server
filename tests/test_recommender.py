"""Integration tests for the Rust recommender CLI output schema (v1).

These run the built release binary when present; they skip when the binary
has not been built yet or predates the --all-profiles flag, so the suite
stays green on machines without Rust.
"""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "recommender/target/release/llm-lan-server-recommend"
COMMAND = [str(BINARY)]
if (ROOT / "bin/llm-lan").is_file():
    BINARY = ROOT / "bin/llm-lan"
    COMMAND = [str(BINARY), "recommend"]
PROFILES = ROOT / "profiles/hardware.json"


def run_recommender(*extra):
    result = subprocess.run(
        [*COMMAND, "--profiles", str(PROFILES), "--json", *extra],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode != 0 and "Unknown option" in result.stderr:
        pytest.skip("binary predates --all-profiles; run cargo build --release")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(not BINARY.is_file(), reason="recommender binary not built")
def test_output_v1_base_shape_and_provenance():
    payload = run_recommender("--memory-gib", "12")
    assert payload["schema_version"] == 1
    assert payload["profile"]["id"] == "12gb"
    assert payload["hardware"]["memory_gib"] == 12.0
    # Detected hardware fields are reported; unknown ones stay null.
    assert "hardware.memory_gib" in payload["provenance"]["detected"]
    assumed = " ".join(payload["provenance"]["assumed"])
    assert "estimated_total_gib" in assumed
    assert "system_reserve_gib" in assumed
    for item in payload["recommendations"]:
        assert item["command"].startswith("make up MODEL=")
        expected = item["estimated_total_gib"]
        assert isinstance(expected, float)
    # Without --all-profiles the additive section is absent.
    assert "profiles" not in payload


@pytest.mark.skipif(not BINARY.is_file(), reason="recommender binary not built")
def test_all_profiles_lists_every_tier_with_requirements_and_commands():
    payload = run_recommender("--memory-gib", "36", "--all-profiles")
    profiles = payload["profiles"]
    assert [p["id"] for p in profiles] == ["8gb", "12gb", "16gb", "32gb-plus"]
    matched = [p for p in profiles if p["matched"]]
    assert len(matched) == 1 and matched[0]["id"] == "32gb-plus"
    for profile in profiles:
        # Requirements: memory range + system reserve.
        assert profile["min_memory_gib"] < profile["max_memory_gib"]
        assert profile["system_reserve_gib"] > 0
        assert profile["candidates"], "every tier must list candidates"
        for candidate in profile["candidates"]:
            assert candidate["command"] == f"make up MODEL={candidate['model_key']}"
            assert candidate["context_tokens"] > 0
            total = (
                candidate["weights_gib"]
                + candidate["runtime_overhead_gib"]
                + candidate["kv_cache_gib"]
            )
            assert abs(candidate["estimated_total_gib"] - total) < 1e-6
