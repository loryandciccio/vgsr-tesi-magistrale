"""Offline analysis of the NATURAL PLAN Trip v1.3 live run (no network, no model call).

Copy of analyze_np_trip_live_v1_1.py adapted to v1.3: benchmark natural_plan_trip_live_fresh (60 test
records), three conditions (direct, guards, chain), the paired comparisons of ``metrics.paired``.
Reads only ``<run>/out/`` and the fresh test split; writes JSON to stdout. Run only after every
episode has ended. The official exact match is computed after the run on the exports; it is never
used as repair feedback.

    python3 -I -B experiments/analyze_np_trip_live_v1_3.py [../results/kernel_v1_live_np_trip_v1_3]

Delivered success (primary): kernel_pass of the final state AND export_roundtrip.ok (``delivered``).
Paired tests: exact two-sided sign test on the discordant episodes.
"""
from collections import Counter, defaultdict
from math import comb
import json
from pathlib import Path
import sys

GEN = Path(__file__).resolve().parents[1]
WT = GEN.parent
sys.path.insert(0, str(GEN))
sys.path.insert(0, str(GEN / 'experiments'))
sys.path.insert(0, str(GEN / 'parity'))

from formats.natural_plan import evaluator_view  # noqa: E402
from natural_plan_trip_live_split import exact_match  # noqa: E402
from natural_plan_check import official_score  # noqa: E402

R = Path(sys.argv[1]) if len(sys.argv) > 1 else WT / 'results/kernel_v1_live_np_trip_v1_3'
OUT = R / 'out'
BENCH = 'natural_plan_trip_live_fresh'
camp = json.loads((OUT / 'campaigns.json').read_text())
certs = json.loads((OUT / 'certificates.json').read_text())
report = json.loads((OUT / 'report.json').read_text())
test = json.loads((WT / 'results/kernel_v1_live_np_trip_fresh/test.json').read_text())

res = dict(report=report)
episodes = {}
for key, c in camp.items():
    v = key.split('/')[0]
    for e in c['episodes']:
        episodes[(v, e['id'])] = e
res['summaries'] = {key.split('/')[0]: c.get('summary') for key, c in sorted(camp.items())}


