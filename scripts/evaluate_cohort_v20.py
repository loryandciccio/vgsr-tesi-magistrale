"""External offline scoring of cohort v2.0 exports (S0 and every repair arm); never feedback.

Runs in the pinned TravelPlanner evaluator environment (Python 3.10), standard
library plus the upstream runtime. Input: the collection written by
``scripts/cohort_v20.py collect`` (read-only replay of every episode in the
planning environment) and its receipt. Optional B0 candidates (``--b0``, JSONL of
``evaluation_record_v2`` rows) are scored on the same rows. No downloads, no model
calls; network and DNS are blocked while the evaluator runs.
"""
import argparse
import ast
import contextlib
import csv
import importlib
import json
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

import evaluate_travelplanner_subset as previous

RECEIPT_STATUSES = ('COHORT_V20_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING',
                    'COHORT_V21_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING',
                    'COHORT_V22_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING',
                    'COHORT_V23_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING',
                    'COHORT_V24_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING',
                    'COHORT_V25_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING')


def question_for(dataset, row_index):
    with Path(dataset).open(newline='', encoding='utf-8') as stream:
        row = next(r for i, r in enumerate(csv.DictReader(stream)) if i == row_index)
    question = {key: row[key] for key in previous.QUERY_FIELDS}
    for key in ('days', 'visiting_city_number', 'people_number', 'budget'):
        question[key] = int(question[key])
    question['local_constraint'] = ast.literal_eval(question['local_constraint'])
    return question


def case_for(dataset, row_index, candidate):
    question = question_for(dataset, row_index)
    previous.validate_candidate(candidate, question, row_index)
    return dict(row_index=row_index, upstream_idx=row_index+1, days=question['days'], level=question['level'],
                question=question, candidate=candidate)


def conditions(collected, b0=None):
    """{condition: {row: candidate}}; errors and missing exports are kept as None (not delivered)."""
    out = {'S0': {}}
    for row, entry in collected['construction'].items():
        out['S0'][int(row)] = entry['export'] if entry['status'] == 'completed' else None
    for row, arms in collected['repair'].items():
        for arm, entry in arms.items():
            out.setdefault(arm, {})[int(row)] = entry['export'] if entry['status'] == 'completed' else None
    if b0:
        out['B0'] = {int(r['idx'])-1: r for r in b0 if int(r['idx'])-1 in out['S0']}
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collection', type=Path, required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--b0', type=Path)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--environment-manifest', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    receipt = json.loads(args.receipt.read_text())
    if (receipt.get('status') not in RECEIPT_STATUSES or receipt.get('official_feedback_allowed_for_repair') is not False
            or receipt.get('collection_file_sha256') != previous.digest(args.collection)):
        raise ValueError('collection_receipt_mismatch')
    collected = json.loads(args.collection.read_text())
    b0 = [json.loads(line) for line in args.b0.read_text().splitlines() if line.strip()] if args.b0 else None
    repository = Path(__file__).resolve().parents[1]
    dataset = repository/'data/travelplanner/train.csv'
    if previous.digest(dataset) != previous.TRAIN_SHA256:
        raise ValueError('dataset_integrity')
    sources = {str(p.resolve()): previous.digest(p) for p in [args.collection, args.receipt, dataset] +
               ([args.b0] if args.b0 else [])}
    environment = json.loads(args.environment_manifest.read_text()); runtime = args.runtime.resolve()
    previous.verify_environment(environment, runtime)
    plan = conditions(collected, b0)
    cases = {c: {r: (case_for(dataset, r, cand) if cand else None) for r, cand in rows.items()} for c, rows in plan.items()}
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
                scores[condition] = {r: (previous.evaluate_case(case, cs.evaluation, hard.evaluation) if case else None)
                                     for r, case in sorted(rows.items())}
    finally:
        os.chdir(initial)
    if sources != {path: previous.digest(path) for path in sources}:
        raise ValueError('scoring_source_changed')
    previous.verify_environment(environment, runtime)
    summary = {}
    for condition, rows in scores.items():
        delivered = [s for s in rows.values() if s]
        summary[condition] = dict(rows=sorted(rows), delivered=len(delivered), not_delivered=sorted(r for r, s in rows.items() if not s),
                                  aggregate=previous.aggregate(delivered) if delivered else None)
    previous.write_json(args.output_dir/'official-cohort-score.json', dict(
        scope='Exploratory train cohort scoring with pinned official functions; not full benchmark FPR',
        upstream_commit=previous.UPSTREAM_COMMIT, per_row={c: {str(r): s for r, s in rows.items()} for c, rows in scores.items()},
        summary=summary, sources=sources, official_feedback_allowed_for_repair=False, model_calls=0))
    print(json.dumps({c: {k: (v['aggregate'] or {}).get('metrics', {}).get(k, {}).get('rate')
                          for k in ('subset_full_pass', 'commonsense_micro', 'hard_micro', 'commonsense_macro', 'hard_macro')}
                      for c, v in summary.items()}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
