"""Complete offline analysis of the structure for the thesis (no network, no model call, no evaluator run).

Reads only saved artefacts:
- TravelPlanner, Qwen (3 blocks) and GLM (7 parts) on the 308 three-day test queries: the operational analyses, the
  raw per-call response records (tokens, HTTP time) and the saved official evaluation (per-export summary and the
  local-vs-official disagreements, from which the per-query official verdict is rebuilt and checked).
- NATURAL PLAN Trip v1.1, v1.3, v1.4 (Qwen): campaigns.json, the call ledger and the per-call audit records.
- The gplan specs of Trip and of TravelPlanner (public rules), for the static dependency analysis.

Sections of the JSON written to stdout (aggregates only: no record text, no record identifier):
  tp.<model>.exports         validity, delivery and cost per export (calls, tokens, HTTP seconds), per query and
                             per valid plan, with distributions
  tp.<model>.blocks          paired contribution of each block of the structure, with the cost difference
  tp.<model>.by_level        validity and cost by difficulty level (easy / medium / hard)
  trip.<run>.configs         same as exports, for each variant / condition / arm
  trip.blocks                paired contributions on v1.3 + v1.4 (120 records)
  trip.by_size               validity and cost by number of cities (v1.3 + v1.4)
  spec_dependencies          static class of each constraint of the two specs (local, neighbour, aggregate, chained)
  repair_by_failure_class    selective vs global success by the class of the constraints failing at S0

    python3 -I -B scripts/analyze_structure_full.py > docs/reports/structure_full_20261127.metrics.json
"""
import csv
import glob
import json
import math
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / 'trip/generalization'
TRIP_RESULTS = ROOT / 'trip/results'
TEST_CSV = ROOT / 'data/travelplanner/test.csv'

QWEN_BLOCKS = [('results/rq0/final_test/{s}-supervision/offline-analysis/operational-analysis.json',
                'results/rq0/final_test/{s}', s, None) for s in (
    '6cad1012b50b0b97ef5bbe19eee5a6c880f4440973711180fc20f248293627db',
    '7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b',
    'd1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e')]
GLM_PARTS = [('results/rq0/glm308_scoped_resilient_analysis/{s}/operational-analysis.json',
              'results/rq0/glm308_scoped_resilient_v1_seed42/{s}', s, limit) for s, limit in (
    ('4811ea151af632347eae930046723bed03c393f72eae2de91c62001f9c5e4c58', None),
    ('03e823addc8a5214d9cea08c70c30043f8963a64f61bdfc613cbe7783885efc5', None),
    ('30c7775cb32b8f5086f0752ae3a49d12efcde1b098c38d7060d724f3714d7b55', None),
    ('d4f4e6ee3a71d6cc25242306240dc0275d54258ee0d92ea99cae767fc468d774', None),
    ('16903551f2d8d72baa01baad04503ed55d5436caa7c56a512ff19383ace4fdcd', None),
    ('160ccb471272719af177e872d1d8f7ea744d85fb0e1ca740c9ffd9e04b209860', 16),   # block 6a: first 16 completed
    ('fa31f736063d3bc6c2b5d9631364735b7448e0caa1ee693d4832ea918ab8eb28', None))]
OFFICIAL = {'qwen': ROOT / 'results/evaluation/qwen308_official_20261120/local-vs-official.json',
            'glm': ROOT / 'results/evaluation/glm308_official_20261121/local-vs-official.json'}
DISAGREE = {'qwen': ROOT / 'docs/reports/qwen308_official_evaluation_20261120.metrics.json',
            'glm': ROOT / 'docs/reports/glm308_official_evaluation_20261121.metrics.json'}
CONSTRUCTION = ('B0', 'D-fixed', 'D-chain', 'D-auto', 'D-fixed-nc', 'D-chain-nc')
ARMS = ('R1', 'R2', 'R4', 'R5', 'global')
TRIP_RUNS = {'v1.1': 'kernel_v1_live_np_trip_v1_1', 'v1.3': 'kernel_v1_live_np_trip_v1_3',
             'v1.4': 'kernel_v1_live_np_trip_v1_4'}
