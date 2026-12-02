"""Reproducible offline artifact audit and Direct conversion. Never calls a model."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .direct_plan import (
    PARSER_VERSION, PARSER_VERSION_V2, REFERENCE_PARSER_VERSION, SUBMISSION_VERSION,
    check_grounding, check_grounding_v2, evaluation_record_v2, parse_direct, parse_direct_v2,
    reference_cost_inventory, submission_record,
)
from .b0 import estimate_input_tokens, load_protocol, protocol_parameters_match
from .ledger import Ledger, LedgerError, campaign_directory
from .experiments import git_metadata
from .prompting import canonical_json, load_template, messages_sha256
from .travelplanner import DATASET_REVISION, TRAIN_SHA256, load_instance

AUDIT_VERSION = "b0_artifacts_v2"
BASE_CHECKS = frozenset((
    "preflight_preserved_in_summary", "dataset_identity", "prompt_identity", "prompt_bytes",
    "b0_qwen_configuration", "preflight_measurements", "context_arithmetic_only",
    "credential_patterns_absent", "recorded_clean_commit_available",
))
SUMMARY_CHECKS = frozenset("summary_log_" + key for key in (
    "finish_reason", "prompt_tokens", "completion_tokens", "latency_seconds", "response_model", "response_sha256"))
REQUEST_CHECKS = frozenset(("log_base_consistency", "single_attempt_no_retry", "payload_original_no_feedback"))
EXPECTED_CHECKS = {
    "success": BASE_CHECKS | REQUEST_CHECKS | SUMMARY_CHECKS | frozenset((
        "response_integrity", "api_usage_model_finish", "plan_original", "usage_totals", "latency_order", "status_consistency")),
    "error": BASE_CHECKS | REQUEST_CHECKS | SUMMARY_CHECKS | {"status_consistency_error"},
    "blocked": BASE_CHECKS | {"no_request_log_expected"},
    "prepared": BASE_CHECKS | {"no_request_log_expected"},
    "rejected": BASE_CHECKS | {"no_request_log_expected"},
}
EXPECTED_CHECKS["incomplete"] = EXPECTED_CHECKS["success"]
SECRET_PATTERNS = (
    r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+", r"\bsk-[A-Za-z0-9_-]{12,}",
    r'(?i)"(?:authorization|api_key|access_token|client_secret|password)"\s*:\s*"(?!\[REDACTED\])[^"\s]+',
)


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _preflight_parameters_match(manifest: dict, summary: dict) -> bool:
    """Audit declarations, including unset H3 limits, without admitting a send."""
    policy = manifest["context_policy"]
    context = summary["context_budget"]
    pairs = {"context_window_tokens": "verified_total_window_tokens",
             "input_limit_tokens": "verified_input_limit_tokens",
             "safety_margin_tokens": "safety_margin_tokens", "allow_estimate": "allow_estimate",
             "counter_id": "counter_id"}
    sources_match = all(context.get(field) == (policy.get(source) or "unverified")
                        for field, source in (("limit_source", "verified_total_window_source"),
                                              ("input_limit_source", "verified_input_limit_source")))
    return (manifest.get("split") == "train" and summary["model"] == manifest["model"] and
            summary["generation"] == manifest["generation"] and
            summary["prompt"]["template_sha256"] == manifest["prompt_sha256"] and
            summary["instance"]["dataset_sha256"] == manifest["dataset_sha256"] and
            summary["instance"]["dataset_revision"] == manifest["dataset_revision"] and
            all(context.get(field) == policy.get(source) for field, source in pairs.items()) and sources_match and
            (context.get("counter_id") != "utf8_json_bytes_plus_256_per_message_plus_64_v1" or context.get("is_estimate") is True) and
            manifest.get("max_attempts_per_instance") == manifest.get("campaign_concurrency") == 1)


def analyze_experiment(directory: Path, dataset: Path, *, repository: Path,
                       protocol: Path | None = None, ledger_root: Path | None = None) -> tuple[dict, dict | None]:
    """Audit local evidence; failures/unknowns are not itinerary pass/fail labels.

    Report contains derived reference records and must remain local/ignored.
    No secret values are returned by the heuristic credential scan.
    """
    raw_files = {name: (directory / name).read_bytes() for name in ("summary.json", "preflight.json")}
    for name in ("request.jsonl", "plan.txt", "prompt.txt"):
        if (directory / name).exists():
            raw_files[name] = (directory / name).read_bytes()
    summary = json.loads(raw_files["summary.json"])
    preflight = json.loads(raw_files["preflight.json"])
    records = [json.loads(line) for line in raw_files.get("request.jsonl", b"").splitlines() if line.strip()]
    if summary.get("input_not_loaded") is True:
        expected = set(EXPECTED_CHECKS["blocked"])
        checks = {"preflight_preserved_in_summary": preflight == summary,
                  "no_request_log_expected": not records and "request.jsonl" not in raw_files and "plan.txt" not in raw_files,
                  "credential_patterns_absent": not any(re.search(pattern, raw.decode()) for raw in raw_files.values() for pattern in SECRET_PATTERNS)}
        if "protocol" in summary:
            expected.add("protocol_audit_requested")
            checks["protocol_audit_requested"] = protocol is not None
        if protocol is not None:
            expected.update(("protocol_manifest_match", "protocol_row_member", "protocol_parameters_match", "ledger_not_consumed_by_experiment"))
            checks["ledger_not_consumed_by_experiment"] = "ledger" not in summary
            manifest, digest = load_protocol(protocol)
            checks["protocol_manifest_match"] = summary["protocol"]["id"] == manifest["protocol_id"] and summary["protocol"]["manifest_sha256"] == digest
            checks["protocol_row_member"] = summary["requested_row_index"] in manifest["row_indices_in_execution_order"]
        return {"schema_version": 1, "audit_version": AUDIT_VERSION, "submission_version": SUBMISSION_VERSION,
                "parser_version": PARSER_VERSION_V2, "literal_parser_retained": PARSER_VERSION,
                "reference_parser_version": REFERENCE_PARSER_VERSION,
                "format_v1": {"valid": False, "errors": ["input not loaded"]},
                "format_v2": {"valid": False, "errors": ["input not loaded"]},
                "format": {"valid": False, "errors": ["input not loaded"]},
                "checks_expected": sorted(expected), "checks_missing": sorted(expected - checks.keys()), "checks": checks,
                "integrity_checks_passed": False, "audit_scope": "no_request_log_available",
                "outcome": {key: summary[key] for key in ("status", "attempts", "api_completed")},
                "cost": {key: summary[key] for key in ("prompt_tokens", "completion_tokens", "latency_seconds")},
                "reference_cost_inventory": {"status": "not_available_invalid_format", "known_components_range_usd": None},
                "evaluation_transformations_v2": [], "official_evaluation": "not_run"}, None
    instance = load_instance(dataset, split="train", row_index=summary["instance"]["row_index"], expected_sha256=TRAIN_SHA256)
    prompt = load_template().render(instance)
    checks = {}
    checks["preflight_preserved_in_summary"] = all(summary.get(k) == v for k, v in preflight.items())
    checks["dataset_identity"] = summary["instance"] == {
        "dataset_id": "osunlp/TravelPlanner", "dataset_revision": DATASET_REVISION,
        "dataset_sha256": instance.source_sha256, "split": "train", "row_index": instance.row_index,
        "upstream_idx": instance.row_index + 1,
    }
    expected_prompt = {"template_id": prompt.template_id, "version": prompt.version,
                       "template_sha256": prompt.template_sha256, "messages_sha256": prompt.sha256,
                       "upstream_commit": prompt.upstream_commit}
    checks["prompt_identity"] = summary["prompt"] == expected_prompt
    checks["prompt_bytes"] = raw_files.get("prompt.txt") == prompt.text.encode()
    expected_generation = {"temperature": 0.0, "seed": None, "max_tokens": 4096,
                           "reasoning_mode": "off", "timeout_seconds": 180.0}
    checks["b0_qwen_configuration"] = (summary["model"] == "lab-qwen38" and
        summary["generation"] == expected_generation and summary["retry_policy"]["max_attempts"] == 1 and
        summary["runner_concurrency"] == summary["local_live_model_concurrency_limit"] == 1)
    expected_payload = {"model": "lab-qwen38", "messages": prompt.messages, "temperature": summary["generation"]["temperature"],
                        "max_tokens": 4096, "chat_template_kwargs": {"enable_thinking": False}}
    measurements = summary["measurements"]
    expected_measurements = {
        "query_characters": len(instance.query), "reference_characters": len(instance.reference_information),
        "prompt_characters": len(prompt.text), "prompt_utf8_bytes": len(prompt.text.encode()),
        "messages_json_utf8_bytes": len(canonical_json(prompt.messages).encode()),
        "request_json_utf8_bytes": len(json.dumps(expected_payload, ensure_ascii=False, allow_nan=False).encode()),
        "estimated_input_tokens": estimate_input_tokens(prompt.messages),
        "exact_input_tokens": summary["context_budget"].get("input_tokens") if not summary["context_budget"].get("is_estimate") else None,
    }
    checks["preflight_measurements"] = measurements == expected_measurements
    context = summary["context_budget"]
    numeric_context = all(type(context.get(key)) is int for key in (
        "input_tokens", "reserved_output_tokens", "safety_margin_tokens", "context_window_tokens"))
    input_limit = context.get("input_limit_tokens")
    input_ok = input_limit is None or (type(input_limit) is int and input_limit > 0 and
        type(context.get("input_tokens")) is int and context["input_tokens"] <= input_limit)
    if numeric_context:
        expected_fits = input_ok and context["input_tokens"] + context["reserved_output_tokens"] + context["safety_margin_tokens"] <= context["context_window_tokens"]
        checks["context_arithmetic_only"] = (
            (not context.get("is_estimate") or context["counter_id"] != "utf8_json_bytes_plus_256_per_message_plus_64_v1"
             or context["input_tokens"] == measurements["estimated_input_tokens"]) and
            context["reserved_output_tokens"] == summary["generation"]["max_tokens"] and
            context["fits"] == expected_fits)
    else:
        checks["context_arithmetic_only"] = context.get("fits") is False and context.get("input_tokens") is None
    checks["log_base_consistency"] = bool(records) and all(
        record["messages"] == prompt.messages and
        messages_sha256(record["messages"]) == record["prompt"]["messages_sha256"] and
        record["run_id"] == summary["request_run_id"] and record["git"] == summary["git"] and
        record["generation"] == summary["generation"] and
        record["retry_policy"] == summary["retry_policy"] and
        record["runner_concurrency"] == 1 and record["model"]["model_id"] == summary["model"] and
        record["execution_kind"] == summary["execution_kind"] and
        record["endpoint"] == "https://<servizio-modelli>/v1/chat/completions" and
        all(record["instance"][key] == value for key, value in summary["instance"].items()) and
        all(record["prompt"][key] == value for key, value in expected_prompt.items())
        for record in records)
    starts = [r for r in records if r["event"] == "attempt_started"]
    finishes = [r for r in records if r["event"] == "attempt_finished"]
    complete_log = [r["event"] for r in records] == ["run_started", "attempt_started", "attempt_finished", "run_finished"]
    checks["single_attempt_no_retry"] = (complete_log and len(starts) == len(finishes) == summary["attempts"] == 1 and
        starts[0]["request_id"] == finishes[0]["request_id"] and
        starts[0]["attempt"] == finishes[0]["attempt"] == 1 and
        finishes[0]["will_retry"] is False and finishes[0]["retry_delay_seconds"] == 0 and records[-1]["retries"] == 0)
    checks["payload_original_no_feedback"] = bool(starts) and all(
        record.get("context_budget") == context and
        record.get("request_payload") == expected_payload and
        record.get("request_sha256") == sha256(canonical_json(expected_payload).encode())
        for record in records if record["event"] != "run_started")
    for key in ("finish_reason", "prompt_tokens", "completion_tokens", "latency_seconds", "response_model", "response_sha256"):
        checks[f"summary_log_{key}"] = len(finishes) == 1 and summary[key] == finishes[0].get(key)
    run_finishes = [r for r in records if r["event"] == "run_finished"]
    final_event = run_finishes[0] if len(run_finishes) == 1 else {}
    if summary["status"] == "error":
        finish = finishes[0] if len(finishes) == 1 else {}
        checks["summary_log_latency_seconds"] = (summary["latency_seconds"] is None and
            isinstance(finish.get("latency_seconds"), (int, float)) and finish["latency_seconds"] >= 0)
        checks["status_consistency_error"] = (
            summary["status"] == finish.get("status") == final_event.get("status") == "error" and
            summary["prompt_tokens"] is summary["completion_tokens"] is None and
            finish.get("prompt_tokens") is finish.get("completion_tokens") is None and
            "plan.txt" not in raw_files and summary["api_completed"] is False and
            summary["error_kind"] == finish.get("error", {}).get("kind") == final_event.get("error_kind"))
    if summary["status"] in ("blocked", "prepared", "rejected"):
        # A rejected before_send call has logs, and must not masquerade as no request.
        checks["no_request_log_expected"] = ("request.jsonl" not in raw_files and summary["attempts"] == 0 and
            summary["api_completed"] is False and "plan.txt" not in raw_files)
    api = finishes[0].get("raw_response") if len(finishes) == 1 else None
    if api is not None:
        finish = finishes[0]
        choice = api["choices"][0]
        usage = api.get("usage", {})
        raw_response = finish.get("raw_response_text", "")
        checks["response_integrity"] = (json.loads(raw_response) == api and
            sha256(raw_response.encode()) == summary["response_sha256"])
        checks["api_usage_model_finish"] = (api["model"] == summary["response_model"] and
            choice["finish_reason"] == summary["finish_reason"] and
            usage.get("prompt_tokens") == summary["prompt_tokens"] and
            usage.get("completion_tokens") == summary["completion_tokens"] and
            ("total_tokens" not in usage or (summary["prompt_tokens"] is not None and
             summary["completion_tokens"] is not None and
             usage["total_tokens"] == summary["prompt_tokens"] + summary["completion_tokens"])))
        checks["plan_original"] = (raw_files.get("plan.txt") == choice["message"]["content"].encode() == finish["content"].encode())
        checks["usage_totals"] = (final_event.get("known_prompt_tokens") == (summary["prompt_tokens"] or 0) and
            final_event.get("known_completion_tokens") == (summary["completion_tokens"] or 0) and
            final_event.get("usage_complete") == (summary["prompt_tokens"] is not None and summary["completion_tokens"] is not None))
        checks["latency_order"] = (len(run_finishes) == 1 and 0 <= summary["latency_seconds"] <= finish["wall_seconds"] <=
                                    final_event["elapsed_seconds"] <= summary["total_runner_seconds"])
        checks["status_consistency"] = (summary["status"] == finish["status"] == final_event.get("status") and
            summary["api_completed"] == (summary["execution_kind"] == "live" and choice["finish_reason"] == "stop" and bool(finish["content"].strip())) and
            summary["protocol_completed"] == (summary["status"] == "success") and
            summary["real_requests_attempted"] == (1 if summary["execution_kind"] == "live" else 0))
    suspicious = [name for name, raw in raw_files.items() if any(re.search(p, raw.decode()) for p in SECRET_PATTERNS)]
    checks["credential_patterns_absent"] = not suspicious
    commit = summary["git"]["commit"]
    provenance = {"recorded": summary["git"], "commit_available": False}
    if isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{40}", commit):
        result = subprocess.run(["git", "-C", str(repository), "show", "-s", "--format=%H%n%an%n%cn%n%B", commit],
                                capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            lines = result.stdout.splitlines()
            provenance.update(commit_available=lines[0] == commit, author=lines[1], committer=lines[2],
                              external_coauthor_present=bool(re.search(r"(?i)co-authored-by:", result.stdout)))
    checks["recorded_clean_commit_available"] = (provenance["commit_available"] and
        (((summary["status"] in ("blocked", "prepared", "rejected") or
           (summary["execution_kind"] == "offline_simulation" and summary.get("protocol_simulation") is True))
          and isinstance(summary["git"]["dirty"], bool)) or
         (summary["git"]["dirty"] is False and summary["git"]["diff_sha256"] == sha256(b"") and summary["git"]["untracked_sha256"] == {})))
    parsed = parse_direct(raw_files.get("plan.txt", b"").decode(), expected_days=instance.days)
    parsed_v2 = parse_direct_v2(raw_files.get("plan.txt", b"").decode(), expected_days=instance.days)
    transformations = []
    if parsed_v2.valid:
        _, transformations = evaluation_record_v2(parsed_v2, row_index=instance.row_index, query=instance.query,
                                                 reference_text=instance.reference_information)
    expected_checks = set(EXPECTED_CHECKS.get(summary["status"], BASE_CHECKS | {"known_status"}))
    if "protocol" in summary:
        expected_checks.add("protocol_audit_requested")
        checks["protocol_audit_requested"] = protocol is not None
    if summary["status"] == "rejected" and records:
        expected_checks.discard("no_request_log_expected")
        expected_checks.update(("log_base_consistency", "payload_original_no_feedback", "before_send_rejected_no_http"))
        checks["before_send_rejected_no_http"] = (
            [r["event"] for r in records] == ["run_started", "attempt_started", "run_finished"] and
            final_event.get("status") == "rejected" and final_event.get("error_kind") == "before_send" and
            summary["error_kind"] == "before_send" and summary["attempts"] == 0 and
            summary["api_completed"] is False and "plan.txt" not in raw_files)
    if protocol is not None:
        consumed = summary["status"] in ("success", "incomplete", "error")
        ledger_check = "ledger_single_consumed_attempt" if consumed else "ledger_not_consumed_by_experiment"
        protocol_checks = {"protocol_manifest_match", "protocol_row_member", "protocol_parameters_match", ledger_check}
        expected_checks.update(protocol_checks)
        checks.update({key: False for key in protocol_checks})
        try:
            manifest, digest = load_protocol(protocol)
            identity = summary.get("protocol", {})
            checks["protocol_manifest_match"] = identity.get("id") == manifest["protocol_id"] and identity.get("manifest_sha256") == digest
            indices = manifest["row_indices_in_execution_order"]
            checks["protocol_row_member"] = instance.row_index in indices and identity.get("row_position") == indices.index(instance.row_index)
            checks["protocol_parameters_match"] = (summary.get("protocol_simulation") is True or not summary["execution_requested"] or manifest["status"] == "frozen_ready") and protocol_parameters_match(manifest, model=summary["model"],
                generation=summary["generation"], prompt_sha256=summary["prompt"]["template_sha256"],
                dataset_sha256=summary["instance"]["dataset_sha256"], dataset_revision=summary["instance"]["dataset_revision"], context=context)
            if not summary["execution_requested"]:
                checks["protocol_parameters_match"] = _preflight_parameters_match(manifest, summary)
            expected_path = campaign_directory(ledger_root or repository / "results", manifest["protocol_id"], digest,
                                               offline=summary["execution_kind"] == "offline_simulation").resolve()
            recorded_path = Path(summary.get("ledger", {}).get("path", "")).resolve()
            if not consumed and "ledger" not in summary:
                checks[ledger_check] = True
            elif recorded_path == expected_path:
                ledger = Ledger(expected_path)
                if consumed:
                    row, events = ledger.inspect_protocol(instance.row_index)
                else:
                    _, events = ledger.inspect(instance.row_index)
                    own_events = [e for e in events if e["experiment_id"] == summary["experiment_id"]]
                    checks[ledger_check] = (not any(e["state"] == "sending" for e in own_events) and
                        (not own_events or own_events[-1]["state"] == "local_failure"))
            if consumed and recorded_path == expected_path:
                sending = [event for event in events if event["state"] == "sending"]
                checks[ledger_check] = (row is not None and row["state"] in ("completed", "uncertain") and
                    row["experiment_id"] == summary["experiment_id"] and len(sending) == 1 and
                    sending[0]["experiment_id"] == summary["experiment_id"] and
                    (row["state"] != "completed" or all(row.get(key) == value for key, value in {
                        "status": summary["status"], "attempts": summary["attempts"], "run_id": summary["request_run_id"],
                        "finish_reason": summary["finish_reason"], "error_kind": summary["error_kind"],
                        "response_sha256": summary["response_sha256"],
                    }.items())))
        except (OSError, ValueError, KeyError, TypeError, LedgerError):
            pass
    missing = sorted(expected_checks - checks.keys())
    integrity = not missing and all(checks[key] for key in expected_checks)
    report = {
        "schema_version": 1, "audit_version": AUDIT_VERSION, "parser_version": PARSER_VERSION_V2, "literal_parser_retained": PARSER_VERSION,
        "reference_parser_version": REFERENCE_PARSER_VERSION, "submission_version": SUBMISSION_VERSION,
        "analysis_git": git_metadata(repository), "experiment_id": summary["experiment_id"],
        "artifact_sha256": {name: sha256(raw) for name, raw in raw_files.items()},
        "checks_expected": sorted(expected_checks), "checks_missing": missing,
        "checks": checks, "integrity_checks_passed": integrity,
        "credential_scan": {"scope": list(raw_files), "heuristic_only": True, "suspicious_files": suspicious},
        "provenance": provenance, "context_admission": summary["context_budget"],
        "audit_scope": "single_attempt_evidence" if records else "no_request_log_available",
        "context_limit_verification": "not_established_by_artifact_consistency",
        "outcome": {key: summary[key] for key in ("status", "finish_reason", "response_model",
                    "attempts", "api_completed", "protocol_completed", "real_requests_attempted")},
        "cost": {key: summary[key] for key in ("prompt_tokens", "completion_tokens", "latency_seconds", "total_runner_seconds")},
        "format": {"valid": parsed.valid, "errors": list(parsed.errors)},
        "format_v1": {"valid": parsed.valid, "errors": list(parsed.errors)},
        "format_v2": {"valid": parsed_v2.valid, "errors": list(parsed_v2.errors)},
        "evaluation_transformations_v2": transformations,
        "grounding": check_grounding(parsed, instance.reference_information),
        "grounding_v2": check_grounding_v2(parsed_v2, instance.reference_information),
        "official_evaluation": "not_run", "itinerary_correctness": "not_established",
    }
    report["reference_cost_inventory"] = reference_cost_inventory(report["grounding"])
    report["reference_cost_inventory_v2"] = reference_cost_inventory(report["grounding_v2"])
    candidate = submission_record(parsed, row_index=instance.row_index, query=instance.query) if (
        parsed.valid and summary["api_completed"] and integrity) else None
    return report, candidate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("--dataset", type=Path, default=Path("data/travelplanner/train.csv"))
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory under repository results/")
    args = parser.parse_args(argv)
    repository = Path(__file__).resolve().parents[2]
    try:
        destination = args.output_dir.resolve()
        if not destination.is_relative_to(repository / "results") or destination == repository / "results":
            raise ValueError("Output must be a new directory under results/")
        if destination.exists():
            raise ValueError("Output directory already exists")
        report, candidate = analyze_experiment(args.experiment, args.dataset, repository=repository, protocol=args.protocol)
        candidate_eval = None
        if report["integrity_checks_passed"] and report["outcome"]["api_completed"] and report["format_v2"]["valid"]:
            summary = json.loads((args.experiment / "summary.json").read_bytes())
            instance = load_instance(args.dataset, split="train", row_index=summary["instance"]["row_index"], expected_sha256=TRAIN_SHA256)
            parsed = parse_direct_v2((args.experiment / "plan.txt").read_bytes().decode(), expected_days=instance.days)
            candidate_eval, _ = evaluation_record_v2(parsed, row_index=instance.row_index,
                query=instance.query, reference_text=instance.reference_information)
        destination.mkdir(parents=True, mode=0o700)
        for name, value in (("analysis.json", report), ("candidate_literal_v1.jsonl", candidate), ("candidate_eval_v2.jsonl", candidate_eval)):
            if value is not None:
                with os.fdopen(os.open(destination / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
                    out.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
        print(json.dumps({"integrity_checks_passed": report["integrity_checks_passed"], "format_valid": report["format"]["valid"],
                          "format_v2_valid": report["format_v2"]["valid"], "candidate_written": candidate is not None,
                          "candidate_eval_v2_written": candidate_eval is not None, "official_evaluation": "not_run"}))
        return 0 if report["integrity_checks_passed"] and report["format_v2"]["valid"] else 2
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError):
        # Artifacts are untrusted: do not echo their values or exception details.
        print("Offline analysis failed: invalid/missing artifacts, dataset, or output directory", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
