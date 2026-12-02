"""Offline analysis of the NATURAL PLAN Trip v1.1 live run (no network, no model call).

Reads only ``<run>/out/`` and the test split; writes JSON to stdout. Per variant and arm:
delivered success, kernel_pass, certificates, calls, search outcomes, backtracks, repeats
served by reuse, records solved in construction vs rescued by repair, and (secondary)
the official NATURAL PLAN exact match on the exported texts, cross-checked with
``parity/natural_plan_check.py:official_score``. Run only after every episode has ended.

    python3 -I -B experiments/analyze_np_trip_live_v1_1.py [../results/kernel_v1_live_np_trip_v1_1]

Used for docs/kernel_v1_live_np_trip_v1_1_20261124.md.
"""
from collections import Counter, defaultdict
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

R = Path(sys.argv[1]) if len(sys.argv) > 1 else WT / 'results/kernel_v1_live_np_trip_v1_1'
OUT = R / 'out'
camp = json.loads((OUT / 'campaigns.json').read_text())
certs = json.loads((OUT / 'certificates.json').read_text())
report = json.loads((OUT / 'report.json').read_text())
test = json.loads((WT / 'results/kernel_v1_live_np_trip/test.json').read_text())

res = dict(report=report)
ARMS = ['global', 'R4-P0', 'R5-P1']

# per variant: construction, search, calls
var = {}
episodes = {}
for key, c in sorted(camp.items()):
    v = key.split('/')[0]
    eps = c['episodes']
    d = dict(n=len(eps), extraction_failed=sum(bool(e.get('extraction_failed')) for e in eps))
    outc, sm = Counter(), Counter()
    shared = constr = 0
    arm_calls = Counter()
    arm_repeats = Counter()
    constr_pass = 0
    forced = 0
    for e in eps:
        episodes[(v, e['id'])] = e
        shared += (e.get('shared_cost') or {}).get('calls', 0)
        g = (e.get('conditions') or {}).get('guards')
        if not g:
            continue
        con = g['construction']
        constr += (con.get('cost') or {}).get('calls', 0)
        constr_pass += bool((con.get('kernel') or {}).get('kernel_pass'))
        s = con.get('search') or {}
        outc[s.get('outcome')] += 1
        for k in ('backtracks', 'steps', 'calls', 'forced', 'repeats_served', 'reused'):
            if isinstance(s.get(k), (int, float)):
                sm[k] += s[k]
        sm['node_errors'] += len(con.get('node_errors') or [])
        for ne in con.get('node_errors') or []:
            for err in ne.get('errors', []):
                sm['err:' + err.split(':', 1)[-1].strip()] += 1
        for a, r in (g.get('repair') or {}).items():
            arm_calls[a] += r.get('wallet_calls', (r.get('cost') or {}).get('calls', 0)) or 0
            arm_repeats[a] += r.get('repeats_served', 0) or 0
    d.update(shared_calls=shared, construction_calls=constr, construction_kernel_pass=constr_pass,
             search_outcomes=dict(outc), search_sums=dict(sm), arm_calls=dict(arm_calls),
             arm_repeats_served=dict(arm_repeats),
             total_calls=shared + constr + sum(arm_calls.values()),
             summary=c.get('summary'))
    var[v] = d
res['variants'] = var

# per variant x arm
tab = defaultdict(lambda: Counter())
em_rows = []
for row in certs:
    v, a, ep = row['variant'], row['arm'], row['episode']
    t = tab[(v, a)]
    t['n'] += 1
    t['success'] += row['success']
    t['kernel_pass'] += row['kernel_pass']
    t['certified'] += row['certified']
    t['delivered'] += row['delivered'] is True
    t['src:' + row['source']] += 1
    t['calls'] += row['calls'] or 0
    e = episodes[(v, ep)]
    g = (e.get('conditions') or {}).get('guards') or {}
    constr_ok = bool(((g.get('construction') or {}).get('kernel') or {}).get('kernel_pass'))
    if row['kernel_pass']:
        t['pass_from_construction' if constr_ok else 'pass_rescued_by_repair'] += 1
    # exported text of the final state
    if row['source'] == 'repair':
        text = g['repair'][a].get('export')
    elif row['source'] == 'initial':
        text = g['construction'].get('export')
    else:
        text = None
    rec = test[ep]
    em = bool(text) and exact_match(rec, text)
    em2 = bool(text) and official_score(rec['cities'], rec['durations'], evaluator_view(text)) == 1
    assert em == em2, (v, a, ep)
    t['exact_match'] += em
    t['em_and_kernel_pass'] += em and row['kernel_pass']
    t['kernel_pass_not_em'] += row['kernel_pass'] and not em
    t['em_not_kernel_pass'] += em and not row['kernel_pass']
    em_rows.append(dict(variant=v, arm=a, episode=ep, num_cities=rec['num_cities'], kernel_pass=row['kernel_pass'],
                        exact_match=em, source=row['source'], calls=row['calls']))
res['arms'] = {f'{v}/{a}': dict(t) for (v, a), t in sorted(tab.items())}

# by number of cities
bync = defaultdict(Counter)
for r in em_rows:
    k = f"{r['variant']}/{r['arm']}/{r['num_cities']}"
    bync[k]['n'] += 1
    bync[k]['kernel_pass'] += r['kernel_pass']
    bync[k]['exact_match'] += r['exact_match']
res['by_num_cities'] = {k: dict(v) for k, v in sorted(bync.items())}
res['rows'] = em_rows
json.dump(res, sys.stdout, indent=1, default=str)
