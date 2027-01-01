"""Read-only artifact discovery with synthetic headers and Hub snapshots."""
import json
import os
from pathlib import Path
import struct
import subprocess

import pytest

BIN = Path(os.getenv("LLM_LAN_BIN", "console/target/debug/llm-lan")).resolve()
pytestmark = pytest.mark.skipif(not BIN.is_file(), reason="Build the Rust console first")


def run(root, *args):
    data = subprocess.check_output(
        [BIN, "models", *args, "--json"], cwd=root, timeout=10,
        env={"HF_HUB_CACHE": str(root / "hub")},
    )
    assert str(root).encode() not in data
    result = json.loads(data)
    assert result["schema_version"] == 1
    return result


def safe(file):
    file.write_bytes(struct.pack("<Q", 8) + b"{}      " + bytes(8))


def test_index_groups_files_once_and_detects_missing(tmp_path):
    root = tmp_path / "models" / "Qwen4-35B"
    root.mkdir(parents=True)
    (root / "config.json").write_text('{"quantization_config":{"quant_method":"exl3"}}')
    shards = [f"model-{i:05d}-of-00002.safetensors" for i in (1, 2)]
    index = root / "model.safetensors.index.json"
    index.write_text(json.dumps({"weight_map": dict(zip("abc", [*shards, shards[0]]))}))
    safe(root / shards[0])
    partial, = run(tmp_path, "inspect", "qwen4_35b")["artifacts"]
    assert partial["state"] == "needs_review"
    assert partial["issues"] == ["missing:" + shards[1]]
    safe(root / shards[1])
    group, = run(tmp_path, "discover")["artifacts"]
    assert group["weight_bytes"] == 48 and group["quantization"] == "exl3"
    assert len(group["components"]) == 2 and not group["issues"]
    index.unlink()
    assert all("unindexed_shard" in g["issues"] for g in run(tmp_path, "discover")["artifacts"])


def test_multiformat_roots_and_components(tmp_path):
    strata = tmp_path / "strata"
    strata.mkdir()
    for name in ["Compact", "Vision", "MTP"]:
        (strata / f"Example-{name}.strata").write_bytes(b"STRATA\0" + bytes(9))
    (strata / "Example-PLE-Q8.gguf").write_bytes(b"GGUF" + bytes(12))
    fitq = tmp_path / "fitq"
    fitq.mkdir()
    info = b'{"meta":{"code":{"rate":3.0}}}'
    (fitq / "model.fitq").write_bytes(b"FITQ" + struct.pack("<IQ", 1, len(info)) + info)
    first, second = run(tmp_path, "discover", "--path", "strata", "--path", "fitq")["artifacts"]
    assert first["weight_bytes"] == 16 and first["auxiliary_bytes"] == 48
    assert {p["role"] for p in first["components"]} == {"weights", "vision", "ple", "mtp"}
    assert second["quantization"] == "3 bpw"


def test_hub_snapshot_links_and_metadata(tmp_path):
    repo = tmp_path / "hub/models--org--model"
    blob = repo / "blobs" / "hash"
    blob.parent.mkdir(parents=True)
    safe(blob)
    full = repo / "snapshots" / "abc"
    full.mkdir(parents=True)
    (full / "model.safetensors").symlink_to(blob)
    (full / "broken.gguf").symlink_to(repo / "missing")
    (repo / "snapshots" / "def").mkdir()
    result = run(tmp_path, "discover", "--hf-cache")
    assert result["skipped"] == 1
    a, b = result["artifacts"]
    assert a["revision"] == "abc" and a["repository"] == "org/model"
    assert a["weight_bytes"] == 24 and b["state"] == "metadata_only"
    assert blob.stat().st_size == 24


def test_auxiliaries_and_ambiguous_association(tmp_path):
    root = tmp_path / "models"
    draft = root / "draft"
    draft.mkdir(parents=True)
    safe(draft / "model.safetensors")
    (root / "mmproj-example.gguf").write_bytes(b"GGUF" + bytes(12))
    group, = run(tmp_path, "discover")["artifacts"]
    assert group["state"] == "auxiliary_only" and group["weight_bytes"] == 0
    (root / "example.gguf").write_bytes(b"GGUF" + bytes(12))
    group, = run(tmp_path, "discover")["artifacts"]
    assert group["auxiliary_bytes"] == 40
    (root / "another.gguf").write_bytes(b"GGUF" + bytes(12))
    groups = run(tmp_path, "discover")["artifacts"]
    assert any("ambiguous_association" in g["issues"] for g in groups)
    assert all(g["auxiliary_bytes"] == 0 for g in groups if g["weight_bytes"])


def test_invalid_header_and_no_external_links(tmp_path):
    root = tmp_path / "models"
    root.mkdir()
    (root / "bad.gguf").write_bytes(bytes(20))
    (root / "loop").symlink_to(root)
    safe(tmp_path / "external.safetensors")
    (root / "escape.safetensors").symlink_to(tmp_path / "external.safetensors")
    result = run(tmp_path, "discover")
    group, = result["artifacts"]
    assert group["issues"] == ["invalid:bad.gguf"]
    assert result["skipped"] == 2
