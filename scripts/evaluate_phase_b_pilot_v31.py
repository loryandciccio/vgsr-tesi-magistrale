"""External offline scoring of the phase B train pilot v2 (repair v3.1, envelope); never feedback.

Runs in the pinned TravelPlanner evaluator environment (Python 3.10), with network and
DNS blocked. It implements the ``analysis`` field of the frozen manifest
(``phase_b_pilot_v31.ANALYSIS``), written before any outcome. Train development: every
figure is descriptive and the sign tests are for orientation only.

* engineering check: rounds discarded for ``output_identity_version_status`` (expected 0);
* official full pass and calls per arm, per source and per condition;
* contrasts R5 vs R4, R5 vs R1, R4 vs R1, per state and per train row (sign of the summed
  difference over the states of a row);
* rounds per decision and per candidate cost; stop reasons; operational anytime recovery;
* with ``--v30-score`` (the official score of the v3.0 pilot): same arm, v3.1 vs v3.0 on
  the same state. This is a comparison across sessions, not a paired randomized contrast.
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

RECEIPT_STATUS = 'PHASE_B_TRAIN_PILOT_V2_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING'
ARMS = ('R1', 'R4', 'R5')
PAIRS = (('R5', 'R4'), ('R5', 'R1'), ('R4', 'R1'))
BUDGETS = (2, 4, 6, 8, 10, 12)
ENVELOPE_REASON = 'output_identity_version_status'


def state_key(e):
    return f"{e['source']}|{e['condition']}|{e['row']}"


def _row(state):
    return state.rsplit('|', 1)[1]


def contrast(full, a, b, states):
    """Sign test per state and per train row (states of one row are not independent)."""
    w, l, p = v43.sign_test([full[a][s] for s in states], [full[b][s] for s in states])
    balance = {}
    for s in states:
        balance[_row(s)] = balance.get(_row(s), 0)+full[a][s]-full[b][s]
    rw, rl, rp = v43.sign_test([v > 0 for v in balance.values()], [v < 0 for v in balance.values()])
    return dict(wins=w, losses=l, p=p, states=len(states), rows=dict(wins=rw, losses=rl, p=rp, rows=len(balance)))


def analyse(collected, final_scores, initial_scores, v30_final=None):
    episodes = {(state_key(e), e['arm']): e for e in collected['episodes']}
    states = sorted({s for s, _ in episodes})
    full = {arm: {s: bool(final_scores[(s, arm)]['full_pass']) for s in states} for arm in ARMS}
    groups = {}
    for s in states:
        source, condition, _ = s.split('|')
        for name in ('natural' if source == 'natural' else 'injected', condition):
            g = groups.setdefault(name, dict(states=0, initial_full_pass=0, **{a: 0 for a in ARMS},
                                             **{a+'_calls': 0 for a in ARMS}))
            g['states'] += 1; g['initial_full_pass'] += bool(initial_scores[s]['full_pass'])
            for a in ARMS:
                g[a] += full[a][s]; g[a+'_calls'] += (episodes[(s, a)].get('metrics') or {}).get('calls') or 0
    calls, completed, envelope = ({a: 0 for a in ARMS} for _ in range(3))
    decisions, by_cost, stops = ({a: {} for a in ARMS} for _ in range(3))
    anytime = {a: {b: 0 for b in BUDGETS} for a in ARMS}
    for (s, a), e in episodes.items():
        calls[a] += (e.get('metrics') or {}).get('calls') or 0
        completed[a] += e['status'] == 'completed'
        stops[a][str(e.get('stop'))] = stops[a].get(str(e.get('stop')), 0)+1
        for b in BUDGETS:
            anytime[a][b] += e.get('recovered_at') is not None and e['recovered_at'] <= b
        for r in e.get('rounds') or ():
            decisions[a][r['decision']] = decisions[a].get(r['decision'], 0)+1
            cell = by_cost[a].setdefault(str(r['cost']), {})
            cell[r['decision']] = cell.get(r['decision'], 0)+1
            envelope[a] += r.get('validator_reason') == ENVELOPE_REASON
    out = dict(states=len(states), rows=len({_row(s) for s in states}),
               initial_full_pass=sum(bool(initial_scores[s]['full_pass']) for s in states),
               full_pass={a: sum(full[a].values()) for a in ARMS}, completed=completed, calls=calls,
               engineering_check=dict(envelope_discarded_rounds=envelope, expected=0, passed=not any(envelope.values())),
               contrasts={f'{a} vs {b}': contrast(full, a, b, states) for a, b in PAIRS}, groups=groups,
               rounds=dict(decisions=decisions, by_cost=by_cost), stop_reasons=stops, anytime_operational=anytime,
               note='train development, descriptive; no pre-registered test')
    if v30_final is not None:
        old = {a: {s: bool(v30_final[f'{s}|{a}']['full_pass']) for s in states} for a in ARMS}
        out['v31_vs_v30_same_arm'] = dict(
            v30_full_pass={a: sum(old[a].values()) for a in ARMS},
            per_arm={a: dict(zip(('wins', 'losses', 'p'), v43.sign_test([full[a][s] for s in states],
                                                                        [old[a][s] for s in states]))) for a in ARMS},
            caveat='comparison across sessions; temperature 0 is not deterministic on this endpoint')
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('--collection', '--receipt', '--runtime', '--environment-manifest', '--output-dir'):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument('--v30-score', type=Path, help='official-pilot-score.json of the v3.0 pilot (read-only)')
    args = parser.parse_args(argv)
    receipt = json.loads(args.receipt.read_text())
    if (receipt.get('status') != RECEIPT_STATUS or receipt.get('official_feedback_allowed_for_repair') is not False
            or receipt.get('split') != 'train' or receipt.get('collection_file_sha256') != previous.digest(args.collection)):
        raise ValueError('collection_receipt_mismatch')
    collected = json.loads(args.collection.read_text())
    dataset = Path(__file__).resolve().parents[1]/'data/travelplanner/train.csv'
    if previous.digest(dataset) != previous.TRAIN_SHA256:
        raise ValueError('dataset_integrity')
    inputs = [args.collection, args.receipt, dataset]+([args.v30_score] if args.v30_score else [])
    sources = {str(p.resolve()): previous.digest(p) for p in inputs}
    v30_final = json.loads(args.v30_score.read_text())['final'] if args.v30_score else None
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
    analysis = analyse(collected, final_scores, initial_scores, v30_final)
    previous.write_json(args.output_dir/'official-pilot-v31-score.json', dict(
        scope='Phase B train pilot v2 (repair v3.1); final exports per arm and initial S0 exports; pinned official functions',
        upstream_commit=previous.UPSTREAM_COMMIT, manifest_sha256=collected.get('manifest_sha256'),
        final={f'{s}|{arm}': v for (s, arm), v in final_scores.items()}, initial=initial_scores,
        analysis=analysis, sources=sources, official_feedback_allowed_for_repair=False, model_calls=0))
    print(json.dumps({k: analysis[k] for k in ('states', 'full_pass', 'calls', 'engineering_check', 'contrasts')}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