TRIP_ARMS = ('global', 'R4-P0', 'R5-P1')
COST_KEYS = ('calls', 'input_tokens', 'output_tokens', 'http_seconds')


# ---------------------------------------------------------------- statistics

def sign_test(a, b):
    n = a + b
    if n == 0:
        return 1.0
    k = min(a, b)
    return float('%.3g' % min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n))


def wilson(k, n, z=1.959964):
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 3), round(c + h, 3)]


def dist(v):
    v = sorted(x for x in v if x is not None)
    if not v:
        return None
    q = lambda p: v[min(len(v) - 1, int(round(p * (len(v) - 1))))]  # noqa: E731
    return dict(n=len(v), mean=round(statistics.fmean(v), 2), median=round(q(0.5), 2), p90=round(q(0.9), 2),
                total=round(sum(v), 1))


def r(x, nd=1):
    return None if x is None else round(x, nd)


def cost_summary(rows, valid):
    """rows: list of cost dicts (one per query/episode); valid: list of bool."""
    out = dict(n=len(rows), valid=sum(valid), valid_rate=r(sum(valid) / len(rows), 3) if rows else None,
               wilson95=wilson(sum(valid), len(rows)))
    for k in COST_KEYS:
        vals = [c.get(k) for c in rows]
        known = [x for x in vals if x is not None]
        out[k] = dist(known)
        out[k + '_coverage'] = len(known)
        tot = sum(known)
        out[k + '_per_valid'] = r(tot / sum(valid), 1) if sum(valid) and len(known) == len(rows) else None
    return out


def paired(xs, ys):
    a = sum(1 for x, y in zip(xs, ys) if x and not y)
    b = sum(1 for x, y in zip(xs, ys) if y and not x)
    both = sum(1 for x, y in zip(xs, ys) if x and y)
    return dict(both=both, only_first=a, only_second=b, neither=len(xs) - a - b - both, p=sign_test(a, b))


def add(c1, c2):
    return {k: (None if c1.get(k) is None or c2.get(k) is None else c1[k] + c2[k]) for k in COST_KEYS}


def zero():
    return {k: 0 for k in COST_KEYS}


# ---------------------------------------------------------------- TravelPlanner

def response_cost(paths):
    c = zero()
    for p in paths:
        try:
            x = json.loads(Path(p).read_text())
        except (OSError, ValueError):
            continue
        if not x.get('http_request_attempted', True):
            continue
        c['calls'] += 1
        for k in ('input_tokens', 'output_tokens', 'http_seconds'):
            if x.get(k) is None:
                c[k] = None if c[k] is None else c[k]
                if k != 'http_seconds':
                    c[k] = None
            elif c[k] is not None:
                c[k] += x[k]
    return c


def from_analysis(d):
    d = d or {}
    return {k: d.get(k) for k in COST_KEYS}


