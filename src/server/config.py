"""Configuration loader for LLM LAN Server.

Loads and merges settings from YAML config files and environment variables.
"""

import ipaddress
import os
from pathlib import Path
from typing import Any

import yaml

from .envfile import inject_env_file
from .files import usable_file

ROOT_DIR = Path(__file__).resolve().parent.parent.parent

inject_env_file(ROOT_DIR / ".env")
CONFIG_DIR = ROOT_DIR / "config"


def load_yaml(filename: str) -> dict[str, Any]:
    """Load a YAML file from the config directory."""
    path = CONFIG_DIR / filename
    if not path.exists():
        if filename == "models.yaml":
            example = CONFIG_DIR / "models.yaml.example"
            if example.is_file():
                path = example
            else:
                raise FileNotFoundError(
                    f"Model registry not found: {path}; shared example is missing too."
                )
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {path}")
    with open(path) as f:
        return yaml.safe_load(f) or {}


def get_server_config() -> dict[str, Any]:
    """Load server configuration with env overrides."""
    cfg = load_yaml("server.yaml").get("server", {})
    cfg["host"] = os.getenv("LLAMA_HOST", cfg.get("host", "127.0.0.1"))
    cfg["port"] = int(os.getenv("LLAMA_PORT", cfg.get("port", 8080)))
    cfg["api_port"] = int(os.getenv("API_PORT", cfg.get("api_port", 8082)))
    return cfg


def get_api_config() -> dict[str, Any]:
    """Return public proxy address from API-specific settings."""
    server = load_yaml("server.yaml").get("server", {})
    return {
        "host": os.getenv("API_HOST", "127.0.0.1").strip(),
        "port": int(os.getenv("API_PORT", server.get("api_port", 8082))),
    }


def api_key(values=None) -> str:
    """Resolve the canonical key first, keeping old installations functional."""
    for name in ("LLM_LAN_API_KEY", "LIVETOKENS_API_KEY"):
        value = os.getenv(name) or (values or {}).get(name)
        if value:
            return value
    return ""


def get_public_model_id() -> str:
    return public_model_id(os.getenv("API_HOST", "127.0.0.1"), os.getenv("API_MODEL_ID", ""))


