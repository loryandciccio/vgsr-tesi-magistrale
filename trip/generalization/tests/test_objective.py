"""Objective and variable-length plans (amendment v1.2), on a toy written for this test.

Toy (not from any dataset): choose up to three delivery jobs, no job twice, total
weight within the capacity, maximize total value. Plans have variable length: a plan
may use fewer than three jobs, the remaining cells being deliberately empty.
"""
from pathlib import Path
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from gplan.dsl import SpecError  # noqa: E402
from gplan.model import Meter, PolicyModel  # noqa: E402
from gplan.onboard import judge  # noqa: E402
from gplan.planner import Planner  # noqa: E402
from gplan.repair import global_repair, repair  # noqa: E402
from gplan.rules import fill_tail  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan.verify import objective_value, rank, verify  # noqa: E402

JOB = ['row', ['cell', 'job', ['var', 'i']]]
SPEC = {
    'name': 'deliveries', 'description': 'Pick delivery jobs within the capacity; maximize the total value.',
    'requirements': {'capacity': {'type': 'number', 'description': 'max total weight', 'source': 'context'}},
    'catalogs': {'jobs': {'key': 'id', 'fields': ['id', 'value', 'weight']}},
    'dims': {'k': ['const', 3]},
    'slots': {'job': {'dim': 'k', 'kind': 'ref', 'catalog': 'jobs'}},
    'constraints': [
        {'id': 'no_repeat', 'check': ['distinct', 'i', 'k', ['cell', 'job', ['var', 'i']]]},
        {'id': 'capacity', 'label': 'total weight within capacity',
         'check': ['le', ['sum', 'i', 'k', ['default', ['get', JOB, 'weight'], ['const', 0]]], ['req', 'capacity']]},
    ],
    'objective': {'sense': 'max', 'label': 'total value',
                  'value': ['sum', 'i', 'k', ['default', ['get', JOB, 'value'], ['const', 0]]]},
}
CATALOGS = {'jobs': [dict(id='A', value=1, weight=1), dict(id='B', value=5, weight=2),
                     dict(id='C', value=4, weight=2), dict(id='D', value=9, weight=9)]}
REQS = {'capacity': 4}


def model(improve=True):
    """Builds a poor first plan (only the cheapest job); asked to improve, it takes the best candidate."""
    def policy(task, p):
        if task == 'extract':
            return {}
        if task == 'decide':
            rows = p['candidates'].get('job') or []
            if improve and any('Objective' in f for f in p['feedback']):
                return {'job': max(rows, key=lambda r: r['value'])['id'] if rows else None}
            return {'job': 'A' if p['step']['index'] == 1 and rows else None}
        if task in ('replan', 'direct'):
            if improve and any('Objective' in f for f in p['feedback']):
                return {'job[1]': 'B', 'job[2]': 'C', 'job[3]': None}
            return {'job[1]': 'A', 'job[2]': None, 'job[3]': None}
        raise AssertionError(task)
    return Meter(PolicyModel(policy))


class ObjectiveTests(unittest.TestCase):
    def setUp(self):
        self.spec = Spec.from_dict(SPEC)

    def test_objective_is_type_checked(self):
        for bad in ({'sense': 'most', 'value': ['const', 1]}, {'sense': 'max'},
                    {'sense': 'max', 'value': ['cell', 'nope', ['const', 1]]}):
            with self.assertRaises(SpecError):
                Spec.from_dict(dict(SPEC, objective=bad))

    def test_rank_puts_validity_before_the_objective(self):
        valid_low = {'job[1]': 'A', 'job[2]': None, 'job[3]': None}
        valid_high = {'job[1]': 'B', 'job[2]': 'C', 'job[3]': None}
        invalid_higher = {'job[1]': 'D', 'job[2]': None, 'job[3]': None}       # value 9, weight 9 > 4
        r = {name: rank(self.spec, CATALOGS, REQS, p, verify(self.spec, CATALOGS, REQS, p))
             for name, p in dict(low=valid_low, high=valid_high, bad=invalid_higher).items()}
        self.assertEqual(objective_value(self.spec, CATALOGS, REQS, valid_high), 9)
        self.assertLess(r['high'], r['low'])
        self.assertLess(r['low'], r['bad'])

    def test_without_objective_rank_is_the_plain_score(self):
        plain = Spec.from_dict({k: v for k, v in SPEC.items() if k != 'objective'})
        p = {'job[1]': 'A', 'job[2]': None, 'job[3]': None}
        self.assertEqual(rank(plain, CATALOGS, REQS, p, verify(plain, CATALOGS, REQS, p)), (0, 0))

    def test_selective_improvement_raises_the_objective_and_keeps_validity(self):
        planner = Planner(self.spec, model())
        run = planner.construct('deliveries', CATALOGS, REQS)
        self.assertEqual(objective_value(self.spec, CATALOGS, REQS, run.plan), 1)
        result = repair(planner, run, 'cost_aware', improve_rounds=3)
        self.assertTrue(result.recovered)
        self.assertGreater(objective_value(self.spec, CATALOGS, REQS, result.plan), 1)
        self.assertTrue(all(t['phase'] == 'improve' for t in result.trace))
        self.assertTrue(any(t['accepted'] for t in result.trace))

    def test_global_improvement(self):
        planner = Planner(self.spec, model())
        run = planner.direct('deliveries', CATALOGS, REQS)
        result = global_repair(planner, run, improve_rounds=1)
        self.assertEqual(objective_value(self.spec, CATALOGS, REQS, result.plan), 9)

    def test_no_improvement_is_rejected(self):
        planner = Planner(self.spec, model(improve=False))
        run = planner.construct('deliveries', CATALOGS, REQS)
        result = repair(planner, run, 'cost_aware', improve_rounds=2)
        self.assertEqual(result.plan, run.plan)                    # equal objective: not strictly better
        self.assertFalse(any(t['accepted'] for t in result.trace))

    def test_variable_length_tail_is_empty(self):
        self.assertEqual(fill_tail(self.spec, CATALOGS, REQS, {'job[1]': 'B'}),
                         {'job[1]': 'B', 'job[2]': None, 'job[3]': None})
        self.assertEqual(fill_tail(self.spec, CATALOGS, REQS, {}), {})   # nothing read: still missing

    def test_judge_compares_the_objective_with_gold(self):
        gold = {'job[1]': 'B', 'job[2]': 'C'}                               # value 9
        self.assertTrue(judge(self.spec, CATALOGS, REQS, {'job[1]': 'C', 'job[2]': 'B'}, gold))
        self.assertFalse(judge(self.spec, CATALOGS, REQS, {'job[1]': 'B'}, gold))           # valid, worse
        self.assertFalse(judge(self.spec, CATALOGS, REQS, {'job[1]': 'D'}, gold))           # invalid
        self.assertTrue(judge(self.spec, CATALOGS, REQS, {'job[1]': 'B'}, None))            # no gold: validity


if __name__ == '__main__':
    unittest.main()
