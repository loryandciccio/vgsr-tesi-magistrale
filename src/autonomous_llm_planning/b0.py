"""B0 Direct Planning: one original train instance, one generation, no feedback."""

from __future__ import annotations

import argparse
import fcntl
import getpass
import hashlib
import io
import json
import os
import sys
import time
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
from pathlib import Path

from .client import redact_text, redact_value, request_payload
from .config import GenerationConfig, MODELS, ModelConfig
from .experiments import ExecutionResult, RetryPolicy, git_metadata, run_request, utc_now
from .prompting import ContextBudget, ContextBudgetError, RenderedPrompt, canonical_json, load_template
from .ledger import Ledger, LedgerError, campaign_directory
from .travelplanner import DATASET_REVISION, TRAIN_SHA256, TravelPlannerInstance, load_instance


@dataclass(frozen=True)
class B0Input:
    instance: TravelPlannerInstance
    prompt: RenderedPrompt
    model: ModelConfig
    generation: GenerationConfig


@dataclass(frozen=True)
class B0Result:
    experiment_id: str
    directory: Path
    status: str
    execution: ExecutionResult | None


def prepare_b0(dataset_path: str | Path, *, model: str = "qwen", split: str = "train",
               row_index: int = 0, generation: GenerationConfig | None = None) -> B0Input:
    """Pin original train bytes. Held-out splits are deliberately not enabled."""
    if split != "train":
        raise ValueError("This B0 pilot permits only the official train split")
    if model not in MODELS:
        raise ValueError("Unknown model profile")
    config = MODELS[model]
    options = generation if generation is not None else GenerationConfig(
        temperature=0, max_tokens=4096, timeout_seconds=180,
        reasoning_mode="off" if model == "qwen" else "default",
    )
    instance = load_instance(dataset_path, split="train", row_index=row_index, expected_sha256=TRAIN_SHA256)
    prompt = load_template(family="official", name="direct_v1").render(instance)
    request_payload(config, prompt.messages, options)  # Reject unsupported parameters before credentials/network.
    return B0Input(instance, prompt, config, options)


def estimate_input_tokens(messages: list[dict[str, str]]) -> int:
    """Prudential UTF-8 heuristic, NOT an exact Qwen/GLM count or proven bound.

    Includes serialized roles/content plus an allowance of 256 per message and
    64 global tokens. Actual hidden formatting/tokenization remains unverified.
    """
    return len(canonical_json(messages).encode("utf-8")) + 256 * len(messages) + 64


def estimated_context_budget(*, context_window_tokens: int | None = None,
                             limit_source: str = "unverified", allow_estimate: bool = False,
                             safety_margin_tokens: int = 512,
                             input_limit_tokens: int | None = None, input_limit_source: str = "unverified") -> ContextBudget:
    return ContextBudget(
        context_window_tokens, estimate_input_tokens,
        counter_id="utf8_json_bytes_plus_256_per_message_plus_64_v1",
        limit_source=limit_source, safety_margin_tokens=safety_margin_tokens,
        is_estimate=True, allow_estimate=allow_estimate,
        input_limit_tokens=input_limit_tokens, input_limit_source=input_limit_source,
    )