def public_model_id(host: str, override: str = "") -> str:
    """Keep the public ID independent of the loaded weights."""
    if override.strip():
        return override.strip()
    try:
        address = ipaddress.ip_address(host.strip())
    except ValueError:
        return "llm-lan-local"
    if isinstance(address, ipaddress.IPv4Address) and any(
        address in ipaddress.ip_network(network)
        for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        return f"llm-lan-{address.packed[-1]}"
    return "llm-lan-local"


def get_model_config(model_name: str | None = None) -> dict[str, Any]:
    """Load configuration for a specific model.

    Falls back to the active model defined in server.yaml if no name is given.
    """
    models = load_yaml("models.yaml").get("models", {})
    if model_name is None:
        server_cfg = get_server_config()
        model_name = server_cfg.get("active_model", next(iter(models), None))
    if model_name not in models:
        raise KeyError(f"Model '{model_name}' not found in models.yaml")
    model_cfg = models[model_name]
    # Resolve relative model path against project root
    model_cfg["path"] = str(ROOT_DIR / model_cfg["path"])
    draft = model_cfg.get("draft_model")
    if draft:
        draft_path = Path(draft)
        model_cfg["draft_model"] = str(
            draft_path if draft_path.is_absolute() else ROOT_DIR / draft_path
        )
    ple_file = model_cfg.get("ple_file")
    if ple_file:
        ple_path = Path(ple_file)
        model_cfg["ple_file"] = str(
            ple_path if ple_path.is_absolute() else ROOT_DIR / ple_path
        )
    # The vision projector follows the same relative-to-repo-root rule as the
    # weights, draft model and PLE file (ADR-001, vision integrity).
    mmproj = model_cfg.get("mmproj")
    if mmproj:
        mmproj_path = Path(mmproj)
        model_cfg["mmproj"] = str(
            mmproj_path if mmproj_path.is_absolute() else ROOT_DIR / mmproj_path
        )
    model_cfg["name"] = model_name
    return model_cfg


# Keys that make up a per-model effective llama.cpp profile. Every one of these
# is resolved to a concrete value by get_effective_profile (model entry >
# server.yaml defaults > DEFAULT_FALLBACKS) so scripts/start-server.sh and the
# server resolve identical arguments.
EFFECTIVE_PROFILE_KEYS = (
    "ctx_size",
    "n_gpu_layers",
    "threads",
    "batch_size",
    "ubatch_size",
    "parallel",
    "flash_attn",
    "cache_type_k",
    "cache_type_v",
    "output_tokens",
    "reasoning",
    "reasoning_effort",
    "reasoning_budget",
    "reasoning_preserve",
    "n_cpu_moe",
    "spec_type",
    "spec_draft_n_max",
    "draft_model",
    "override_tensor",
    "ple_file",
)

# Model flags that are not llama.cpp arguments but drive the server and the API
# proxy. ``vision`` toggles image support; ``mmproj`` is the companion vision
# projector path passed to llama-server via --mmproj (empty when disabled).
MODEL_FLAGS = (
    "vision",
    "mmproj",
)

# Hard-coded last-resort fallbacks used when a key is absent from both the
# model entry and config/server.yaml.
DEFAULT_FALLBACKS = {
    "ctx_size": 32768,
    "n_gpu_layers": 99,
    "threads": 12,
    "batch_size": 4096,
    "ubatch_size": 4096,
    "parallel": 1,
    "flash_attn": True,
    "cache_type_k": "q8_0",
    "cache_type_v": "q8_0",
    "output_tokens": 8192,
    "reasoning": False,
    "reasoning_effort": "default",
    "reasoning_budget": -1,
    "reasoning_preserve": False,
    "n_cpu_moe": 0,
    "spec_type": "none",
    "spec_draft_n_max": 3,
    "draft_model": "",
    "override_tensor": "",
    "ple_file": "",
    "vision": False,
    "mmproj": "",
}

PROFILE_ENV_OVERRIDES = {
    "ctx_size": ("LLAMA_CTX_SIZE", int),
    "threads": ("LLAMA_THREADS", int),
    "batch_size": ("LLAMA_BATCH_SIZE", int),
    "ubatch_size": ("LLAMA_UBATCH_SIZE", int),
    "parallel": ("LLAMA_PARALLEL", int),
    "n_cpu_moe": ("LLAMA_N_CPU_MOE", int),
}


def get_context_profiles() -> dict[str, int]:
    """Return named local context profiles from server.yaml."""
    server = load_yaml("server.yaml").get("server", {})
    profiles = server.get("context_profiles", {})
    return {str(name): int(size) for name, size in profiles.items()}


def get_active_context_profile(
    context_profile: str | bool | None = None,
) -> tuple[str, int] | None:
    """Resolve an optional context profile override.

    Only an explicit CONTEXT_PROFILE is an execution override. The configured
    default is materialized in the active model's ctx_size so models with
    deliberately smaller windows are not changed implicitly.
    """
    profiles = get_context_profiles()
    if context_profile is False:
        return None
    profile_name = (
        context_profile
        if isinstance(context_profile, str) and context_profile
        else os.getenv("CONTEXT_PROFILE")
    )
    if not profile_name:
        return None
    if profile_name not in profiles:
        raise ValueError(
            f"Unknown context profile '{profile_name}'. "
            f"Choose one of: {', '.join(profiles)}"
        )
    return profile_name, profiles[profile_name]


def get_server_defaults() -> dict[str, Any]:
    """Effective llama.cpp defaults from config/server.yaml."""
    return load_yaml("server.yaml").get("server", {}).get("defaults", {})


def get_effective_profile(
    model_name=None,
    context_profile: str | bool | None = None,
) -> dict[str, Any]:
    """Return the resolved llama.cpp profile for a model.

    Precedence for every key in EFFECTIVE_PROFILE_KEYS:
      model entry > config/server.yaml defaults > DEFAULT_FALLBACKS.

    The result mirrors what scripts/start-server.sh emits so the two stay in
    sync. ``path`` and ``name`` come from get_model_config.
    """
    model_cfg = get_model_config(model_name)
    defaults = get_server_defaults()
    profile = {}
    for key in EFFECTIVE_PROFILE_KEYS:
        if model_cfg.get(key) is not None:
            profile[key] = model_cfg[key]
        elif key in defaults:
            profile[key] = defaults[key]
        else:
            profile[key] = DEFAULT_FALLBACKS[key]
    named_context = get_active_context_profile(context_profile)
    if named_context:
        profile["ctx_size"] = named_context[1]
    # Model flags are resolved like profile keys but are not llama.cpp arguments
    # themselves; the server and the proxy read them separately.
    for key in MODEL_FLAGS:
        if model_cfg.get(key) is not None:
            profile[key] = model_cfg[key]
        else:
            profile[key] = DEFAULT_FALLBACKS[key]
    # Low-level environment overrides remain the final authority for
    # diagnostics and automation.
    for key, (env_name, converter) in PROFILE_ENV_OVERRIDES.items():
        value = os.getenv(env_name)
        if value not in (None, ""):
            profile[key] = converter(value)
    return profile


def get_logging_config() -> dict[str, Any]:
    """Load logging configuration."""
    cfg = load_yaml("server.yaml").get("logging", {})
    cfg["level"] = os.getenv("LOG_LEVEL", cfg.get("level", "INFO"))
    cfg["dir"] = os.getenv("LOG_DIR", cfg.get("dir", "./logs"))
    return cfg


def list_models() -> dict[str, dict[str, Any]]:
    """Return all configured models."""
    return load_yaml("models.yaml").get("models", {})


def list_available_models() -> dict[str, dict[str, Any]]:
    """Return only models whose configured files exist locally."""
    available = {}
    for name, model in list_models().items():
        if model.get("runtime") == "remote":
            continue
        path = ROOT_DIR / model["path"]
        ple_file = model.get("ple_file")
        mmproj = model.get("mmproj")
        present = usable_file(path) and (
            not ple_file or usable_file(ROOT_DIR / ple_file)
        )
        # A vision model is only available when its projector is usable; a
        # declared mmproj must exist too even without ``vision: true``. This
        # prevents advertising a vision model that cannot load images
        # (ADR-001, vision integrity).
        if present and (model.get("vision") or mmproj):
            present = bool(mmproj) and usable_file(ROOT_DIR / mmproj)
        if present:
            available[name] = model
    return available
