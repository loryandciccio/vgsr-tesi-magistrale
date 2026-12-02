"""Onboarding gates on the real NATURAL PLAN Trip file, offline, with a dev/held-out split.

The proposer is scripted with the reference artifacts (no model call): this checks
the gates and the rules-only path on real data, not a model's ability to propose.
Dev = first 100 examples (gates, incl. agreement on the Gemini answers); held-out =
the other 1500 (parse issues, gold soundness, agreement), through the onboarded
manifest only (``gplan.rules`` parser, no Python format code).
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys

GEN = Path(__file__).resolve().parents[1]
ROOT = Path(os.environ.get('GPLAN_REPO_ROOT') or GEN.parent)  # data/results outside a worktree
sys.path.insert(0, str(GEN))

from domains import natural_plan_trip as npt  # noqa: E402
from formats.natural_plan import evaluator_view, oracle_extraction  # noqa: E402
from gplan.benchmark import Benchmark  # noqa: E402
from gplan.induce import _with_derivations  # noqa: E402
from gplan.model import PolicyModel  # noqa: E402
from gplan.onboard import Onboarding  # noqa: E402
from gplan.rules import consistent, read_output  # noqa: E402
from gplan.verify import verify  # noqa: E402

DATA = ROOT/'data/natural_plan/trip_planning.json'
OUT = ROOT/'results/natural_plan_trip_onboarding_check_20261119/run2_read_stated_days'
TEMPLATE = {'format': 'text', 'per': 'stop', 'separator': '\n', 'empty': '',
            'header': 'Here is the trip plan for visiting the {cities} European cities for {days} days:\n\n',
            'block': '{flight}**Day {start}-{end}:** Visiting {city} for {stay} days.'}
REFERENCE = {'onboard_fields': {'id': 'id', 'query': 'prompt_0shot', 'gold': 'golden_plan'},
             'onboard_spec': npt.SPEC, 'onboard_extract': npt.EXTRACT, 'onboard_read': npt.READ_GOLD,
             'onboard_export': TEMPLATE}


def official(record, text):
    stays = [x for x in record['cities'].split('**') if x]
    days = [int(x) for x in record['durations'].split('**') if x]
    parsed = evaluator_view(text)
    return len(parsed) >= len(stays) and all(parsed[i] == (stays[i], days[i]) for i in range(len(stays)))


def main():
    raw = DATA.read_bytes()
    records = [dict(id=k, **v) for k, v in json.loads(raw).items()]
    dev, held = records[:100], records[100:]
    model = PolicyModel(lambda task, p: oracle_extraction(p['request']) if task == 'extract' else REFERENCE[task])
    graded = [(r, r['pred_5shot_pro'], int(official(r, r['pred_5shot_pro']))) for r in dev]
    result = Onboarding(model, dev, 'NATURAL PLAN trip planning', evaluator=official, graded=graded).run()
    summary = dict(data_sha256=hashlib.sha256(raw).hexdigest(), dev=len(dev), held_out=len(held),
                   accepted=result['accepted'], failed_phase=result['failed_phase'],
                   gates=[(h['task'], h['round'], h['accepted']) for h in result['history']],
                   dev_agreement=next(h['report'] for h in result['history'] if h['task'] == 'agreement'))
    if result['accepted']:
        bench = Benchmark(result['manifest'], GEN)
        spec = bench.spec
        c = Counter()
        for inst in bench.instances(records=held):
            r = inst.raw
            reqs = {k: v['value'] for k, v in oracle_extraction(inst.query).items()}
            c['parse_clean'] += not inst.issues
            gold = _with_derivations(spec, inst.catalogs, reqs, inst.gold)
            c['gold_all_pass'] += all(f.state == 'PASS' for f in verify(spec, inst.catalogs, reqs, gold))
            cells = read_output(r['pred_5shot_pro'], bench.manifest['read_gold'])
            wanted = [f'city[{k}]' for k in range(1, reqs['cities'] + 1)]
            known = set(spec.cells(inst.catalogs, reqs))
            plan, wrong = consistent(spec, inst.catalogs, reqs, {c: v for c, v in cells.items() if c in known})
            ok = all(w in cells for w in wanted) and not wrong and all(
                f.state == 'PASS' for f in verify(spec, inst.catalogs, reqs, plan))
            em = official(r, r['pred_5shot_pro'])
            c[f'official={int(em)},generic={int(ok)}'] += 1
        summary['held_out'] = dict(c)
    OUT.mkdir(parents=True, exist_ok=False)
    with (OUT/'findings.json').open('x', encoding='utf-8') as s:
        json.dump(dict(summary, limits=[
            'Scripted proposer = hand-written reference artifacts; no model proposed anything.',
            'Requirements from a regex oracle, not from model extraction.',
            'The event-window rule was chosen on this test file (see the reference check report).']),
            s, indent=1, default=str)
    print(json.dumps(summary, indent=1, default=str))


if __name__ == '__main__':
    main()