def tp_load(model, parts):
    levels = [row['level'] for row in csv.DictReader(TEST_CSV.open())]
    queries = {}
    for ana, raw, sha, limit in parts:
        a = json.loads((ROOT / ana.format(s=sha)).read_text())
        qs = a['queries'][:limit] if limit else a['queries']
        for q in qs:
            if q['query_index'] in queries:
                continue
            base = ROOT / raw.format(s=sha) / f"{q['query_index']:04d}"
            shared = from_analysis(q.get('shared_dag_prefix_cost')) if q.get('shared_dag_prefix_cost') else zero()
            row = dict(level=levels[q['query_index']], exports={})
            for cond in CONSTRUCTION:
                x = q['conditions'][cond]
                if cond == 'B0':
                    cons = from_analysis(x['cost'])
                else:
                    files = response_cost(glob.glob(str(base / cond / 'construction' / '**' / '*response.json'),
                                                    recursive=True))
                    cons = add(shared, files)
                    calls = (x.get('cost') or {}).get('calls')
                    if calls is not None and calls != cons['calls']:
                        row.setdefault('reconcile_mismatch', []).append(cond)
                local = x['outcome'] == 'RECOVERED'
                row['exports'][f'{cond}-initial'] = dict(local=local, delivered=bool(x.get('delivered')), cost=cons)
                if cond in ('D-chain', 'D-auto'):
                    for arm in ARMS:
                        rr = x['arms'].get(arm) or {}
                        if x['outcome'] == 'FAIL':
                            fin = bool(rr.get('recovered'))
                            cost = add(cons, from_analysis(rr.get('cost')))
                        else:
                            fin = local
                            cost = cons
                        row['exports'][f'{cond}-{arm}'] = dict(local=fin, delivered=bool(x.get('delivered')),
                                                               cost=cost, eligible=x['outcome'] == 'FAIL')
            queries[q['query_index']] = row
    # official verdict per query: local verdict flipped where the saved evaluation records a disagreement
    disc = json.loads(DISAGREE[model].read_text())['local_vs_official']
    summ = json.loads(OFFICIAL[model].read_text())['summary']
    check = {}
    for exp, info in disc.items():
        if exp not in summ:
            continue
        if 'disagreements' in info:
            flips = {d['position']: bool(d['official_final']) for d in info['disagreements']}
        else:
            flips = {p: None for p in info.get('disagreement_positions', [])}
        for qi, row in queries.items():
            e = row['exports'].get(exp)
            if e is None:
                continue
            if qi in flips:
                e['official'] = (not e['local']) if flips[qi] is None else flips[qi]
            else:
                e['official'] = e['local']
        got = sum(1 for row in queries.values() if row['exports'].get(exp, {}).get('official'))
        check[exp] = dict(rebuilt=got, saved=summ[exp]['official_final_pass'], ok=got == summ[exp]['official_final_pass'])
    return queries, check


def tp_analysis(model, parts):
    qs, check = tp_load(model, parts)
    order = sorted(qs)
    exports = sorted({e for row in qs.values() for e in row['exports']})
    out = dict(queries=len(qs), official_rebuild_check=check,
               reconcile_mismatch=sum(1 for row in qs.values() if row.get('reconcile_mismatch')))
    ex = {}
    for e in exports:
        rows = [qs[i]['exports'][e] for i in order]
        s = cost_summary([x['cost'] for x in rows], [bool(x.get('official')) for x in rows])
        s['delivered'] = sum(x['delivered'] for x in rows)
        ex[e] = s
    out['exports'] = ex

    def v(e):
        return [bool(qs[i]['exports'][e].get('official')) for i in order]

    def c(e, k):
        vals = [qs[i]['exports'][e]['cost'].get(k) for i in order]
        return None if any(x is None for x in vals) else sum(vals)

    blocks = [
        ('struttura: LLM da solo -> D-chain', 'B0-initial', 'D-chain-initial'),
        ('archi tra i giorni: D-fixed -> D-chain', 'D-fixed-initial', 'D-chain-initial'),
        ('grafo scelto dall LLM: D-chain -> D-auto', 'D-chain-initial', 'D-auto-initial'),
        ('contesto tra nodi: D-chain-nc -> D-chain', 'D-chain-nc-initial', 'D-chain-initial'),
        ('contesto senza archi: D-fixed-nc -> D-fixed', 'D-fixed-nc-initial', 'D-fixed-initial'),
        ('riparazione selettiva: D-chain -> D-chain+R5', 'D-chain-initial', 'D-chain-R5'),
        ('riparazione globale: D-chain -> D-chain+globale', 'D-chain-initial', 'D-chain-global'),
        ('selettiva contro globale: globale -> R5', 'D-chain-global', 'D-chain-R5'),
        ('R4 contro R5', 'D-chain-R4', 'D-chain-R5'),
        ('R1 contro R5', 'D-chain-R1', 'D-chain-R5'),
        ('intero sistema: LLM da solo -> D-chain+R5', 'B0-initial', 'D-chain-R5'),
    ]
    out['blocks'] = {name: dict(**paired(v(a), v(b)), valid_from=sum(v(a)), valid_to=sum(v(b)),
                                d_calls=_d(c(b, 'calls'), c(a, 'calls')),
                                d_input_tokens=_d(c(b, 'input_tokens'), c(a, 'input_tokens')),
                                d_output_tokens=_d(c(b, 'output_tokens'), c(a, 'output_tokens')),
                                d_http_hours=r(_d(c(b, 'http_seconds'), c(a, 'http_seconds')) / 3600, 2)
                                if _d(c(b, 'http_seconds'), c(a, 'http_seconds')) is not None else None)
                     for name, a, b in blocks}
    lv = {}
    for level in ('easy', 'medium', 'hard'):
        idx = [i for i in order if qs[i]['level'] == level]
        lv[level] = {e: cost_summary([qs[i]['exports'][e]['cost'] for i in idx],
                                     [bool(qs[i]['exports'][e].get('official')) for i in idx])
                     for e in ('B0-initial', 'D-fixed-initial', 'D-chain-nc-initial', 'D-chain-initial',
                               'D-auto-initial', 'D-chain-R5', 'D-chain-global', 'D-auto-R5')}
    out['by_level'] = lv
    # repair eligibility by level
    out['repair_by_level'] = {level: dict(
        eligible=sum(1 for i in order if qs[i]['level'] == level and qs[i]['exports']['D-chain-R5'].get('eligible')),
        saved_R5=sum(1 for i in order if qs[i]['level'] == level and qs[i]['exports']['D-chain-R5'].get('eligible')
                     and qs[i]['exports']['D-chain-R5'].get('official')),
        saved_global=sum(1 for i in order if qs[i]['level'] == level and qs[i]['exports']['D-chain-global'].get('eligible')
                         and qs[i]['exports']['D-chain-global'].get('official')))
        for level in ('easy', 'medium', 'hard')}
    return out


