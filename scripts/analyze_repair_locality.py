"""Offline analysis: how local are the errors that selective repair has to fix?

Compares the saved TravelPlanner Qwen 308 runs (phase I) with the saved NATURAL PLAN Trip
kernel runs v1.1, v1.3 and v1.4 (phase II). No network and no model call. Reads only local
files that already exist and writes JSON to stdout.

For each episode that needs repair (the S0 plan is not valid) and for each selective arm
(TravelPlanner R4 / R5, Trip R4-P0 / R5-P1):

- ``first_fraction``: the share of the plan that the first selective round invalidates
  (regenerated nodes over all plan nodes for TravelPlanner; invalidated cells over all plan
  cells, 6 per stop, for Trip);
- ``mean_fraction``: the same share, averaged over every round of the arm;
- ``decision_fraction`` (Trip only): LLM decisions re-asked in the first round over the stops;
- ``suffix_fraction`` (Trip only): share of the stops from the first failing stop to the end;
- whether the selective arm and the global arm end with a valid plan.

    python3 -I -B scripts/analyze_repair_locality.py \
        [--tp results/rq0/final_test] [--trip trip/results]
"""
import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parents[1]
TP_BLOCKS = (
    '6cad1012b50b0b97ef5bbe19eee5a6c880f4440973711180fc20f248293627db',
    '7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b',
    'd1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e',
)
TP_CONDITIONS = ('D-chain', 'D-auto')
TP_SELECTIVE = ('R4', 'R5')
TRIP_RUNS = {
    'v1.1': 'kernel_v1_live_np_trip_v1_1',
    'v1.3': 'kernel_v1_live_np_trip_v1_3',
    'v1.4': 'kernel_v1_live_np_trip_v1_4',
}
TRIP_SELECTIVE = ('R4-P0', 'R5-P1')
CELLS_PER_STOP = 6  # city, stay, start, end, flight, leg (natural_plan_trip SPEC)
BUCKETS = ((0.0, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.01))


def bucket(x):
    for lo, hi in BUCKETS:
        if lo <= x < hi:
            return f'{int(lo * 100)}-{min(100, int(hi * 100))}%'
    return 'n/a'


def summarize(rows):
    """Distribution of the locality shares and success by bucket of the first round."""
    if not rows:
        return dict(n=0)
    out = dict(n=len(rows))
    for key in ('first_fraction', 'mean_fraction', 'decision_fraction', 'suffix_fraction'):
        xs = [r[key] for r in rows if r.get(key) is not None]
        if xs:
            out[key] = dict(mean=round(mean(xs), 3), median=round(median(xs), 3),
                            min=round(min(xs), 3), max=round(max(xs), 3))
    out['selective_valid'] = sum(r['selective_valid'] for r in rows)
    out['global_valid'] = sum(r['global_valid'] for r in rows)
    by = defaultdict(lambda: dict(n=0, selective_valid=0, global_valid=0))
    for r in rows:
        b = by[bucket(r['first_fraction'])]
        b['n'] += 1
        b['selective_valid'] += r['selective_valid']
        b['global_valid'] += r['global_valid']
    out['by_first_fraction'] = dict(sorted(by.items()))
    return out


def tp_rows(base):
    rows = []
    for sha in TP_BLOCKS:
        analysis = json.loads((base / f'{sha}-supervision/offline-analysis/operational-analysis.json').read_text())
        for q in analysis['queries']:
            qdir = base / sha / f"{q['query_index']:04d}"
            for cond in TP_CONDITIONS:
                c = q['conditions'].get(cond)
                if not c or not c.get('arms'):
                    continue
                nodes_dir = qdir / cond / 'construction' / 'B'
                total = sum(1 for p in nodes_dir.glob('*-record.json')) if nodes_dir.is_dir() else 0
                if not total:
                    continue
                glob_ok = bool(c['arms'].get('global', {}).get('recovered'))
                for arm in TP_SELECTIVE:
                    a = c['arms'].get(arm)
                    if not a or not a.get('rounds'):
                        continue
                    sizes = [r['invalidation_size'] for r in a['rounds'] if r.get('invalidation_size') is not None]
                    if not sizes:
                        continue
                    rows.append(dict(benchmark='TravelPlanner', block=sha[:8], query=q['query_index'],
                                     condition=cond, arm=arm, plan_units=total,
                                     first_fraction=sizes[0] / total,
                                     mean_fraction=mean(sizes) / total,
                                     rounds=len(sizes),
                                     selective_valid=bool(a.get('recovered')), global_valid=glob_ok))
    return rows


