"""Offline categorization of the failures in the saved runs (no network, no model call).

TravelPlanner (Qwen 308, three blocks): a funnel of the best configuration D-chain + R5 (where
each query stops and why) and the failing checks of B0 and of the D-chain S0.
NATURAL PLAN Trip (kernel runs v1.1, v1.3, v1.4): for each variant and condition, the failing
constraint families of S0 and of the final state after Global, the construction stop reason of
main, and everything by number of cities.

Only aggregate counts are written to stdout as JSON; no record text or identifier.

    python3 -I -B scripts/analyze_failure_categories.py \
        [--tp results/rq0/final_test] [--trip trip/results]
"""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TP_BLOCKS = (
    '6cad1012b50b0b97ef5bbe19eee5a6c880f4440973711180fc20f248293627db',
    '7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b',
    'd1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e',
)
TRIP_RUNS = {
    'v1.1': 'kernel_v1_live_np_trip_v1_1',
    'v1.3': 'kernel_v1_live_np_trip_v1_3',
    'v1.4': 'kernel_v1_live_np_trip_v1_4',
}
SUFFIX = re.compile(r':.*$')


def family(check_id):
    """'budget' -> 'budget'; 'present_meals:2' -> 'present_meals'; 'requirement:<hash>' -> 'requirement'."""
    return SUFFIX.sub('', check_id)


def size_bucket(n):
    return '3-5' if n <= 5 else '6-7' if n <= 7 else '8+'


def tp(base):
    funnel = Counter()
    not_delivered = Counter()
    r5_left = Counter()
    r5_left_stop = Counter()
    s0_fail = Counter()
    b0 = Counter()
    b0_fail = Counter()
    b0_unknown = Counter()
    n = 0
    for sha in TP_BLOCKS:
        analysis = json.loads((base / f'{sha}-supervision/offline-analysis/operational-analysis.json').read_text())
        for q in analysis['queries']:
            n += 1
            x = q['conditions']['D-chain']
            if x['outcome'] == 'RECOVERED':
                funnel['valid_at_S0'] += 1
            elif x['outcome'] == 'FAIL':
                for f in {family(f['id']) for f in x['findings'] if f['state'] == 'FAIL'}:
                    s0_fail[f] += 1
                r5 = x['arms'].get('R5') or {}
                if r5.get('recovered'):
                    funnel['repaired_by_R5'] += 1
                else:
                    funnel['R5_not_repaired'] += 1
                    r5_left_stop[r5.get('stop_reason') or 'none'] += 1
                    for f in {family(f['id']) for f in r5.get('findings', []) if f['state'] == 'FAIL'}:
                        r5_left[f] += 1
            else:
                funnel['not_delivered'] += 1
                reason = q.get('prefix_error') or x.get('error') or x.get('status')
                not_delivered[str(reason)] += 1
            y = q['conditions'].get('B0') or {}
            b0[str(y.get('outcome'))] += 1
            if y.get('outcome') != 'RECOVERED':
                for f in {family(f['id']) for f in y.get('findings', []) if f['state'] == 'FAIL'}:
                    b0_fail[f] += 1
                for f in {family(f['id']) for f in y.get('findings', []) if f['state'] == 'UNKNOWN'}:
                    b0_unknown[f] += 1
    return dict(queries=n,
                d_chain_r5_funnel=dict(funnel),
                not_delivered_reasons=dict(not_delivered.most_common()),
                d_chain_s0_failing_checks=dict(s0_fail.most_common()),
                r5_not_repaired_failing_checks=dict(r5_left.most_common()),
                r5_not_repaired_stop_reason=dict(r5_left_stop.most_common()),
                b0_outcome=dict(b0.most_common()),
                b0_failing_checks=dict(b0_fail.most_common()),
                b0_unknown_checks=dict(b0_unknown.most_common()))


def trip_families(state):
    k = state.get('kernel') or {}
    fams = {family(f) for f in k.get('fails', [])}
    if not fams and k.get('unknown'):
        fams = {'UNKNOWN:' + family(u) for u in k['unknown']}
    rt = state.get('export_roundtrip') or {}
    if rt and not rt.get('ok') and k.get('kernel_pass'):
        fams.add('export_roundtrip')
    return fams


def trip(base):
    out = {}
    for run, name in TRIP_RUNS.items():
        path = base / name / 'out' / 'campaigns.json'
        if not path.exists():
            continue
        camp = json.loads(path.read_text())
        groups = defaultdict(lambda: dict(episodes=0, s0_valid=0, s0_fail_families=Counter(),
                                          s0_fail_by_size=Counter(), size=Counter(),
                                          after_global_valid=0, after_global_fail_families=Counter(),
                                          after_global_fail_by_size=Counter(),
                                          search_outcome_on_fail=Counter(), extraction_failed=0))
        for key, c in camp.items():
            variant = key.split('/')[0]
            for e in c['episodes']:
                n = (e.get('requirements') or {}).get('cities') or 0
                for cond, x in e['conditions'].items():
                    g = groups[f'{variant}/{cond}']
                    g['episodes'] += 1
                    g['size'][size_bucket(n)] += 1
                    g['extraction_failed'] += bool(e.get('extraction_failed'))
                    s0 = x.get('construction') or {}
                    if (s0.get('kernel') or {}).get('kernel_pass'):
                        g['s0_valid'] += 1
                        g['after_global_valid'] += 1
                        continue
                    g['s0_fail_by_size'][size_bucket(n)] += 1
                    for f in trip_families(s0):
                        g['s0_fail_families'][f] += 1
                    if s0.get('search'):
                        g['search_outcome_on_fail'][s0['search'].get('outcome')] += 1
                    glob = (x.get('repair') or {}).get('global')
                    if glob is None:
                        continue
                    if (glob.get('kernel') or {}).get('kernel_pass'):
                        g['after_global_valid'] += 1
                    else:
                        g['after_global_fail_by_size'][size_bucket(n)] += 1
                        for f in trip_families(glob):
                            g['after_global_fail_families'][f] += 1
        out[run] = {k: {kk: (dict(vv.most_common()) if isinstance(vv, Counter) else vv) for kk, vv in v.items()}
                    for k, v in sorted(groups.items())}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tp', type=Path, default=ROOT / 'results/rq0/final_test')
    ap.add_argument('--trip', type=Path, default=ROOT / 'trip/results')
    args = ap.parse_args()
    print(json.dumps(dict(
        note=('offline, from saved runs only; TravelPlanner outcomes are the operational verifier, '
              'Trip outcomes the kernel; a failing episode can count in several families'),
        travelplanner=tp(args.tp), trip=trip(args.trip)), indent=1, sort_keys=True))


if __name__ == '__main__':
    main()
