"""Shared test setup for a clean checkout."""

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pytest


@pytest.fixture(autouse=True)
def clear_runtime_overrides(monkeypatch):
    for key in (
        "API_HOST", "API_MODEL_ID", "API_PORT", "LIVETOKENS_API_KEY", "LLM_LAN_API_KEY",
        "LLAMA_HOST", "LLAMA_PORT", "LLAMA_CTX_SIZE", "CONTEXT_PROFILE",
        "LLAMA_THREADS", "LLAMA_BATCH_SIZE", "LLAMA_UBATCH_SIZE",
        "LLAMA_PARALLEL", "LLAMA_N_CPU_MOE",
    ):
        monkeypatch.delenv(key, raising=False)

