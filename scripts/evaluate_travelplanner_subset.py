"""Offline B0 train-subset adapter; run in the separate TravelPlanner environment.

Only calls the pinned upstream evaluation functions. Does not import our model
client, parse/regenerate plans, load annotated plans, or score validation/test.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import copy
import csv
import hashlib
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import traceback
from unittest.mock import patch

UPSTREAM_COMMIT = "e52c87f4ac348a3410c46dc3553c519db5ec5e23"
SCIENCE_COMMIT = "0519525a9858b081f17fa4b0573fe3eb5bf2b4f7"
DATASET_REVISION = "8736504ecfc31b7f8b7e40122873c337e83fff7c"
TRAIN_SHA256 = "2c02c4a31bf08599ea84013565a05d9a1a0a1b0c7613ded0ca932fb964780da1"
ROWS = (1, 2, 5, 10, 15, 20, 21, 25, 30, 35, 40, 41)
COHORT = "b0_train12_historical_context_20261103"
CS_RULES = (
    "is_reasonable_visiting_city", "is_valid_restaurants", "is_valid_attractions",
    "is_valid_accommodation", "is_valid_transportation",
    "is_valid_information_in_current_city", "is_valid_information_in_sandbox", "is_not_absent",
)
HARD_FIELDS = {"valid_cuisine": "cuisine", "valid_room_rule": "house rule",
               "valid_transportation": "transportation", "valid_room_type": "room type",
               "valid_cost": None}
QUERY_FIELDS = ("org", "dest", "days", "visiting_city_number", "date", "people_number",
                "local_constraint", "budget", "query", "level")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def validate_candidate(candidate, question, row_index):
    if candidate["idx"] != row_index + 1 or candidate["query"] != question["query"]:
        raise ValueError(f"Candidate identity mismatch: train:{row_index}")
    plan = candidate["plan"]
    if len(plan) != question["days"] or [x["days"] for x in plan] != list(range(1, question["days"] + 1)):
        raise ValueError(f"Candidate day mismatch: train:{row_index}")


def replay_logged_transformations(literal, transformations):
    """Verify existing exports against their recorded T1/T2 edits; never reparse."""
    record = copy.deepcopy(literal)
    for change in transformations:
        day = record["plan"][change["day"] - 1]
        field, index = change["field"], change["item_index"]
        if index is None:
            if day[field] != change["before"]:
                raise ValueError("Logged transformation does not match literal value")
            day[field] = change["after"]
        else:
            items = day[field].split(";")[:-1]
            if items[index] != change["before"]:
                raise ValueError("Logged attraction transformation does not match literal value")
            items[index] = change["after"]
            day[field] = ";".join(items) + ";"
    return record


def prepare_inputs(repository, output):
    dataset = repository / "data/travelplanner/train.csv"
    if digest(dataset) != TRAIN_SHA256:
        raise ValueError("Pinned train checksum mismatch")
    # Select evaluator metadata explicitly. annotated_plan is never parsed or used.
    with dataset.open(newline="", encoding="utf-8") as stream:
        rows = [{key: row[key] for key in QUERY_FIELDS} for row in csv.DictReader(stream)]
    if len(rows) != 45:
        raise ValueError("Unexpected full train length")
    protocol = repository / f"results/diagnostics/{COHORT}.json"
    manifest = json.loads(protocol.read_text())
    if (tuple(manifest["row_indices_in_execution_order"]) != ROWS or
            manifest["dataset_revision"] != DATASET_REVISION or manifest["dataset_sha256"] != TRAIN_SHA256 or
            manifest["split"] != "train" or manifest["dataset_id"] != "osunlp/TravelPlanner"):
        raise ValueError("Campaign manifest identity mismatch")
    sources = {str(dataset): digest(dataset), str(protocol): digest(protocol)}
    cases, seen, candidate_hashes, experiment_ids = [], set(), set(), set()
    for candidate_path in sorted((repository / f"results/analysis/{COHORT}").glob("*/candidate_eval_v2.jsonl")):
        candidates = [json.loads(line) for line in candidate_path.read_text().splitlines() if line.strip()]
        if len(candidates) != 1:
            raise ValueError("Expected one existing candidate per file")
        candidate = candidates[0]
        index = candidate["idx"] - 1
        if index not in ROWS or index in seen or digest(candidate_path) in candidate_hashes:
            raise ValueError("Unexpected or duplicate candidate")
        seen.add(index)
        candidate_hashes.add(digest(candidate_path))
        question = rows[index].copy()
        for key in ("days", "visiting_city_number", "people_number", "budget"):
            question[key] = int(question[key])
        question["local_constraint"] = ast.literal_eval(question["local_constraint"])
        # Upstream operates on date strings using literal_eval itself.
        validate_candidate(candidate, question, index)
        analysis_path = candidate_path.with_name("analysis.json")
        analysis = json.loads(analysis_path.read_text())
        experiment_id = analysis["experiment_id"]
        if experiment_id in experiment_ids:
            raise ValueError("Duplicate source experiment")
        experiment_ids.add(experiment_id)
        original = repository / "results/diagnostics/b0_train12_live" / experiment_id
        for name, expected in analysis["artifact_sha256"].items():
            path = original / name
            if digest(path) != expected:
                raise ValueError(f"Original artifact checksum mismatch: {path}")
            sources[str(path)] = expected
        summary = json.loads((original / "summary.json").read_text())
        identity = summary["instance"]
        if (identity != {"dataset_id": "osunlp/TravelPlanner", "dataset_revision": DATASET_REVISION,
                        "dataset_sha256": TRAIN_SHA256, "split": "train", "row_index": index,
                        "upstream_idx": index + 1} or summary["git"]["commit"] != SCIENCE_COMMIT or
                summary["protocol"]["manifest_sha256"] != digest(protocol) or
                summary["attempts"] != 1 or summary["status"] != "success" or
                not analysis["integrity_checks_passed"]):
            raise ValueError(f"Original run provenance mismatch: train:{index}")
        literal_path = candidate_path.with_name("candidate_literal_v1.jsonl")
        literal = json.loads(literal_path.read_text())
        if replay_logged_transformations(literal, analysis["evaluation_transformations_v2"]) != candidate:
            raise ValueError("Existing v2 export does not match logged literal transformations")
        for path in (analysis_path, literal_path, candidate_path):
            sources[str(path)] = digest(path)
        # Preserve bytes, not a new serialization, of both exports and raw response.
        target = output / "inputs" / f"train-{index:02d}"
        target.mkdir(parents=True)
        for path in (literal_path, candidate_path, original / "plan.txt"):
            (target / path.name).write_bytes(path.read_bytes())
        cases.append({"row_index": index, "upstream_idx": index + 1, "question": question,
                      "candidate": candidate, "experiment_id": experiment_id,
                      "source_candidate": str(candidate_path), "candidate_sha256": digest(candidate_path),
                      "days": question["days"], "level": question["level"],
                      "verified": {"exact_query": True, "dataset_identity": True, "days": True,
                                   "original_artifacts": True, "logged_transformations": True}})
    if seen != set(ROWS):
        raise ValueError("Missing candidates")
    write_json(output / "source_integrity_before.json", sources)
    write_json(output / "input_manifest.json", [{k: v for k, v in case.items() if k not in ("candidate", "question")} for case in sorted(cases, key=lambda c: c["row_index"])])
    return sorted(cases, key=lambda c: c["row_index"]), sources


def invoke(function, question, plan, rules):
    """Keep upstream exceptions and any results already stored in its frame."""
    error = None
    try:
        raw = function(question, plan)
    except Exception as exc:
        raw = {}
        tb = exc.__traceback__
        while tb:
            if tb.tb_frame.f_code is function.__code__:
                raw = copy.deepcopy(tb.tb_frame.f_locals.get("return_info", {}))
            tb = tb.tb_next
        error = {"type": type(exc).__name__, "message": str(exc), "traceback": traceback.format_exc()}
    results = {}
    for rule in rules:
        if rule not in raw:
            results[rule] = {"status": "undetermined_exception", "value": None, "message": None}
        else:
            value, message = raw[rule]
            value = None if value is None else bool(value)
            results[rule] = {"status": "not_applicable" if value is None else "pass" if value else "fail",
                             "value": value, "message": message}
    return results, error


def evaluate_case(case, commonsense_eval, hard_eval):
    question, plan = copy.deepcopy(case["question"]), copy.deepcopy(case["candidate"]["plan"])
    delivered = bool(plan)
    cs, cs_error = invoke(commonsense_eval, question, plan, CS_RULES) if delivered else (
        {key: {"status": "not_run_no_delivery", "value": None, "message": None} for key in CS_RULES}, None)
    # Exact activation condition from upstream eval.py, with exceptions kept unknown.
    gate = bool(cs and cs["is_not_absent"]["value"] and cs["is_valid_information_in_sandbox"]["value"])
    if gate:
        hard, hard_error = invoke(hard_eval, question, plan, HARD_FIELDS)
    else:
        hard_error = None
        hard = {key: {"status": "undetermined_exception" if cs_error else "not_run_official_gate",
                      "value": None, "message": None} for key in HARD_FIELDS}
    for rule, field in HARD_FIELDS.items():
        hard[rule]["applicable"] = field is None or question["local_constraint"][field] is not None
    cs_pass = delivered and all(item["value"] is not False for item in cs.values())
    hard_pass = gate and all(item["value"] is not False for item in hard.values())
    # eval.py skips all three macro counters when hard_info_box is None.
    cs_macro = cs_pass and gate
    if cs_error or hard_error:
        cs_macro = hard_pass = final = None
    else:
        final = cs_macro and hard_pass
    violations = [{"category": category, "rule": key, "message": value["message"]}
                  for category, values in (("commonsense", cs), ("hard", hard))
                  for key, value in values.items() if value["status"] == "fail"]
    return {"row_index": case["row_index"], "upstream_idx": case["upstream_idx"],
            "days": case["days"], "level": case["level"], "delivery": delivered,
            "commonsense": cs, "hard": hard, "hard_gate": gate,
            "commonsense_macro_pass": cs_macro, "hard_macro_pass": hard_pass, "full_pass": final,
            "violations": violations, "exceptions": {"commonsense": cs_error, "hard": hard_error},
            "failure_categories": sorted({x["category"] for x in violations} |
                                         ({"evaluator_exception"} if cs_error or hard_error else set()) |
                                         ({"hard_not_run_official_gate"} if not gate else set()))}


def ratio(passed, total, unknown=0):
    return {"passed": passed, "total": total, "undetermined": unknown,
            "rate": passed / total if total and not unknown else None,
            "lower_bound": passed / total if total else None,
            "upper_bound": (passed + unknown) / total if total else None}


def aggregate(results):
    n = len(results)
    metrics = {"delivery": ratio(sum(r["delivery"] for r in results), n)}
    for category, keys in (("commonsense", CS_RULES), ("hard", HARD_FIELDS)):
        applicable = [r[category][key] for r in results for key in keys
                      if category == "commonsense" or r[category][key]["applicable"]]
        metrics[category + "_micro"] = ratio(sum(x["status"] == "pass" for x in applicable), len(applicable),
                                              sum(x["status"] == "undetermined_exception" for x in applicable))
        key = category + "_macro_pass"
        metrics[category + "_macro"] = ratio(sum(r[key] is True for r in results), n, sum(r[key] is None for r in results))
    metrics["subset_full_pass"] = ratio(sum(r["full_pass"] is True for r in results), n,
                                        sum(r["full_pass"] is None for r in results))
    per_rule = {}
    for category, rules in (("commonsense", CS_RULES), ("hard", HARD_FIELDS)):
        per_rule[category] = {}
        for key in rules:
            counts = {}
            for r in results:
                state = r[category][key]["status"]
                counts[state] = counts.get(state, 0) + 1
            per_rule[category][key] = counts
    return {"scope": "exploratory fixed subset of train; NOT official full-benchmark Final Pass Rate",
            "n": n, "metrics": metrics, "per_rule_status_counts": per_rule,
            "micro_denominator": "8 commonsense per case; budget plus non-null local hard constraints per case, including gate-skipped checks with zero pass credit (not observed failures)",
            "macro_semantics": "Exact upstream gate and None-ignore logic; exceptions remain unknown"}


def verify_environment(manifest, runtime):
    if manifest["upstream_commit"] != UPSTREAM_COMMIT:
        raise ValueError("Unexpected upstream commit")
    if digest(manifest["database_archive"]) != manifest["archive_sha256"]:
        raise ValueError("Database archive integrity failure")
    for key, info in manifest["upstream_source_files"].items():
        if digest(runtime / key) != info["sha256"]:
            raise ValueError(f"Modified upstream runtime source: {key}")
    for info in manifest["archive_files"]:
        if digest(runtime / info["path"]) != info["sha256"]:
            raise ValueError(f"Database integrity failure: {info['path']}")
    for name in manifest["required_files"]:
        if not (runtime / name).is_file() or (runtime / name).stat().st_size == 0:
            raise ValueError(f"Missing required database file: {name}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, type=Path)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--environment-manifest", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    repository, runtime, output = (p.resolve() for p in (args.repository, args.runtime, args.output_dir))
    environment = json.loads(args.environment_manifest.read_text())
    verify_environment(environment, runtime)
    if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip() != SCIENCE_COMMIT:
        raise ValueError("Scientific checkout is not the campaign commit")
    os.umask(0o077)
    output.mkdir(parents=True, exist_ok=False)
    cases, sources = prepare_inputs(repository, output)
    # Prevent incidental telemetry, HF downloads and every socket connection.
    os.environ.update(GRADIO_ANALYTICS_ENABLED="False", HF_HUB_OFFLINE="1", HF_DATASETS_OFFLINE="1")
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(runtime / "evaluation"), str(runtime)]
    initial_cwd = Path.cwd()
    results = []
    try:
        with (output / "evaluator_stdout.txt").open("x") as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log), \
                patch.object(socket.socket, "connect", side_effect=RuntimeError("Network prohibited during scoring")), \
                patch.object(socket, "create_connection", side_effect=RuntimeError("Network prohibited during scoring")):
            cs = importlib.import_module("commonsense_constraint")
            hard = importlib.import_module("hard_constraint")
            for case in cases:
                result = evaluate_case(case, cs.evaluation, hard.evaluation)
                results.append(result)
                write_json(output / f"train-{case['row_index']:02d}.json", result)
            write_json(output / "loaded_database.json", {name: {"rows_after_upstream_loading": len(getattr(cs, name).data)}
                       for name in ("flight", "accommodation", "restaurants", "googleDistanceMatrix", "attractions")})
    finally:
        os.chdir(initial_cwd)
    after = {path: digest(path) for path in sources}
    if after != sources:
        raise ValueError("Source artifacts changed during scoring")
    verify_environment(environment, runtime)
    write_json(output / "source_integrity_after.json", after)
    write_json(output / "integrity.json", {"all_original_artifacts_unchanged": True,
                                         "upstream_source_and_database_unchanged": True,
                                         "adapter_sha256": digest(__file__), "network_connections_allowed": 0})
    write_json(output / "aggregate.json", aggregate(results))
    print(json.dumps(aggregate(results)["metrics"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