def _d(a, b):
    return None if a is None or b is None else a - b


# ---------------------------------------------------------------- Trip

PHASE = re.compile(r'^(?P<variant>[^:]+):instance:(?P<id>[^:]+):(?P<kind>extraction|construction|repair)'
                   r'(?::(?P<cond>[^:]+))?(?::(?P<arm>.+))?$')


def ok(state):
    if not state:
        return False
    rt = state.get('export_roundtrip')
    return bool((state.get('kernel') or {}).get('kernel_pass')) and (rt is None or bool(rt.get('ok')))


def trip_calls(run_dir):
    """(variant, id, kind, cond, arm) -> cost; plus run-level wall time and retries."""
    cost = defaultdict(zero)
    retries = 0
    t0 = t1 = None
    with open(run_dir / 'out' / 'ledger.jsonl') as f:
        f.readline()
        for line in f:
            e = json.loads(line)
            m = PHASE.match(e['phase'])
            if not m:
                continue
            adir = run_dir / 'audit' / f"{e['seq'] + 1:06d}"   # ledger seq is 0-based, audit folders 1-based
            resp = sorted(glob.glob(str(adir / 'attempt-*-response.json')),
                          key=lambda p: int(re.search(r'attempt-(\d+)-', p).group(1)))
            good = None
            http = 0.0
            for p in resp:
                x = json.loads(Path(p).read_text())
                http += x.get('http_seconds') or 0
                if x.get('http_status') == 200:
                    good = x
            retries += len(glob.glob(str(adir / 'attempt-*-failure.json')))
            for p in glob.glob(str(adir / 'attempt-*-sending.json')):
                t = json.loads(Path(p).read_text()).get('unix_time')
                if t is not None:
                    t0 = t if t0 is None else min(t0, t)
                    t1 = t if t1 is None else max(t1, t)
            key = (m['variant'], m['id'], m['kind'], m['cond'], m['arm'])
            c = cost[key]
            c['calls'] += 1
            c['http_seconds'] += http
            if good is None or good.get('input_tokens') is None:
                c['input_tokens'] = None
            if good is not None:
                if c['input_tokens'] is not None:
                    c['input_tokens'] += good.get('input_tokens') or 0
                if c['output_tokens'] is not None and good.get('output_tokens') is not None:
                    c['output_tokens'] += good['output_tokens']
    wall = (t1 - t0) / 3600 if t0 is not None else None
    return cost, dict(retries=retries, wall_hours_first_to_last_send=r(wall, 2))


def trip_episodes(run_dir):
    camp = json.loads((run_dir / 'out' / 'campaigns.json').read_text())
    for key in sorted(camp):
        variant = key.split('/')[0]
        for e in camp[key]['episodes']:
            for cond, x in sorted(e['conditions'].items()):
                yield variant, cond, e, x


