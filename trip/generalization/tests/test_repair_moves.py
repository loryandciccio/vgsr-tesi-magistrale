"""R4/R5 moves beyond a single cell (opt-in, 25/11/2026; offline, scripted models).

On NATURAL PLAN Trip v1.3 the selective repair re-decided one or two ``city`` cells with the other
stops fixed: under ``distinct_cities`` the only unused city was the current one. These tests use the
Trip spec on a synthetic three-city instance (not from the dataset) where every wrong order needs
cities to move between stops: a single-cell repair cannot fix it, a swap (F1) or a reopened suffix
(F2) can. The defaults are unchanged.
"""
from pathlib import Path
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from domains.natural_plan_trip import SPEC  # noqa: E402
from gplan import repair_moves  # noqa: E402
from gplan.historical_v2 import repair_historical  # noqa: E402
from gplan.model import Meter, PolicyModel  # noqa: E402
from gplan.planner import Planner  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan.verify import score, verify  # noqa: E402

S = Spec.from_dict(SPEC)
CITIES = [dict(name='Madrid', days=7, window_start=1, window_end=7),
          dict(name='Dublin', days=5, window_start=7, window_end=11),
          dict(name='Oslo', days=4, window_start=None, window_end=None)]
PAIRS = [('Madrid', 'Dublin'), ('Dublin', 'Oslo'), ('Madrid', 'Oslo')]
CATS = {'cities': CITIES,
        'flights': [dict(pair=f'{a}|{b}', a=a, b=b) for x, y in PAIRS for a, b in ((x, y), (y, x))]}
REQS = {'cities': 3, 'days': 14}
GOLD = {'city[1]': 'Madrid', 'city[2]': 'Dublin', 'city[3]': 'Oslo'}


class Scripted:
    """S0 follows ``s0`` (no feedback); a repair call answers the gold city of its stop."""

    def __init__(self, s0):
        self.s0, self.payloads = s0, []

    def __call__(self, task, p):
        if task != 'decide':
            return {}
        self.payloads.append(p)
        step = p['step']['id']
        return {'city': GOLD[step] if p['feedback'] else self.s0[step]}


def repaired(s0, **options):
    model = Scripted(s0)
    meter = Meter(PolicyModel(model))
    planner = Planner(S, meter, 'guards', prune=False, track_provenance=True, context_provenance='evidence')
    run = planner.construct('trip toy', CATS, REQS)
    repairer = Planner(S, meter, 'guards', prune=False, track_provenance=True, context_provenance='evidence')
    before = meter.total_calls
    result = repair_historical(repairer, run, policy='P1', call_budget=12, max_rounds=12,
                               acceptance='graded', retire_unchanged=True, **options)
    return run, result, meter.total_calls - before, model


SWAPPED = {'city[1]': 'Dublin', 'city[2]': 'Madrid', 'city[3]': 'Oslo'}
ROTATED = {'city[1]': 'Oslo', 'city[2]': 'Madrid', 'city[3]': 'Dublin'}


def valid(result):
    return score(verify(S, CATS, REQS, result.plan)) == (0, 0)


class DistinctSlots(unittest.TestCase):
    def test_trip_city_is_a_distinct_group(self):
        self.assertEqual(repair_moves.distinct_slots(S), {'city'})

    def test_conditioned_or_derived_distinct_is_ignored(self):
        d = dict(SPEC, constraints=[dict(c, where=['const', True]) if c['id'] == 'distinct_cities' else c
                                    for c in SPEC['constraints']])
        self.assertEqual(repair_moves.distinct_slots(Spec.from_dict(d)), set())


class SwapOnCollision(unittest.TestCase):
    def test_without_swap_a_swapped_order_needs_a_two_target_closure(self):
        # the one-target trials leave a duplicate or the same city; only the closure of both
        # stops repairs it, after two rejected trials (4 calls instead of 1)
        run, result, calls, _ = repaired(SWAPPED)
        self.assertNotEqual(score(verify(S, CATS, REQS, run.plan)), (0, 0))
        self.assertTrue(valid(result))
        self.assertEqual(calls, 4)
        self.assertEqual([t['accepted'] for t in result.trace], [False, False, True])

    def test_swap_fixes_it(self):
        run, result, calls, model = repaired(SWAPPED, swap_on_collision=True)
        self.assertTrue(valid(result))
        self.assertEqual({c: result.plan[c] for c in GOLD}, GOLD)
        self.assertEqual(result.status, 'operational_pass_not_certified')   # no qualification here
        self.assertTrue(any(s['applied'] for t in result.trace for s in t.get('swaps', ())))
        # the swap costs no call: one repair call for the one target
        self.assertEqual(calls, 1)
        notes = [f for p in model.payloads if p['feedback'] for f in p['feedback'] if isinstance(f, dict)
                 and 'swap' in f]
        self.assertTrue(notes)

    def test_rotation_needs_two_swaps(self):
        _, result, calls, _ = repaired(ROTATED, swap_on_collision=True)
        self.assertTrue(valid(result))
        self.assertEqual(calls, 3)
        self.assertGreaterEqual(sum(s['applied'] for t in result.trace for s in t.get('swaps', ())), 2)

    def test_swap_skipped_when_a_decision_is_downstream_of_the_partner(self):
        model = Scripted(SWAPPED)
        meter = Meter(PolicyModel(model))
        planner = Planner(S, meter, 'chain', prune=False, track_provenance=True, context_provenance='evidence')
        run = planner.construct('trip toy', CATS, REQS)
        repairer = Planner(S, meter, 'chain', prune=False, track_provenance=True, context_provenance='evidence')
        result = repair_historical(repairer, run, policy='P1', call_budget=12, max_rounds=12,
                                   acceptance='graded', retire_unchanged=True, swap_on_collision=True)
        for t in result.trace:
            for s in t.get('swaps', ()):
                if not s['applied']:
                    self.assertEqual(s['reason'], 'decision_downstream_of_partner')


class SuffixEscalation(unittest.TestCase):
    def test_suffix_reopens_from_the_earliest_producer(self):
        _, result, calls, _ = repaired(ROTATED, suffix_escalation=True)
        self.assertTrue(valid(result))
        escalated = [t for t in result.trace if t.get('escalated')]
        self.assertTrue(escalated)
        self.assertEqual(escalated[0]['escalation'], 'suffix_from:city[1]')
        self.assertLessEqual(calls, 12)

    def test_without_moves_the_rotation_stays_broken(self):
        _, result, _, _ = repaired(ROTATED)
        self.assertFalse(valid(result))

    def test_unaffordable_suffix_is_not_taken(self):
        model = Scripted(ROTATED)
        meter = Meter(PolicyModel(model))
        planner = Planner(S, meter, 'guards', prune=False, track_provenance=True, context_provenance='evidence')
        run = planner.construct('trip toy', CATS, REQS)
        repairer = Planner(S, meter, 'guards', prune=False, track_provenance=True, context_provenance='evidence')
        result = repair_historical(repairer, run, policy='P1', call_budget=2, max_rounds=12,
                                   acceptance='graded', retire_unchanged=True, suffix_escalation=True)
        for t in result.trace:
            if t.get('escalated'):
                self.assertLessEqual(t['cost_estimate'], 2)


class DefaultsUnchanged(unittest.TestCase):
    def test_trace_has_no_new_fields_by_default(self):
        _, result, _, _ = repaired(SWAPPED)
        for t in result.trace:
            self.assertNotIn('swaps', t)
            self.assertNotIn('escalated', t)


if __name__ == '__main__':
    unittest.main()