def tp_round_stats(base):
    """Per selective round: accepted or rejected, and how the FAIL count moved (as for Trip).
    ``regression`` counts rounds where some check went from PASS to FAIL."""
    out = defaultdict(lambda: defaultdict(int))
    for sha in TP_BLOCKS:
        analysis = json.loads((base / f'{sha}-supervision/offline-analysis/operational-analysis.json').read_text())
        for q in analysis['queries']:
            for cond in TP_CONDITIONS:
                c = q['conditions'].get(cond) or {}
                for arm in TP_SELECTIVE:
                    for r in (c.get('arms') or {}).get(arm, {}).get('rounds', []):
                        t = r.get('transitions') or {}
                        s = out[f'{cond}/{arm}']
                        s['rounds'] += 1
                        s['accepted'] += r.get('decision') == 'accepted'
                        s['regression'] += bool(t.get('regressions'))
                        b = (t.get('counts_before') or {}).get('FAIL', 0)
                        a = (t.get('counts_after') or {}).get('FAIL', 0)
                        s['fails_down' if a < b else 'fails_same' if a == b else 'fails_up'] += 1
    return {k: dict(v) for k, v in out.items()}


STOP_RE = re.compile(r':(\d+)$')
VISIT_RE = re.compile(r'Visiting (.+?) for')


def trip_upstream(base):
    """For each successful Trip repair, where its plan first differs from S0 relative to the first
    failing stop of S0 (stop order read from the frozen exports; nothing is re-evaluated). Also
    the per-round FAIL movement of the selective arms."""
    where = defaultdict(lambda: defaultdict(int))
    rounds = defaultdict(lambda: defaultdict(int))
    for run, name in TRIP_RUNS.items():
        path = base / name / 'out' / 'campaigns.json'
        if not path.exists():
            continue
        for key, c in json.loads(path.read_text()).items():
            variant = key.split('/')[0]
            if variant == 'S_search':
                continue
            for e in c['episodes']:
                for cond, x in e['conditions'].items():
                    s0 = x.get('construction') or {}
                    if (s0.get('kernel') or {}).get('kernel_pass') or not x.get('repair'):
                        continue
                    stops = [int(m.group(1)) for f in s0['kernel'].get('fails', []) if (m := STOP_RE.search(f))]
                    if not stops:
                        continue
                    first_fail = min(stops)
                    before = VISIT_RE.findall(s0.get('export') or '')
                    group = 'direct' if cond == 'direct' else 'structured'
                    for arm in ('global',) + TRIP_SELECTIVE:
                        r = x['repair'].get(arm) or {}
                        if not (r.get('kernel') or {}).get('kernel_pass'):
                            continue
                        after = VISIT_RE.findall(r.get('export') or '')
                        diff = next((i + 1 for i, (p, q) in enumerate(zip(before, after)) if p != q), None)
                        if diff is None and len(before) != len(after):
                            diff = min(len(before), len(after)) + 1
                        label = ('unchanged' if diff is None else
                                 'changes_before_first_fail' if diff < first_fail else 'changes_at_or_after')
                        where[f'{group}/{arm}'][label] += 1
                    for arm in TRIP_SELECTIVE:
                        for t in (x['repair'].get(arm) or {}).get('trace') or []:
                            if 'before' not in t:
                                continue
                            s = rounds[arm]
                            s['rounds'] += 1
                            s['accepted'] += bool(t.get('accepted'))
                            b, a = t['before'][0], t['after'][0]
                            s['fails_down' if a < b else 'fails_same' if a == b else 'fails_up'] += 1
    return {k: dict(v) for k, v in where.items()}, {k: dict(v) for k, v in rounds.items()}