def final_ok(cond, x, arm):
    if arm is None:
        return ok(x.get('construction'))
    if cond == 'direct' and arm != 'global':
        return None
    if ok(x.get('construction')):
        return True
    rr = (x.get('repair') or {}).get(arm)
    return None if rr is None else ok(rr)


def trip_rows(run_dir):
    calls, meta = trip_calls(run_dir)
    rows = []
    for variant, cond, e, x in trip_episodes(run_dir):
        eid = e['id']
        ext = calls.get((variant, eid, 'extraction', None, None), zero())
        cons = calls.get((variant, eid, 'construction', cond, None), zero())
        n = (e.get('requirements') or {}).get('cities') or 0
        base = dict(variant=variant, cond=cond, cities=n, extraction=ext, construction=cons)
        for arm in (None,) + TRIP_ARMS:
            fin = final_ok(cond, x, arm)
            if fin is None:
                continue
            rep = calls.get((variant, eid, 'repair', cond, arm), zero()) if arm else zero()
            rows.append(dict(base, arm=arm or 'S0', valid=bool(fin), repair=rep,
                             s0_fail=not ok(x.get('construction')),
                             fail_families=sorted({f.split(':')[0] for f in
                                                   ((x.get('construction') or {}).get('kernel') or {}).get('fails', [])}),
                             total=add(add(ext, cons), rep), generation=add(cons, rep), eid=eid))
    return rows, meta


def trip_config_table(rows):
    groups = defaultdict(list)
    for x in rows:
        groups[f"{x['variant']}/{x['cond']}/{x['arm']}"].append(x)
    out = {}
    for g, xs in sorted(groups.items()):
        s = cost_summary([x['total'] for x in xs], [x['valid'] for x in xs])
        s['without_extraction'] = cost_summary([x['generation'] for x in xs], [x['valid'] for x in xs])
        out[g] = s
    return out


def trip_analysis():
    runs, metas, allrows = {}, {}, {}
    for run, name in TRIP_RUNS.items():
        d = TRIP_RESULTS / name
        if not (d / 'out' / 'campaigns.json').exists():
            continue
        rows, meta = trip_rows(d)
        allrows[run] = rows
        metas[run] = meta
        runs[run] = trip_config_table(rows)
    pooled = allrows.get('v1.3', []) + allrows.get('v1.4', [])
    idx = defaultdict(dict)
    for x in pooled:
        idx[f"{x['variant']}/{x['cond']}/{x['arm']}"][(x['eid'])] = x

    def pair(a, b):
        keys = sorted(set(idx[a]) & set(idx[b]))
        xs = [idx[a][k]['valid'] for k in keys]
        ys = [idx[b][k]['valid'] for k in keys]
        ca = [idx[a][k]['total'] for k in keys]
        cb = [idx[b][k]['total'] for k in keys]

        def tot(cs, k):
            v = [c.get(k) for c in cs]
            return None if any(z is None for z in v) else sum(v)
        res = paired(xs, ys)
        res.update(n=len(keys), valid_from=sum(xs), valid_to=sum(ys),
                   d_calls=_d(tot(cb, 'calls'), tot(ca, 'calls')),
                   d_input_tokens=_d(tot(cb, 'input_tokens'), tot(ca, 'input_tokens')),
                   d_output_tokens=_d(tot(cb, 'output_tokens'), tot(ca, 'output_tokens')),
                   d_http_hours=r((_d(tot(cb, 'http_seconds'), tot(ca, 'http_seconds')) or 0) / 3600, 2))
        return res

    blocks = {
        'struttura: LLM da solo (direct) -> main guards': ('main/direct/S0', 'main/guards/S0'),
        'candidati vincolanti + backtracking: A_greedy -> main (guards)': ('A_greedy/guards/S0', 'main/guards/S0'),
        'ricerca deterministica al posto dell LLM: main -> S_search (guards)': ('main/guards/S0', 'S_search/guards/S0'),
        'grafo dai vincoli: chain -> guards (main)': ('main/chain/S0', 'main/guards/S0'),
        'riparazione globale su S0 forte: main guards S0 -> Global': ('main/guards/S0', 'main/guards/global'),
        'riparazione selettiva su S0 forte: main guards S0 -> R5-P1': ('main/guards/S0', 'main/guards/R5-P1'),
        'riparazione globale su S0 debole: A_greedy guards S0 -> Global': ('A_greedy/guards/S0', 'A_greedy/guards/global'),
        'riparazione selettiva su S0 debole: A_greedy guards S0 -> R5-P1': ('A_greedy/guards/S0', 'A_greedy/guards/R5-P1'),
        'selettiva contro globale (A_greedy guards): R5-P1 -> Global': ('A_greedy/guards/R5-P1', 'A_greedy/guards/global'),
        'riparazione globale dell LLM da solo: direct S0 -> Global': ('main/direct/S0', 'main/direct/global'),
        'intero sistema: LLM da solo -> main guards + Global': ('main/direct/S0', 'main/guards/global'),
    }
    trip_blocks = {k: pair(a, b) for k, (a, b) in blocks.items()}
    by_size = {}
    for cfg in ('main/direct/S0', 'main/guards/S0', 'main/guards/global', 'A_greedy/guards/S0',
                'A_greedy/guards/global', 'A_greedy/guards/R5-P1', 'S_search/guards/S0'):
        per = {}
        for n in range(3, 11):
            xs = [x for x in idx[cfg].values() if x['cities'] == n]
            if xs:
                per[str(n)] = cost_summary([x['total'] for x in xs], [x['valid'] for x in xs])
        by_size[cfg] = per
    return dict(runs=runs, run_meta=metas, blocks_pooled_v13_v14=trip_blocks, by_size_pooled=by_size), allrows


