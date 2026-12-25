"""Structured logging setup for LLM Lan Server."""

import logging
import sys
from pathlib import Path

from .config import get_logging_config


def setup_logging(name: str = "llm_lan_server") -> logging.Logger:
    """Configure and return a logger with console and file handlers."""
    cfg = get_logging_config()
    level = getattr(logging, cfg.get("level", "INFO").upper(), logging.INFO)
    log_dir = Path(cfg.get("dir", "./logs"))
    log_dir.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(name)
    logger.setLevel(level)

    # Avoid duplicate handlers on reload
    if logger.handlers:
        return logger

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Console handler
    console = logging.StreamHandler(sys.stderr)
    console.setLevel(level)
    console.setFormatter(fmt)
    logger.addHandler(console)

    # File handler
    file_handler = logging.FileHandler(log_dir / f"{name}.log")
    file_handler.setLevel(level)
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    return logger
