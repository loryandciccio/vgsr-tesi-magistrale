"""External offline scoring of the phase B held-out validation test (repair v3.0); never feedback.

Runs in the pinned TravelPlanner evaluator environment (Python 3.10), with network
and DNS blocked. It implements exactly the analysis pre-registered in the frozen manifest
(``analysis`` field, manifest 85d48516...9919):

* **Primary**: R5 vs R4, official full pass of the final delivered export, exact two-sided
  sign test on discordant states, alpha 0.05. A not-completed episode counts as not passing.
* **Secondary**: R4 vs R1, R1 vs R0, R5 vs R0, same test, Holm over the three.
* **Descriptive**:
  - full pass per arm and per stratum (topology; blocking family of S0);
  - operational anytime recovery at b in {2, 4, 6, 8, 10, 12};
  - calls and output tokens; regressions (official rules passed by S0 and failed by the
    final state);
  - operational/official agreement; P0/P1 first-candidate divergence;
  - RQ0 share (R4 or R5 pass, R1 does not), with an exact Clopper-Pearson 95% interval.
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
import evaluate_cohort_v43_validation as v43
import evaluate_travelplanner_subset as previous

RECEIPT_STATUS = 'PHASE_B_VALIDATION_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING'
MANIFEST_SHA256 = '85d485162579c6ecf2b72abbe55d06c82f7ad66e5c7451b1c3e624aed5bf9919'
ARMS = ('R0', 'R1', 'R4', 'R5')
PRIMARY = ('R5', 'R4')
SECONDARY = (('R4', 'R1'), ('R1', 'R0'), ('R5', 'R0'))
BUDGETS = (2, 4, 6, 8, 10, 12)


def state_key(e):
    return f"{e['condition']}|{e['row']}"


def binom_cdf(k, n, p):
    return sum(comb(n, i)*p**i*(1-p)**(n-i) for i in range(k+1))


def clopper_pearson(k, n, alpha=0.05):
    """Exact two-sided interval by bisection on the binomial tails."""
    def bisect(go_up):
        lo, hi = 0.0, 1.0
        for _ in range(200):
            mid = (lo+hi)/2
            lo, hi = (mid, hi) if go_up(mid) else (lo, mid)
        return (lo+hi)/2
    lower = 0.0 if k == 0 else bisect(lambda p: 1-binom_cdf(k-1, n, p) < alpha/2)
    upper = 1.0 if k == n else bisect(lambda p: binom_cdf(k, n, p) > alpha/2)
    return lower, upper


def rules(score):
    out = {}
    for family in ('commonsense', 'hard'):
        for name, v in (score.get(family) or {}).items():
            if v.get('status') in ('pass', 'fail'):
                out[f'{family}:{name}'] = v['status'] == 'pass'
    return out


def analyse(collected, final_scores, initial_scores, families=None):
    episodes = {(state_key(e), e['arm']): e for e in collected['episodes']}
    states = sorted({s for s, _ in episodes})
    full = {arm: {s: bool(final_scores[(s, arm)]['full_pass']) for s in states} for arm in ARMS}

    def contrast(a, b):
        w, l, p = v43.sign_test([full[a][s] for s in states], [full[b][s] for s in states])
        return dict(wins=w, losses=l, p=p, states=len(states))
    primary = dict(contrast(*PRIMARY), comparison='R5 vs R4')
    primary['significant_0.05'] = primary['p'] < 0.05
    secondary = {f'{a} vs {b}': contrast(a, b) for a, b in SECONDARY}
    for h, p in v43.holm({h: v['p'] for h, v in secondary.items()}).items():
        secondary[h]['p_holm'] = p; secondary[h]['significant_holm_0.05'] = p < 0.05

    strata = {}
    for s in states:
        condition = s.split('|')[0]
        g = strata.setdefault(condition, dict(states=0, initial_full_pass=0, **{a: 0 for a in ARMS}))
        g['states'] += 1; g['initial_full_pass'] += bool(initial_scores[s]['full_pass'])
        for a in ARMS:
            g[a] += full[a][s]
    by_family = {}
    for s in states:
        for fam in (families or {}).get(s, ()):
            g = by_family.setdefault(fam, dict(states=0, **{a: 0 for a in ARMS}))
            g['states'] += 1
            for a in ARMS:
                g[a] += full[a][s]
    strata_contrast = {c: v43.sign_test([full['R5'][s] for s in states if s.startswith(c+'|')],
                                        [full['R4'][s] for s in states if s.startswith(c+'|')]) for c in strata}

    anytime = {a: {b: 0 for b in BUDGETS} for a in ARMS}
    calls, tokens, to_recovery, agreement, regressions, completed = ({a: 0 for a in ARMS} for _ in range(6))
    for (s, a), e in episodes.items():
        m = e.get('metrics') or {}
        calls[a] += m.get('calls') or 0; tokens[a] += m.get('output_tokens') or 0
        completed[a] += e['status'] == 'completed'
        r = e.get('recovered_at')
        for b in BUDGETS:
            anytime[a][b] += r is not None and r <= b
        agreement[a] += (e.get('outcome') == 'RECOVERED') == full[a][s]
        before, after = rules(initial_scores[s]), rules(final_scores[(s, a)])
        regressions[a] += sum(1 for k, ok in before.items() if ok and after.get(k) is False)
    for a in ARMS:
        rec = sorted(e['recovered_at'] for (s, x), e in episodes.items() if x == a and e.get('recovered_at') is not None)
        to_recovery[a] = dict(n=len(rec), median=(rec[len(rec)//2] if len(rec) % 2 else (rec[len(rec)//2-1]+rec[len(rec)//2])/2) if rec else None)

    first = {}
    for s in states:
        c4, c5 = (episodes[(s, a)].get('initial_first_candidate') for a in ('R4', 'R5'))
        first[s] = bool(c4 and c5 and c4['targets'] != c5['targets'])
    rq0 = sum((full['R4'][s] or full['R5'][s]) and not full['R1'][s] for s in states)
    lo, hi = clopper_pearson(rq0, len(states))
    return dict(
        states=len(states), initial_full_pass=sum(bool(initial_scores[s]['full_pass']) for s in states),
        full_pass={a: sum(full[a].values()) for a in ARMS}, completed=completed,
        primary=primary, secondary=secondary,
        descriptive=dict(strata=strata, blocking_family=by_family, strata_R5_vs_R4={c: dict(zip(('wins', 'losses', 'p'), v)) for c, v in strata_contrast.items()},
                         anytime_operational=anytime, calls=calls, output_tokens=tokens, calls_to_recovery=to_recovery,
                         regressions_rules=regressions, operational_official_agreement=agreement,
                         first_candidate_P0_P1_differs=sum(first.values()),
                         rq0=dict(states=rq0, share=rq0/len(states), exact_95=[lo, hi],
                                  definition='R4 or R5 full pass and R1 not')),
        test='primary: exact two-sided sign test, alpha 0.05; secondary: Holm over three')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--population', type=Path, required=True, help='operational population_v21.json (blocking families)')
    for name in ('--collection', '--receipt', '--runtime', '--environment-manifest', '--output-dir'):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args(argv)
    receipt = json.loads(args.receipt.read_text())
    if (receipt.get('status') != RECEIPT_STATUS or receipt.get('official_feedback_allowed_for_repair') is not False
            or receipt.get('split') != 'validation' or receipt.get('collection_file_sha256') != previous.digest(args.collection)):
        raise ValueError('collection_receipt_mismatch')
    collected = json.loads(args.collection.read_text())
    if collected.get('manifest_sha256') != MANIFEST_SHA256:
        raise ValueError('collection_manifest_mismatch')
    dataset = Path(__file__).resolve().parents[1]/'data/travelplanner/validation.csv'
    if previous.digest(dataset) != v30.VALIDATION_SHA256:
        raise ValueError('dataset_integrity')
    sources = {str(p.resolve()): previous.digest(p) for p in (args.collection, args.receipt, dataset, args.population)}
    population = json.loads(args.population.read_text())['validation']
    families = {f"{c}|{st['row']}": st['blocking'] for c, v in population.items() for st in v['failed_states']}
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
    analysis = analyse(collected, final_scores, initial_scores, families)
    previous.write_json(args.output_dir/'official-validation-score.json', dict(
        scope='Phase B held-out validation test; final exports per arm and initial S0 exports; pinned official functions',
        upstream_commit=previous.UPSTREAM_COMMIT, manifest_sha256=MANIFEST_SHA256,
        final={f'{s}|{arm}': v for (s, arm), v in final_scores.items()}, initial=initial_scores,
        analysis=analysis, sources=sources, official_feedback_allowed_for_repair=False, model_calls=0))
    print(json.dumps(dict((k, analysis[k]) for k in ('states', 'initial_full_pass', 'full_pass', 'primary', 'secondary'))))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
