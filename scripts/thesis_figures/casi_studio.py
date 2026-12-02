"""Case studies of the thesis: the facts of four episodes, read from the saved runs and checked.

Offline only: reads saved artefacts, no network, no model call, no evaluator run (the official outcomes are the
saved per-instance files of the evaluation done on 20-21/11). Writes docs/tesi/dati/casi_studio.json.
The request texts of the benchmarks are not copied: only the facts needed (cities, durations, budget, outcomes).

    python3 -I -B scripts/thesis_figures/casi_studio.py
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TP_RUN = ROOT / 'results/rq0/final_test'
TP_BLOCK1 = '6cad1012b50b0b97ef5bbe19eee5a6c880f4440973711180fc20f248293627db'
OFF_Q = ROOT / 'results/evaluation/qwen308_official_20261120'
OFF_G = ROOT / 'results/evaluation/glm308_official_20261121'
TRIP = ROOT / 'trip/results'
OUT = ROOT / 'docs/tesi/dati/casi_studio.json'
VISIT = re.compile(r'Visiting (.+?) for (\d+) days')


def official(folder, export, position):
    rows = json.loads((folder / f'{export}.instances.json').read_text())
    x = next(r for r in rows if r['position'] == position)
    failed = [k for part in ('commonsense', 'hard') for k, v in (x[part] or {}).items() if v is False]
    return dict(valid=x['final_pass'], delivered=x['delivered'], failed=failed)


def tp_query(position):
    for f in TP_RUN.glob('*-supervision/offline-analysis/operational-analysis.json'):
        for q in json.loads(f.read_text())['queries']:
            if q['query_index'] == position:
                return q
    raise KeyError(position)


def export_plan(name, idx):
    for f in TP_RUN.glob(f'*-supervision/offline-analysis/{name}.jsonl'):
        for line in f.read_text().splitlines():
            x = json.loads(line)
            if x['idx'] == idx:
                return x['plan']
    raise KeyError((name, idx))


def caso_budget():
    """TravelPlanner 692: GC over budget by 46 dollars; RBC fixes the return flight and the last dinner."""
    pos = 692
    q = tp_query(pos)['conditions']['D-chain']
    arms = q['arms']
    base = TP_RUN / TP_BLOCK1 / f'{pos:04d}' / 'D-chain/repair'
    first = json.dumps(json.loads((base / 'R5/r1_bundle_03-request.json').read_text()))
    final = json.dumps(json.loads((base / 'R5/result.json').read_text()))
    total_before = float(re.search(r'"total_usd": "([0-9.]+)"', first).group(1))
    ceiling = float(re.search(r'"ceiling_usd": "([0-9.]+)"', first).group(1))
    total_after = min(float(t) for t in re.findall(r'"total": "([0-9.]+)"', final))
    s0, r5 = export_plan('D-chain', pos + 1), export_plan('D-chain-R5', pos + 1)
    changed = [dict(day=a['day'], field=k, before=a[k], after=b[k])
               for a, b in zip(s0, r5) for k in a if k != 'day' and a[k] != b[k]]
    glob = []
    for i in range(1, 7):
        d = json.loads((base / f'global/attempt_{i}/decision.json').read_text())
        failing = [f['id'] for f in (d.get('verification') or {}).get('findings', []) if f.get('state') == 'FAIL']
        glob.append(dict(attempt=i, status=d['status'], failing=failing))
    rounds = [dict(round=r['round'], decision=r['decision'], calls=r['calls'],
                   regenerated=[n for n in r['regenerated'] if n.startswith(('transfer', 'bundle', 'lodging'))],
                   resolved=r['transitions']['resolved'], persisting=r['transitions']['persisting_fails'])
              for r in arms['R5']['rounds']]
    out = dict(
        benchmark='TravelPlanner', query=pos, request='3 giorni, 2 persone, da Sioux Falls a Minneapolis, '
        'alloggio che accetta animali con stanze private, niente auto propria, budget 1.100 dollari',
        failing_at_start=[f['id'] for f in q['findings'] if f['state'] == 'FAIL'],
        total_before=total_before, ceiling=ceiling, total_after=total_after,
        rbc_rounds=rounds, rbc_calls=arms['R5']['first_recovery']['calls'],
        other_selective_calls={a: arms[a]['first_recovery']['calls'] for a in ('R1', 'R2', 'R4')},
        changed_by_rbc=changed, global_attempts=glob, global_recovered=arms['global']['recovered'],
        official={k: official(OFF_Q, e, pos) for k, e in (('LLM da solo', 'B0-initial'), ('GC', 'D-chain-initial'),
                                                         ('GC + RBC', 'D-chain-R5'), ('GC + RG', 'D-chain-global'))})
    assert out['total_before'] > out['ceiling'] >= out['total_after']
    assert out['official']['GC + RBC']['valid'] and not out['official']['GC + RG']['valid']
    assert not out['official']['GC']['valid'] and not out['official']['LLM da solo']['valid']
    assert not out['global_recovered'] and out['rbc_calls'] == 3
    return out


def caso_lettura():
    """TravelPlanner 32: the request says the trip ends at the destination; the benchmark expects the return."""
    pos = 32
    q = tp_query(pos)
    resp = json.loads((TP_RUN / TP_BLOCK1 / f'{pos:04d}/interpretation/response.json').read_text())
    read = json.loads(resp['content'])
    b0 = export_plan('B0', pos + 1)
    out = dict(
        benchmark='TravelPlanner', query=pos, request='3 giorni, una persona, da Salt Lake City a Fresno, budget 900 dollari',
        read_terminal=read['terminal'], read_origin=read['origin'], stop_reason=q['prefix_error'],
        llm_alone_route=[d['current_city'] for d in b0],
        official={'LLM da solo, Qwen': official(OFF_Q, 'B0-initial', pos),
                  'GC + RBC, Qwen': official(OFF_Q, 'D-chain-R5', pos),
                  'LLM da solo, GLM': official(OFF_G, 'B0-initial', pos),
                  'GC + RBC, GLM': official(OFF_G, 'D-chain-R5', pos)})
    assert 'terminal' in out['stop_reason'] and out['read_terminal']['value'] == 'Fresno'
    assert out['official']['LLM da solo, Qwen']['valid'] and not out['official']['GC + RBC, Qwen']['delivered']
    return out


def trip_episode(run_dir, eid):
    camp = json.loads((TRIP / run_dir / 'out/campaigns.json').read_text())
    found = {}
    for key, c in camp.items():
        for e in c['episodes']:
            if e['id'] == eid:
                for cond, x in e['conditions'].items():
                    found[(key.split('/')[0], cond)] = x
    return found


def stops(export):
    return [(c, int(d)) for c, d in VISIT.findall(export or '')]


def trip_record(data_dir, eid):
    rec = json.loads((TRIP / data_dir / 'test.json').read_text())[eid]
    q = rec['prompt_0shot']
    task = q[q.rfind('You plan to visit'):]
    events = re.findall(r'(?:in|at) (\w[\w ]*?) between day (\d+) and day (\d+)|From day (\d+) to day (\d+), .*? in (\w[\w ]*?)\.', task)
    ev = [(m[0], int(m[1]), int(m[2])) if m[0] else (m[5], int(m[3]), int(m[4])) for m in events]
    return dict(cities=rec['num_cities'], events=ev, solution=stops(rec['golden_plan'].replace('Visit ', 'Visiting ')
                                                                       .replace('Arriving in ', '').replace('and visit ', 'Visiting ')))


def caso_causa_prima():
    """Trip 475 (replica): the cause is the first stop; RG fixes it with one call, RB and RBC do not."""
    eid = 'trip_planning_example_475'
    ep = trip_episode('kernel_v1_live_np_trip_v1_4', eid)
    g = ep[('A_greedy', 'guards')]
    s0, rep = g['construction'], g['repair']
    sel = {}
    for arm, name in (('R4-P0', 'RB'), ('R5-P1', 'RBC')):
        t = rep[arm].get('trace') or []
        sel[name] = dict(valid=bool((rep[arm].get('kernel') or {}).get('kernel_pass')), calls=rep[arm]['cost']['calls'],
                         attempts=len(t), unchanged=sum(1 for x in t if x.get('before') == x.get('after')),
                         targets=[x.get('targets') for x in t])
    out = dict(
        benchmark='Trip', run='replica', record=eid, record_facts=trip_record('kernel_v1_live_np_trip_v1_4_data', eid),
        greedy_first_plan=stops(s0['export']), greedy_fails=s0['kernel']['fails'],
        rg_plan=stops(rep['global']['export']), rg_valid=rep['global']['kernel']['kernel_pass'],
        rg_calls=rep['global']['cost']['calls'], selective=sel,
        others={f'{v}/{c}': bool((x['construction'].get('kernel') or {}).get('kernel_pass'))
                for (v, c), x in ep.items() if c in ('guards', 'direct')})
    assert out['rg_valid'] and out['rg_calls'] == 1 and not any(s['valid'] for s in sel.values())
    assert out['rg_plan'] == out['record_facts']['solution']
    return out


def caso_viaggio_lungo():
    """Trip 1425 (replica): 10 cities; backtracking spends its 40 calls, the deterministic search solves it."""
    eid = 'trip_planning_example_1425'
    ep = trip_episode('kernel_v1_live_np_trip_v1_4', eid)
    m, d, s = ep[('main', 'guards')], ep[('main', 'direct')], ep[('S_search', 'guards')]
    out = dict(
        benchmark='Trip', run='replica', record=eid, record_facts=trip_record('kernel_v1_live_np_trip_v1_4_data', eid),
        backtracking=dict(valid=m['construction']['kernel']['kernel_pass'], calls=m['construction']['cost']['calls'],
                          stops_filled=stops(m['construction']['export']),
                          repaired={a: bool((r.get('kernel') or {}).get('kernel_pass')) for a, r in m['repair'].items()}),
        llm_alone=dict(valid=d['construction']['kernel']['kernel_pass'], fails=d['construction']['kernel']['fails'],
                       plan=stops(d['construction']['export']),
                       rg_valid=bool((d['repair']['global'].get('kernel') or {}).get('kernel_pass'))),
        search=dict(valid=s['construction']['kernel']['kernel_pass'], extra_calls=s['construction']['cost']['calls'],
                    plan=stops(s['construction']['export'])))
    assert not out['backtracking']['valid'] and out['backtracking']['calls'] == 40
    assert out['search']['valid'] and out['search']['plan'] == out['record_facts']['solution']
    assert not out['llm_alone']['valid']
    return out


def main():
    data = dict(note='offline, from saved runs; request texts summarised, not copied',
                budget=caso_budget(), lettura=caso_lettura(), causa_prima=caso_causa_prima(),
                viaggio_lungo=caso_viaggio_lungo())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + '\n')
    print(OUT.relative_to(ROOT))


if __name__ == '__main__':
    main()
