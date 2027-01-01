"""Black-box benchmark tests. Only the local HTTP fixture receives tasks."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import platform
import re
from pathlib import Path
import subprocess
import threading

import pytest


BINARY = Path(os.getenv("LLM_LAN_BIN", "console/target/debug/llm-lan")).resolve()
pytestmark = pytest.mark.skipif(not BINARY.is_file(), reason="Build the Rust console first")


class FixtureProxy(BaseHTTPRequestHandler):
    def send_json(self, body, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer test-only":
            return self.send_json({}, 401)
        active = "changed" if self.server.mode == "swap" and self.server.count else "served"
        engine = getattr(self.server, "engine", "test-engine")
        build = "b2" if self.server.mode == "build_swap" and self.server.count else "b1"
        context = getattr(self.server, "context", 2048)
        info = {"schema_version": 1, "engine": engine, "build": build, "context": context, "slots": 1}
        bodies = {
            "/health": {"backend": "up"},
            "/v1/server": {"backend_local": self.server.mode != "remote", "node": "llm-lan-test", "public_model": "stable", "backend": "up"},
            "/v1/models": {"data": [{"id": "stable", "backend_model": active, "llm_lan": info}]},
            "/runtime": {"status": "ok", "model": active, "backend": engine,
                         "identity_source": "catalog_v1", "build_info": build,
                         "model_path": "/private/fixture", "context": context, "slots": 1},
        }
        if self.server.mode == "ambiguous":
            bodies["/runtime"]["identity_source"] = "unverified"
        if self.server.mode == "missing_build":
            del bodies["/runtime"]["build_info"]
        self.send_json(bodies[self.path])

    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        assert self.headers.get("Authorization") == "Bearer test-only"
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == "stable"
        self.server.count += 1
        mode = self.server.mode
        if mode == "busy":
            return self.send_json({"error": "busy"}, 429)
        answer = "def fizzbuzz(n): return []" if mode == "wrong" else "[16,4,4]"
        model = "unexpected" if mode == "mismatch" else "served"
        if mode == "missing_model":
            model = None
        finish = "length" if mode == "truncated" else "stop"
        usage = {"completion_tokens": 13, "prompt_tokens": 111,
                 "prompt_tokens_details": {"cached_tokens": 22}}
        if hasattr(self.server, "context"):
            messages = body["messages"]
            prompt = messages[1]["content"]
            tokens = prompt.count("The city archive") * 35 + 120 + len(messages) * 12
            if not body["stream"]:
                assert body["max_tokens"] == 1
                return self.send_json({"model": model, "usage": {"prompt_tokens": tokens}})
            assert body["stream_options"]["include_usage"]
            self.server.inputs.append(messages)
            codes = re.findall(r"code is ([0-9]+)", prompt)
            assert len(codes) == 3
            index = len(messages) // 2 - 1
            answer = json.dumps([codes[index]] if index < 3 else codes[::-1])
            usage["prompt_tokens"] = tokens
            if len(self.server.inputs) > 1:
                usage["prompt_tokens_details"]["cached_tokens"] = tokens - 100
            if mode == "underfilled":
                usage["prompt_tokens"] = 1024
            if mode == "no_usage":
                usage = {}
        if not body["stream"]:
            return self.send_json({"model": model, "choices": [
                {"message": {"content": answer}, "finish_reason": finish}
            ]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        for delta, reason in [({"reasoning_content": "hidden"}, None),
                              ({"content": answer}, None), ({}, finish)]:
            data = {"model": model, "choices": [{"delta": delta, "finish_reason": reason}]}
            event = ("data: " + json.dumps(data) + "\r\n\r\n").encode()
            self.wfile.write(event[:8])
            self.wfile.write(event[8:])
        self.wfile.write(("data: " + json.dumps({"choices": [], "usage": usage}) + "\n\n").encode())
        if mode != "incomplete":
            self.wfile.write(b"data: [DONE]\n\n")


@pytest.fixture
def service(tmp_path):
    (tmp_path / ".env").write_text("LLM_LAN_NODE=llm-lan-test\nLLM_LAN_API_KEY=test-only\n")
    with ThreadingHTTPServer(("127.0.0.1", 0), FixtureProxy) as server:
        server.mode = "ok"
        server.count = 0
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def run(*args, ok=True):
            result = subprocess.run(
                [BINARY, "benchmark", "--json", *args], cwd=tmp_path,
                env={"PATH": os.environ["PATH"], "API_PORT": str(server.server_port)},
                capture_output=True, text=True, timeout=15,
            )
            assert (result.returncode == 0) == ok, result.stderr
            for value in ("test-only", "/private/fixture", "hidden", "fizzbuzz"):
                assert value not in result.stdout + result.stderr
            return json.loads(result.stdout) if result.stdout else None

        try:
            yield server, run
        finally:
            server.shutdown()
            thread.join()


def test_history_and_comparison(service):
    server, run = service
    args = ("--quick", "--role", "coding", "--concurrency", "2")
    assert run("--history") == []
    assert run(*args, "--node", "llm-lan-other", ok=False) is None
    assert server.count == 0
    first = run(*args, "--node", "llm-lan-test")
    assert first["identity"]["model"] == "served"
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        signals = first["memory"]["unified"]
        assert signals["samples"] >= 2
        assert signals["peak_pressure"] in (None, "normal", "warning", "critical")
        if signals["swap_start_mib"] is not None:
            assert signals["swap_peak_mib"] >= signals["swap_start_mib"]
    else:
        assert "unified" not in first["memory"]
    assert first["summary"][0]["passed"] == 2
    assert first["samples"][0]["first_visible_ms"] is not None
    assert first["samples"][0]["completion_tokens"] == 13
    assert first["samples"][0]["decode_tps"] is None
    regular = run(*args, "--transport", "json")
    assert regular["samples"][0]["first_visible_ms"] is None
    assert regular["samples"][0]["completion_tokens"] is None
    assert run("--compare", ok=False) is None
    server.mode = "wrong"
    last = run(*args)
    assert last["summary"][0]["passed"] == last["summary"][0]["errors"] == 0
    assert len(run("--history")) == 3
    assert [r["started_unix_ms"] for r in run("--compare")] == [
        last["started_unix_ms"], first["started_unix_ms"]]


def test_output_budget_separates_reports(service):
    server, run = service
    args = ("--quick", "--role", "coding")
    assert run(*args, "--max-tokens", "2048", ok=False) is None
    assert server.count == 0
    assert run(*args)["settings"]["max_tokens"] == 512
    assert run(*args, "--max-tokens", "1024")["settings"]["max_tokens"] == 1024
    assert run("--compare", ok=False) is None


@pytest.mark.parametrize("mode,error", [
    ("incomplete", "incomplete_sse"), ("truncated", "truncated"), ("busy", "HTTP 429"),
    ("swap", None), ("mismatch", None), ("missing_model", None), ("build_swap", None),
])
def test_invalid_samples(service, mode, error):
    server, run = service
    server.mode = mode
    report = run("--quick", "--role", "coding", ok=False)
    if error is None:
        assert report is None and run("--history") == []
    else:
        assert report["summary"][0]["errors"] == 1
        assert report["samples"][0]["error"] == error
        assert not report["samples"][0]["passed"]


def test_agent_preflight_without_inference(service, tmp_path):
    server, run = service
    info = run("--list")
    assert len(info["tasks"]) == 12 and info["executes_model_code"] is False
    notes = tmp_path / "notes.md"
    notes.write_text("other\nMiniCPM o 5.5: test-only\n")
    url = "https://huggingface.co/openbmb/MiniCPM-o-5_5"
    result = run("--profile", url, "--lessons", str(notes))
    assert result["lesson_line_matches"] == [2]
    assert result["local_reports"] == [] and not result["inference_performed"]
    assert not result["metadata"]["online"]
    assert not result["external"]["comparable_to_local_suite"]
    assert result["runtime"]["compatibility"] == "unverified"
    assert result["metadata"]["declared_context"] == 262144
    q4 = next(v for v in result["scenarios"] if "Q4_K_M" in v["artifact"])
    assert q4["weights_gib"] == pytest.approx(19.7128, abs=0.01)
    assert q4["auxiliary_gib"] == pytest.approx(3.257, abs=0.01)
    assert q4["contexts"][3]["kv_gib"] == 0.3125
    pair = run("--profile", url, "--concurrency", "2")
    assert pair["scenarios"][1]["contexts"][3]["kv_gib"] == 0.625
    assert server.count == 0 and not (tmp_path / "experiments").exists()
    assert run("--profile", "unknown/model")["scenarios"] == []
    assert run("--profile", "https://example.org/a/b", "--online", ok=False) is None


def test_profile_matches_registered_source_and_preserves_token_counts(service, tmp_path):
    server, run = service
    (tmp_path / "config").mkdir()
    (tmp_path / "config/models.yaml").write_text(
        "models:\n  local: {alias: served, source: org/model}\n"
    )
    report = run("--quick", "--role", "coding")
    sample = report["samples"][0]
    assert sample["finish_reason"] == "stop"
    assert sample["prompt_tokens"] == 111 and sample["cached_prompt_tokens"] == 22
    assert run("--profile", "other/model")["local_reports"] == []
    hit, = run("--profile", "org/model")["local_reports"]
    assert hit["max_passed_prompt_tokens"] == 111
    assert server.count == 1


def test_viability_before_inference(service, tmp_path):
    server, run = service
    args = ("--profile", "openbmb/MiniCPM-o-5_5", "--engine", "llama.cpp",
            "--task", "voice", "--variant")
    q4 = "MiniCPM-o-5_5-Q4_K_M.gguf"
    report = run(*args, q4, "--context", "12288", "--concurrency", "2")
    check = report["viability"]
    assert check["schema_version"] == 1
    assert check["estimate"]["kv_gib"] == pytest.approx(0.46875)
    assert "modality_unverified" in check["checks"]
    assert "architecture_unverified" in check["checks"]
    assert check["decision"] != "candidate"
    assert not report["inference_performed"]
    assert "requires_gguf" in run(*args, "safetensors")["viability"]["blockers"]
    limit = run(*args, q4, "--context", "262145")["viability"]
    assert "above_declared_context" in limit["blockers"] and limit["estimate"] is None
    for extra in [("unknown",), (q4, "--context", "0"), (q4, "--device", "auto")]:
        assert run(*args, *extra, ok=False) is None
    assert server.count == 0 and not (tmp_path / "experiments").exists()


def test_local_variant_unknown_engine(service, tmp_path):
    server, run = service
    (tmp_path / "config").mkdir()
    (tmp_path / "demo.gguf").write_bytes(b"fixture")
    (tmp_path / "config/models.yaml").write_text(
        "models:\n  demo: {path: demo.gguf, mmproj: missing.gguf}\n"
    )
    result = run("--profile", "demo", "--engine", "unknown-engine",
                 "--variant", "demo", "--task", "vision")["viability"]
    assert result["format"] == "gguf"
    assert "missing_components" in result["blockers"]
    assert "format_unverified" in result["checks"]
    assert "modality_unverified" in result["checks"]
    assert server.count == 0


@pytest.mark.parametrize("mode", ["ambiguous", "missing_build", "remote"])
def test_unverified_runtime_rejected_before_inference(service, mode):
    server, run = service
    server.mode = mode
    assert run("--quick", ok=False) is None
    assert server.count == 0 and run("--history") == []


def test_check_target_without_generating_load(service):
    server, run = service
    identity = run("--identify", "--node", "llm-lan-test")
    assert identity["source"] == "catalog_v1" and identity["build"] == "b1"
    for flag in ["--engine", "--build", "--model"]:
        assert run("--quick", flag, "wrong", ok=False) is None
    assert run("--identify", "--quick", ok=False) is None
    assert server.count == 0 and run("--history") == []


def test_external_api_history_is_readable_but_not_ranked(service, tmp_path):
    server, run = service
    server.engine = "Ollama"
    assert run("--quick", ok=False) is None
    assert run("--profile", "demo", "--engine", "ollama", "--task", "coding",
               "--variant", "demo", ok=False) is None
    assert server.count == 0
    server.engine = "test-engine"
    report = run("--quick", "--role", "coding")
    report["identity"]["engine"] = "ollama"
    folder = tmp_path / "experiments/benchmarks"
    (folder / "old.json").write_text(json.dumps(report))
    assert len(run("--history")) == 2
    assert run("--compare", ok=False) is None
    assert run("--compare-engines", ok=False) is None
    assert len(run("--profile", "served")["local_reports"]) == 1


@pytest.mark.parametrize("window", [64, 128])
def test_long_context_replay_and_controlled_history(service, window):
    server, run = service
    server.context = window * 1024
    server.inputs = []
    report = run("--long-context", f"{window}k", "--max-tokens", "1024")
    assert server.count == 7
    assert report["settings"]["long_context"] == server.context
    assert report["summary"][0]["passed"] == 5
    assert [len(m) for m in server.inputs] == [2, 2, 4, 6, 8]
    assert server.inputs[0] == server.inputs[1]
    assert all(m[1] == server.inputs[0][1] for m in server.inputs)
    rows = report["samples"]
    assert [r["task"] for r in rows] == ["fresh", "replay", "middle", "end", "recall"]
    assert all(.95 <= r["prompt_tokens"] / (server.context - 1024) <= 1 for r in rows)
    assert rows[1]["cached_prompt_tokens"] > rows[0]["cached_prompt_tokens"]
    assert "Station ALPHA" not in json.dumps(run("--history"))
    assert run("--compare", ok=False) is None


@pytest.mark.parametrize("mode,reason", [("underfilled", "context_out_of_range"),
                                          ("no_usage", "missing_usage")])
def test_long_context_requires_observed_coverage(service, mode, reason):
    server, run = service
    server.context = 65536
    server.inputs = []
    server.mode = mode
    report = run("--long-context", "64k", ok=False)
    assert report["samples"][0]["error"] == reason
    assert server.count == 3 and report["summary"][0]["passed"] == 0


def test_long_context_rejects_unsupported_load_before_sending(service):
    server, run = service
    for extra in [(), ("--role", "coding"), ("--quick",), ("--concurrency", "2"),
                  ("--transport", "json"), ("--long-context", "128k")]:
        assert run("--long-context", "64k", *extra, ok=False) is None
    assert server.count == 0
