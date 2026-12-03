"""Phase 4: dominance acceptance, Kleene screening and conflict backjump.

Offline only (PolicyModel). The soundness tests brute-force every assignment
of the masked cells, so an exclusion proof is checked against ground truth.
"""
import itertools
import random
import unittest
from types import SimpleNamespace

from gplan.historical_v2 import repair_historical
from gplan.kernel import Bundle, certify, qualify_spec
from gplan.kernel_bridge import records_for
from gplan.model import PolicyModel
from gplan.pipeline import run_episode
from gplan.planner import Planner
from gplan.repair_kernel import _masked_state, dominates, kleene_screen, screenable
from gplan.spec import Spec
from gplan.verify import Finding

ITEMS = {'items': [{'id': 'A', 'price': 10, 'ok': True}, {'id': 'B', 'price': 30, 'ok': False},
                   {'id': 'C', 'price': 5, 'ok': True}]}
PRICE = lambda s: ['get', ['row', ['cell', s]], 'price']  # noqa: E731


def make_spec(constraints, slots=('a', 'b', 'c')):
    return Spec.from_dict(dict(name='search', description='x', requirements={},
                               catalogs={'items': {'key': 'id', 'fields': ['id', 'price', 'ok']}}, dims={},
                               slots={s: {'kind': 'ref', 'catalog': 'items'} for s in slots},
                               constraints=[{'id': f'f_{s}', 'check': ['filled', ['cell', s]]} for s in slots]
                               + list(constraints)))


def scripted(construction, repairs):
    """construction: slot -> value; repairs: slot -> list of successive repair answers."""
    queue = {s: list(v) for s, v in repairs.items()}
    built = set()

    def reply(task, payload):
        if task != 'decide':
            return {}
        name = payload['step']['slots'][0]['name']
        if name not in built:
            built.add(name)
            return {name: construction[name]}
        return {name: queue[name].pop(0) if queue.get(name) else construction[name]}
    return PolicyModel(reply)


def setup(spec, construction, repairs):
    planner = Planner(spec, scripted(construction, repairs), track_provenance=True, prune=False,
                      context_provenance='evidence')
    return planner, planner.construct('q', ITEMS, {})


class DominanceTests(unittest.TestCase):

    def test_ce6_unknowns_do_not_beat_a_fail(self):
        ok, worse, _ = dominates({f'u{k}': 'UNKNOWN' for k in range(5)} | {'x': 'PASS'}, {'x': 'FAIL'})
        self.assertFalse(ok)
        self.assertEqual(worse, [f'u{k}' for k in range(5)])

    def test_ce6_fail_swap_is_not_progress(self):
        ok, worse, better = dominates({'x': 'PASS', 'y': 'FAIL'}, {'x': 'FAIL', 'y': 'PASS'})
        self.assertFalse(ok)
        self.assertEqual((worse, better), (['y'], ['x']))

    def test_strict_improvement_and_objective(self):
        self.assertTrue(dominates({'x': 'PASS'}, {'x': 'FAIL'})[0])
        self.assertFalse(dominates({'x': 'FAIL'}, {'x': 'FAIL'})[0])          # no progress
        self.assertFalse(dominates({'x': 'PASS'}, {'x': 'FAIL'}, objective_new=1, objective_old=5,
                                   sense='max')[0])
        self.assertTrue(dominates({'x': 'PASS'}, {'x': 'FAIL'}, objective_new=1, objective_old=5,
                                  sense='min')[0])

    def test_loop_rejects_a_swap_that_count_accepts(self):
        """Repairing a from A to B fixes x and breaks y: count sees (1,0)->(1,0) and accepts."""
        spec = make_spec([{'id': 'x', 'check': ['neq', ['cell', 'a'], ['const', 'A']]},
                          {'id': 'y', 'check': ['neq', ['cell', 'a'], ['const', 'B']]}], slots=('a',))
        for acceptance, expect in (('count', True), ('dominance', False)):
            planner, run = setup(spec, {'a': 'A'}, {'a': ['B']})
            res = repair_historical(planner, run, call_budget=1, acceptance=acceptance)
            self.assertEqual(res.trace[0]['accepted'], expect, acceptance)
            if acceptance == 'dominance':
                self.assertEqual((res.trace[0]['worsened'], res.trace[0]['improved']), (['y'], ['x']))
                self.assertEqual(res.plan['a'], 'A')  # best state kept


