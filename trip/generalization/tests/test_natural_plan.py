"""NATURAL PLAN Trip Planning: format layer and spec on synthetic prompts (no dataset file used)."""
from pathlib import Path
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from domains import natural_plan_trip as npt  # noqa: E402
from formats.natural_plan import evaluator_view, oracle_extraction, parse_plan, parse_prompt  # noqa: E402
from gplan.export import export  # noqa: E402
from gplan.benchmark import Benchmark  # noqa: E402
from gplan.fake import greedy_model  # noqa: E402
from gplan.induce import validate_spec  # noqa: E402
from gplan.model import Meter  # noqa: E402
from gplan.planner import Planner  # noqa: E402
from gplan.repair import repair  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan.verify import verify  # noqa: E402

REQS = dict(cities=3, days=14)


class FormatTests(unittest.TestCase):
    def test_prompt_to_catalogs(self):
        cats, issues = parse_prompt(npt.PROMPT)
        self.assertEqual(issues, [])
        by = {c['name']: c for c in cats['cities']}
        self.assertEqual((by['Madrid']['days'], by['Madrid']['window_start'], by['Madrid']['window_end']), (7, 1, 7))
        self.assertEqual(by['Oslo']['window_start'], None)
        self.assertEqual({f['pair'] for f in cats['flights']},
                         {'Dublin|Madrid', 'Madrid|Dublin', 'Dublin|Oslo', 'Oslo|Dublin'})

    def test_unattributable_sentences_are_reported(self):
        prompt = npt.PROMPT.replace('You would like to visit Oslo for 4 days.',
                                    'You would like to visit Oslo or Dublin for 4 days.')
        _, issues = parse_prompt(prompt)
        self.assertTrue(any(i.startswith('sentence not attributed') for i in issues))
        self.assertIn('city without stay length: Oslo', issues)

    def test_directed_flights_and_window_variants(self):
        prompt = npt.PROMPT.replace('Dublin and Oslo.', 'from Dublin to Oslo.').replace(
            'between day 7 and day 11', 'during day 7 and day 11')
        cats, issues = parse_prompt(prompt)
        self.assertEqual(issues, [])
        pairs = {f['pair'] for f in cats['flights']}
        self.assertIn('Dublin|Oslo', pairs)
        self.assertNotIn('Oslo|Dublin', pairs)
        self.assertEqual({c['name']: c['window_start'] for c in cats['cities']}['Dublin'], 7)
        _, issues = parse_prompt(npt.PROMPT.replace('You would like to visit Oslo for 4 days.',
                                                    'You would like to visit Oslo for 4 days. On day 3 it rains in Oslo.'))
        self.assertTrue(any(i.startswith('day reference not parsed') for i in issues))

    def test_plan_and_requirements(self):
        self.assertEqual(parse_plan(npt.GOLDEN), {'city[1]': 'Madrid', 'city[2]': 'Dublin', 'city[3]': 'Oslo'})
        self.assertEqual(oracle_extraction(npt.PROMPT)['days']['value'], 14)


class SpecTests(unittest.TestCase):
    def setUp(self):
        self.cats, _ = parse_prompt(npt.PROMPT)
        self.ex = dict(catalogs=self.cats, reqs=REQS, plan=parse_plan(npt.GOLDEN))

    def test_gold_is_accepted_and_mutations_detected(self):
        report, _ = validate_spec(npt.SPEC, [self.ex])
        self.assertTrue(report['accept'], report)

    def test_wrong_orders_fail_for_the_right_reason(self):
        spec = Spec.from_dict(npt.SPEC)
        from gplan.induce import _with_derivations
        plan = _with_derivations(spec, self.cats, REQS, {'city[1]': 'Dublin', 'city[2]': 'Madrid', 'city[3]': 'Oslo'})
        fails = {f.ident for f in verify(spec, self.cats, REQS, plan) if f.state == 'FAIL'}
        # Dublin too early, the Madrid stay (5-11) misses the wedding (1-7), no Madrid-Oslo flight
        self.assertEqual(fails, {'event_window:1', 'event_window:2', 'direct_flight:3'})

    def test_dataset_shaped_file_runs_through_the_manifest(self):
        inst = Benchmark.load(GEN/'domains/benchmarks/natural_plan_trip/benchmark.json').instances()[0]
        self.assertEqual((inst.id, inst.gold, inst.issues), ('trip_toy_1', parse_plan(npt.GOLDEN), []))


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.cats, _ = parse_prompt(npt.PROMPT)

    def build(self, strategy, mistakes=None):
        planner = Planner(Spec.from_dict(npt.SPEC), Meter(greedy_model(mistakes=mistakes)), strategy)
        return planner, planner.construct(npt.PROMPT, self.cats, REQS)

    def test_pruning_with_derived_dates_finds_the_gold_order(self):
        _, run = self.build('guards')
        self.assertEqual({k: v for k, v in run.plan.items() if k.startswith('city')}, parse_plan(npt.GOLDEN))

    def test_export_is_read_by_the_official_evaluator_logic(self):
        b = Benchmark.load(GEN/'domains/benchmarks/natural_plan_trip/benchmark.json')
        _, run = self.build('guards')
        text = export(b.spec, self.cats, REQS, run.plan, b.export_template)
        self.assertIn('European cities for 14 days', text)
        self.assertIn('**Day 7:** Fly from Madrid to Dublin.', text)
        self.assertEqual(evaluator_view(text), [('Madrid', 7), ('Dublin', 5), ('Oslo', 4)])
        self.assertEqual(evaluator_view(npt.GOLDEN), evaluator_view(text))

    def test_wrong_city_is_repaired_with_chain(self):
        """A wrong 2nd city: the chain closure re-decides the 2nd and the 3rd stop together."""
        planner, run = self.build('chain', {'city[2]': {'city': 'Oslo'}})
        self.assertTrue(any(f.state == 'FAIL' for f in verify(planner.spec, run.catalogs, run.reqs, run.plan)))
        result = repair(planner, run, 'cost_aware')
        self.assertTrue(result.recovered)
        self.assertEqual({k: v for k, v in result.plan.items() if k.startswith('city')}, parse_plan(npt.GOLDEN))

if __name__ == '__main__':
    unittest.main()