# ---------------------------------------------------------------- static dependency analysis of the specs

def load_spec(module):
    sys.path.insert(0, str(GEN))
    try:
        mod = __import__(module, fromlist=['SPEC'])
        return mod.SPEC
    finally:
        sys.path.pop(0)


def idx_eval(e, env, n):
    if isinstance(e, int):
        return e
    if isinstance(e, list):
        op = e[0]
        if op == 'var':
            return env.get(e[1])
        if op == 'sub':
            a, b = idx_eval(e[1], env, n), idx_eval(e[2], env, n)
            return None if a is None or b is None else a - b
        if op == 'add':
            a, b = idx_eval(e[1], env, n), idx_eval(e[2], env, n)
            return None if a is None or b is None else a + b
        if op == 'size':
            return n
    return None


def cond_eval(e, env, n):
    if isinstance(e, list) and e and e[0] in ('is_first', 'is_last'):
        i = env.get(e[1])
        if i is None:
            return None
        return i == 1 if e[0] == 'is_first' else i == n
    return None


def refs(e, env, n, out):
    """collect (slot, position) cells read by expression e."""
    if not isinstance(e, list) or not e:
        return
    op = e[0]
    if op == 'cell' and isinstance(e[1], str):
        i = idx_eval(e[2], env, n)
        if i is not None and 1 <= i <= n:
            out.add((e[1], i))
        return
    if op == 'run_length' and isinstance(e[1], str):
        i = idx_eval(e[2], env, n)
        for j in range(1, (i or n) + 1):
            out.add((e[1], j))
        return
    if op in ('sum', 'forall', 'exists') and len(e) == 4 and isinstance(e[1], str) and isinstance(e[2], str):
        for j in range(1, n + 1):
            refs(e[3], dict(env, **{e[1]: j}), n, out)
        return
    if op == 'distinct' and isinstance(e[1], str):
        for j in range(1, n + 1):
            for sub in e[3:]:
                refs(sub, dict(env, **{e[1]: j}), n, out)
        return
    if op == 'if':
        c = cond_eval(e[1], env, n)
        if c is True:
            refs(e[2], env, n, out)
            return
        if c is False:
            refs(e[3], env, n, out)
            return
    for sub in e[1:]:
        if isinstance(sub, list):
            refs(sub, env, n, out)