def trip_rows(base):
    rows = []
    for run, name in TRIP_RUNS.items():
        path = base / name / 'out' / 'campaigns.json'
        if not path.exists():
            continue
        camp = json.loads(path.read_text())
        for key, c in camp.items():
            variant = key.split('/')[0]
            if variant == 'S_search':
                continue
            for e in c['episodes']:
                n = (e.get('requirements') or {}).get('cities')
                if not n:
                    continue
                for cond, x in e['conditions'].items():
                    s0 = x.get('construction') or {}
                    if (s0.get('kernel') or {}).get('kernel_pass'):
                        continue
                    rep = x.get('repair') or {}
                    if not rep:
                        continue
                    stops = [int(m.group(1)) for f in (s0.get('kernel') or {}).get('fails', [])
                             if (m := STOP_RE.search(f))]
                    suffix = (n - min(stops) + 1) / n if stops else None
                    glob_ok = bool((rep.get('global', {}).get('kernel') or {}).get('kernel_pass'))
                    for arm in TRIP_SELECTIVE:
                        a = rep.get(arm)
                        if not a:
                            continue
                        trace = [t for t in a.get('trace') or [] if t.get('invalid') is not None]
                        if not trace:
                            continue
                        fr = [len(t['invalid']) / (CELLS_PER_STOP * n) for t in trace]
                        rows.append(dict(benchmark='Trip', run=run, variant=variant, condition=cond,
                                         episode=e['id'], arm=arm, stops=n, plan_units=CELLS_PER_STOP * n,
                                         first_fraction=fr[0], mean_fraction=mean(fr),
                                         decision_fraction=len(trace[0].get('targets') or []) / n,
                                         suffix_fraction=suffix, rounds=len(trace),
                                         selective_valid=bool((a.get('kernel') or {}).get('kernel_pass')),
                                         global_valid=glob_ok))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tp', type=Path, default=ROOT / 'results/rq0/final_test')
    ap.add_argument('--trip', type=Path, default=ROOT / 'trip/results')
    args = ap.parse_args()
    tp, trip = tp_rows(args.tp), trip_rows(args.trip)
    groups = {}
    for cond in TP_CONDITIONS:
        for arm in TP_SELECTIVE:
            groups[f'TravelPlanner/{cond}/{arm}'] = [r for r in tp if r['condition'] == cond and r['arm'] == arm]
    for run in TRIP_RUNS:
        for variant in ('main', 'A_greedy'):
            for arm in TRIP_SELECTIVE:
                groups[f'Trip/{run}/{variant}/{arm}'] = [
                    r for r in trip if r['run'] == run and r['variant'] == variant and r['arm'] == arm]
    pooled = {
        'TravelPlanner/all': tp,
        'Trip/all': trip,
    }
    # The global arm is shared by R4 and R5 of the same episode: count it once per episode.
    episodes = {}
    for r in tp:
        episodes.setdefault(('TP', r['block'], r['query'], r['condition']), r)
    for r in trip:
        episodes.setdefault(('Trip', r['run'], r['variant'], r['condition'], r['episode']), r)
    per_episode = defaultdict(lambda: dict(episodes=0, global_valid=0))
    for k, r in episodes.items():
        g = per_episode[k[0]]
        g['episodes'] += 1
        g['global_valid'] += r['global_valid']
    where, trip_rounds = trip_upstream(args.trip)
    print(json.dumps(dict(
        note='offline, from saved runs only; plan units = all nodes (TravelPlanner) or all cells (Trip)',
        groups={k: summarize(v) for k, v in groups.items() if v},
        pooled={k: summarize(v) for k, v in pooled.items()},
        global_per_episode=per_episode,
        tp_selective_rounds=tp_round_stats(args.tp),
        trip_selective_rounds=trip_rounds,
        trip_successful_repairs_where=where,
    ), indent=1, default=str))


if __name__ == '__main__':
    main()
