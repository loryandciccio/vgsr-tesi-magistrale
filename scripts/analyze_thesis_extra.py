"""Extra offline analyses for the thesis (27 November 2026). Saved artefacts only, no model call, no network.

1. Where the 308 TravelPlanner queries end up: valid, delivered but failed (by constraint), not delivered (by cause).
2. Constraint-by-constraint pass rates of the official evaluator, on the delivered plans.
3. Standard TravelPlanner metrics (delivery, commonsense and hard micro/macro, Final Pass) on the 308 queries.
4. Precision and recall of the local verifier against the official evaluator, over all 16 exports.
5. Qwen against GLM, query by query.
6. Extraction accuracy (TravelPlanner annotations; Trip through S_search and the official exact match).
7. Estimated share of input tokens a prefix cache could serve (Qwen, from the saved request texts).
8. Robustness of the harness: transport retries and calls that never got an answer.

    python3 -I -B scripts/analyze_thesis_extra.py > docs/reports/thesis_extra_20261127.metrics.json
"""
import glob
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_structure_full import GLM_PARTS, OFFICIAL, QWEN_BLOCKS, ROOT, TRIP_RESULTS, TRIP_RUNS  # noqa: E402

EXPORTS = ('B0-initial', 'D-fixed-initial', 'D-chain-initial', 'D-auto-initial', 'D-fixed-nc-initial',
           'D-chain-nc-initial', 'D-chain-R1', 'D-chain-R2', 'D-chain-R4', 'D-chain-R5', 'D-chain-global',
           'D-auto-R1', 'D-auto-R2', 'D-auto-R4', 'D-auto-R5', 'D-auto-global')
MAIN = ('B0-initial', 'D-fixed-initial', 'D-chain-nc-initial', 'D-chain-initial', 'D-chain-R5', 'D-chain-global')
EXTRACTION = {'qwen': ROOT / 'docs/reports/qwen308_extraction_accuracy_20261120.metrics.json',
              'glm': ROOT / 'docs/reports/glm308_extraction_accuracy_20261121.metrics.json'}
PARTS = {'qwen': QWEN_BLOCKS, 'glm': GLM_PARTS}


def r(x, n=3):
    return None if x is None else round(x, n)


def instances(model, export):
    return json.loads((OFFICIAL[model].parent / f'{export}.instances.json').read_text())


def failing(x):
    """Names of the failed official checks of one delivered plan."""
    out = [k for k, v in x['commonsense'].items() if v is False]
    out += [k for k, v in (x.get('hard') or {}).items() if v is False]
    return out


# ------------------------------------------------------------------ 1. where the queries end up

def outcome_breakdown(model):
    ext = json.loads(EXTRACTION[model].read_text())
    causes = Counter()
    for k, n in ext['nondelivery_causes']['D-chain'].items():
        causes[k.split('|')[0]] += n
    out = {}
    for e in MAIN:
        xs = instances(model, e)
        fails = [x for x in xs if x['delivered'] and not x['final_pass']]
        # when a commonsense check fails the evaluator often skips the hard checks, so two classes only
        kind = Counter('solo hard' if x['commonsense_pass'] else 'commonsense' for x in fails)
        first = Counter(c for x in fails for c in failing(x))
        out[e] = dict(n=len(xs), valid=sum(x['final_pass'] for x in xs),
                      delivered=sum(x['delivered'] for x in xs),
                      delivered_failed=len(fails), not_delivered=sum(not x['delivered'] for x in xs),
                      failed_kind=dict(sorted(kind.items())), failed_checks=dict(sorted(first.items())),
                      valid_share_of_delivered=r(sum(x['final_pass'] for x in xs) / max(1, sum(x['delivered'] for x in xs))))
    return dict(exports=out, not_delivered_causes_D_chain=dict(sorted(causes.items())),
                outcome_by_extraction_D_chain_R5=ext['outcome_by_extraction']['D-chain-R5'])


# ------------------------------------------------------------------ 2. constraint by constraint

