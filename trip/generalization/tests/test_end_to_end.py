"""End-to-end offline tests: manifest -> ingestion -> plan -> verify -> repair -> export, four benchmarks."""
import json
from pathlib import Path
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from domains import blocksworld, car, meetings, travel  # noqa: E402
from gplan.benchmark import Benchmark  # noqa: E402
from gplan.decompose import decompose  # noqa: E402
from gplan.export import export  # noqa: E402
from gplan.fake import greedy_model  # noqa: E402
from gplan.ingest import ground_actions, infer_schema, map_catalogs, parse_context  # noqa: E402
from gplan.model import ChatBackend, Meter  # noqa: E402
from gplan.pipeline import official_inputs, run_campaign  # noqa: E402
from gplan.planner import Planner  # noqa: E402
from gplan.repair import repair  # noqa: E402
from gplan.verify import score, verify  # noqa: E402

BENCH = GEN/'domains/benchmarks'
NAMES = ('travel', 'meetings', 'car', 'blocksworld')


def load(name):
    return Benchmark.load(BENCH/name/'benchmark.json')


def oracle(inst):
    return greedy_model({inst.query: inst.raw.get('_oracle_extraction', {})})


def canon(rows):
    return sorted(json.dumps(r, sort_keys=True) for r in rows)


class IngestionTests(unittest.TestCase):
    def test_shapes_are_detected(self):
        md = '| a | b |\n|---|---|\n| 1 | x |'
        self.assertEqual(parse_context(md)[0], {'table': [{'a': '1', 'b': 'x'}]})
        self.assertEqual(parse_context('a,b\n1,x\n')[0], {'table': [{'a': '1', 'b': 'x'}]})
        self.assertEqual(parse_context({'t': [{'a': 1}]})[0], {'t': [{'a': 1}]})
        sections = [{'Description': 'S', 'Content': md}, {'Description': 'Note', 'Content': 'free text'}]
        tables, issues = parse_context(repr(sections))
        self.assertEqual(tables['S'], [{'a': '1', 'b': 'x'}])
        self.assertEqual(tables['Note'], [{'text': 'free text'}])  # kept, and reported
        self.assertEqual(issues, ['Note: kept as text'])

    def test_rules_capture_groups_and_numbers(self):
        tables = {'Hotels in Rome': [{'name': 'Inn', 'price': '$1,200'}], 'Other': []}
        spec_catalogs = {'hotels': {'key': 'name', 'fields': ['name', 'city', 'price']}}
        rules = [{'match': 'Hotels in (?P<city>.+)', 'catalog': 'hotels', 'key': '{name}, {city}', 'numbers': ['price']}]
        cats, unmatched = map_catalogs(tables, rules, spec_catalogs)
        self.assertEqual(cats['hotels'], [{'name': 'Inn, Rome', 'city': 'Rome', 'price': 1200}])
        self.assertEqual(unmatched, ['Other'])

    def test_schema_inference_finds_key_candidates(self):
        s = infer_schema({'cars': car.CATALOGS['cars']})['cars']
        self.assertIn('model', s['key_candidates'])
        self.assertIn('price', s['numeric'])

    def test_strips_grounding(self):
        rows = ground_actions(['a', 'b'], blocksworld.SCHEMAS)
        self.assertEqual(len(rows), 8)
        stack = next(r for r in rows if r['name'] == 'stack a b')
        self.assertEqual(stack['pre'], ['clear b', 'holding a'])

    def test_manifests_reproduce_the_reference_catalogs(self):
        for name, mod in (('travel', travel), ('meetings', meetings), ('car', car)):
            inst = load(name).instances()[0]
            for catalog, rows in mod.CATALOGS.items():
                self.assertEqual(canon(inst.catalogs[catalog]), canon(rows), (name, catalog))
            self.assertEqual(inst.issues, [], name)


class ExportTests(unittest.TestCase):
    def test_travelplanner_day_format(self):
        b = load('travel')
        inst = b.instances()[0]
        text = export(b.spec, inst.catalogs, travel.REQS, _derived(b, inst, travel.REQS, travel.GOLD), b.export_template)
        self.assertTrue(text.startswith('Travel Plan:\nDay 1:\nCurrent City: from Rome to Milan\nTransportation: T2'))
        self.assertIn('Attraction: Castello Sforzesco;Pinacoteca di Brera', text)
        self.assertIn('Day 3:\nCurrent City: from Milan to Rome', text)

    def test_pddl_plan_format(self):
        b = load('blocksworld')
        inst = b.instances()[0]
        reqs = dict(inst.constants)
        plan = _derived(b, inst, reqs, {'action[1]': 'pick-up a', 'action[2]': None})  # states are filled too
        text = export(b.spec, inst.catalogs, reqs, plan, b.export_template)
        self.assertEqual(text, '(pick-up a)\n')


def _derived(bench, inst, reqs, plan):
    from gplan.induce import _with_derivations
    return _with_derivations(bench.spec, inst.catalogs, reqs, plan)


