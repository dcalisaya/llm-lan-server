"""HTTP contract tests against the built Rust executable and a local stub."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import subprocess
import threading
import time

import httpx
import pytest

BINARY = Path(os.getenv("LLM_LAN_BIN", "rust/target/debug/llm-lan")).resolve()
pytestmark = pytest.mark.skipif(not BINARY.is_file(), reason="Build the Rust console first")


class Backend(BaseHTTPRequestHandler):
    def reply(self, data, status=200):
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("x-request-id", "test")
        self.send_header("retry-after", "2")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        if self.path == "/v1/models" and hasattr(self.server, "catalog"):
            self.reply({"data": self.server.catalog})
        elif self.path == "/status" and hasattr(self.server, "splash"):
            self.reply(self.server.splash)
        elif self.path == "/api/ps" and hasattr(self.server, "loaded"):
            self.reply({"models": self.server.loaded})
        elif self.path == "/api/version" and hasattr(self.server, "loaded"):
            self.reply({"version": "1.2.3"})
        elif self.path == "/v1/models":
            self.reply({"data": [{"id": "stable", "root": "active"},
                                 {"id": "active", "context_length": 4096},
                                 {"id": "other", "root": "active"}]})
        elif self.path == "/props" and self.server.props:
            self.reply({"model_alias": "active", "default_generation_settings": {"n_ctx": 512},
                        "total_slots": 2})
        else:
            self.reply({}, 404)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if hasattr(self.server, "catalog"):
            assert data["model"] == "active"
            self.server.requests += 1
            if self.server.swap:
                self.server.catalog[0]["llm_lan"]["build"] = "changed"
            return self.reply({"model": "active", "choices": [
                {"message": {"content": "[16,4,4]"}, "finish_reason": "stop"}]})
        if data.get("prompt") == "error":
            self.reply({"detail": "busy"}, 429)
        elif data.get("prompt") == "stream":
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b"data: first\n\n")
            self.wfile.flush()
            if self.server.release.wait(3):
                self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.reply([self.path, data, self.headers.get("authorization")])


@pytest.fixture
def proxy(tmp_path, request):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/server.yaml").write_text("server: {}")
    (tmp_path / "weights").write_bytes(b"x")
    (tmp_path / "config/models.yaml").write_text(
        "models:\n  local: {alias: active, path: weights, output_tokens: 128, reasoning: true}\n"
    )
    if getattr(request, "param", {}).get("LLM_LAN_NODE"):
        (tmp_path / ".env").write_text("LLM_LAN_NODE=llm-lan-test\n")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with ThreadingHTTPServer(("127.0.0.1", 0), Backend) as backend:
        backend.release = threading.Event()
        backend.props = False
        worker = threading.Thread(target=backend.serve_forever, daemon=True)
        worker.start()
        proc = subprocess.Popen([BINARY, "proxy"], cwd=tmp_path, env={
            "API_PORT": str(port), "LLAMA_PORT": str(backend.server_port),
            **getattr(request, "param", {"LLM_LAN_API_KEY": "test", "LIVETOKENS_API_KEY": "old", "API_MODEL_ID": "stable"}),
        })
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                for _ in range(100):
                    assert proc.poll() is None
                    try:
                        assert client.get("/health").json()["backend"] == "up"
                        break
                    except httpx.ConnectError:
                        time.sleep(0.02)
                else:
                    pytest.fail("proxy startup timed out")
                yield client, backend
        finally:
            backend.release.set()
            proc.terminate()
            proc.wait(timeout=5)
            backend.shutdown()
            worker.join()


def test_access_and_discovery(proxy):
    client, backend = proxy
    for path in ("/runtime", "/v1/models"):
        assert client.get(path).status_code == 401
    client.headers["authorization"] = "Bearer test"
    assert client.get("/runtime").json()["source"] == "/v1/models"
    model, = client.get("/v1/models").json()["data"]
    assert (model["id"], model["backend_model"], model["context_length"]) == ("stable", "active", 4096)
    backend.props = True
    runtime = client.get("/runtime").json()
    assert (runtime["context"], runtime["slots"], runtime["model_name"]) == (512, 2, "local")
    assert client.get("/v1/models").json()["data"][0]["max_output_tokens"] == 128


def test_routing_and_errors(proxy):
    client, _ = proxy
    path = "/v1/chat/completions"
    assert client.post(path, json={}).status_code == 401
    client.headers["authorization"] = "bearer test"
    for raw, code in [(b"{", "invalid_json"), (b"[]", "invalid_body")]:
        response = client.post(path, content=raw)
        assert response.status_code == 400 and response.json()["error"]["code"] == code
    for model in ("stable", "unknown", "other", None):
        data = {"model": model, "stream": True, "messages": [], "tools": []}
        response = client.post(path, json=data)
        data["model"] = "other" if model == "other" else "active"
        assert response.json() == [path, data, None]
    response = client.post("/v1/completions", json={"prompt": "error", "stream": True})
    assert response.status_code == 429 and response.json()["error"]["message"] == "busy"
    assert response.headers["retry-after"] == "2" and response.headers["x-request-id"] == "test"


def test_sse_is_incremental(proxy):
    client, backend = proxy
    client.headers["authorization"] = "Bearer test"
    with client.stream("POST", "/v1/completions", json={"prompt": "stream", "stream": True}) as r:
        assert r.headers["cache-control"] == "no-cache"
        lines = r.iter_lines()
        assert next(lines) == "data: first"
        backend.release.set()
        assert list(lines) == ["", "data: [DONE]", ""]


def test_non_loopback_requires_key(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/server.yaml").write_text("server: {}")
    result = subprocess.run([BINARY, "proxy"], cwd=tmp_path, env={"API_HOST": "192.0.2.1"},
                            capture_output=True, timeout=3)
    assert result.returncode != 0 and b"LLM_LAN_API_KEY" in result.stderr


def test_background_proxy_without_venv_or_registry(tmp_path):
    import shutil

    root = Path(__file__).resolve().parents[1]
    (tmp_path / "config").mkdir()
    (tmp_path / "config/server.yaml").write_text("server: {}")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/llm-lan").symlink_to(BINARY)
    (tmp_path / "scripts").mkdir()
    for name in ("listener-guard.sh", "port-guard.sh", "load-env.sh", "start-api.sh", "run-api.sh", "api-host-guard.sh", "stop-api.sh"):
        shutil.copy(root / "scripts" / name, tmp_path / "scripts")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {"PATH": os.environ["PATH"], "API_PORT": str(port), "LLAMA_PORT": "1"}
    subprocess.run(["bash", "scripts/start-api.sh"], cwd=tmp_path, env=env, check=True)
    try:
        r = httpx.get(f"http://127.0.0.1:{port}/health", trust_env=False)
        assert r.json() == {"status": "degraded", "backend": "down"}
    finally:
        subprocess.run(["bash", "scripts/stop-api.sh"], cwd=tmp_path, env=env, check=True)


@pytest.mark.parametrize("role", ["api", "server"])
def test_stop_never_adopts_an_unregistered_listener(tmp_path, role):
    import shutil

    root = Path(__file__).resolve().parents[1]
    (tmp_path / "scripts").mkdir()
    (tmp_path / "logs").mkdir()
    for name in (f"stop-{role}.sh", "listener-guard.sh"):
        shutil.copy(root / "scripts" / name, tmp_path / "scripts")
    child = subprocess.Popen(
        ["python3", "-u", "-c",
         "import socket,time;s=socket.socket();s.bind(('127.0.0.1',0));"
         "s.listen();print(s.getsockname()[1]);time.sleep(30)"],
        cwd=tmp_path, stdout=subprocess.PIPE, text=True,
    )
    try:
        port = child.stdout.readline().strip()
        assert port.isdigit()
        env = {"PATH": os.environ["PATH"], "LLAMA_PORT": port, "API_PORT": port}
        result = subprocess.run(["bash", f"scripts/stop-{role}.sh"], cwd=tmp_path,
                                env=env, capture_output=True, timeout=4)
        assert result.returncode != 0 and child.poll() is None
    finally:
        child.terminate()
        child.wait(timeout=5)

@pytest.mark.parametrize("proxy", [{"LIVETOKENS_API_KEY": "legacy"}], indirect=True)
def test_legacy_token_and_default_id(proxy):
    client, _ = proxy
    assert client.get("/v1/models").status_code == 401
    client.headers["authorization"] = "Bearer legacy"
    assert client.get("/v1/models").json()["data"][0]["id"] == "llm-lan-local"


def test_node_bound_independent_services(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / ".env").write_text("LLM_LAN_NODE=llm-lan-test\nLLM_LAN_API_KEY=test\n")
    (tmp_path / "config/server.yaml").write_text("server: {}")
    (tmp_path / "weights").write_bytes(b"x")
    (tmp_path / "config/models.yaml").write_text(
        "models:\n  first: {path: weights}\n  second: {path: weights}\n"
    )
    (tmp_path / "scripts/start-server.sh").write_text("""exec python3 -u - <<'PY'
