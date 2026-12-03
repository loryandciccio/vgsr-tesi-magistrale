"""R4/R5 with the options of the v3.4 TravelPlanner repair (opt-in, 24/11/2026; offline, scripted models).

The generic R4/R5 lacked four pieces of the repair that recovered 56 of 71 failed states on
the 308 TravelPlanner queries (core/repair_v34.py): graded acceptance (the budget excess),
retirement of an unchanged invalidation closure, feedback on what a discarded attempt broke,
and repair candidates from the relevant options. In the Trip v1.1 run, on A_greedy, R4/R5
rejected 362 of 391 trials and repeated an invalidation closure 184 times. Each test below
reproduces the mechanism on a toy written for the test; the defaults are unchanged.
"""
from pathlib import Path
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from gplan.historical_v2 import repair_historical  # noqa: E402
from gplan.model import Meter, PolicyModel  # noqa: E402
from gplan.pipeline import run_episode  # noqa: E402
from gplan.planner import Planner  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan.verify import score, verify, violation  # noqa: E402


def row(c, f):
    return ['default', ['get', ['row', ['cell', c]], f], ['const', 0]]


def spec_of(constraints, cells=('x', 'y', 'z')):
    return Spec.from_dict(dict(
        name='repair_toy', description='Pick items within the budget.', requirements={},
        catalogs={'items': {'key': 'id', 'fields': ['id', 'cost', 'tag']}}, dims={},
        slots={c: {'kind': 'ref', 'catalog': 'items'} for c in cells},
        constraints=[{'id': f'{c}_set', 'check': ['filled', ['cell', c]]} for c in cells] + constraints))


def budget(cells=('x', 'y', 'z'), limit=5):
    total = row(cells[-1], 'cost')
    for c in reversed(cells[:-1]):
        total = ['add', row(c, 'cost'), total]
    return {'id': 'budget', 'label': 'over budget', 'check': ['le', total, ['const', limit]]}


BUDGET = budget()
ITEMS = {'items': [dict(id='A', cost=4, tag='ok'), dict(id='B', cost=1, tag='ok'), dict(id='C', cost=1, tag='bad')]}


class Scripted:
    """S0 picks ``s0``; a repair call (feedback present) answers from ``fix`` for its step."""

    def __init__(self, s0, fix, candidate_first=False):
        self.s0, self.fix, self.candidate_first, self.payloads = s0, fix, candidate_first, []

    def __call__(self, task, p):
        if task != 'decide':
            return {}
        self.payloads.append(p)
        name = p['step']['slots'][0]['name']
        if p['feedback']:
            if self.candidate_first:
                rows = p['candidates'].get(name) or []
                return {name: rows[0]['id'] if rows else None}
            v = self.fix[name]
            return {name: v(p) if callable(v) else v}
        return {name: self.s0[name]}


def s0_and_repair(S, cats, model, *, guarded=False, **options):
    meter = Meter(PolicyModel(model))
    # S0 exactly as scripted: no guard prunes the construction choices
    planner = Planner(S, meter, 'guards', prune=False, track_provenance=True, context_provenance='evidence')
    run = planner.construct('toy', cats, {})
    repairer = Planner(S, meter, 'guards', prune=guarded, track_provenance=True, context_provenance='evidence',
                       ordered_candidates=guarded)
    before = meter.total_calls
    result = repair_historical(repairer, run, policy='P1', call_budget=12, max_rounds=12, **options)
    return run, result, meter.total_calls - before


class Violation(unittest.TestCase):

    def test_the_excess_of_a_numeric_comparison(self):
        S = spec_of([BUDGET])
        plan = {'x': 'A', 'y': 'A', 'z': 'B'}
        f = next(f for f in verify(S, ITEMS, {}, plan) if f.cid == 'budget')
        self.assertEqual((f.state, violation(S, ITEMS, {}, plan, f)), ('FAIL', 4))      # 9 - 5
        ok = next(f for f in verify(S, ITEMS, {}, {'x': 'B', 'y': 'B', 'z': 'B'}) if f.cid == 'budget')
        self.assertEqual(violation(S, ITEMS, {}, {'x': 'B', 'y': 'B', 'z': 'B'}, ok), 0)   # a PASS counts 0


