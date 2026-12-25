"""Benchmark runner for evaluating local models.

Run via CLI: python -m workflows.benchmark.runner
"""

import argparse
import json
import sys
import time

import httpx
from tabulate import tabulate

from src.server.config import get_api_config, get_model_config
from .metrics import BenchmarkResult, BenchmarkSuite

# Simple coding tasks for quick validation benchmarks.
# Extend or replace with HumanEval / MBPP imports as needed.
BUILTIN_TASKS = [
    {
        "id": "fizzbuzz",
        "prompt": "Write a Python function `fizzbuzz(n)` that returns a list of strings for 1..n with FizzBuzz rules.",
        "check": "def fizzbuzz",
    },
    {
        "id": "fibonacci",
        "prompt": "Write a Python function `fibonacci(n)` that returns the first n Fibonacci numbers as a list.",
        "check": "def fibonacci",
    },
    {
        "id": "is_palindrome",
        "prompt": "Write a Python function `is_palindrome(s)` that returns True if the string is a palindrome.",
        "check": "def is_palindrome",
    },
    {
        "id": "merge_sorted",
        "prompt": "Write a Python function `merge_sorted(a, b)` that merges two sorted lists into one sorted list.",
        "check": "def merge_sorted",
    },
]


def run_task(
    task: dict,
    *,
    api_base: str,
    model: str,
    max_tokens: int = 512,
) -> BenchmarkResult:
    """Run a single benchmark task and return the result."""
    t0 = time.perf_counter()
    result = BenchmarkResult(task_id=task["id"], model=model)

    try:
        resp = httpx.post(
            f"{api_base}/v1/chat/completions",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": "Respond only with code. No explanations."},
                    {"role": "user", "content": task["prompt"]},
                ],
                "max_tokens": max_tokens,
                "temperature": 0.0,
            },
            timeout=120.0,
        )
        resp.raise_for_status()
        data = resp.json()

        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})

        result.prompt_tokens = usage.get("prompt_tokens", 0)
        result.completion_tokens = usage.get("completion_tokens", 0)
        result.passed = task.get("check", "") in content

    except Exception as exc:
        result.error = str(exc)

    result.elapsed_sec = time.perf_counter() - t0
    return result


def run_suite(
    tasks: list[dict] | None = None,
    *,
    model_name: str | None = None,
) -> BenchmarkSuite:
    """Run a full benchmark suite."""
    if tasks is None:
        tasks = BUILTIN_TASKS

    cfg = get_api_config()
    model_cfg = get_model_config(model_name)
    api_base = f"http://{cfg['host']}:{cfg['port']}"
    alias = model_cfg.get("alias", model_cfg["name"])

    suite = BenchmarkSuite(name="builtin-coding", model=alias)
    print(f"\n▶ Benchmarking {alias} ({len(tasks)} tasks)\n")

    for task in tasks:
        result = run_task(task, api_base=api_base, model=alias)
        suite.add(result)
        status = "✓" if result.passed else "✗"
        print(f"  {status} {task['id']:20s}  {result.elapsed_sec:6.1f}s  {result.tokens_per_sec:5.1f} tok/s")

    suite.finalize()
    return suite


def main() -> None:
    parser = argparse.ArgumentParser(description="Run coding benchmarks")
    parser.add_argument("--model", "-m", default=None, help="Model name from models.yaml")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    suite = run_suite(model_name=args.model)
    summary = suite.summary()

    if args.as_json:
        json.dump(summary, sys.stdout, indent=2)
        print()
    else:
        print()
        print(tabulate([summary], headers="keys", tablefmt="rounded_outline"))
        print()


if __name__ == "__main__":
    main()
