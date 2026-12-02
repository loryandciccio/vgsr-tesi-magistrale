"""External offline scoring of the phase B train pilot (repair v3.0); never feedback.

Runs in the pinned TravelPlanner evaluator environment (Python 3.10), with network
and DNS blocked. Input: the collection written by ``scripts/phase_b_pilot.py collect``
and its receipt. For every episode it scores the final export of the arm, and for
every state the initial export S0 once, which gives the official transition. Train
development: the analysis is descriptive (paired counts R5 vs R4, R4 vs R1, R5 vs R1;
exact sign tests reported for orientation only, no pre-registered claim).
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

import evaluate_cohort_v30 as v30
import evaluate_cohort_v43_validation as v43
import evaluate_travelplanner_subset as previous

RECEIPT_STATUS = 'PHASE_B_TRAIN_PILOT_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING'
PAIRS = (('R5', 'R4'), ('R4', 'R1'), ('R5', 'R1'))


def state_key(e):
    return f"{e['source']}|{e['condition']}|{e['row']}"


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
    finals = {(state_key(e), e['arm']): (e['row'], e.get('export') if e['status'] == 'completed' else None)
              for e in collected['episodes']}
    initials = {state_key(e): (e['row'], e.get('s0_export')) for e in collected['episodes'] if e.get('s0_export')}
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=False)
    os.environ.update(GRADIO_ANALYTICS_ENABLED='False', HF_HUB_OFFLINE='1', HF_DATASETS_OFFLINE='1')
    sys.dont_write_bytecode = True; sys.path[:0] = [str(runtime/'evaluation'), str(runtime)]
    initial = Path.cwd()
    try:
        with (args.output_dir/'evaluator-log.txt').open('x') as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log), \
                patch.object(socket.socket, 'connect', side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket.socket, 'connect_ex', side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket, 'getaddrinfo', side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket, 'create_connection', side_effect=RuntimeError('Offline scoring')):
            cs = importlib.import_module('commonsense_constraint'); hard = importlib.import_module('hard_constraint')

            def score(row, export):
                return previous.evaluate_case(v30.case_for(dataset, row, export), cs.evaluation, hard.evaluation)
            final_scores = {k: score(*v) for k, v in sorted(finals.items())}
            initial_scores = {k: score(*v) for k, v in sorted(initials.items())}
    finally:
        os.chdir(initial)
    if sources != {path: previous.digest(path) for path in sources}:
        raise ValueError('scoring_source_changed')
    previous.verify_environment(environment, runtime)
    states = sorted({k for k, _ in final_scores})
    full = {arm: {s: bool(final_scores[(s, arm)]['full_pass']) for s in states if (s, arm) in final_scores}
            for arm in ('R1', 'R4', 'R5')}
    calls = {(state_key(e), e['arm']): e.get('metrics', {}).get('calls') for e in collected['episodes']}
    by_source = {}
    for s in states:
        source = s.split('|')[0]
        group = by_source.setdefault('natural' if source == 'natural' else 'injected', dict(states=0, initial_full_pass=0))
        group['states'] += 1; group['initial_full_pass'] += bool(initial_scores.get(s, {}).get('full_pass'))
        for arm in full:
            group[arm] = group.get(arm, 0)+full[arm].get(s, False)
            group[arm+'_calls'] = group.get(arm+'_calls', 0)+(calls.get((s, arm)) or 0)
    paired = {}
    for a, b in PAIRS:
        common = [s for s in states if s in full[a] and s in full[b]]
        w, l, p = v43.sign_test([full[a][s] for s in common], [full[b][s] for s in common])
        paired[f'{a} vs {b}'] = dict(wins=w, losses=l, p=p, states=len(common))
    analysis = dict(full_pass={arm: sum(v.values()) for arm, v in full.items()},
                    initial_full_pass=sum(bool(v['full_pass']) for v in initial_scores.values()),
                    calls={arm: sum(calls.get((s, arm)) or 0 for s in states) for arm in full},
                    by_source=by_source, paired=paired, states=len(states),
                    note='train development, descriptive; no pre-registered test')
    previous.write_json(args.output_dir/'official-pilot-score.json', dict(
        scope='Phase B train pilot; final exports per arm and initial S0 exports; pinned official functions',
        upstream_commit=previous.UPSTREAM_COMMIT,
        final={f'{s}|{arm}': v for (s, arm), v in final_scores.items()}, initial=initial_scores,
        analysis=analysis, sources=sources, official_feedback_allowed_for_repair=False, model_calls=0))
    print(json.dumps(analysis))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
