#!/usr/bin/env python3
"""Sample a running inference process and report its peak resident memory."""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

GIB = 1024**3


def resident_bytes(pid: int) -> int:
    """Read resident set size from the platform's ps command (RSS in bytes)."""
    result = subprocess.run(
        ["ps", "-o", "rss=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
        timeout=3,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise ValueError(f"No readable process found for PID {pid}")
    # macOS and Linux report RSS in KiB with this ps format.
    return int(result.stdout.strip().splitlines()[0]) * 1024


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sample peak RSS for an already-running inference process."
    )
    parser.add_argument("pid", type=int, help="inference server process ID")
    parser.add_argument("--model", required=True, type=Path, help="local model file")
    parser.add_argument("--context", required=True, type=int, help="configured context tokens")
    parser.add_argument("--duration", type=float, default=120, help="sampling duration in seconds (default: 120)")
    parser.add_argument("--interval", type=float, default=0.5, help="sample interval in seconds (default: 0.5)")
    parser.add_argument("--kv-cache-gib", type=float, help="KV cache size reported by the runtime, in GiB")
    parser.add_argument("--output", type=Path, help="write JSON to this path instead of stdout")
    args = parser.parse_args()

    if args.context <= 0 or args.duration <= 0 or args.interval <= 0:
        parser.error("context, duration and interval must be greater than zero")
    if args.kv_cache_gib is not None and args.kv_cache_gib < 0:
        parser.error("KV cache size cannot be negative")
    try:
        model_size = args.model.stat().st_size
        if not args.model.is_file() or model_size <= 0:
            raise ValueError("model must be a non-empty regular file")
        samples = [resident_bytes(args.pid)]
        deadline = time.monotonic() + args.duration
        while time.monotonic() < deadline:
            time.sleep(min(args.interval, max(0, deadline - time.monotonic())))
            samples.append(resident_bytes(args.pid))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Measurement failed: {exc}", file=sys.stderr)
        return 1

    report = {
        "schema_version": 1,
        "measured_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.system().lower(),
        "architecture": platform.machine(),
        "pid": args.pid,
        "context_tokens": args.context,
        "model_size_bytes": model_size,
        "model_size_gib": round(model_size / GIB, 4),
        "sample_interval_seconds": args.interval,
        "duration_seconds": args.duration,
        "sample_count": len(samples),
        "rss_start_bytes": samples[0],
        "rss_peak_bytes": max(samples),
        "rss_peak_gib": round(max(samples) / GIB, 4),
        "kv_cache_gib": args.kv_cache_gib,
        "kv_cache_source": "runtime-reported" if args.kv_cache_gib is not None else None,
    }
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
