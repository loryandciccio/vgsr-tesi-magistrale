"""Offline tables for the thesis from the saved runs (no network, no model call, no evaluator).

A1  repair: plans saved as a function of the calls spent, global vs selective, TravelPlanner and Trip
A3  Trip v1.3 + v1.4 pooled (120 records): Wilson intervals and paired sign tests
A6  cost of the structure: calls per query/episode and per valid plan, both benchmarks
A7  verifier reliability, TravelPlanner part (local verifier vs official evaluator, from the saved metrics)

Only aggregate counts are written to stdout as JSON; no record text or identifier.

    python3 -I -B scripts/analyze_thesis_tables.py \
        [--tp results/rq0/final_test] [--trip trip/results]
"""
import argparse
import json
import math
from collections import defaultdict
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
TP_ARMS = ('R1', 'R2', 'R4', 'R5', 'global')
TRIP_ARMS = ('global', 'R4-P0', 'R5-P1')
GRID = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48)
TP_EVAL = ROOT / 'docs/reports/qwen308_official_evaluation_20261120.metrics.json'
GLM_EVAL = ROOT / 'docs/reports/glm308_official_evaluation_20261121.metrics.json'


# ---------- statistics ----------

def wilson(k, n, z=1.959964):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 3), round(c + h, 3)]


def sign_test(a_only, b_only):
    n = a_only + b_only
    if n == 0:
        return 1.0
    k = min(a_only, b_only)
    p = 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return float('%.3g' % min(1.0, p))


def paired(xs, ys):
    both = sum(1 for x, y in zip(xs, ys) if x and y)
    xo = sum(1 for x, y in zip(xs, ys) if x and not y)
    yo = sum(1 for x, y in zip(xs, ys) if y and not x)
    none = len(xs) - both - xo - yo
    return dict(both=both, only_first=xo, only_second=yo, neither=none, p=sign_test(xo, yo))


def curve(calls_to_success):
    """calls_to_success: list with the calls spent when the plan became valid (None = never)."""
    ok = [c for c in calls_to_success if c is not None]
    return {str(g): sum(1 for c in ok if c <= g) for g in GRID}


# ---------- TravelPlanner ----------

def tp_queries(base):
    for sha in TP_BLOCKS:
        a = json.loads((base / f'{sha}-supervision/offline-analysis/operational-analysis.json').read_text())
        yield from a['queries']


def tp(base):
    qs = list(tp_queries(base))
    a1 = {}
    for cond in ('D-chain', 'D-auto'):
        rows = defaultdict(list)
        spent = defaultdict(int)
        eligible = 0
        for q in qs:
            x = q['conditions'][cond]
            if x['outcome'] != 'FAIL':
                continue
            eligible += 1
            for arm in TP_ARMS:
                r = x['arms'].get(arm) or {}
                fr = r.get('first_recovery')
                rows[arm].append(fr['calls'] if (r.get('recovered') and fr) else None)
                spent[arm] += (r.get('cost') or {}).get('calls') or 0
        a1[cond] = {arm: dict(eligible=eligible, saved=sum(c is not None for c in rows[arm]),
                              calls_total=spent[arm],
                              calls_per_saved=(round(spent[arm] / max(1, sum(c is not None for c in rows[arm])), 1)),
                              median_calls_to_success=_median([c for c in rows[arm] if c is not None]),
                              saved_within_calls=curve(rows[arm]))
                    for arm in TP_ARMS}

    # A6: cost per query (all 308), construction and end-to-end with the arm
    def c(d, k):
        return (d or {}).get(k) or 0
    a6 = {}
    n = len(qs)
    b0 = [q['conditions']['B0']['cost'] for q in qs]
    a6['B0'] = dict(queries=n, calls=sum(c(x, 'calls') for x in b0),
                    http_seconds=round(sum(c(x, 'http_seconds') for x in b0)),
                    output_reserved=sum(c(x, 'output_reserved') for x in b0))
    for cond in ('D-chain', 'D-auto'):
        cons = [q['conditions'][cond]['cost'] for q in qs]
        a6[cond] = dict(queries=n, calls=sum(c(x, 'calls') for x in cons),
                        http_seconds=round(sum(c(x, 'http_seconds') for x in cons)),
                        output_reserved=sum(c(x, 'output_reserved') for x in cons))
        for arm in TP_ARMS:
            tot = dict(calls=0, http_seconds=0.0, output_reserved=0)
            for q in qs:
                x = q['conditions'][cond]
                r = x['arms'].get(arm) or {}
                src = r.get('end_to_end_cost') if (x['outcome'] == 'FAIL' and r.get('end_to_end_cost')) else x['cost']
                for k in tot:
                    tot[k] += c(src, k)
            tot['http_seconds'] = round(tot['http_seconds'])
            a6[f'{cond}+{arm}'] = dict(queries=n, **tot)
    return dict(queries=n, a1_repair_curves=a1, a6_cost=a6)


