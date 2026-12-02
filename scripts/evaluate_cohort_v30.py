"""External offline scoring of the v3.0 validation cohort over its whole 60-row universe; never feedback.

Runs in the pinned TravelPlanner evaluator environment (Python 3.10), standard
library plus the upstream runtime, with network and DNS blocked. Input: the
collection written by ``scripts/cohort_v30.py collect`` and its receipt.

Conditions, each over the same 60 rows (a row without a plan is scored as not
delivered, as in the official evaluation):

* B0: Direct Planning, one call per row;
* S0: frozen v2.1 construction (rows the interpreter made eligible);
* R0, R1, R1-nc: repair v2.5; on a row whose S0 needed no repair (RECOVERED,
  no arm executed) the method's output is S0 itself.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import sys
import contextlib
import importlib
from unittest.mock import patch

import evaluate_cohort_v20 as v20
import evaluate_travelplanner_subset as previous

VALIDATION_SHA256 = '0e54b26b13c0b6d50e8683765e930bffca949488c44634e530da899914d40e80'
RECEIPT_STATUS = 'COHORT_V30_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING'
ARMS = ('R0', 'R1', 'R1-nc')


def conditions(collected):
    """{condition: {row: candidate or None}} over the universe."""
    universe = [int(r) for r in collected['universe']]
    construction = {int(r): e for r, e in collected['construction'].items()}
    repair = {int(r): a for r, a in collected['repair'].items()}
    b0 = {int(r): c for r, c in collected['b0'].items()}
    out = {'B0': {r: b0.get(r) for r in universe}, 'S0': {}}
    for r in universe:
        entry = construction.get(r)
        s0 = entry['export'] if entry and entry['status'] == 'completed' else None
        out['S0'][r] = s0
        for arm in ARMS:
            ran = repair.get(r, {}).get(arm)
            if ran is not None:
                value = ran['export'] if ran['status'] == 'completed' else None
            else:
                value = s0 if entry and entry['outcome'] == 'RECOVERED' else None
            out.setdefault(arm, {})[r] = value
    return out


def case_for(dataset, row, candidate):
    question = v20.question_for(dataset, row)
    if candidate is None:
        return dict(row_index=row, upstream_idx=row+1, days=question['days'], level=question['level'],
                    question=question, candidate=dict(idx=row+1, query=question['query'], plan=[]))
    return v20.case_for(dataset, row, candidate)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collection', type=Path, required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--environment-manifest', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    receipt = json.loads(args.receipt.read_text())
    if (receipt.get('status') != RECEIPT_STATUS or receipt.get('official_feedback_allowed_for_repair') is not False
            or receipt.get('split') != 'validation' or receipt.get('collection_file_sha256') != previous.digest(args.collection)):
        raise ValueError('collection_receipt_mismatch')
    collected = json.loads(args.collection.read_text())
    repository = Path(__file__).resolve().parents[1]
    dataset = repository/'data/travelplanner/validation.csv'
    if previous.digest(dataset) != VALIDATION_SHA256:
        raise ValueError('dataset_integrity')
    sources = {str(p.resolve()): previous.digest(p) for p in (args.collection, args.receipt, dataset)}
    environment = json.loads(args.environment_manifest.read_text()); runtime = args.runtime.resolve()
    previous.verify_environment(environment, runtime)
    plan = conditions(collected)
    cases = {c: {r: case_for(dataset, r, cand) for r, cand in rows.items()} for c, rows in plan.items()}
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
        scope='Validation, 60 three-day rows, frozen method; pinned official functions; undelivered rows scored as not delivered',
        upstream_commit=previous.UPSTREAM_COMMIT, per_row={c: {str(r): s for r, s in rows.items()} for c, rows in scores.items()},
        summary=summary, sources=sources, official_feedback_allowed_for_repair=False, model_calls=0))
    print(json.dumps({c: {k: v['aggregate']['metrics'][k]['rate']
                          for k in ('delivery', 'commonsense_micro', 'hard_micro', 'commonsense_macro', 'hard_macro', 'subset_full_pass')}
                      for c, v in summary.items()}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
