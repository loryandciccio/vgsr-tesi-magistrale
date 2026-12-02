"""Offline check of the hand-written NATURAL PLAN Trip reference on the real test file.

No model call. Measures (1) prompt-parser coverage, (2) spec soundness on the gold
sequences (``cities``/``durations`` fields), (3) agreement between the generic
verifier and the official exact-match on the existing Gemini answers
(``pred_5shot_pro``), and (4) whether the rendered gold export is scored 1 by the
official script logic. Writes a new folder; the dataset is read only.
"""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

GEN = Path(__file__).resolve().parents[1]
ROOT = GEN.parent
sys.path.insert(0, str(GEN))

from domains.natural_plan_trip import SPEC  # noqa: E402
from formats.natural_plan import evaluator_view, oracle_extraction, parse_prompt  # noqa: E402
from gplan.export import export  # noqa: E402
from gplan.induce import _with_derivations  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan.verify import verify  # noqa: E402

DATA = ROOT/'data/natural_plan/trip_planning.json'
OUT = ROOT/'results/natural_plan_trip_reference_check_20261119/run4_window_containment'
TEMPLATE = {'format': 'text', 'per': 'stop', 'separator': '\n', 'empty': '',
            'header': 'Here is the trip plan for visiting the {cities} European cities for {days} days:\n\n',
            'block': '{flight}**Day {start}-{end}:** Visiting {city} for {stay} days.'}


def official_score(cities, durations, parsed):
    stays = [x for x in cities.split('**') if x]
    days = [int(x) for x in durations.split('**') if x]
    ok = len(parsed) >= len(stays) and all(parsed[i] == (stays[i], days[i]) for i in range(len(stays)))
    return 1 if ok else 0


def main():
    raw = DATA.read_bytes()
    data = json.loads(raw)
    spec = Spec.from_dict(SPEC)
    stats, issues_kind, gold_fail, pred = Counter(), Counter(), Counter(), Counter()
    examples = []
    for ident, e in data.items():
        cats, issues = parse_prompt(e['prompt_0shot'])
        ext = oracle_extraction(e['prompt_0shot'])
        reqs = {k: v['value'] for k, v in ext.items()}
        stats['records'] += 1
        stats['parser_clean'] += not issues
        for i in issues:
            issues_kind[i.split(':')[0]] += 1
        gold_seq = [c for c in e['cities'].split('**') if c]
        gold_days = [int(x) for x in e['durations'].split('**') if x]
        by = {c['name']: c for c in cats['cities']}
        stats['gold_durations_match_parser'] += all(by.get(c, {}).get('days') == n for c, n in zip(gold_seq, gold_days))
        if issues or reqs.get('cities') != len(gold_seq):
            continue
        stats['checked'] += 1
        plan = _with_derivations(spec, cats, reqs, {f'city[{k}]': c for k, c in enumerate(gold_seq, 1)})
        findings = verify(spec, cats, reqs, plan)
        fails = sorted({f.cid for f in findings if f.state == 'FAIL'})
        for f in fails:
            gold_fail[f] += 1
        stats['gold_no_fail'] += not fails
        stats['gold_all_pass'] += all(f.state == 'PASS' for f in findings)
        rendered = export(spec, cats, reqs, plan, TEMPLATE)
        stats['gold_export_official_1'] += official_score(e['cities'], e['durations'], evaluator_view(rendered))
        # Existing Gemini answer: our verifier vs official exact match.
        parsed = evaluator_view(e['pred_5shot_pro'])
        em = official_score(e['cities'], e['durations'], parsed)
        cells = {f'city[{k}]': c for k, (c, _) in enumerate(parsed[:reqs['cities']], 1)}
        if len(cells) == reqs['cities']:
            p = _with_derivations(spec, cats, reqs, cells)
            stays_ok = all(p.get(f'stay[{k}]') == n for k, (_, n) in enumerate(parsed[:reqs['cities']], 1))
            ours = all(f.state == 'PASS' for f in verify(spec, cats, reqs, p)) and stays_ok
        else:
            ours = False
        pred[(em, int(ours))] += 1
        if em != int(ours) and len(examples) < 15:
            examples.append(dict(id=ident, official=em, generic=int(ours), parsed=parsed, gold=list(zip(gold_seq, gold_days))))
    result = dict(data_sha256=hashlib.sha256(raw).hexdigest(), stats=dict(stats),
                  parser_issue_kinds=dict(issues_kind.most_common()), gold_fail_by_constraint=dict(gold_fail),
                  pred_official_vs_generic={f'official={a},generic={b}': n for (a, b), n in sorted(pred.items())},
                  disagreement_examples=examples,
                  limits=['Hand-written reference adapter, not an induced one.',
                          'Official scoring re-implemented from a static reading; the original script was not executed.',
                          'Requirements taken from the prompt by regex (offline oracle), not by a model.'])
    OUT.mkdir(parents=True, exist_ok=False)
    with (OUT/'findings.json').open('x', encoding='utf-8') as s:
        json.dump(result, s, ensure_ascii=False, indent=1)
    print(json.dumps({k: result[k] for k in ('stats', 'parser_issue_kinds', 'gold_fail_by_constraint',
                                             'pred_official_vs_generic')}, indent=1))


if __name__ == '__main__':
    main()
