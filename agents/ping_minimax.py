# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "anthropic>=0.40",
#   "python-dotenv>=1.0",
# ]
# ///
"""Smoke test for the MiniMax Anthropic-compatible endpoint.

Run with:
    uv run agents/ping_minimax.py
or:
    uv run agents/ping_minimax.py --key MINIMAX_API_KEY2

Verifies each MINIMAX_API_KEY{1..4} works against MiniMax-M2.7.
Does not log full keys; only the first 12 chars + length.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from anthropic import Anthropic
from dotenv import load_dotenv

MINIMAX_BASE_URL = "https://api.minimax.io/anthropic"
DEFAULT_MODEL = "MiniMax-M2.7"


def mask(key: str) -> str:
    return f"{key[:12]}...(len={len(key)})"


def ping(key_name: str, key: str, model: str) -> bool:
    print(f"\n--- {key_name} ({mask(key)}) -> {model} ---")
    client = Anthropic(api_key=key, base_url=MINIMAX_BASE_URL)
    try:
        msg = client.messages.create(
            model=model,
            max_tokens=64,
            messages=[{"role": "user", "content": "ping. reply with the single word 'pong'."}],
        )
    except Exception as e:
        print(f"FAIL: {type(e).__name__}: {e}")
        return False

    text_blocks = [b.text for b in msg.content if getattr(b, "type", None) == "text"]
    print(f"  stop_reason: {msg.stop_reason}")
    print(f"  usage: in={msg.usage.input_tokens} out={msg.usage.output_tokens}")
    print(f"  text: {' '.join(text_blocks)[:200]}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--key",
        default=None,
        help="Specific env var to test (e.g. MINIMAX_API_KEY2). Default: all four.",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    load_dotenv(repo_root / ".env")

    key_names = [args.key] if args.key else [f"MINIMAX_API_KEY{i}" for i in (1, 2, 3, 4)]

    results: dict[str, bool] = {}
    for name in key_names:
        value = os.environ.get(name, "")
        if not value:
            print(f"\n--- {name} ---")
            print("SKIP: not set in .env")
            results[name] = False
            continue
        results[name] = ping(name, value, args.model)

    print("\n=== summary ===")
    for name, ok in results.items():
        print(f"  {name}: {'OK' if ok else 'FAIL'}")

    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