class ScreeningTests(unittest.TestCase):

    def test_screen_excludes_a_candidate_that_cannot_help(self):
        # b must be ok and a filled: with a masked the conjunction is still False
        spec = make_spec([{'id': 'pair', 'check': ['and', ['get', ['row', ['cell', 'b']], 'ok'],
                                                   ['filled', ['cell', 'a']]]}], slots=('a', 'b'))
        construction = {'a': 'A', 'b': 'B'}
        planner, run = setup(spec, construction, {'a': ['A'], 'b': ['A']})
        plain = repair_historical(planner, run, call_budget=1)
        planner, run = setup(spec, construction, {'a': ['A'], 'b': ['A']})
        screened = repair_historical(planner, run, call_budget=1, screening=True)
        self.assertEqual(plain.trace[0]['targets'], ['a'])      # R5 wastes the call
        self.assertEqual(plain.plan['b'], 'B')
        self.assertEqual(screened.trace[0]['targets'], ['b'])   # the proof steers it to b
        self.assertEqual(screened.plan['b'], 'A')
        self.assertEqual(screened.status, 'operational_pass_not_certified')

    def test_non_monotone_constraints_are_never_screened(self):
        spec = make_spec([{'id': 'k', 'check': ['known', ['cell', 'a']]}], slots=('a',))
        self.assertFalse(screenable(spec, [c for c in spec.constraints if c['id'] == 'k'][0]))

    def test_i10_every_exclusion_is_true_by_brute_force(self):
        """For random monotone constraints, a screened candidate cannot fix the finding
        under ANY assignment of its masked cells."""
        rng = random.Random(4)
        keys = [r['id'] for r in ITEMS['items']] + [None]
        slots = ('a', 'b', 'c')
        atoms = lambda s: [['eq', ['cell', s], ['const', rng.choice('ABC')]],  # noqa: E731
                           ['le', PRICE(s), rng.choice([5, 10, 20])],
                           ['get', ['row', ['cell', s]], 'ok'],
                           ['filled', ['cell', s]]]

        def expr(depth=2):
            if depth == 0 or rng.random() < 0.3:
                return rng.choice(atoms(rng.choice(slots)))
            op = rng.choice(['and', 'or', 'not', 'implies'])
            if op == 'not':
                return ['not', expr(depth - 1)]
            if op == 'implies':
                return ['implies', expr(depth - 1), expr(depth - 1)]
            return [op, expr(depth - 1), expr(depth - 1)]

        proofs = 0
        for trial in range(250):
            spec = make_spec([{'id': 'c', 'check': expr()}])
            plan = {s: rng.choice(keys) for s in slots}
            planner = Planner(spec, PolicyModel(lambda t, p: {}), track_provenance=True, prune=False,
                              context_provenance='evidence')
            run = SimpleNamespace(reqs={}, catalogs=ITEMS, extraction=None)
            graph = planner.construct('q', ITEMS, {}).graph
            fs = [f for f in __import__('gplan.verify', fromlist=['verify']).verify(spec, ITEMS, {}, plan)
                  if f.cid == 'c' and f.state == 'FAIL']
            if not fs:
                continue
            screen = kleene_screen(spec, run, plan, graph)
            for size in (1, 2):
                for closure in itertools.combinations(slots, size):
                    proof = screen(fs[0], frozenset(closure), frozenset(closure))
                    if proof is None:
                        continue
                    proofs += 1
                    for values in itertools.product(keys, repeat=size):
                        alt = dict(plan, **dict(zip(closure, values)))
                        state, _ = _masked_state(spec, run, alt, graph, fs[0].ident, ())
                        self.assertEqual(state, 'FAIL', (trial, spec.constraints[-1], plan, closure, values))
        self.assertGreater(proofs, 50)


