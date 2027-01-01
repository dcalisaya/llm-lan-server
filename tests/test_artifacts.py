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


def profile(root, query, *args, ok=True):
    result = subprocess.run(
        [BIN, "benchmark", "--profile", query, "--json", *args],
        cwd=root, capture_output=True, timeout=10,
        env={"HF_HUB_CACHE": str(root / "hub")},
    )
    assert (result.returncode == 0) == ok, result.stderr
    assert not (root / "experiments").exists()
    if ok:
        doc = json.loads(result.stdout)
        assert not doc["inference_performed"] and not doc["metadata"]["online"]
        return doc


def test_inventory_placement_and_exclusions(tmp_path):
    (tmp_path / "Example-Compact.strata").write_bytes(b"STRATA\0" + bytes(25))
    (tmp_path / "Example-Vision.strata").write_bytes(b"STRATA\0" + bytes(9))
    (tmp_path / "Example-PLE-Q8.gguf").write_bytes(b"GGUF" + bytes(60))
    args = ("--path", ".", "--engine", "strata", "--task", "coding", "--device", "cuda")
    full = profile(tmp_path, "compact", *args)
    assert full["scenarios"][0]["auxiliary_gib"] == 80 / 2**30
    split = profile(tmp_path, "compact", *args, "--aux", "ple", "--ram-aux", "ple")
    assert split["inventory"]["host_auxiliary_gib"] == 64 / 2**30
    assert split["scenarios"][0]["auxiliary_gib"] == 0
    assert split["inventory"]["auxiliary_bytes"] == 80
    places = {p["role"]: p["placement"] for p in split["inventory"]["components"]}
    assert places == {"weights": "cuda", "vision": "excluded", "ple": "ram"}
    assert "placement_unverified" in split["viability"]["checks"]
    assert split["viability"]["estimate"]["kv_gib"] is None
    for extra in [("--aux", "draft"), ("--aux", "none", "--ram-aux", "ple"), ("--online",)]:
        profile(tmp_path, "compact", *args, *extra, ok=False)
    profile(tmp_path, "compact", "--path", ".", "--ram-aux", "ple", ok=False)


def test_profile_index_and_rejection(tmp_path):
    root = tmp_path / "sample"
    root.mkdir()
    files = ["a.safetensors", "b.safetensors"]
    (root / "model.safetensors.index.json").write_text(
        json.dumps({"weight_map": {"a": files[0], "b": files[1], "c": files[0]}}))
    (root / "config.json").write_text(json.dumps({
        "model_type": "demo", "quantization_config": {"quant_method": "exl3"},
        "text_config": {"max_position_embeddings": 8192, "head_dim": 128,
                        "num_hidden_layers": 8, "num_key_value_heads": 2}}))
    safe(root / files[0])
    args = ("--path", ".", "--engine", "llama.cpp", "--task", "coding")
    profile(tmp_path, "sample", *args, ok=False)
    safe(root / files[1])
    result = profile(tmp_path, "sample", *args)
    assert result["scenarios"][0]["weight_bytes"] == 48
    assert result["inventory"]["quantization"] == "exl3"
    assert result["metadata"]["declared_context"] == 8192
    assert result["assumptions"]["attention_kv_fp16_bytes_per_token"] == 8192
    assert "requires_gguf" in result["viability"]["blockers"]


def test_gguf_hub_profile_reads_local_metadata(tmp_path):
    def string(s):
        return struct.pack("<Q", len(s)) + s.encode()

    fields = {"context_length": 16384, "attention.head_count_kv": 2,
              "attention.key_length": 128, "attention.value_length": 128, "block_count": 4}
    data = b"GGUF" + struct.pack("<IQQ", 3, 1, len(fields) + 1)
    data += string("general.architecture") + struct.pack("<I", 8) + string("qwen3")
    for key, value in fields.items():
        data += string("qwen3." + key) + struct.pack("<II", 4, value)
    repo = tmp_path / "hub/models--org--demo"
    root = repo / "snapshots/abc"
    root.mkdir(parents=True)
    (repo / "blobs").mkdir()
    blob = repo / "blobs/weight"
    blob.write_bytes(data)
    (root / "demo.gguf").symlink_to(blob)
    (root / "demo2.gguf").symlink_to(blob)
    args = ("--hf-cache", "--engine", "llama.cpp", "--task", "assistant")
    profile(tmp_path, "demo", *args, ok=False)
    report = profile(tmp_path, "demo", *args, "--variant", "demo.gguf", "--concurrency", "2")
    assert report["inventory"]["revision"] == "abc"
    assert report["inventory"]["repository"] == "org/demo"
    assert report["metadata"]["architecture"] == "qwen3"
    assert report["viability"]["estimate"]["kv_gib"] == 4096 * 4096 * 2 / 2**30
    (root / "draft.gguf").write_bytes(data)
    profile(tmp_path, "demo", *args, "--variant", "draft.gguf", ok=False)