def _median(v):
    if not v:
        return None
    v = sorted(v)
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def tp_verifier():
    out = {}
    for name, path in (('qwen', TP_EVAL), ('glm', GLM_EVAL)):
        m = json.loads(path.read_text())
        rows = {}
        for exp, v in m['local_vs_official'].items():
            if not isinstance(v, dict) or 'agreement' not in v:
                continue
            row = dict(agreement=round(v['agreement'], 4))
            dis = v.get('disagreements')
            if dis is not None:
                row['local_fail_official_pass'] = sum(1 for d in dis if d.get('local') == 'FAIL' and d.get('official_final'))
                row['local_pass_official_fail'] = sum(1 for d in dis if d.get('local') != 'FAIL' and not d.get('official_final'))
            else:
                row['disagreements'] = len(v.get('disagreement_positions') or [])
            rows[exp] = row
        out[name] = rows
        if name == 'glm':
            fp = m.get('false_positive')
            out['glm_false_positive_count'] = 1 if isinstance(fp, dict) else len(fp or [])
            out['glm_false_positive_rule'] = fp.get('failed_rule') if isinstance(fp, dict) else None
    return out


# ---------- Trip ----------

def ok(state):
    if not state:
        return False
    k = state.get('kernel') or {}
    rt = state.get('export_roundtrip')
    return bool(k.get('kernel_pass')) and (rt is None or bool(rt.get('ok')))


def trip_load(base):
    runs = {}
    for run, name in TRIP_RUNS.items():
        path = base / name / 'out' / 'campaigns.json'
        if path.exists():
            runs[run] = json.loads(path.read_text())
    return runs


def trip_episodes(camp):
    """yield (variant, cond, episode, condition-dict) in file order."""
    for key in sorted(camp):
        variant = key.split('/')[0]
        for e in camp[key]['episodes']:
            for cond, x in sorted(e['conditions'].items()):
                yield variant, cond, e, x


def arm_final_ok(cond, x, arm):
    """Final validity with this arm; None when the arm does not apply (R4/R5 on direct).

    When S0 is already valid, the repair does not run (Global is often absent from the record) and the
    final state is S0.
    """
    if cond == 'direct' and arm != 'global':
        return None
    s0 = x.get('construction') or {}
    if ok(s0):
        return True
    r = (x.get('repair') or {}).get(arm)
    if r is None:
        return None
    return ok(r)


def trip(runs):
    a1 = {}
    a6 = {}
    for run, camp in runs.items():
        rows = defaultdict(lambda: defaultdict(list))
        spent = defaultdict(lambda: defaultdict(int))
        cost = defaultdict(lambda: dict(episodes=0, valid_s0=0, calls_extraction=0, calls_construction=0,
                                        units_in=0, units_out=0, **{f'calls_{a}': 0 for a in TRIP_ARMS},
                                        **{f'valid_{a}': 0 for a in TRIP_ARMS}))
        for variant, cond, e, x in trip_episodes(camp):
            g = f'{variant}/{cond}'
            s0 = x.get('construction') or {}
            cc = s0.get('cost') or {}
            sc = e.get('shared_cost') or {}
            t = cost[g]
            t['episodes'] += 1
            t['valid_s0'] += ok(s0)
            t['calls_extraction'] += sc.get('calls') or 0
            t['calls_construction'] += cc.get('calls') or 0
            t['units_in'] += (cc.get('units_in') or 0) + (sc.get('units_in') or 0)
            t['units_out'] += (cc.get('units_out') or 0) + (sc.get('units_out') or 0)
            for arm in TRIP_ARMS:
                r = (x.get('repair') or {}).get(arm) or {}
                calls = (r.get('cost') or {}).get('calls') or 0
                t[f'calls_{arm}'] += calls
                fin = arm_final_ok(cond, x, arm)
                t[f'valid_{arm}'] += bool(fin)
                if ok(s0) or fin is None:
                    continue
                rows[g][arm].append(calls if ok(r) else None)
                spent[g][arm] += calls
        a1[run] = {g: {arm: dict(to_repair=len(v), saved=sum(c is not None for c in v), calls_total=spent[g][arm],
                                 calls_per_saved=(round(spent[g][arm] / sum(c is not None for c in v), 1)
                                                  if any(c is not None for c in v) else None),
                                 median_calls_to_success=_median([c for c in v if c is not None]),
                                 saved_within_calls=curve(v))
                       for arm, v in sorted(arms.items())}
                   for g, arms in sorted(rows.items())}
        a6[run] = {g: v for g, v in sorted(cost.items())}
    return a1, a6


