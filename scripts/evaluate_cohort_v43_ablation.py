"""External offline scoring of the v4.3 ablation (2x2 structure x derived context); never feedback.

It runs in the pinned TravelPlanner evaluator environment (Python 3.10), with network
and DNS blocked. Inputs:

* the ablation collection (D-fixed-nc, D-chain-nc) and its receipt;
* the consumed v4.3 validation collection (D-fixed, D-chain, D-auto) and its receipt,
  read only, with the hash fixed in the ablation manifest;
* the consumed v3.0 validation collection (B0, R0) and its receipt, read only.

All conditions are scored in the same run on the same 60 rows. The pre-registered
analysis is exact two-sided sign tests, with Holm over H4-H5.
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

RECEIPT_STATUS = 'COHORT_V43_ABLATION_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING'
CONTEXT_SHA256 = 'f1b6fcffaf29dea52922d7a7a972d941a6b7ea366852ac83fd68cda06f85f347'
HYPOTHESES = dict(H4=('D-chain', 'D-chain-nc'), H5=('D-chain-nc', 'D-fixed-nc'))
SECONDARY = (('D-fixed', 'D-fixed-nc'), ('D-chain-nc', 'B0'), ('D-auto', 'D-chain-nc'))


def analysis(scores, universe):
    full = {c: [bool(scores[c][r]['full_pass']) for r in universe] for c in scores}
    primary = {h: dict(zip(('wins', 'losses', 'p'), v43.sign_test(full[a], full[b])), comparison=f'{a} vs {b}')
               for h, (a, b) in HYPOTHESES.items()}
    for h, p in v43.holm({h: v['p'] for h, v in primary.items()}).items():
        primary[h]['p_holm'] = p
        primary[h]['significant_holm_0.05'] = p < 0.05
    secondary = {f'{a} vs {b}': dict(zip(('wins', 'losses', 'p'), v43.sign_test(full[a], full[b])))
                 for a, b in SECONDARY if a in full and b in full}
    n = {c: sum(v) for c, v in full.items()}
    interaction = dict(structure_effect_with_context=n['D-chain']-n['D-fixed'],
                       structure_effect_without_context=n['D-chain-nc']-n['D-fixed-nc'],
                       context_effect_chained=n['D-chain']-n['D-chain-nc'], context_effect_fixed=n['D-fixed']-n['D-fixed-nc'])
    interaction['difference_in_differences'] = (interaction['structure_effect_with_context']
                                                - interaction['structure_effect_without_context'])
    return dict(full_pass=n, primary=primary, secondary=secondary, interaction=interaction, rows=len(universe),
                test='exact two-sided sign test on discordant rows; Holm over H4-H5; interaction descriptive')


def _receipt(path, collection, status):
    receipt = json.loads(path.read_text())
    if (receipt.get('status') != status or receipt.get('split') != 'validation'
            or receipt.get('collection_file_sha256') != previous.digest(collection)):
        raise ValueError('receipt_mismatch:'+status)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('--collection', '--receipt', '--context-collection', '--context-receipt', '--reference-collection',
                 '--reference-receipt', '--runtime', '--environment-manifest', '--output-dir'):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args(argv)
    receipt = _receipt(args.receipt, args.collection, RECEIPT_STATUS)
    if receipt.get('official_feedback_allowed_for_repair') is not False:
        raise ValueError('collection_receipt_mismatch')
    _receipt(args.context_receipt, args.context_collection, v43.RECEIPT_STATUS)
    if previous.digest(args.context_collection) != CONTEXT_SHA256:
        raise ValueError('context_collection_not_the_frozen_reference')
    _receipt(args.reference_receipt, args.reference_collection, v43.REFERENCE_STATUS)
    collected = json.loads(args.collection.read_text())
    context = json.loads(args.context_collection.read_text()); reference = json.loads(args.reference_collection.read_text())
    universe = [int(r) for r in collected['universe']]
    for other in (context, reference):
        if [int(r) for r in other['universe']] != universe:
            raise ValueError('reference_universe_mismatch')
    dataset = Path(__file__).resolve().parents[1]/'data/travelplanner/validation.csv'
    if previous.digest(dataset) != v30.VALIDATION_SHA256:
        raise ValueError('dataset_integrity')
    inputs = (args.collection, args.receipt, args.context_collection, args.context_receipt, args.reference_collection,
              args.reference_receipt, dataset)
    sources = {str(p.resolve()): previous.digest(p) for p in inputs}
    environment = json.loads(args.environment_manifest.read_text()); runtime = args.runtime.resolve()
    previous.verify_environment(environment, runtime)
    plan = v43.conditions(collected)
    plan.update(v43.conditions(context))
    plan.update({c: rows for c, rows in v30.conditions(reference).items() if c in ('B0', 'R0')})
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
    previous.write_json(args.output_dir/'official-ablation-score.json', dict(
        scope='Validation, 60 three-day rows, v4.3 ablation (no derived context) plus consumed v4.3 and v3.0 references; '
              'pinned official functions; undelivered rows scored as not delivered',
        upstream_commit=previous.UPSTREAM_COMMIT, per_row={c: {str(r): s for r, s in rows.items()} for c, rows in scores.items()},
        summary=summary, analysis=result, sources=sources, official_feedback_allowed_for_repair=False, model_calls=0))
    print(json.dumps(dict(rates={c: {k: v['aggregate']['metrics'][k]['rate']
                                     for k in ('delivery', 'commonsense_micro', 'commonsense_macro', 'hard_macro', 'subset_full_pass')}
                                 for c, v in summary.items()}, analysis=result)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