class GradedAcceptance(unittest.TestCase):
    """No single change and no pair of changes fixes the budget (12 -> 9 -> 6 -> 3): only a
    measure of the excess lets the repair accept the intermediate steps."""

    def test_dominance_rejects_every_step_graded_accepts_them(self):
        S = spec_of([BUDGET])
        run, dom, _ = s0_and_repair(S, ITEMS, Scripted(dict(x='A', y='A', z='A'), dict(x='B', y='B', z='B')),
                                    acceptance='dominance')
        self.assertEqual(score(verify(S, ITEMS, {}, run.plan))[0], 1)
        self.assertNotIn(dom.status, ('operational_pass', 'operational_pass_not_certified'))
        _, graded, calls = s0_and_repair(S, ITEMS, Scripted(dict(x='A', y='A', z='A'), dict(x='B', y='B', z='B')),
                                         acceptance='graded')
        self.assertEqual(score(verify(S, ITEMS, {}, graded.plan)), (0, 0))
        self.assertEqual(graded.plan, {'x': 'B', 'y': 'B', 'z': 'B'})
        self.assertLessEqual(calls, 12)

    def test_a_trial_that_increases_the_excess_is_rejected(self):
        S = spec_of([BUDGET])
        _, r, _ = s0_and_repair(S, ITEMS, Scripted(dict(x='A', y='A', z='B'), dict(x='A', y='A', z='A')),
                                acceptance='graded')
        self.assertEqual(r.plan, {'x': 'A', 'y': 'A', 'z': 'B'})                    # 9 never becomes 12
        self.assertFalse(any(t.get('accepted') for t in r.trace))


class RetireUnchanged(unittest.TestCase):
    """x keeps answering the same value: its closure is set aside until the next accepted trial."""

    def test_unchanged_closures_stop_wasting_the_wallet(self):
        S = spec_of([BUDGET])
        out = {}
        for retire in (False, True):
            model = Scripted(dict(x='A', y='A', z='A'), dict(x='A', y='B', z='B'))
            _, r, calls = s0_and_repair(S, ITEMS, model, acceptance='graded', retire_unchanged=retire)
            out[retire] = (r, calls, sum(1 for t in r.trace if t.get('invalid') == ['x']))
        self.assertGreater(out[False][2], out[True][2])            # fewer trials of the unchanged x
        self.assertLessEqual(out[True][1], out[False][1])
        self.assertTrue(any(t.get('unchanged') for t in out[True][0].trace))
        self.assertNotIn('unchanged', out[False][0].trace[0])     # earlier records unchanged


class WorsenedFeedback(unittest.TestCase):
    """The discarded attempt picked C, which breaks the tag check: the next attempt is told."""

    def test_the_next_attempt_learns_what_broke(self):
        TAG = {'id': 'tag', 'label': 'item {} has a bad tag', 'check': ['neq', row('x', 'tag'), ['const', 'bad']]}
        S = spec_of([budget(('x', 'y')), TAG], cells=('x', 'y'))
        answers = iter(['C', 'B'])
        for flag in (False, True):
            answers = iter(['C', 'B', 'B', 'B'])
            model = Scripted(dict(x='A', y='A'), dict(x=lambda p: next(answers), y='A'))
            # C costs as much as A and has a bad tag: the trial adds a FAIL and is discarded
            cats = {'items': [dict(id='A', cost=4, tag='ok'), dict(id='B', cost=1, tag='ok'),
                              dict(id='C', cost=4, tag='bad')]}
            s0_and_repair(S, cats, model, acceptance='graded', worsened_feedback=flag)
            told = [fb for p in model.payloads for fb in p['feedback']
                    if isinstance(fb, dict) and fb.get('worsened_findings')]
            if flag:
                self.assertTrue(told, 'no worsened findings in the feedback')
                self.assertEqual(told[0]['worsened_findings'][0]['constraint'], 'item {} has a bad tag')
            else:
                self.assertFalse(told)


class GuardedCandidates(unittest.TestCase):
    """30 items, the only valid one is the last: the unguarded preview (first 25 rows) hides it."""

    def test_the_repair_sees_the_relevant_option(self):
        cats = {'items': [dict(id=f'r{k:02d}', cost=1, tag='bad') for k in range(29)] + [dict(id='r29', cost=1, tag='ok')]}
        TAG = {'id': 'tag', 'label': 'bad tag', 'check': ['eq', row('x', 'tag'), ['const', 'ok']]}
        S = spec_of([TAG], cells=('x',))
        _, plain, _ = s0_and_repair(S, cats, Scripted(dict(x='r00'), {}, candidate_first=True), acceptance='graded')
        self.assertNotEqual(plain.plan['x'], 'r29')
        _, guarded, calls = s0_and_repair(S, cats, Scripted(dict(x='r00'), {}, candidate_first=True),
                                          guarded=True, acceptance='graded')
        self.assertEqual((guarded.plan['x'], calls), ('r29', 1))


class Options(unittest.TestCase):

    def test_options_are_validated(self):
        with self.assertRaises(ValueError):
            repair_historical(None, None, acceptance='strict')
        with self.assertRaises(ValueError):
            run_episode(None, None, None, repair_search={'unknown_option': True})


if __name__ == '__main__':
    unittest.main()
