"""Automatic onboarding, offline: a scripted proposer stands in for the model.

The proposer first returns flawed artifacts (a missing extraction variant, a too-lenient
event rule, an export without flight lines), then the reference ones. The test shows
that each gate rejects the flaw for the right reason and that the accepted manifest
runs end to end. It does not show that a real model proposes good artifacts.
"""
import copy
from pathlib import Path
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from domains import natural_plan_trip as npt  # noqa: E402
from formats.natural_plan import evaluator_view, oracle_extraction  # noqa: E402
from gplan.benchmark import Benchmark  # noqa: E402
from gplan.fake import greedy_model  # noqa: E402
from gplan.model import PolicyModel  # noqa: E402
from gplan.onboard import Onboarding  # noqa: E402
from gplan.pipeline import run_episode  # noqa: E402

R1 = dict(id='r1', prompt_0shot=npt.PROMPT.replace('Dublin and Madrid, Dublin and Oslo.',
                                                    'Dublin and Madrid, Dublin and Oslo, Madrid and Oslo.'),
          golden_plan=npt.GOLDEN.replace('Visiting Madrid', 'Arriving in Madrid and visit Madrid'))
R2 = dict(id='r2', prompt_0shot=(
    'You plan to visit 3 European cities for 9 days in total. You only take direct flights to commute between '
    'cities. You plan to stay in Rome for 3 days. During day 1 and day 3, you have to attend a conference in Rome. '
    'You want to spend 4 days in Paris. You would like to visit Vienna for 4 days.\n\n'
    'Here are the cities that have direct flights:\nfrom Rome to Paris, Paris and Vienna.\n\n'
    'Find a trip plan of visiting the cities for 9 days by taking direct flights to commute between them.'),
    golden_plan=('Here is the trip plan for visiting the 3 European cities for 9 days:\n\n'
                 '**Day 1-3:** Arriving in Rome and visit Rome for 3 days.\n**Day 3:** Fly from Rome to Paris.\n'
                 '**Day 3-6:** Visit Paris for 4 days.\n**Day 6:** Fly from Paris to Vienna.\n'
                 '**Day 6-9:** Visit Vienna for 4 days.'))
# Overlaps the Dublin window (7-11) only on days 10-11: valid under "overlap", wrong under "contain".
OVERLAP_ONLY = ('**Day 1-7:** Visit Madrid for 7 days.\n**Day 7:** Fly from Madrid to Oslo.\n'
                '**Day 7-10:** Visit Oslo for 4 days.\n**Day 10:** Fly from Oslo to Dublin.\n'
                '**Day 10-14:** Visit Dublin for 5 days.')
GRADED = [(R1, OVERLAP_ONLY, 0), (R1, R1['golden_plan'], 1), (R2, R2['golden_plan'], 1)]

LENIENT = copy.deepcopy(npt.SPEC)
LENIENT['constraints'][-1]['check'] = ['and', ['le', ['cell', 'start', ['var', 'k']], npt.CITY('window_end')],
                                       ['ge', ['cell', 'end', ['var', 'k']], npt.CITY('window_start')]]
TEMPLATE = {'format': 'text', 'per': 'stop', 'separator': '\n', 'empty': '',
            'header': 'Here is the trip plan for visiting the {cities} European cities for {days} days:\n\n',
            'block': '{flight}**Day {start}-{end}:** Visiting {city} for {stay} days.'}
NO_FLIGHTS = dict(TEMPLATE, block='**Day {start}-{end}:** Visiting {city} for {stay} days.')

PROPOSALS = {
    'onboard_fields': [{'id': 'id', 'query': 'prompt_0shot', 'gold': 'golden_plan'}],
    'onboard_spec': [LENIENT, npt.SPEC],
    'onboard_spec_edit': [npt.SPEC],          # a full spec in an edit answer replaces the current one
    'onboard_extract': [[r for r in npt.EXTRACT if 'During' not in r['pattern']], npt.EXTRACT],
    'onboard_read': [npt.READ_GOLD],
    'onboard_export': [NO_FLIGHTS, TEMPLATE],
}


def proposer():
    calls = {}

    def policy(task, payload):
        if task == 'extract':
            return oracle_extraction(payload['request'])
        options = PROPOSALS[task]
        calls[task] = calls.get(task, 0) + 1
        return options[min(calls[task], len(options)) - 1]
    return PolicyModel(policy)


def evaluator(record, text):
    return evaluator_view(text) == evaluator_view(record['golden_plan'])


class OnboardingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = Onboarding(proposer(), [R1, R2], 'Plan a multi-city trip with direct flights.',
                                evaluator=evaluator, graded=GRADED).run()
        cls.log = [(h['task'], h['round'], h['accepted']) for h in cls.result['history']]

    def test_accepted_after_rejections(self):
        self.assertTrue(self.result['accepted'], self.log)

    def test_missing_extraction_variant_is_caught_by_number_coverage(self):
        first = next(h for h in self.result['history'] if h['task'] == 'onboard_extract')
        self.assertFalse(first['accepted'])
        self.assertTrue(any('matched by no rule' in e for e in first['report']['errors']))

    def test_lenient_rule_passes_gold_but_fails_agreement(self):
        soundness = [h for h in self.result['history'] if h['task'] == 'soundness']
        agreement = [h for h in self.result['history'] if h['task'] == 'agreement']
        self.assertTrue(soundness[0]['accepted'])             # gold alone cannot see it
        self.assertFalse(agreement[0]['accepted'])            # the graded wrong answer does
        self.assertEqual(agreement[0]['report']['verifier_pass_grade_0'], 1)
        self.assertTrue(agreement[-1]['accepted'])

    def test_export_without_flight_lines_is_rejected(self):
        exports = [h for h in self.result['history'] if h['task'] == 'onboard_export']
        self.assertEqual([h['accepted'] for h in exports], [False, True])

    def test_onboarded_manifest_runs_end_to_end(self):
        bench = Benchmark(self.result['manifest'], GEN)
        inst = bench.instances(records=[R2])[0]
        self.assertEqual(inst.issues, [])
        self.assertEqual({c: v for c, v in inst.gold.items() if c.startswith('city')},
                         {'city[1]': 'Rome', 'city[2]': 'Paris', 'city[3]': 'Vienna'})
        self.assertEqual((inst.gold['start[2]'], inst.gold['end[3]']), (3, 9))  # stated days are read too
        ep = run_episode(bench, inst, greedy_model({R2['prompt_0shot']: oracle_extraction(R2['prompt_0shot'])}),
                         conditions=['guards'], arms=[])
        export = ep['conditions']['guards']['construction']['export']
        self.assertEqual(evaluator_view(export), evaluator_view(R2['golden_plan']))

    def test_answer_with_wrong_days_is_rejected(self):
        from gplan.rules import consistent, read_output
        bench = Benchmark(self.result['manifest'], GEN)
        inst = bench.instances(records=[R2])[0]
        reqs = {k: v['value'] for k, v in oracle_extraction(R2['prompt_0shot']).items()}
        wrong_days = R2['golden_plan'].replace('Day 3-6', 'Day 3-7')
        _, contradictions = consistent(bench.spec, inst.catalogs, reqs, read_output(wrong_days, npt.READ_GOLD))
        self.assertEqual(contradictions, ['end[2]'])

    def test_cost_is_recorded(self):
        self.assertGreater(self.result['cost']['total_calls'], 0)


if __name__ == '__main__':
    unittest.main()