def _write_private(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as output:
        output.write(text)
        output.flush()
        os.fsync(output.fileno())


class B0BusyError(RuntimeError):
    """Another cooperating local B0 process is using the same model."""


@contextmanager
def single_model_request(model_id: str, lock_dir: Path):
    """One local live B0 request per model; no queue or automatic retry."""
    lock_dir.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(lock_dir / f"{model_id}.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise B0BusyError("Another local B0 request is active for this model") from None
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def load_protocol(path: str | Path) -> tuple[dict, str]:
    """Hash exact manifest bytes. No mutation, credentials or network."""
    raw = Path(path).read_bytes()
    manifest = json.loads(raw)
    required = {"protocol_id", "status", "row_indices_in_execution_order", "model", "generation",
                "prompt_sha256", "dataset_sha256", "dataset_revision", "context_policy"}
    if not isinstance(manifest, dict) or not required.issubset(manifest):
        raise ValueError("Invalid protocol manifest")
    indices = manifest["row_indices_in_execution_order"]
    if (not isinstance(indices, list) or not indices or len(set(indices)) != len(indices)
            or any(type(i) is not int or i < 0 for i in indices)):
        raise ValueError("Invalid protocol row indices")
    digest = hashlib.sha256(raw).hexdigest()
    campaign_directory(Path("results"), manifest["protocol_id"], digest, offline=False)
    return manifest, digest


def protocol_parameters_match(manifest: dict, *, model: str, generation: dict,
                              prompt_sha256: str, dataset_sha256: str, dataset_revision: str,
                              context: dict) -> bool:
    """Compare declarations literally, including sources and separate input cap."""
    try:
        policy = manifest["context_policy"]
        window = policy["verified_total_window_tokens"]
        pairs = {
            "context_window_tokens": "verified_total_window_tokens",
            "limit_source": "verified_total_window_source",
            "safety_margin_tokens": "safety_margin_tokens", "allow_estimate": "allow_estimate",
            "counter_id": "counter_id", "input_limit_tokens": "verified_input_limit_tokens",
        }
        if type(window) is not int or window <= 0 or not policy["verified_total_window_source"]:
            return False
        if (manifest.get("split") != "train" or model != manifest["model"] or generation != manifest["generation"]
                or prompt_sha256 != manifest["prompt_sha256"] or dataset_sha256 != manifest["dataset_sha256"]
                or dataset_revision != manifest["dataset_revision"]
                or any(context.get(k) != policy.get(v) for k, v in pairs.items())):
            return False
        if policy.get("verified_input_limit_tokens") is not None:
            if context.get("input_limit_source") != policy.get("verified_input_limit_source"):
                return False
        if context.get("counter_id") == "utf8_json_bytes_plus_256_per_message_plus_64_v1" and context.get("is_estimate") is not True:
            return False
        if context.get("is_estimate") and not context.get("allow_estimate"):
            return False
        if (context.get("is_estimate") and window < policy.get("max_estimated_admission_tokens_selected", 0)):
            return False
        return manifest.get("max_attempts_per_instance") == manifest.get("campaign_concurrency") == 1
    except (KeyError, TypeError):
        return False


def run_b0(
    dataset_path: str | Path, *, model: str = "qwen", split: str = "train", row_index: int = 0,
    generation: GenerationConfig | None = None, context_budget: ContextBudget | None = None,
    results_dir: str | Path = "results/b0", execute: bool = False, api_key: str | None = None,
    transport=None, protocol: str | Path | None = None, ledger_root: Path | None = None,
    credential_provider=None, simulate: bool = False,
) -> B0Result:
    """One row, no retry; a live attempt requires a frozen binding manifest.

    Transport injection without a protocol retains the legacy offline test path.
    CLI credentials are deferred until protocol, ledger and context admission.
    """
    if simulate and transport is None:
        raise ValueError("Simulation requires an injected transport")
    if transport is not None and not execute:
        raise ValueError("Injected transport requires explicit execute=True")
    started = time.perf_counter()
    # Membership is checked before indexing the dataset, including nonexistent rows.
    # A refusal cannot claim input provenance for bytes that were never loaded.
    if protocol is not None:
        try:
            early_manifest, early_digest = load_protocol(protocol)
        except (OSError, ValueError, TypeError):
            early_manifest = None
        if early_manifest is not None and row_index not in early_manifest["row_indices_in_execution_order"]:
            repository = Path(__file__).resolve().parents[2]
            destination = Path(results_dir).expanduser().resolve()
            if destination.is_relative_to(repository) and (not destination.relative_to(repository).parts or
                    destination.relative_to(repository).parts[0] not in ("runs", "logs", "results")):
                raise ValueError("Invalid results directory")
            experiment_id = str(uuid.uuid4())
            directory = destination / experiment_id
            directory.mkdir(parents=True, mode=0o700)
            record = {"schema_version": 1, "experiment_id": experiment_id, "created_at": utc_now(),
                      "status": "blocked", "input_not_loaded": True,
                      "protocol": {"id": early_manifest["protocol_id"], "manifest_sha256": early_digest, "row_position": None},
                      "requested_row_index": row_index, "blockers": [{"kind": "protocol", "message": "Row is outside manifest"}],
                      "attempt_state": "not_attempted", "attempts": 0, "api_completed": False,
                      "protocol_completed": False, "real_requests_attempted": 0,
                      "execution_kind": "offline_simulation" if transport is not None else ("live" if execute else "preflight"),
                      "prompt_tokens": None, "completion_tokens": None, "latency_seconds": None,
                      "finish_reason": None, "response_model": None, "error_kind": None,
                      "total_runner_seconds": time.perf_counter() - started}
            for name in ("preflight.json", "summary.json"):
                _write_private(directory / name, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
            return B0Result(experiment_id, directory, "blocked", None)
    prepared = prepare_b0(dataset_path, model=model, split=split, row_index=row_index, generation=generation)
    instance, prompt, config, options = prepared.instance, prepared.prompt, prepared.model, prepared.generation
    budget = context_budget if context_budget is not None else estimated_context_budget()
    repository = Path(__file__).resolve().parents[2]
    destination = Path(results_dir).expanduser().resolve()
    if destination.is_relative_to(repository):
        relative = destination.relative_to(repository)
        if not relative.parts or relative.parts[0] not in ("runs", "logs", "results"):
            raise ValueError("Results inside this repository must use runs/, logs/ or results/")
    experiment_id = str(uuid.uuid4())
    git = git_metadata(repository)
    live = execute and transport is None
    blockers, manifest, digest, ledger, claim, ledger_state = [], None, None, None, None, None
    if protocol is not None:
        try:
            manifest, digest = load_protocol(protocol)
        except (OSError, ValueError, TypeError):
            blockers.append({"kind": "protocol", "message": "Manifest missing or invalid"})
    elif live:
        blockers.append({"kind": "protocol", "message": "Live execution requires --protocol"})
    # This comparison does not count tokens or consult credentials.
    declared_context = {"context_window_tokens": budget.context_window_tokens, "limit_source": budget.limit_source,
                        "safety_margin_tokens": budget.safety_margin_tokens, "allow_estimate": budget.allow_estimate,
                        "counter_id": budget.counter_id, "is_estimate": budget.is_estimate,
                        "input_limit_tokens": budget.input_limit_tokens, "input_limit_source": budget.input_limit_source}
    member = manifest is not None and row_index in manifest["row_indices_in_execution_order"]
    if manifest is not None:
        if (not member or (execute and not simulate and (manifest["status"] != "frozen_ready" or git["dirty"] is not False))
                or not protocol_parameters_match(manifest, model=config.model_id, generation=asdict(options),
                    prompt_sha256=prompt.template_sha256, dataset_sha256=instance.source_sha256,
                    dataset_revision=DATASET_REVISION, context=declared_context)):
            blockers.append({"kind": "protocol", "message": "Manifest requirements not satisfied"})
        if execute and member:
            ledger = Ledger(campaign_directory(ledger_root or repository / "results", manifest["protocol_id"],
                                                digest, offline=transport is not None))
            try:
                claim = ledger.claim(row_index, experiment_id, manifest_sha256=digest)
            except LedgerError as exc:
                blockers.append({"kind": exc.kind, "message": "Row cannot be claimed"})
            ledger_state = ledger.inspect(row_index)[0]
    key = api_key.strip() if isinstance(api_key, str) else ""
    execution = None
    directory = destination / experiment_id
    try:
        destination.mkdir(parents=True, exist_ok=True)
        directory.mkdir(mode=0o700)
        try:
            context = budget.check(prompt.messages, options.max_tokens)
        except ContextBudgetError as exc:
            context = exc.report
            blockers.append({"kind": "context", "message": str(exc)})
        if execute and not blockers and not key and credential_provider is not None:
            key = credential_provider().strip()
        if execute and not key:
            blockers.append({"kind": "credentials", "message": "Authorized API credential is unavailable"})
        payload = request_payload(config, prompt.messages, options)
        record = {
            "schema_version": 1, "strategy": "B0 Direct Planning", "protocol_version": "b0_v1",
            "experiment_id": experiment_id, "created_at": utc_now(), "execution_requested": execute,
            "execution_kind": "offline_simulation" if transport is not None else ("live" if execute else "preflight"),
            "credential_available": bool(key), "model": config.model_id, "generation": asdict(options),
            "instance": {"dataset_id": "osunlp/TravelPlanner", "dataset_revision": DATASET_REVISION,
                         "dataset_sha256": instance.source_sha256, "split": instance.split,
                         "row_index": instance.row_index, "upstream_idx": instance.row_index + 1},
            "prompt": {"template_id": prompt.template_id, "version": prompt.version,
                       "template_sha256": prompt.template_sha256, "messages_sha256": prompt.sha256,
                       "upstream_commit": prompt.upstream_commit},
            "measurements": {
                "query_characters": len(instance.query), "reference_characters": len(instance.reference_information),
                "prompt_characters": len(prompt.text), "prompt_utf8_bytes": len(prompt.text.encode("utf-8")),
                "messages_json_utf8_bytes": len(canonical_json(prompt.messages).encode("utf-8")),
                "request_json_utf8_bytes": len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")),
                "estimated_input_tokens": estimate_input_tokens(prompt.messages),
                "exact_input_tokens": context.get("input_tokens") if not budget.is_estimate else None,
            },
            "context_budget": context, "blockers": blockers, "git": git,
            "retry_policy": asdict(RetryPolicy(max_attempts=1)), "runner_concurrency": 1,
            "local_live_model_concurrency_limit": 1,
        }
        if manifest is not None:
            record["protocol_simulation"] = simulate
            record["protocol"] = {"id": manifest["protocol_id"], "manifest_sha256": digest,
                                  "row_position": manifest["row_indices_in_execution_order"].index(row_index) if member else None}
        if ledger is not None:
            record["ledger"] = {"path": str(ledger.directory), "initial_state": ledger_state["state"] if ledger_state else None}

        def save_json(name, value):
            safe = redact_value(value, key)
            _write_private(directory / name, json.dumps(safe, ensure_ascii=False, indent=2, allow_nan=False) + "\n")

        save_json("preflight.json", record)
        _write_private(directory / "prompt.txt", redact_text(prompt.text, key))
        status = "blocked" if blockers else "prepared"
        if execute and not blockers:
            try:
                lock = single_model_request(config.model_id, repository / ".local" / "b0-locks") if transport is None else nullcontext()
                with lock:
                    execution = run_request(
                        config, key, instance=instance, prompt=prompt, options=options, context_budget=budget,
                        log_path=directory / "request.jsonl", retry_policy=RetryPolicy(max_attempts=1),
                        dataset_revision=DATASET_REVISION, repository_root=repository, transport=transport,
                        **({"before_send": claim.before_send} if claim is not None else {}),
                    )
                status = execution.status
            except B0BusyError:
                blockers.append({"kind": "concurrency", "message": "Another local B0 request is active for this model"})
                status = "blocked"
        result = execution.completion if execution else None
        if claim is not None:
            current, _ = ledger.inspect(row_index)
            if current["state"] == "claimed":
                claim.transition("local_failure", reason="before_send_rejected", status=status)
            elif current["state"] == "sending":
                if execution is None or execution.error_kind == "before_send":
                    claim.transition("uncertain", reason="sending_without_confirmed_result", status=status)
                else:
                    events = [json.loads(line) for line in (directory / "request.jsonl").read_text().splitlines()]
                    request_id = next((e["request_id"] for e in events if e["event"] == "attempt_started"), None)
                    claim.transition("completed", status=status, finish_reason=result.finish_reason if result else None,
                                     error_kind=execution.error_kind, attempts=execution.attempts,
                                     run_id=execution.run_id, request_id=request_id,
                                     response_sha256=result.response_sha256 if result else None)
        ledger_state = ledger.inspect(row_index)[0] if ledger else None
        if result is not None:
            _write_private(directory / "plan.txt", result.content)
        save_json("summary.json", {
            **record, "status": status, "request_run_id": execution.run_id if execution else None,
            "attempts": execution.attempts if execution else 0,
            "finish_reason": result.finish_reason if result else None,
            "prompt_tokens": result.prompt_tokens if result else None,
            "completion_tokens": result.completion_tokens if result else None,
            "latency_seconds": result.elapsed_seconds if result else None,
            "response_model": result.model if result else None,
            "response_sha256": result.response_sha256 if result else None,
            "error_kind": execution.error_kind if execution else None,
            "protocol_completed": status == "success", "api_completed": status == "success" and live,
            "real_requests_attempted": execution.attempts if execution and live else 0,
            "itinerary_correctness": "not_evaluated", "plan_path": "plan.txt" if result is not None else None,
            "request_log_path": "request.jsonl" if execution is not None else None,
            "total_runner_seconds": time.perf_counter() - started,
            "attempt_state": ledger_state["attempt_state"] if ledger_state else ("attempted" if execution and execution.attempts else "not_attempted"),
            **({"ledger_final_state": ledger_state["state"]} if ledger_state else {}),
        })
        return B0Result(experiment_id, directory, status, execution)
    except BaseException:
        if claim is not None:
            current, _ = ledger.inspect(row_index)
            if current["state"] == "claimed":
                claim.transition("local_failure", reason="local_exception_before_send")
        raise
    finally:
        if claim is not None:
            claim.__exit__(None, None, None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path)
    parser.add_argument("--input-limit", type=int)
    parser.add_argument("--input-limit-source", default="unverified")
    parser.add_argument("--dataset", type=Path, default=Path("data/travelplanner/train.csv"))
    parser.add_argument("--model", choices=MODELS, default="qwen")
    parser.add_argument("--split", choices=("train",), default="train")
    parser.add_argument("--row-index", type=int, default=0)
    parser.add_argument("--temperature", type=float, default=0)
    parser.add_argument("--max-tokens", type=int, default=4096)
    parser.add_argument("--timeout-seconds", type=float, default=180)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--reasoning-mode", choices=("default", "off", "on"))
    parser.add_argument("--results-dir", type=Path, default=Path("results/b0"))
    parser.add_argument("--context-window", type=int)
    parser.add_argument("--context-source", default="unverified")
    parser.add_argument("--safety-margin", type=int, default=512)
    parser.add_argument("--allow-estimate", action="store_true")
    parser.add_argument("--prompt-key", action="store_true", help="Hidden prompt on an interactive terminal only")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--execute", action="store_true", help="At most one live generation; no retry")
    modes.add_argument("--simulate", action="store_true", help="In-memory response; no lab calls")
    args = parser.parse_args(argv)
    key = None
    transport = None
    if args.simulate:
        key = "OFFLINE_B0_SIMULATION_KEY"
        def transport(request, *, timeout):
            return io.BytesIO(json.dumps({
                "model": MODELS[args.model].model_id,
                "choices": [{"message": {"role": "assistant", "content": "OFFLINE_SIMULATION: no model-generated itinerary."},
                             "finish_reason": "stop"}],
            }).encode())
    elif args.prompt_key and not args.execute:
        parser.error("--prompt-key requires --execute")
    def credential_provider():
        value = os.environ.get(MODELS[args.model].api_key_env, "").strip()
        if not value and args.prompt_key and sys.stdin.isatty():
            value = getpass.getpass("API credential (hidden): ").strip()
        return value
    try:
        result = run_b0(
            args.dataset, model=args.model, split=args.split, row_index=args.row_index,
            generation=GenerationConfig(
                temperature=args.temperature, max_tokens=args.max_tokens, timeout_seconds=args.timeout_seconds,
                seed=args.seed, reasoning_mode=args.reasoning_mode or ("off" if args.model == "qwen" else "default"),
            ),
            context_budget=estimated_context_budget(
                context_window_tokens=args.context_window, limit_source=args.context_source,
                safety_margin_tokens=args.safety_margin, allow_estimate=args.allow_estimate,
                input_limit_tokens=args.input_limit, input_limit_source=args.input_limit_source,
            ),
            results_dir=args.results_dir, execute=args.execute or args.simulate, api_key=key, transport=transport,
            protocol=args.protocol, credential_provider=credential_provider if args.execute else None, simulate=args.simulate,
        )
    except (ValueError, OSError):
        print("B0 preparation failed: check dataset, configuration and output path.", file=sys.stderr)
        return 1
    kind = "offline_simulation" if args.simulate else ("live" if args.execute else "preflight")
    print(f"B0 {kind}: {result.status}; experiment_id={result.experiment_id}")
    print(f"Artifacts: {result.directory}")
    print("API completion is separate from itinerary correctness (not evaluated).")
    return 0 if result.status in ("prepared", "success") else 2


if __name__ == "__main__":
    raise SystemExit(main())