def constraints(model):
    out = {}
    for e in MAIN:
        xs = [x for x in instances(model, e) if x['delivered']]
        per = {}
        for group in ('commonsense', 'hard'):
            keys = sorted({k for x in xs for k in (x.get(group) or {})})
            for k in keys:
                vals = [(x.get(group) or {}).get(k) for x in xs]
                app = [v for v in vals if v is not None]
                per[f'{group}/{k}'] = dict(passed=sum(bool(v) for v in app), applicable=len(app))
        out[e] = dict(delivered=len(xs), checks=per)
    return out


# ------------------------------------------------------------------ 3. standard metrics

def standard(model):
    summ = json.loads(OFFICIAL[model].read_text())['summary']
    out = {}
    for e in EXPORTS:
        s = summ[e]
        out[e] = dict(delivery=r(s['delivered'] / 308), commonsense_micro=r(s['official_commonsense_micro']['passed'] /
                                                                             s['official_commonsense_micro']['total']),
                      commonsense_macro=r(s['official_commonsense_macro'] / 308),
                      hard_micro=r(s['official_hard_micro']['passed'] / s['official_hard_micro']['total']),
                      hard_macro=r(s['official_hard_macro'] / 308), final_pass=r(s['official_final_pass'] / 308),
                      final_pass_count=s['official_final_pass'])
    return out


# ------------------------------------------------------------------ 4. verifier precision

def verifier(model):
    agr = json.loads(OFFICIAL[model].read_text())['agreement']
    tp = fp = fn = tn = 0
    per = {}
    for e in EXPORTS:
        a = agr[e]
        tp += a['local_recovered_official_pass']
        fp += a['local_recovered_official_fail']
        fn += a['local_not_recovered_official_pass']
        tn += a['local_not_recovered_official_fail']
        per[e] = dict(accepted_and_valid=a['local_recovered_official_pass'], accepted_not_valid=a['local_recovered_official_fail'],
                      rejected_but_valid=a['local_not_recovered_official_pass'])
    structure = [e for e in EXPORTS if e != 'B0-initial']   # B0 has no local verdict (never RECOVERED)
    tp_s = sum(agr[e]['local_recovered_official_pass'] for e in structure)
    fn_s = sum(agr[e]['local_not_recovered_official_pass'] for e in structure)
    return dict(accepted_total=tp + fp, accepted_not_valid=fp, precision=r(tp / (tp + fp)) if tp + fp else None,
                recall_structure_exports=r(tp_s / (tp_s + fn_s)), rejected_but_valid_structure_exports=fn_s,
                per_export=per)


# ------------------------------------------------------------------ 5. Qwen against GLM

def cross_model():
    out = {}
    for e in ('B0-initial', 'D-chain-initial', 'D-chain-R5', 'D-chain-global'):
        q = {x['idx']: x['final_pass'] for x in instances('qwen', e)}
        g = {x['idx']: x['final_pass'] for x in instances('glm', e)}
        assert q.keys() == g.keys()
        c = Counter((q[i], g[i]) for i in q)
        out[e] = dict(both=c[(True, True)], only_qwen=c[(True, False)], only_glm=c[(False, True)],
                      neither=c[(False, False)], qwen=sum(q.values()), glm=sum(g.values()))
    # queries that fail with both models after D-chain + R5: delivered or not
    q = {x['idx']: x for x in instances('qwen', 'D-chain-R5')}
    g = {x['idx']: x for x in instances('glm', 'D-chain-R5')}
    both_fail = [i for i in q if not q[i]['final_pass'] and not g[i]['final_pass']]
    out['D-chain-R5 both fail'] = dict(n=len(both_fail),
                                       not_delivered_by_both=sum(not q[i]['delivered'] and not g[i]['delivered']
                                                                 for i in both_fail))
    return out


# ------------------------------------------------------------------ 6. extraction

