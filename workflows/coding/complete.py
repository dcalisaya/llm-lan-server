"""Code completion workflow.

Sends completion requests to the local LLM server and returns results.
Usable as a library or via CLI: python -m workflows.coding.complete
"""

import argparse
import json
import sys

import httpx

from src.server.config import get_api_config

DEFAULT_SYSTEM = "You are an expert programming assistant. Respond only with code unless asked otherwise."


def complete(
    prompt: str,
    *,
    model: str = "default",
    system: str = DEFAULT_SYSTEM,
    max_tokens: int = 512,
    temperature: float = 0.1,
    api_base: str | None = None,
) -> str:
    """Request a code completion from the local LLM."""
    if api_base is None:
        cfg = get_api_config()
        api_base = f"http://{cfg['host']}:{cfg['port']}"

    resp = httpx.post(
        f"{api_base}/v1/chat/completions",
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
        },
        timeout=120.0,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Code completion via local LLM")
    parser.add_argument("--prompt", "-p", required=True, help="The coding prompt")
    parser.add_argument("--model", "-m", default="default", help="Model alias")
    parser.add_argument("--max-tokens", type=int, default=512)
    parser.add_argument("--temperature", type=float, default=0.1)
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output raw JSON")
    args = parser.parse_args()

    result = complete(
        args.prompt,
        model=args.model,
        max_tokens=args.max_tokens,
        temperature=args.temperature,
    )

    if args.as_json:
        json.dump({"prompt": args.prompt, "completion": result}, sys.stdout, indent=2)
        print()
    else:
        print(result)


if __name__ == "__main__":
    main()