from http.server import HTTPServer, BaseHTTPRequestHandler
import os, json
class Engine(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"status":"ok","model_alias":os.environ["MODEL_NAME"],"build_info":"b-test"}).encode())
HTTPServer(("127.0.0.1",int(os.environ["LLAMA_PORT"])),Engine).serve_forever()
PY
""")
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        port = a.getsockname()[1]
        env = {"PATH": os.environ["PATH"], "API_PORT": str(port),
               "LLAMA_PORT": str(b.getsockname()[1])}

    def cli(*args, ok=True):
        result = subprocess.run([BINARY, *args], cwd=tmp_path, env=env,
                                capture_output=True, text=True, timeout=15)
        assert (result.returncode == 0) == ok, result.stderr
        return result.stdout

    assert cli("node").strip() == "llm-lan-test"
    cli("proxy", "start", "--node", "llm-lan-test")
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
            assert client.get("/v1/server").status_code == 401
            client.headers["authorization"] = "Bearer test"
            assert client.get("/v1/server").json()["node"] == "llm-lan-test"
            assert client.get("/v1/models").json()["data"] == []
            r = client.post("/v1/chat/completions", json={})
            assert r.status_code == 503 and r.headers["retry-after"] == "2"
            cli("model", "load", "first")
            cli("stop", "--node", "llm-lan-other", ok=False)
            cli("model", "switch", "missing", ok=False)
            assert client.get("/runtime").json()["model"] == "first"
            assert json.loads(cli("benchmark", "--identify", "--json"))["source"] == "supervisor"
            cli("model", "switch", "second")
            assert client.get("/runtime").json()["model"] == "second"
            cli("model", "unload")
            assert client.get("/health").json()["backend"] == "down"
            cli("model", "load", "first")
            cli("proxy", "stop")
            state = json.loads(cli("status", "--json"))["managed"]
            assert state["ready"] and not state["proxy"] and state["model"] == "first"
            cli("proxy", "start")
            assert client.get("/health").json()["backend"] == "up"
            cli("restart", "--node", "llm-lan-test")
            assert client.get("/runtime").json()["model"] == "first"
    finally:
        cli("stop", "--node", "llm-lan-test")


def benchmark_cli(client, cwd, *args, ok=True):
    result = subprocess.run(
        [BINARY, "benchmark", "--json", *args], cwd=cwd,
        env={"PATH": os.environ["PATH"], "API_PORT": str(client.base_url.port),
             "LLM_LAN_NODE": "llm-lan-test", "LLM_LAN_API_KEY": "test"},
        capture_output=True, text=True, timeout=15,
    )
    assert (result.returncode == 0) == ok, result.stderr
    return json.loads(result.stdout) if result.stdout else None


@pytest.mark.parametrize("proxy", [{"LLM_LAN_API_KEY": "test", "LLM_LAN_NODE": "llm-lan-test"}],
                         indirect=True)
def test_external_measurement_and_comparison(proxy, tmp_path):
    client, backend = proxy
    backend.requests = 0
    backend.swap = False
    info = {"schema_version": 1, "engine": "first", "build": "1", "context": 4096, "slots": 1}
    backend.catalog = [{"id": "active", "llm_lan": info}, {"id": "extra"}]

    def run(*args, ok=True):
        return benchmark_cli(client, tmp_path, *args, ok=ok)

    args = ("--quick", "--role", "coding", "--transport", "json")
    assert run(*args, ok=False) is None
    assert backend.requests == 0
    backend.catalog.pop()
    assert run("--identify")["engine"] == "first"
    first = run(*args, "--engine", "first", "--model", "active", "--build", "1")
    assert first["summary"][0]["passed"] == 1
    info.update(engine="second", context=8192)
    run(*args)
    assert run("--compare-engines", ok=False) is None
    info.update(context=4096)
    run(*args)
    assert [r["identity"]["engine"] for r in run("--compare-engines")] == ["second", "first"]
    backend.swap = True
    assert run(*args, ok=False) is None
    assert len(run("--history")) == 3 and backend.requests == 4


@pytest.mark.parametrize("proxy", [{"LLM_LAN_API_KEY": "test", "LLM_LAN_NODE": "llm-lan-test"}],
                         indirect=True)
def test_ollama_api_remains_available_outside_benchmark(proxy, tmp_path):
    client, backend = proxy
    (tmp_path / "logs").mkdir(exist_ok=True)
    (tmp_path / "logs/server.env").write_text("BACKEND=ollama\n")
    backend.catalog = [{"id": "active"}]
    backend.loaded = [{"name": "active", "context_length": 4096}]
    assert benchmark_cli(client, tmp_path, "--identify", ok=False) is None
    backend.loaded[0]["digest"] = "fixture-digest"
    client.headers["authorization"] = "Bearer test"
    runtime = client.get("/runtime").json()
    assert runtime["backend"] == "ollama" and runtime["build_info"] == "1.2.3"
    backend.requests = 0
    assert benchmark_cli(client, tmp_path, "--quick", ok=False) is None
    assert backend.requests == 0


@pytest.mark.parametrize("proxy", [{"LLM_LAN_API_KEY": "test", "LLM_LAN_NODE": "llm-lan-test"}],
                         indirect=True)
def test_splash_status_identity(proxy, tmp_path):
    client, backend = proxy
    (tmp_path / "logs").mkdir(exist_ok=True)
    (tmp_path / "logs/server.env").write_text("BACKEND=splash\n")
    backend.catalog = [{"id": "active", "owned_by": "splash", "context_length": 131072}]
    backend.splash = {
        "schema_version": 9, "ready": True, "maximum_context_tokens": 131072,
        "identity": {"cache": {"build_id": "src-test"}},
        "memory_plan": {"budget": {"concurrent_requests": 1}},
    }
    identity = benchmark_cli(client, tmp_path, "--identify")
    assert identity["source"] == "splash_status_v9" and identity["build"] == "src-test"
    for key, value in [("ready", False), ("maximum_context_tokens", 4096),
                       ("schema_version", 10), ("identity", {}), ("memory_plan", {})]:
        original = backend.splash[key]
        backend.splash[key] = value
        assert benchmark_cli(client, tmp_path, "--identify", ok=False) is None
        backend.splash[key] = original