def extraction():
    out = {}
    for model, p in EXTRACTION.items():
        d = json.loads(p.read_text())
        eff = d['effective']
        local = sum(c['annotated'] for c in eff['constraints'].values())
        local_ok = sum(c['exact_on_annotated'] for c in eff['constraints'].values())
        o = d['outcome_by_extraction']['D-chain-R5']
        ok_n = sum(v for k, v in o.items() if k.startswith('extraction_correct'))
        out[model] = dict(all_fields_correct=eff['all_fields_correct'],
                          all_fields_except_terminal_raw=d['raw'].get('scalars_except_terminal_correct'),
                          terminal_correct=eff['field_accuracy']['terminal']['correct'],
                          local_constraints_annotated=local, local_constraints_exact=local_ok,
                          d_chain_r5_pass_when_extraction_correct=dict(passed=o.get('extraction_correct|pass', 0), n=ok_n),
                          d_chain_r5_extraction_error_not_delivered=o.get('extraction_error|not_delivered', 0))
    trip = {}
    for run in ('v1.3', 'v1.4'):
        c = json.loads((TRIP_RESULTS / TRIP_RUNS[run] / 'out' / 'campaigns.json').read_text())
        s = [v for k, v in c.items() if k.startswith('S_search/')][0]
        trip[run] = dict(extraction_failed=s['summary']['extraction']['failed'], n=s['summary']['extraction']['total'],
                         s_search_kernel_pass=s['summary']['guards']['construction']['kernel_pass'],
                         s_search_model_calls_after_extraction=s['summary']['guards']['construction']['calls'])
    # official exact match of S_search, from the run reports (computed there with parity/natural_plan_check.py)
    trip['official_exact_match_s_search'] = {'v1.3': '60/60', 'v1.4': '57/60, the other 3 checked by hand: valid '
                                             'alternatives to the gold'}
    out['trip'] = trip
    return out


# ------------------------------------------------------------------ 7. prefix cache estimate

def text_of(req):
    p = req['payload']
    return '\x1e'.join(f"{m['role']}\x1f{m['content']}" for m in p['messages']), p['messages'][0]['content']