def expand(spec, cells, n):
    """expand derived cells down to decision cells; return decisions, max derivation depth, carried flag."""
    slots = spec['slots']
    decisions, depth, carried = set(), 0, False
    frontier = [(c, 0, c) for c in sorted(cells)]
    seen = set()
    while frontier:                      # breadth first: each cell gets its shortest derivation distance
        (slot, i), d, origin = frontier.pop(0)
        if (slot, i) in seen:
            continue
        seen.add((slot, i))
        deriv = slots.get(slot, {}).get('derive')
        if deriv is None:
            decisions.add((slot, i))
            continue
        depth = max(depth, d + 1)
        sub = set()
        refs(deriv, {'i': i}, n, sub)
        for (s2, j) in sorted(sub):
            if slots.get(s2, {}).get('derive') is not None and j != i:
                carried = True       # a derived value reads a derived value at another position: a carried chain
            frontier.append(((s2, j), d + 1, origin))
    return decisions, depth, carried


def classify_spec(spec, n):
    dim_var = None
    out = {}
    for c in spec['constraints']:
        insts = []
        if c.get('forall'):
            var, _dim = c['forall'][0]
            envs = [{var: j} for j in range(1, n + 1)]
        else:
            envs = [{}]
        for env in envs:
            cells = set()
            refs(c['check'], env, n, cells)
            for u in c.get('uses', []):
                refs(u, env, n, cells)
            dec, depth, carried = expand(spec, cells, n)
            positions = {j for _, j in dec}
            insts.append(dict(positions=len(positions), decisions=len(dec), depth=depth, carried=carried,
                              span=(max(positions) - min(positions) + 1) if positions else 0))
        mx = max(insts, key=lambda z: (z['carried'], z['positions']))
        if any(z['carried'] for z in insts):
            cls = 'a catena'
        elif mx['positions'] <= 1:
            cls = 'locale'
        elif mx['positions'] <= 2:
            cls = 'vicinato'
        else:
            cls = 'aggregato'
        out[c['id']] = dict(cls=cls, instances=len(insts), max_positions=mx['positions'],
                            max_derivation_depth=max(z['depth'] for z in insts),
                            carried_instances=sum(z['carried'] for z in insts))
    del dim_var
    out['_coupling'] = coupling(spec, n)
    return out


def coupling(spec, n):
    """How far a single decision reaches: for the decision at position j, the share of the other positions whose
    positioned constraints read it (directly or through derived cells). 0 = a change stays in its own position."""
    reach = defaultdict(set)          # decision position -> positions of constraint instances reading it
    carried_reach = defaultdict(set)
    for c in spec['constraints']:
        if not c.get('forall'):
            continue
        var = c['forall'][0][0]
        for k in range(1, n + 1):
            cells = set()
            refs(c['check'], {var: k}, n, cells)
            for u in c.get('uses', []):
                refs(u, {var: k}, n, cells)
            dec, _depth, carried = expand(spec, cells, n)
            for _slot, j in dec:
                reach[j].add(k)
                if carried:
                    carried_reach[j].add(k)
    if n <= 1:
        return None
    other = [len(reach[j] - {j}) / (n - 1) for j in range(1, n + 1)]
    oc = [len(carried_reach[j] - {j}) / (n - 1) for j in range(1, n + 1)]
    return dict(mean_share_other_positions=round(statistics.fmean(other), 3),
                first_position_share=round(other[0], 3),
                mean_share_through_derived_chain=round(statistics.fmean(oc), 3))


def spec_analysis():
    res = {}
    for name, module, n_values in (('trip', 'domains.natural_plan_trip', (4, 8)),
                                   ('travelplanner', 'domains.travelplanner_public', (3, 5))):
        spec = load_spec(module)
        res[name] = {f'n={n}': classify_spec(spec, n) for n in n_values}
        cls = Counter(v['cls'] for k, v in res[name][f'n={n_values[-1]}'].items() if not k.startswith('_'))
        res[name]['class_counts'] = dict(sorted(cls.items()))
    return res