def sign_test(b, c):
    """Exact two-sided sign test: b = only first succeeds, c = only second succeeds."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, p)


def text_of(row):
    e = episodes.get((row['variant'], row['episode']))
    cond = ((e or {}).get('conditions') or {}).get(row['condition']) or {}
    if row['source'] == 'repair':
        return ((cond.get('repair') or {}).get(row['arm']) or {}).get('export')
    if row['source'] == 'initial':
        return (cond.get('construction') or {}).get('export')
    return None


# per variant x condition x arm
tab = defaultdict(Counter)
cell = {}
for row in certs:
    v, cnd, a, ep = row['variant'], row['condition'], row['arm'], row['episode']
    t = tab[(v, cnd, a)]
    t['n'] += 1
    ds = bool(row['kernel_pass']) and row['delivered'] is True
    t['delivered_success'] += ds
    t['success_field'] += bool(row['success'])
    t['kernel_pass'] += bool(row['kernel_pass'])
    t['certified'] += bool(row['certified'])
    t['delivered_true'] += row['delivered'] is True
    t['delivered_false'] += row['delivered'] is False
    t['src:' + str(row['source'])] += 1
    t['state:' + str(row['state'])] += 1
    t['calls'] += row['calls'] or 0
    e = episodes.get((v, ep)) or {}
    cond = (e.get('conditions') or {}).get(cnd) or {}
    rep = (cond.get('repair') or {}).get(a) or {}
    if rep.get('status'):
        t['status:' + rep['status']] += 1
    constr_ok = bool(((cond.get('construction') or {}).get('kernel') or {}).get('kernel_pass'))
    if row['kernel_pass']:
        t['pass_from_construction' if constr_ok else 'pass_rescued_by_repair'] += 1
    text = text_of(row)
    rec = test[ep]
    em = bool(text) and exact_match(rec, text)
    em2 = bool(text) and official_score(rec['cities'], rec['durations'], evaluator_view(text)) == 1
    assert em == em2, (v, cnd, a, ep)
    t['exact_match'] += em
    t['kernel_pass_not_em'] += bool(row['kernel_pass']) and not em
    t['em_not_kernel_pass'] += em and not row['kernel_pass']
    cell[(v, cnd, a, ep)] = dict(ds=ds, em=em, kp=bool(row['kernel_pass']), nc=rec['num_cities'])
res['arms'] = {f'{v}/{c}/{a}': dict(t) for (v, c, a), t in sorted(tab.items())}

# S0 (construction) per variant x condition
s0 = defaultdict(Counter)
s0cell = {}
for (v, ep), e in episodes.items():
    for cnd, cond in (e.get('conditions') or {}).items():
        con = cond.get('construction') or {}
        kp = bool((con.get('kernel') or {}).get('kernel_pass'))
        ok = bool((con.get('export_roundtrip') or {}).get('ok'))
        text = con.get('export')
        rec = test[ep]
        em = bool(text) and exact_match(rec, text)
        t = s0[(v, cnd)]
        t['n'] += 1
        t['delivered_success'] += kp and ok
        t['kernel_pass'] += kp
        t['exact_match'] += em
        t['calls'] += (con.get('cost') or {}).get('calls', 0)
        t['node_errors'] += len(con.get('node_errors') or [])
        so = (con.get('search') or {}).get('outcome')
        if so:
            t['search:' + so] += 1
        s0cell[(v, cnd, ep)] = dict(ds=kp and ok, em=em)
    t = s0[(v, 'extraction')]
    t['failed'] += bool(e.get('extraction_failed'))
res['s0'] = {f'{v}/{c}': dict(t) for (v, c), t in sorted(s0.items())}


def paired(xs, ys, key):
    common = sorted(set(xs) & set(ys))
    a = sum(xs[i][key] and ys[i][key] for i in common)
    b = sum(xs[i][key] and not ys[i][key] for i in common)
    c = sum(ys[i][key] and not xs[i][key] for i in common)
    d = len(common) - a - b - c
    return dict(n=len(common), both=a, only_first=b, only_second=c, neither=d, p_sign=sign_test(b, c))


pairs = {}
ARMS = ['global', 'R4-P0', 'R5-P1']
b0 = {ep: s0cell[('main', 'direct', ep)] for (v, c, ep) in s0cell if v == 'main' and c == 'direct'}
for key in ('ds', 'em'):
    for cnd in ('guards', 'chain'):
        other = {ep: s0cell[('main', cnd, ep)] for (v, c, ep) in s0cell if v == 'main' and c == cnd}
        pairs[f'{key}: B0(main/direct S0) vs main/{cnd} S0'] = paired(b0, other, key)
        for a in ARMS:
            fin = {ep: cell[('main', cnd, a, ep)] for (v, c, aa, ep) in cell if v == 'main' and c == cnd and aa == a}
            pairs[f'{key}: B0(main/direct S0) vs main/{cnd}/{a} final'] = paired(b0, fin, key)
    for v in ('main', 'A_greedy', 'S_search'):
        g = {ep: s0cell[(v, 'guards', ep)] for (vv, c, ep) in s0cell if vv == v and c == 'guards'}
        ch = {ep: s0cell[(v, 'chain', ep)] for (vv, c, ep) in s0cell if vv == v and c == 'chain'}
        pairs[f'{key}: {v} chain S0 vs guards S0'] = paired(ch, g, key)
        for a in ARMS:
            g = {ep: cell[(v, 'guards', a, ep)] for (vv, c, aa, ep) in cell if vv == v and c == 'guards' and aa == a}
            ch = {ep: cell[(v, 'chain', a, ep)] for (vv, c, aa, ep) in cell if vv == v and c == 'chain' and aa == a}
            pairs[f'{key}: {v}/{a} chain vs guards'] = paired(ch, g, key)
res['paired'] = pairs

# by number of cities (delivered success / exact match)
bync = defaultdict(Counter)
for (v, cnd, a, ep), x in cell.items():
    k = f'{v}/{cnd}/{a}/{x["nc"]}'
    bync[k]['n'] += 1
    bync[k]['delivered_success'] += x['ds']
    bync[k]['exact_match'] += x['em']
res['by_num_cities'] = {k: dict(v) for k, v in sorted(bync.items())}
res['num_cities'] = dict(Counter(r['num_cities'] for r in test.values()))

# failed / not delivered episodes with reasons (final state)
fails = []
for row in certs:
    if row['source'] == 'not_attempted':
        continue
    ds = bool(row['kernel_pass']) and row['delivered'] is True
    if ds:
        continue
    e = episodes.get((row['variant'], row['episode'])) or {}
    cond = (e.get('conditions') or {}).get(row['condition']) or {}
    rep = (cond.get('repair') or {}).get(row['arm']) or {}
    src = rep if row['source'] == 'repair' and 'kernel' in rep else (cond.get('construction') or {})
    k = src.get('kernel') or {}
    fails.append(dict(variant=row['variant'], condition=row['condition'], arm=row['arm'], episode=row['episode'],
                      state=row['state'], source=row['source'], status=rep.get('status'), delivered=row['delivered'],
                      fails=k.get('fails'), unknown=k.get('unknown'), blocking=row['blocking'],
                      roundtrip=(src.get('export_roundtrip') or {}).get('differing')))
res['not_successful'] = fails
json.dump(res, sys.stdout, indent=1, default=str)
