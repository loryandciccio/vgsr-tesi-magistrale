"""External offline scoring of the phase B train pilot v3 (repair v3.2, sibling exclusion); never feedback.

Runs in the pinned TravelPlanner evaluator environment (Python 3.10), with network and
DNS blocked. It implements the ``analysis`` field of the frozen manifest
(``phase_b_pilot_v32.ANALYSIS``), written before any outcome. Train development: every
figure is descriptive and the sign tests are for orientation only.

The descriptive analysis is that of ``evaluate_phase_b_pilot_v31.analyse`` on the natural
states, with two changes: the engineering check counts the final exports that fail the
official ``is_valid_restaurants`` / ``is_valid_attractions`` checks and the rounds
discarded for an invalid output, and the same-arm comparison (``--v31-score``) is
v3.2 vs v3.1. That comparison is across sessions, not a paired randomized contrast.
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
import evaluate_phase_b_pilot_v31 as v31
import evaluate_travelplanner_subset as previous

RECEIPT_STATUS = 'PHASE_B_TRAIN_PILOT_V3_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING'
ARMS = v31.ARMS
DIVERSITY = ('is_valid_restaurants', 'is_valid_attractions')
state_key = v31.state_key


def analyse(collected, final_scores, initial_scores, v31_final=None):
    out = v31.analyse(collected, final_scores, initial_scores, v31_final)
    failing = {a: {c: 0 for c in DIVERSITY} for a in ARMS}
    discarded = {a: 0 for a in ARMS}
    for e in collected['episodes']:
        commonsense = final_scores[(state_key(e), e['arm'])].get('commonsense') or {}
        for check in DIVERSITY:
            failing[e['arm']][check] += (commonsense.get(check) or {}).get('status') == 'fail'
        discarded[e['arm']] += sum(r['decision'] == 'discarded_invalid_output' for r in e.get('rounds') or ())
    out['engineering_check'] = dict(final_official_diversity_failures=failing, discarded_invalid_rounds=discarded,
                                    initial_official_diversity_failures={
                                        c: sum((s.get('commonsense') or {}).get(c, {}).get('status') == 'fail'
                                               for s in initial_scores.values()) for c in DIVERSITY})
    if 'v31_vs_v30_same_arm' in out:
        old = out.pop('v31_vs_v30_same_arm')
        out['v32_vs_v31_same_arm'] = dict(v31_full_pass=old['v30_full_pass'], per_arm=old['per_arm'], caveat=old['caveat'])
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('--collection', '--receipt', '--runtime', '--environment-manifest', '--output-dir'):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument('--v31-score', type=Path, help='official-pilot-v31-score.json of the v3.1 pilot (read-only)')
    args = parser.parse_args(argv)
    receipt = json.loads(args.receipt.read_text())
    if (receipt.get('status') != RECEIPT_STATUS or receipt.get('official_feedback_allowed_for_repair') is not False
            or receipt.get('split') != 'train' or receipt.get('collection_file_sha256') != previous.digest(args.collection)):
        raise ValueError('collection_receipt_mismatch')
    collected = json.loads(args.collection.read_text())
    dataset = Path(__file__).resolve().parents[1]/'data/travelplanner/train.csv'
    if previous.digest(dataset) != previous.TRAIN_SHA256:
        raise ValueError('dataset_integrity')
    inputs = [args.collection, args.receipt, dataset]+([args.v31_score] if args.v31_score else [])
    sources = {str(p.resolve()): previous.digest(p) for p in inputs}
    v31_final = json.loads(args.v31_score.read_text())['final'] if args.v31_score else None
    environment = json.loads(args.environment_manifest.read_text()); runtime = args.runtime.resolve()
    previous.verify_environment(environment, runtime)
    finals = {(state_key(e), e['arm']): (e['row'], e.get('export') if e['status'] == 'completed' else None)
              for e in collected['episodes']}
    initials = {state_key(e): (e['row'], e['s0_export']) for e in collected['episodes']}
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
    analysis = analyse(collected, final_scores, initial_scores, v31_final)
    previous.write_json(args.output_dir/'official-pilot-v32-score.json', dict(
        scope='Phase B train pilot v3 (repair v3.2); final exports per arm and initial S0 exports; pinned official functions',
        upstream_commit=previous.UPSTREAM_COMMIT, manifest_sha256=collected.get('manifest_sha256'),
        final={f'{s}|{arm}': v for (s, arm), v in final_scores.items()}, initial=initial_scores,
        analysis=analysis, sources=sources, official_feedback_allowed_for_repair=False, model_calls=0))
    print(json.dumps({k: analysis[k] for k in ('states', 'full_pass', 'calls', 'engineering_check', 'contrasts')}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