TP_FAMILY_CLASS = {
    # families of the frozen TravelPlanner verifier mapped to the classes of the public-rule spec
    'budget': 'aggregato', 'present_accommodation': 'locale', 'present_meals': 'locale',
    'present_attraction': 'locale', 'present_transport': 'locale', 'minimum_stay': 'aggregato',
    'diverse_restaurants': 'aggregato', 'diverse_attractions': 'aggregato', 'transport_modes': 'aggregato',
    'requirement': 'aggregato',
}


def repair_by_failure_class(spec_classes, trip_rows_by_run, tp_parts):
    trip_cls = {k: v['cls'] for k, v in spec_classes['trip']['n=8'].items() if isinstance(v, dict) and 'cls' in v}
    out = {}
    groups = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for run, rows in trip_rows_by_run.items():
        for x in rows:
            if not x['s0_fail'] or x['arm'] == 'S0' or x['cond'] == 'direct' or x['variant'] == 'S_search':
                continue
            classes = {trip_cls.get(f, 'altro') for f in x['fail_families']}
            label = 'con vincoli a catena' if 'a catena' in classes else 'solo locali / vicinato / aggregati'
            arm = 'globale' if x['arm'] == 'global' else 'selettiva'
            g = groups[f"trip/{x['variant']}/{label}"][arm]
            g[0] += x['valid']
            g[1] += 1
    for k, v in sorted(groups.items()):
        out[k] = {arm: dict(saved=s, attempts=n, rate=r(s / n, 3) if n else None) for arm, (s, n) in sorted(v.items())}
    # TravelPlanner: failing families at S0 of D-chain, R5 vs global (operational verdict)
    tg = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for ana, _raw, sha, limit in tp_parts:
        a = json.loads((ROOT / ana.format(s=sha)).read_text())
        for q in (a['queries'][:limit] if limit else a['queries']):
            x = q['conditions']['D-chain']
            if x['outcome'] != 'FAIL':
                continue
            fams = {f['id'].split(':')[0] for f in x['findings'] if f['state'] == 'FAIL'}
            classes = {TP_FAMILY_CLASS.get(f, 'altro') for f in fams}
            label = 'con vincoli a catena' if 'a catena' in classes else 'solo locali / vicinato / aggregati'
            for arm, name in (('R5', 'selettiva'), ('global', 'globale')):
                rr = x['arms'].get(arm) or {}
                tg[f'travelplanner/qwen/{label}'][name][0] += bool(rr.get('recovered'))
                tg[f'travelplanner/qwen/{label}'][name][1] += 1
    for k, v in sorted(tg.items()):
        out[k] = {arm: dict(saved=s, attempts=n, rate=r(s / n, 3) if n else None) for arm, (s, n) in sorted(v.items())}
    # Trip: selective / global success by failing family (A_greedy, guards and chain, all runs)
    fam = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for run, rows in trip_rows_by_run.items():
        for x in rows:
            if not x['s0_fail'] or x['arm'] == 'S0' or x['variant'] != 'A_greedy':
                continue
            arm = 'globale' if x['arm'] == 'global' else 'selettiva'
            for f in x['fail_families']:
                fam[f][arm][0] += x['valid']
                fam[f][arm][1] += 1
    out['trip_A_greedy_by_family'] = {f: {arm: dict(saved=s, attempts=n, rate=r(s / n, 3)) for arm, (s, n) in
                                          sorted(v.items())} for f, v in sorted(fam.items())}
    return out


def main():
    tp = {'qwen': tp_analysis('qwen', QWEN_BLOCKS), 'glm': tp_analysis('glm', GLM_PARTS)}
    trip, rows = trip_analysis()
    spec = spec_analysis()
    rep = repair_by_failure_class(spec, rows, QWEN_BLOCKS)
    print(json.dumps(dict(
        note=('offline, saved artefacts only. TravelPlanner validity: official evaluator verdict rebuilt per query from '
              'the saved evaluation (checked against the saved totals). Trip validity: kernel_pass with a valid '
              'export. Costs: calls, server-reported input/output tokens and HTTP seconds of the successful attempt '
              '(Trip: all attempts for HTTP seconds). Trip "total" includes the shared extraction call.'),
        tp=tp, trip=trip, spec_dependencies=spec, repair_by_failure_class=rep), indent=1, sort_keys=True))


if __name__ == '__main__':
    main()
