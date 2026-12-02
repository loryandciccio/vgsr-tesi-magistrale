"""External offline scoring of the v4.3 validation cohort over the 60-row universe; never feedback.

Runs in the pinned TravelPlanner evaluator environment (Python 3.10), with
network and DNS blocked. Inputs:

* the collection written by ``scripts/cohort_v43_validation.py collect`` and its receipt
  (conditions D-fixed, D-chain, D-auto; a row not run or without a plan is not delivered);
* the consumed v3.0 validation collection and its receipt, read only, for the
  reference conditions B0 (direct planning), S0 (v2.1 construction), R0 (repair v2.5).

All conditions are scored in the same run on the same 60 rows. The pre-registered
analysis of the frozen manifest (exact two-sided sign tests, Holm over H1-H3) is
computed here, from the per-row full pass only.
"""
import argparse
import contextlib
import importlib
import json
from math import comb
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

import evaluate_cohort_v30 as v30
import evaluate_travelplanner_subset as previous

RECEIPT_STATUS = 'COHORT_V43_VALIDATION_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING'
REFERENCE_STATUS = v30.RECEIPT_STATUS
REFERENCE_CONDITIONS = ('B0', 'S0', 'R0')
HYPOTHESES = dict(H1=('D-chain', 'D-fixed'), H2=('D-auto', 'D-fixed'), H3=('D-auto', 'D-chain'))
SECONDARY = (('D-chain', 'B0'), ('D-auto', 'B0'), ('D-chain', 'R0'), ('D-auto', 'R0'))


def conditions(collected):
    universe = [int(r) for r in collected['universe']]
    out = {c: {} for c in collected['conditions']}
    for r in universe:
        for c in collected['conditions']:
            entry = collected['construction'].get(str(r), {}).get(c)
            out[c][r] = entry['export'] if entry and entry['status'] == 'completed' else None
    return out


def sign_test(a, b):
    """Exact two-sided sign test on discordant rows: (wins of a, wins of b, p)."""
    wins = sum(x and not y for x, y in zip(a, b)); losses = sum(y and not x for x, y in zip(a, b))
    n = wins+losses
    if n == 0:
        return wins, losses, 1.0
    tail = sum(comb(n, k) for k in range(0, min(wins, losses)+1))/2**n
    return wins, losses, min(1.0, 2*tail)


def holm(pvalues):
    order = sorted(pvalues, key=pvalues.get); adjusted, running = {}, 0.0
    for i, key in enumerate(order):
        running = max(running, min(1.0, (len(order)-i)*pvalues[key])); adjusted[key] = running
    return adjusted


def analysis(scores, universe):
    full = {c: [bool(scores[c][r]['full_pass']) for r in universe] for c in scores}
    primary = {h: dict(zip(('wins', 'losses', 'p'), sign_test(full[a], full[b])), comparison=f'{a} vs {b}')
               for h, (a, b) in HYPOTHESES.items()}
    for h, p in holm({h: v['p'] for h, v in primary.items()}).items():
        primary[h]['p_holm'] = p
        primary[h]['significant_holm_0.05'] = p < 0.05
    secondary = {f'{a} vs {b}': dict(zip(('wins', 'losses', 'p'), sign_test(full[a], full[b])))
                 for a, b in SECONDARY if a in full and b in full}
    return dict(full_pass={c: sum(v) for c, v in full.items()}, primary=primary, secondary=secondary,
                rows=len(universe), test='exact two-sided sign test on discordant rows; Holm over H1-H3')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('--collection', '--receipt', '--reference-collection', '--reference-receipt', '--runtime',
                 '--environment-manifest', '--output-dir'):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args(argv)
    receipt = json.loads(args.receipt.read_text()); reference_receipt = json.loads(args.reference_receipt.read_text())
    if (receipt.get('status') != RECEIPT_STATUS or receipt.get('official_feedback_allowed_for_repair') is not False
            or receipt.get('split') != 'validation' or receipt.get('collection_file_sha256') != previous.digest(args.collection)):
        raise ValueError('collection_receipt_mismatch')
    if (reference_receipt.get('status') != REFERENCE_STATUS or reference_receipt.get('split') != 'validation'
            or reference_receipt.get('collection_file_sha256') != previous.digest(args.reference_collection)):
        raise ValueError('reference_receipt_mismatch')
    collected = json.loads(args.collection.read_text()); reference = json.loads(args.reference_collection.read_text())
    universe = [int(r) for r in collected['universe']]
    if [int(r) for r in reference['universe']] != universe:
        raise ValueError('reference_universe_mismatch')
    dataset = Path(__file__).resolve().parents[1]/'data/travelplanner/validation.csv'
    if previous.digest(dataset) != v30.VALIDATION_SHA256:
        raise ValueError('dataset_integrity')
    sources = {str(p.resolve()): previous.digest(p) for p in (args.collection, args.receipt, args.reference_collection,
                                                               args.reference_receipt, dataset)}
    environment = json.loads(args.environment_manifest.read_text()); runtime = args.runtime.resolve()
    previous.verify_environment(environment, runtime)
    plan = conditions(collected)
    plan.update({c: rows for c, rows in v30.conditions(reference).items() if c in REFERENCE_CONDITIONS})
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
    result = analysis(scores, universe)
    previous.write_json(args.output_dir/'official-cohort-score.json', dict(
        scope='Validation, 60 three-day rows, frozen v4.3 method plus v3.0 references; pinned official functions; '
              'undelivered rows scored as not delivered',
        upstream_commit=previous.UPSTREAM_COMMIT, per_row={c: {str(r): s for r, s in rows.items()} for c, rows in scores.items()},
        summary=summary, analysis=result, sources=sources, official_feedback_allowed_for_repair=False, model_calls=0))
    print(json.dumps(dict(rates={c: {k: v['aggregate']['metrics'][k]['rate']
                                     for k in ('delivery', 'commonsense_micro', 'commonsense_macro', 'hard_macro', 'subset_full_pass')}
                                 for c, v in summary.items()}, analysis=result)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