def trip_pooled(runs):
    pooled = [runs[r] for r in ('v1.3', 'v1.4') if r in runs]
    states = defaultdict(list)   # (variant/cond, state) -> list of bool, aligned by episode order
    for camp in pooled:
        for variant, cond, e, x in trip_episodes(camp):
            g = f'{variant}/{cond}'
            states[(g, 'S0')].append(ok(x.get('construction')))
            for arm in TRIP_ARMS:
                fin = arm_final_ok(cond, x, arm)
                if fin is not None:
                    states[(g, arm)].append(fin)
    rates = {}
    for (g, s), v in sorted(states.items()):
        rates.setdefault(g, {})[s] = dict(valid=sum(v), n=len(v), wilson95=wilson(sum(v), len(v)))
    pairs = {
        'B0 (main/direct S0) vs main/guards S0': (('main/direct', 'S0'), ('main/guards', 'S0')),
        'B0 vs main/guards Global': (('main/direct', 'S0'), ('main/guards', 'global')),
        'B0 Global vs main/guards Global': (('main/direct', 'global'), ('main/guards', 'global')),
        'main/guards Global vs R4-P0': (('main/guards', 'global'), ('main/guards', 'R4-P0')),
        'main/guards Global vs R5-P1': (('main/guards', 'global'), ('main/guards', 'R5-P1')),
        'A_greedy/guards Global vs R4-P0': (('A_greedy/guards', 'global'), ('A_greedy/guards', 'R4-P0')),
        'A_greedy/guards Global vs R5-P1': (('A_greedy/guards', 'global'), ('A_greedy/guards', 'R5-P1')),
        'A_greedy/chain Global vs R4-P0': (('A_greedy/chain', 'global'), ('A_greedy/chain', 'R4-P0')),
        'A_greedy/chain Global vs R5-P1': (('A_greedy/chain', 'global'), ('A_greedy/chain', 'R5-P1')),
        'main/guards vs main/chain S0': (('main/guards', 'S0'), ('main/chain', 'S0')),
        'main/guards S0 vs S_search/guards S0': (('main/guards', 'S0'), ('S_search/guards', 'S0')),
    }
    tests = {}
    for name, (a, b) in pairs.items():
        xs, ys = states.get(a, []), states.get(b, [])
        if len(xs) == len(ys) and xs:
            tests[name] = paired(xs, ys)
    return dict(runs=['v1.3', 'v1.4'], rates=rates, paired_sign_tests=tests)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tp', type=Path, default=ROOT / 'results/rq0/final_test')
    ap.add_argument('--trip', type=Path, default=ROOT / 'trip/results')
    args = ap.parse_args()
    runs = trip_load(args.trip)
    trip_a1, trip_a6 = trip(runs)
    print(json.dumps(dict(
        note=('offline, from saved runs only; TravelPlanner success is the operational verifier, Trip success is '
              'kernel_pass with a valid export round trip; Trip units are server fields, not verified tokens'),
        grid_calls=list(GRID),
        travelplanner=tp(args.tp),
        travelplanner_verifier=tp_verifier(),
        trip_a1_repair_curves=trip_a1,
        trip_a6_cost=trip_a6,
        trip_a3_pooled=trip_pooled(runs)), indent=1, sort_keys=True))


if __name__ == '__main__':
    main()