def test_long_context_targets_separate_declared_and_estimated(tmp_path):
    safe(tmp_path / "model.safetensors")
    config = {"model_type": "demo", "max_position_embeddings": 65536, "head_dim": 128,
              "num_hidden_layers": 8, "num_key_value_heads": 2}
    (tmp_path / "config.json").write_text(json.dumps(config))
    args = ("--path", ".", "--engine", "demo", "--task", "coding", "--context")
    doc = profile(tmp_path, "model", *args, "long")
    assert "viability" not in doc
    low, high = doc["viability_targets"]
    assert low["tokens_per_session"] == 65536 and low["estimate"]["kv_gib"] == 0.5
    assert high["tokens_per_session"] == 131072 and high["estimate"] is None
    assert "above_declared_context" in high["blockers"]
    assert profile(tmp_path, "model", *args, "64K")["viability"]["tokens_per_session"] == 65536
    config["max_position_embeddings"] = 131072
    (tmp_path / "config.json").write_text(json.dumps(config))
    single = profile(tmp_path, "model", *args, "128k")["viability"]
    assert single["estimate"]["kv_gib"] == 1
    assert single["memory_scope"] == "resident_selected_weights"


def hybrid_gguf(path, duplicate_offset=False):
    def text(value):
        return struct.pack("<Q", len(value)) + value.encode()

    fields = {"context_length": 131072, "block_count": 4, "expert_count": 8,
              "attention.key_length": 256, "attention.value_length": 256}
    data = b"GGUF" + struct.pack("<IQQ", 3, 3, len(fields) + 2)
    data += text("general.architecture") + struct.pack("<I", 8) + text("nemochonk")
    for key, value in fields.items():
        data += text("nemochonk." + key) + struct.pack("<II", 4, value)
    data += text("nemochonk.attention.head_count_kv") + struct.pack("<IIQ4i", 9, 5, 4, 0, 1, 0, 1)
    for name, offset in [("blk.2.ffn_down_exps.weight", 3), ("token_embd.weight", 0),
                         ("blk.2.ffn_down_shexp.weight", 0 if duplicate_offset else 2)]:
        data += text(name) + struct.pack("<IQIQ", 1, 8, 0, offset << 20)
    with path.open("wb") as f:
        f.write(data)
        f.truncate((len(data) + 31) // 32 * 32 + (7 << 20))


def test_hybrid_residency_kv_and_process_cap(tmp_path):
    hybrid_gguf(tmp_path / "hybrid.gguf")
    args = ("--path", ".", "--engine", "splash", "--task", "coding", "--context", "long")
    full = profile(tmp_path, "hybrid", *args)
    assert full["inventory"]["tensor_layout"]["expert_bytes"] == 4 << 20
    assert full["inventory"]["tensor_layout"]["embedding_bytes"] == 2 << 20
    assert full["assumptions"]["attention_layers"] == 2
    assert full["viability_targets"][1]["estimate"]["kv_gib"] == 0.25
    split = profile(tmp_path, "hybrid", *args, "--expert-memory-mib", "1",
                    "--embedding-cache-mib", "1", "--kv-type", "int8", "--memory-limit-gib", "1")
    assert split["inventory"]["streamed_bytes"] == 4 << 20
    assert split["inventory"]["weight_bytes"] == full["inventory"]["weight_bytes"]
    row = split["scenarios"][0]
    assert row["resident_weights_gib"] + row["streamed_gib"] == row["weights_gib"]
    low, high = split["viability_targets"]
    assert low["estimate"]["kv_gib"] == 0.0625
    assert high["estimate"]["kv_gib"] == 0.125
    assert high["memory_scope"] == "partial_ssd"
    assert "process_limit_exceeded" in high["blockers"]
    assert "ssd_streaming_unverified" in high["checks"]
    assert "kv_precision_unverified" in high["checks"]
    q4 = profile(tmp_path, "hybrid", *args, "--kv-type", "int4", "--concurrency", "2")
    assert q4["viability_targets"][1]["estimate"]["kv_gib"] == 0.125


def test_streaming_requires_known_tensor_layout(tmp_path):
    hybrid_gguf(tmp_path / "hybrid.gguf", duplicate_offset=True)
    args = ("--path", ".", "--engine", "splash", "--task", "coding")
    for options in [("--expert-memory-mib", "1"), ("--embedding-cache-mib", "1"),
                    ("--memory-limit-gib", "NaN"), ("--expert-memory-mib", "0"),
                    ("--kv-type", "auto"), ("--memory-limit-gib", "12", "--device", "cuda")]:
        profile(tmp_path, "hybrid", *args, *options, ok=False)