class BackjumpTests(unittest.TestCase):
    SPEC = make_spec([{'id': 'all_B', 'check': ['and', ['eq', ['cell', 'a'], ['const', 'B']],
                                                ['eq', ['cell', 'b'], ['const', 'B']],
                                                ['eq', ['cell', 'c'], ['const', 'B']]]}])
    BUILD = {'a': 'A', 'b': 'A', 'c': 'A'}
    FIX = {'a': ['B'], 'b': ['B'], 'c': ['B']}

    def test_dominance_alone_is_stuck_in_a_local_minimum(self):
        planner, run = setup(self.SPEC, self.BUILD, self.FIX)
        res = repair_historical(planner, run, call_budget=3, acceptance='dominance')
        self.assertFalse(res.operational_pass)
        self.assertFalse(any(t.get('accepted') for t in res.trace))

    def test_screening_proves_singles_and_pairs_useless(self):
        planner, run = setup(self.SPEC, self.BUILD, self.FIX)
        res = repair_historical(planner, run, call_budget=3, acceptance='dominance', screening=True)
        self.assertEqual(res.status, 'no_localizable_target')
        self.assertEqual(res.calls, 0)

    def test_backjump_finds_the_joint_intervention(self):
        q = qualify_spec(self.SPEC, [dict(catalogs=ITEMS, reqs={}, plan={'a': 'B', 'b': 'B', 'c': 'B'})])
        self.assertTrue(q.qualified, q.reasons)
        planner, run = setup(self.SPEC, self.BUILD, self.FIX)
        res = repair_historical(planner, run, call_budget=3, acceptance='dominance', screening=True,
                                backjump=True, qualification=q)
        self.assertTrue(res.certified, res.trace)
        self.assertEqual(res.calls, 3)
        jump = [t for t in res.trace if t.get('backjump')]
        self.assertEqual(jump[0]['targets'], ['a', 'b', 'c'])

    def test_backjump_respects_the_wallet(self):
        planner, run = setup(self.SPEC, self.BUILD, self.FIX)
        res = repair_historical(planner, run, call_budget=2, acceptance='dominance', screening=True,
                                backjump=True)
        self.assertEqual(res.calls, 0)
        self.assertFalse(res.operational_pass)
        self.assertTrue(any(t.get('status') == 'backjump_none' for t in res.trace))


class SoundnessAcrossOptionsTests(unittest.TestCase):

    def test_every_certificate_is_a_fresh_kernel_pass(self):
        rng = random.Random(9)
        spec = BackjumpTests.SPEC
        q = qualify_spec(spec, [dict(catalogs=ITEMS, reqs={}, plan={'a': 'B', 'b': 'B', 'c': 'B'})])
        certified = 0
        for trial in range(40):
            build = {s: rng.choice('ABC') for s in 'abc'}
            repairs = {s: [rng.choice('ABC') for _ in range(4)] for s in 'abc'}
            for opts in itertools.product(('count', 'dominance'), (False, True), (False, True)):
                planner, run = setup(spec, build, repairs)
                res = repair_historical(planner, run, call_budget=rng.randint(0, 4), acceptance=opts[0],
                                        screening=opts[1], backjump=opts[2], qualification=q)
                if res.certified:
                    certified += 1
                    fresh = certify(Bundle(spec, ITEMS, records_for(spec, {}, None), res.plan))
                    self.assertEqual(fresh.state, 'OPERATIONAL_PASS', (opts, build, res.plan))
        self.assertGreater(certified, 10)


class PipelineSearchTests(unittest.TestCase):

    def test_repair_search_options_reach_the_historical_arm(self):
        spec = BackjumpTests.SPEC
        q = qualify_spec(spec, [dict(catalogs=ITEMS, reqs={}, plan={'a': 'B', 'b': 'B', 'c': 'B'})])
        inst = SimpleNamespace(id='1', query='q', constants={}, issues=[], catalogs=ITEMS)
        bench = SimpleNamespace(spec=spec, export_template={'format': 'json'})
        ep = run_episode(bench, inst, scripted(BackjumpTests.BUILD, BackjumpTests.FIX),
                         conditions=('guards',), arms=('R5-P1',), call_budget=3, protocol='kernel_v1',
                         qualification=q, closure_mode='selective',
                         repair_search=dict(acceptance='dominance', screening=True, backjump=True))
        self.assertEqual(ep['repair_search'], dict(acceptance='dominance', screening=True, backjump=True))
        trace = ep['conditions']['guards']['repair']['R5-P1']['trace']
        rounds = [t for t in trace if 'targets' in t]
        self.assertTrue(rounds)
        self.assertTrue(all(t['acceptance'] == 'dominance' and 'screened_out' in t for t in rounds))
        # every accepted round strictly improved at least one finding and worsened none
        for t in rounds:
            if t['accepted']:
                self.assertTrue(t['improved'])
                self.assertEqual(t['worsened'], [])

    def test_unknown_search_option_is_refused(self):
        inst = SimpleNamespace(id='1', query='q', constants={}, issues=[], catalogs=ITEMS)
        bench = SimpleNamespace(spec=BackjumpTests.SPEC, export_template={'format': 'json'})
        with self.assertRaises(ValueError):
            run_episode(bench, inst, scripted(BackjumpTests.BUILD, {}), conditions=('guards',),
                        arms=('R5-P1',), repair_search=dict(greedy=True))


if __name__ == '__main__':
    unittest.main()
