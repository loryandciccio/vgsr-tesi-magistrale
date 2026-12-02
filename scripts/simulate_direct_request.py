"""Offline integration check on real train data. No inference or evaluation."""

import argparse
import io
import json
from pathlib import Path

from autonomous_llm_planning.config import GenerationConfig, MODELS
from autonomous_llm_planning.experiments import run_request
from autonomous_llm_planning.prompting import ContextBudget, canonical_json, load_template
from autonomous_llm_planning.travelplanner import DATASET_REVISION, TRAIN_SHA256, load_instance


def simulate(train_path: Path, log_path: Path, *, model: str = "qwen"):
    instance = load_instance(train_path, split="train", expected_sha256=TRAIN_SHA256)
    prompt = load_template().render(instance)
    config = MODELS[model]
    options = GenerationConfig(max_tokens=4096, temperature=0,
                               reasoning_mode="off" if model == "qwen" else "default")
    # Deliberately not a model tokenizer or a measured lab context limit.
    def simulated_count(messages):
        return len(canonical_json(messages).encode("utf-8")) + 64

    response = json.dumps({
        "model": config.model_id,
        "choices": [{"message": {"role": "assistant",
                                  "content": "OFFLINE_SIMULATION: no travel plan was generated.",
                                  "reasoning_content": "Simulated reasoning; no model inference."},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": simulated_count(prompt.messages), "completion_tokens": 12},
    }).encode()

    def offline_transport(request, *, timeout):
        return io.BytesIO(response)

    return run_request(
        config, "OFFLINE_SIMULATION_KEY", instance=instance, prompt=prompt, options=options,
        context_budget=ContextBudget(
            context_window_tokens=100_000, count_tokens=simulated_count,
            counter_id="offline_utf8_bytes_plus_64_v1", is_estimate=True, allow_estimate=True,
            limit_source="offline synthetic limit, not a verified lab context window",
        ),
        dataset_revision=DATASET_REVISION, log_path=log_path, transport=offline_transport,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, default=Path("data/travelplanner/train.csv"))
    parser.add_argument("--log", type=Path, default=Path("runs/m0_2_offline.jsonl"))
    parser.add_argument("--model", choices=MODELS, default="qwen")
    args = parser.parse_args()
    result = simulate(args.train, args.log, model=args.model)
    print(f"OFFLINE SIMULATION: {result.status}; run_id={result.run_id}; attempts={result.attempts}")
    print(f"JSONL: {args.log}")
    return 0 if result.status == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
