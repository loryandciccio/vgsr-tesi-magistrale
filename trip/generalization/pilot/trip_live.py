"""Small live pilot on NATURAL PLAN Trip (development benchmark): onboarding, then a few plans.

    python3 -m pilot.trip_live --protocol pilot/trip_live_protocol.json --out DIR \
        --model-factory live.backend:from_environment

Offline dry run: ``--model-factory pilot.trip_live:fake_model`` (reference proposals and
the deterministic stand-in; no network). Everything is written once into ``--out``.
"""
import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path

from domains import natural_plan_trip as npt
from formats.natural_plan import evaluator_view, oracle_extraction
from gplan.benchmark import Benchmark
from gplan.fake import greedy_model
from gplan.model import PolicyModel
from gplan.onboard import Onboarding
from gplan.pipeline import run_episode, summarize
from lobo.blind import rank

GEN = Path(__file__).resolve().parents[1]
ROOT = Path(os.environ.get('GPLAN_REPO_ROOT') or GEN.parent)  # data/results outside a worktree


def official(record, text):
    """NATURAL PLAN Trip exact match on the (city, stay) sequence (see formats/natural_plan.py)."""
    stays = [x for x in record['cities'].split('**') if x]
    days = [int(x) for x in record['durations'].split('**') if x]
    parsed = evaluator_view(text)
    return len(parsed) >= len(stays) and all(parsed[i] == (stays[i], days[i]) for i in range(len(stays)))


def fake_model():
    template = {'format': 'text', 'per': 'stop', 'separator': '\n', 'empty': '',
                'header': 'Here is the trip plan for visiting the {cities} European cities for {days} days:\n\n',
                'block': '{flight}**Day {start}-{end}:** Visiting {city} for {stay} days.'}
    reference = {'onboard_fields': {'id': 'id', 'query': 'prompt_0shot', 'gold': 'golden_plan'},
                 'onboard_spec': npt.SPEC, 'onboard_extract': {'rules': npt.EXTRACT},
                 'onboard_read': {'rules': npt.READ_GOLD}, 'onboard_export': template}
    greedy = greedy_model()

    def policy(task, payload):
        if task in reference:
            return reference[task]
        if task == 'extract':
            return oracle_extraction(payload['request'])
        return greedy.policy(task, payload)
    return PolicyModel(policy)


def _load(ref):
    module, func = ref.split(':')
    return getattr(importlib.import_module(module), func)


def run(protocol_path, out_dir, model):
    p = json.loads(Path(protocol_path).read_text(encoding='utf-8'))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=False)
    raw = (ROOT/p['data_file']).read_bytes()
    if not hashlib.sha256(raw).hexdigest().startswith(p['data_sha256']):
        raise RuntimeError('data file differs from the protocol')
    records = [dict(id=k, **v) for k, v in json.loads(raw).items()]
    order = rank([r['id'] for r in records], p['seed'])
    by_id = {r['id']: r for r in records}
    dev = [by_id[i] for i in order[:p['dev_size']]]
    plan_records = [by_id[i] for i in order[p['dev_size']:p['dev_size'] + p['planning_records']]]
    field = p['graded_field']
    graded = [(r, r[field], int(official(r, r[field]))) for r in dev]
    result = Onboarding(model, dev, p['description_given_to_model'], evaluator=official, graded=graded,
                        rounds=p['rounds_per_proposal']).run()
    summary = dict(protocol_sha256=hashlib.sha256(Path(protocol_path).read_bytes()).hexdigest(),
                   dev=len(dev), accepted=result['accepted'], failed_phase=result['failed_phase'],
                   gates=[(h['task'], h['round'], h['accepted']) for h in result['history']],
                   onboarding_cost=result['cost'])
    with (out/'onboarding_history.json').open('x', encoding='utf-8') as f:
        json.dump(result['history'], f, indent=1, default=str)
    if result['accepted']:
        with (out/'manifest.json').open('x', encoding='utf-8') as f:
            json.dump(result['manifest'], f, indent=1, ensure_ascii=False)
        bench = Benchmark(result['manifest'], GEN)
        episodes = [run_episode(bench, inst, model, conditions=p['conditions'], arms=p['arms'],
                                max_rounds=p['max_rounds'], call_budget=p['call_budget_per_repair'],
                                improve_rounds=p['improve_rounds'])
                    for inst in bench.instances(records=plan_records)]
        grades = []
        for ep in episodes:                                    # all planning is over before any grade
            rec = by_id[ep['id']]
            if ep.get('extraction_failed'):
                for cond in p['conditions']:
                    grades.append(dict(id=ep['id'], condition=cond, arm=None,
                                       official=False, status='extraction_failed'))
                continue
            for cond, r in ep['conditions'].items():
                grades.append(dict(id=ep['id'], condition=cond, arm=None,
                                   official=official(rec, r['construction']['export'])))
                for arm, a in r['repair'].items():
                    grades.append(dict(id=ep['id'], condition=cond, arm=arm, official=official(rec, a['export'])))
        with (out/'episodes.jsonl').open('x', encoding='utf-8') as f:
            for ep in episodes:
                f.write(json.dumps(ep, default=str) + '\n')
        summary.update(attempted_records=len(episodes),
                       planned=sum(not ep['extraction_failed'] for ep in episodes),
                       extraction_failed=sum(ep['extraction_failed'] for ep in episodes),
                       planning=summarize(episodes), official=grades)
    summary.update(model_errors=getattr(model, 'errors', None), model_usage=getattr(model, 'usage', None))
    with (out/'summary.json').open('x', encoding='utf-8') as f:
        json.dump(summary, f, indent=1, default=str)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser()
    for name in ('protocol', 'out', 'model-factory'):
        ap.add_argument('--' + name, required=True)
    a = ap.parse_args(argv)
    s = run(a.protocol, a.out, _load(a.model_factory)())
    print(json.dumps({k: s.get(k) for k in ('accepted', 'failed_phase', 'onboarding_cost', 'planned', 'official',
                                            'model_usage')}, indent=1, default=str))


if __name__ == '__main__':
    main()
