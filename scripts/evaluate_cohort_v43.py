"""External offline scoring of cohort v4.3 (train, D-fixed vs D-chain vs D-auto); never feedback.

Runs in the pinned TravelPlanner evaluator environment (Python 3.10), with
network and DNS blocked. Input: the collection written by
``scripts/cohort_v43.py collect`` and its receipt. Each condition is scored on
the same rows; a row without a plan (decomposer rejection, construction error)
is scored as not delivered, as in the official evaluation.
"""
import argparse
import contextlib
import importlib
import json
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

import evaluate_cohort_v20 as v20
import evaluate_cohort_v30 as v30
import evaluate_travelplanner_subset as previous

RECEIPT_STATUS = 'COHORT_V43_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING'


def conditions(collected):
    rows = [int(r) for r in collected['rows']]
    out = {c: {} for c in collected['conditions']}
    for r in rows:
        for c in collected['conditions']:
            entry = collected['construction'].get(str(r), {}).get(c)
            out[c][r] = entry['export'] if entry and entry['status'] == 'completed' else None
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('--collection', '--receipt', '--runtime', '--environment-manifest', '--output-dir'):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args(argv)
    receipt = json.loads(args.receipt.read_text())
    if (receipt.get('status') != RECEIPT_STATUS or receipt.get('official_feedback_allowed_for_repair') is not False
            or receipt.get('split') != 'train' or receipt.get('collection_file_sha256') != previous.digest(args.collection)):
        raise ValueError('collection_receipt_mismatch')
    collected = json.loads(args.collection.read_text())
    dataset = Path(__file__).resolve().parents[1]/'data/travelplanner/train.csv'
    if previous.digest(dataset) != previous.TRAIN_SHA256:
        raise ValueError('dataset_integrity')
    sources = {str(p.resolve()): previous.digest(p) for p in (args.collection, args.receipt, dataset)}
    environment = json.loads(args.environment_manifest.read_text()); runtime = args.runtime.resolve()
    previous.verify_environment(environment, runtime)
    plan = conditions(collected)
    cases = {c: {r: v30.case_for(dataset, r, cand) for r, cand in rows.items()} for c, rows in plan.items()}
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=False)
    os.environ.update(GRADIO_ANALYTICS_ENABLED='False', HF_HUB_OFFLINE='1', HF_DATASETS_OFFLINE='1')
    sys.dont_write_bytecode = True; sys.path[:0] = [str(runtime/'evaluation'), str(runtime)]
    initial = Path.cwd(); scores = {}
    try:
        with (args.output_dir/'evaluator-log.txt').open('x') as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log), \
                patch.object(socket.socket, 'connect', side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket.socket, 'connect_ex', side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket, 'getaddrinfo', side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket, 'create_connection', side_effect=RuntimeError('Offline scoring')):
            cs = importlib.import_module('commonsense_constraint'); hard = importlib.import_module('hard_constraint')
            for condition, rows in cases.items():
                scores[condition] = {r: previous.evaluate_case(case, cs.evaluation, hard.evaluation)
                                     for r, case in sorted(rows.items())}
    finally:
        os.chdir(initial)
    if sources != {path: previous.digest(path) for path in sources}:
        raise ValueError('scoring_source_changed')
    previous.verify_environment(environment, runtime)
    summary = {c: dict(rows=len(rows), delivered=sum(s['delivery'] for s in rows.values()),
                       not_delivered=sorted(r for r, s in rows.items() if not s['delivery']),
                       aggregate=previous.aggregate(list(rows.values()))) for c, rows in scores.items()}
    previous.write_json(args.output_dir/'official-cohort-score.json', dict(
        scope='Train development cohort (14 single-destination rows); pinned official functions; undelivered = not delivered',
        upstream_commit=previous.UPSTREAM_COMMIT, per_row={c: {str(r): s for r, s in rows.items()} for c, rows in scores.items()},
        summary=summary, sources=sources, official_feedback_allowed_for_repair=False, model_calls=0))
    print(json.dumps({c: {k: v['aggregate']['metrics'][k]['rate']
                          for k in ('delivery', 'commonsense_micro', 'hard_micro', 'commonsense_macro', 'subset_full_pass')}
                      for c, v in summary.items()}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
