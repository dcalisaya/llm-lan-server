"""Serve a read-only laboratory panel on loopback."""

from pathlib import Path
import json
import subprocess

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .hardware import detect_hardware, runtime_options
from src.server.engine import resolve_engine

PROJECT_DIR = Path(__file__).resolve().parents[2]
STATIC_DIR = Path(__file__).with_name("static")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/diagnostics")
def diagnostics():
    hardware = detect_hardware(PROJECT_DIR)
    binary = PROJECT_DIR / "recommender/target/release/llm-lan-server-recommend"
    recommendation = None
    if binary.is_file():
        try:
            result = subprocess.run(
                [str(binary), "--profiles", str(PROJECT_DIR / "profiles/hardware.json"), "--json", "--all-profiles"],
                cwd=PROJECT_DIR, capture_output=True, text=True, timeout=5, check=True,
            )
            recommendation = json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            recommendation = {"error": "No se pudo calcular la recomendación."}
    return {
        "hardware": hardware,
        "engine": resolve_engine(),
        "runtimes": runtime_options(hardware, PROJECT_DIR),
        "recommendation": recommendation,
    }


def main():
    print("LLM Lan Server · Lab: http://127.0.0.1:8090", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=8090)


if __name__ == "__main__":
    main()
