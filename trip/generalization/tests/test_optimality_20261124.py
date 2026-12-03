"""Objective reporting and reference optimum (check of 24/11/2026; offline only, synthetic data).

* ``certificate_table(objective=True)`` adds the kernel's exact objective of the final state
  and of S0 and the construction search outcome; the default rows are unchanged.
* ``optimality_table`` compares them, after the run, with a reference optimum from outside
  the run: valid plan, best found and optimum reached stay three different things.
* ``exact.spec_optimum`` is such a reference on small instances: the optimum with respect to
  the spec, by kernel enumeration. On the lab of ``test_lab_check_20261124`` it agrees with the
  independent evaluator, also on random instances.
"""
from pathlib import Path
import random
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))
sys.path.insert(0, str(GEN / 'tests'))

from gplan import experiment as X  # noqa: E402
from gplan.exact import spec_optimum  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from test_lab_check_20261124 import (CATALOGS, REQS, all_plans, brute_best, independent,  # noqa: E402
                                     random_lab, spec)


class SpecOptimum(unittest.TestCase):

    def test_the_lab_optimum_is_the_independent_one(self):
        r = spec_optimum(Spec.from_dict(spec(objective=True)), CATALOGS, REQS)
        self.assertEqual((r['status'], r['optimum'], r['plans']), ('exact', 11, 4096))
        self.assertEqual(r['valid'], sum(independent(p)[0] for p in all_plans()))
        self.assertTrue(all(independent(p) == (True, 11) for p in r['best_plans']))

    def test_class_random_labs(self):
        rng = random.Random('optimality_20261124')
        S = Spec.from_dict(spec(objective=True))
        for n in range(4):
            cats, reqs = random_lab(rng)
            # at most 2 alternatives per op: the enumeration tries every catalog row in every cell
            cats = dict(cats, alts=[r for r in cats['alts'] if r['id'][1] in 'ab'])
            r = spec_optimum(S, cats, reqs)
            self.assertEqual(r['status'], 'exact')
            # spec_optimum enumerates every catalog row per cell, the evaluator the rows of the op
            self.assertEqual(r['optimum'], brute_best(cats, reqs), (n, cats, reqs))

    def test_limits_are_explicit(self):
        S = Spec.from_dict(spec(objective=True))
        self.assertEqual(spec_optimum(S, CATALOGS, REQS, max_plans=100)['status'], 'too_large')
        for bad in (0, -1, True, 2.0):
            with self.assertRaises(ValueError):
                spec_optimum(S, CATALOGS, REQS, max_plans=bad)
        r = spec_optimum(Spec.from_dict(spec(objective=False, mandatory=True)), CATALOGS, REQS)
        self.assertEqual((r['status'], r['optimum'], r['valid']), ('no_objective', None, 8))
        bag = Spec.from_dict(dict(name='bag', description='bag', requirements={},
                                  catalogs={'items': {'key': 'id', 'fields': ['id']}}, dims={},
                                  slots={'bag': {'kind': 'ref', 'catalog': 'items', 'many': True}},
                                  constraints=[], objective=dict(sense='max', value=['size_of', ['cell', 'bag']])))
        self.assertEqual(spec_optimum(bag, {'items': [dict(id='A')]}, {})['status'], 'not_enumerable')


def state(objective, kernel_pass=True, calls=1):
    return dict(kernel=dict(kernel_pass=kernel_pass, state='OPERATIONAL_PASS' if kernel_pass else 'REJECTED',
                            objective=objective), cost=dict(calls=calls))


def results():
    def ep(i, s0, final, outcome):
        construction = dict(state(s0[0], s0[1]), search=dict(outcome=outcome))
        return dict(id=i, conditions={'guards': dict(construction=construction,
                                                     repair={} if final is None else {'global': state(*final)})})
    episodes = [ep('e1', (6, True), (11, True), 'budget_exhausted'),     # improved to the optimum
                ep('e2', (6, True), (8, True), 'best_found'),            # valid, best found, not optimal
                ep('e3', (None, False), (None, False), 'no_alternative'),  # invalid
                ep('e4', ('21/2', True), ('23/2', True), 'best_found'),  # exact fractions, min sense
                ep('e5', (12, True), (12, True), 'best_found')]          # better than the reference
    return {'main/lab': dict(preregistration=dict(pipeline=dict(arms=['global'], conditions=['guards']),
                                                  primary_metric='kernel_pass'), episodes=episodes)}


REFS = {'e1': dict(optimum=11, sense='max', source='spec_optimum'),
        'lab/e2': dict(optimum=11, sense='max', source='spec_optimum'),
        'e3': dict(optimum=11, sense='max', source='spec_optimum'),
        'e4': dict(optimum='21/2', sense='min', source='independent'),
        'e5': dict(optimum=11, sense='max', source='wrong')}


class Reporting(unittest.TestCase):

    def test_default_rows_are_unchanged(self):
        rows = X.certificate_table(results())
        self.assertFalse({'objective', 's0_objective', 'search_outcome'} & set(rows[0]))

    def test_objective_columns(self):
        rows = {r['episode']: r for r in X.certificate_table(results(), objective=True)}
        self.assertEqual((rows['e1']['objective'], rows['e1']['s0_objective'], rows['e1']['search_outcome']),
                         (11, 6, 'budget_exhausted'))

    def test_valid_best_found_and_optimum_stay_apart(self):
        rows = {r['episode']: r for r in X.optimality_table(results(), REFS)}
        e1, e2, e3, e4, e5 = (rows[k] for k in ('e1', 'e2', 'e3', 'e4', 'e5'))
        self.assertEqual((e1['success'], e1['optimum_reached'], e1['gap']), (True, True, 0))
        self.assertEqual((e2['success'], e2['optimum_reached'], e2['gap']), (True, False, 3))   # by benchmark key
        self.assertEqual((e3['success'], e3['optimum_reached'], e3['gap']), (False, False, None))
        self.assertEqual((e4['optimum_reached'], e4['gap']), (False, 1))                         # min: 23/2 vs 21/2
        self.assertEqual((e5['optimum_reached'], e5['better_than_reference']), (False, True))
        self.assertEqual(e1['reference_source'], 'spec_optimum')

    def test_without_a_reference_nothing_is_claimed(self):
        rows = X.optimality_table(results(), {})
        self.assertTrue(all(r['optimum_reached'] is None and r['gap'] is None for r in rows))
        with self.assertRaises(X.ExperimentError):
            X.optimality_table(results(), {'e1': dict(optimum=11)})


if __name__ == '__main__':
    unittest.main()