class PipelineTests(unittest.TestCase):
    def test_every_benchmark_runs_end_to_end(self):
        for name in NAMES:
            campaign = run_campaign(load(name), oracle, conditions=['direct', 'guards', 'chain', 'auto', 'none'],
                                    arms=['global', 'coverage', 'cost_aware', 'ratio', 'cost_aware+fallback'])
            ep = campaign['episodes'][0]
            self.assertTrue(ep['conditions']['guards']['construction']['no_fail'], name)
            self.assertEqual(len(official_inputs(campaign, 'guards')), len(campaign['episodes']))
            self.assertFalse(campaign['official']['executed'])
            json.dumps(campaign, default=str)  # serialisable record

    def test_gold_plans_pass_every_spec(self):
        for name in NAMES:
            b = load(name)
            for inst in b.instances():
                if inst.gold is None:
                    continue
                reqs = {**{k: inst.raw.get('_oracle_extraction', {}).get(k, {}).get('value') for k in b.spec.requirements},
                        **inst.constants}
                reqs = {k: (v if v is not None else b.spec.requirements[k].get('default')) for k, v in reqs.items()
                        if k in b.spec.requirements}
                findings = verify(b.spec, inst.catalogs, reqs, _derived(b, inst, reqs, inst.gold))
                self.assertEqual(score(findings), (0, 0), (name, inst.id, [f.label for f in findings if f.state != 'PASS']))

    def test_direct_baseline_is_one_call_and_selective_repair_recovers_it(self):
        ep = run_campaign(load('car'), oracle, conditions=['direct'], arms=['cost_aware'])['episodes'][0]
        rec = ep['conditions']['direct']
        self.assertEqual(rec['construction']['cost']['calls'], 1)
        self.assertFalse(rec['construction']['no_fail'])
        self.assertTrue(rec['repair']['cost_aware']['no_fail'])


class ActionPlanningTests(unittest.TestCase):
    def setUp(self):
        self.b = load('blocksworld')
        self.inst = self.b.instances()[0]
        self.reqs = dict(self.inst.constants)

    def test_state_dependencies_are_derived(self):
        g = decompose(self.b.spec, self.inst.catalogs, self.reqs, 'guards')
        self.assertIn(('state[1]', 'action[2]'), g.guard_edges)
        self.assertIn(('action[1]', 'state[1]'), g.guard_edges)
        self.assertIn(('state[1]', 'state[2]'), g.guard_edges)

    def test_wrong_action_is_repaired_with_one_call(self):
        planner = Planner(self.b.spec, Meter(greedy_model(mistakes={'action[2]': {'action': 'put-down a'}})))
        run = planner.construct(self.inst.query, self.inst.catalogs, self.reqs)
        self.assertEqual({f.cid for f in verify(self.b.spec, run.catalogs, run.reqs, run.plan) if f.state == 'FAIL'},
                         {'goal'})
        result = repair(planner, run, 'cost_aware')
        self.assertTrue(result.recovered)
        self.assertEqual((result.trace[0]['targets'], result.trace[0]['actual_calls']), (['action[2]'], 1))

    def test_missing_context_requirement_is_reported(self):
        reqs, issues = Planner(self.b.spec, greedy_model()).extract('x', {'init': [], 'goal': []})
        self.assertEqual(issues, {'horizon': 'context_requirement_missing'})


class BackendTests(unittest.TestCase):
    def test_chat_backend_parses_and_records_errors(self):
        replies = iter(['```json\n{"car": "Volt Family"}\n```', 'not json'])
        backend = ChatBackend(lambda messages: next(replies))
        self.assertEqual(backend.complete('decide', {}), {'car': 'Volt Family'})
        self.assertEqual(backend.complete('decide', {}), {})
        self.assertEqual(len(backend.errors), 1)


if __name__ == '__main__':
    unittest.main()

class MissingRequirementEpisodeTests(unittest.TestCase):
    def test_failed_extraction_does_not_generate_a_valid_empty_plan(self):
        from types import SimpleNamespace
        from gplan.spec import Spec
        from gplan.model import PolicyModel
        from gplan.pipeline import official_inputs, run_episode, summarize

        spec = Spec.from_dict(dict(name='neutral', description='Extract a quantity',
                                   requirements={'quantity': {'type': 'number'}},
                                   catalogs={}, dims={}, slots={}, constraints=[]))
        bench = SimpleNamespace(spec=spec, export_template=None)
        inst = SimpleNamespace(id='case1', query='Select a quantity of 3',
                               constants={}, catalogs={}, issues=[])
        calls = []
        def empty_model(task, payload):
            calls.append(task)
            return {}
        ep = run_episode(bench, inst, PolicyModel(empty_model),
                         conditions=['direct', 'guards'], arms=['cost_aware'])
        self.assertTrue(ep['extraction_failed'])
        self.assertEqual(ep['conditions'], {})
        self.assertEqual(calls, ['extract'])
        self.assertEqual(summarize([ep])['extraction'],
                         {'total': 1, 'failed': 1, 'eligible': 0})
        self.assertEqual(official_inputs({'episodes': [ep]}, 'guards'), [])