def lcp(a, b):
    lo, hi = 0, min(len(a), len(b))
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if a[:mid] == b[:mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


ORDER = ('interpretation', 'segments', 'B0', 'D-fixed', 'D-chain', 'D-auto', 'D-fixed-nc', 'D-chain-nc')


def cache_estimate(parts):
    """Per call: share of its prompt that equals a prefix already sent by the same export of the same query (shared
    prefix, construction of that condition, earlier calls of the same repair arm), or the same system prompt earlier
    in the campaign. Applied to the call's input tokens. Order: shared prefix, construction, repair; file names
    sorted inside a stage."""
    seen_system = set()
    tot = defaultdict(lambda: dict(input=0, within_query=0, with_system_reuse=0, calls=0))
    done = set()
    for ana, raw, sha, limit in parts:
        a = json.loads((ROOT / ana.format(s=sha)).read_text())
        for q in (a['queries'][:limit] if limit else a['queries']):
            if q['query_index'] in done:
                continue
            done.add(q['query_index'])
            base = ROOT / raw.format(s=sha) / f"{q['query_index']:04d}"
            files = []
            for k, cond in enumerate(ORDER):
                for stage in ('', 'construction', 'repair'):
                    pat = base / cond / stage / '**' / '*request.json' if stage else base / cond / 'request.json'
                    for f in sorted(glob.glob(str(pat), recursive=True)):
                        files.append((cond, stage, f))
            earlier = defaultdict(list)   # a call may reuse only prefixes of its own export
            for cond, stage, f in files:
                resp = Path(f.replace('request.json', 'response.json'))
                try:
                    x = json.loads(resp.read_text())
                    req = json.loads(Path(f).read_text())
                except (OSError, ValueError):
                    continue
                if not x.get('http_request_attempted', True) or x.get('input_tokens') is None:
                    continue
                t, system = text_of(req)
                arm = f.split('/repair/')[1].split('/')[0] if stage == 'repair' else None
                shared = cond in ('interpretation', 'segments')
                scope = earlier['shared'] + ([] if shared else earlier[(cond, None)] + (earlier[(cond, arm)] if arm else []))
                best = max((lcp(t, e) for e in scope), default=0)
                sys_key = hashlib.sha256(system.encode()).hexdigest()
                sys_len = len('system\x1f') + len(system)
                sys_reuse = sys_len if sys_key in seen_system else 0
                seen_system.add(sys_key)
                earlier['shared' if shared else (cond, arm)].append(t)
                tok = x['input_tokens']
                groups = ['shared prefix' if cond in ('interpretation', 'segments') else
                          (f'{cond} repair {arm}' if arm else f'{cond} construction')]
                for g in groups:
                    s = tot[g]
                    s['calls'] += 1
                    s['input'] += tok
                    s['within_query'] += tok * best / len(t)
                    s['with_system_reuse'] += tok * max(best, sys_reuse) / len(t)
    out = {}
    for g, s in sorted(tot.items()):
        out[g] = dict(calls=s['calls'], input_tokens=s['input'],
                      cacheable_within_query=r(s['within_query'] / s['input']),
                      cacheable_with_system_reuse=r(s['with_system_reuse'] / s['input']),
                      uncached_input_tokens=round(s['input'] - s['with_system_reuse']))
    n = len(done)

    def export(keys):
        inp = sum(tot[k]['input'] for k in keys)
        unc = sum(tot[k]['input'] - tot[k]['with_system_reuse'] for k in keys)
        return dict(input_per_query=round(inp / n), uncached_per_query=round(unc / n), cacheable=r(1 - unc / inp))
    out['per_query'] = {'B0': export(['B0 construction']),
                        'D-chain': export(['shared prefix', 'D-chain construction']),
                        'D-chain + R5': export(['shared prefix', 'D-chain construction', 'D-chain repair R5']),
                        'D-chain + globale': export(['shared prefix', 'D-chain construction', 'D-chain repair global'])}
    out['queries'] = n
    return out


# ------------------------------------------------------------------ 8. robustness

def robustness_tp(parts):
    calls = retried = retries = unanswered = 0
    done = set()
    for ana, raw, sha, limit in parts:
        a = json.loads((ROOT / ana.format(s=sha)).read_text())
        for q in (a['queries'][:limit] if limit else a['queries']):
            if q['query_index'] in done:
                continue
            done.add(q['query_index'])
            base = ROOT / raw.format(s=sha) / f"{q['query_index']:04d}"
            for f in glob.glob(str(base / '**' / '*response.json'), recursive=True):
                try:
                    x = json.loads(Path(f).read_text())
                except (OSError, ValueError):
                    continue
                if not x.get('http_request_attempted', True):
                    continue
                calls += 1
                n = x.get('transport_retry_count') or 0
                retried += n > 0
                retries += n
                unanswered += x.get('http_status') not in (200, None) or x.get('content') is None
    return dict(queries=len(done), calls=calls, calls_with_retry=retried, retries=retries,
                calls_without_answer=unanswered)


def robustness_trip():
    out = {}
    for run in ('v1.3', 'v1.4'):
        audit = TRIP_RESULTS / TRIP_RUNS[run] / 'audit'
        dirs = [d for d in audit.iterdir() if d.is_dir()]
        ok = sum(bool(glob.glob(str(d / 'attempt-*-response.json'))) for d in dirs)
        retries = sum(len(glob.glob(str(d / 'attempt-*-failure.json'))) for d in dirs)
        out[run] = dict(calls=len(dirs), answered=ok, without_answer=len(dirs) - ok, retries=retries)
    return out


def main():
    print(json.dumps(dict(
        note=('offline, saved artefacts only; aggregates only. TravelPlanner: 308 three-day test queries, official '
              'per-instance verdicts. Cache: estimate from saved request texts (characters mapped to the call input '
              'tokens), Qwen only.'),
        outcomes={m: outcome_breakdown(m) for m in ('qwen', 'glm')},
        constraints={m: constraints(m) for m in ('qwen', 'glm')},
        standard_metrics={m: standard(m) for m in ('qwen', 'glm')},
        verifier={m: verifier(m) for m in ('qwen', 'glm')},
        cross_model=cross_model(),
        extraction=extraction(),
        cache_qwen=cache_estimate(QWEN_BLOCKS),
        robustness=dict(tp={m: robustness_tp(PARTS[m]) for m in ('qwen', 'glm')}, trip=robustness_trip())),
        indent=1, sort_keys=True))


if __name__ == '__main__':
    main()
