"""CLI smoke tests for the lab endpoints; never logs credentials."""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from .client import APIRequestError, completion
from .config import MODELS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke test API Roma Tre")
    parser.add_argument("--model", required=True, choices=MODELS)
    args = parser.parse_args(argv)
    config = MODELS[args.model]

    key = os.environ.get(config.api_key_env, "").strip()
    if not key:
        key = getpass.getpass(f"Chiave API {args.model} (input nascosto): ").strip()

    try:
        result = completion(config, key, "Rispondi esclusivamente con la parola OK.")
    except (APIRequestError, ValueError) as exc:
        print(f"TEST FALLITO: {exc}", file=sys.stderr)
        return 1

    print("Modello:", result.model)
    print(f"Tempo end-to-end: {result.elapsed_seconds:.2f} s")
    print("Token input:", result.prompt_tokens)
    print("Token output:", result.completion_tokens)
    print("Terminazione:", result.finish_reason)
    print("Reasoning esposto:", result.has_reasoning_content)
    print("Risposta:", result.content[:400] or "[VUOTA]")

    success = result.finish_reason == "stop" and bool(result.content.strip())
    print("ESITO:", "OK" if success else "INCOMPLETO")
    return 0 if success else 2


if __name__ == "__main__":
    sys.exit(main())
