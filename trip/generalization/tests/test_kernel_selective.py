"""Phase 3: provenance demoted to efficiency; selective closure vs conservative ablation.

Offline only (PolicyModel). With context_provenance='evidence' a model decision's
functional inputs are its declared DAG reads; the prompt context is an evidence
hash. Soundness rests on the trusted kernel re-deriving the final plan.
"""
import json
import unittest
from types import SimpleNamespace

from gplan.historical_v2 import repair_historical
from gplan.integration_v2 import closure_nodes
from gplan.kernel import CERTIFIED_UNDER_ASSUMPTIONS, Bundle, certify, qualify_spec
from gplan.kernel_bridge import records_for
from gplan.model import PolicyModel
from gplan.pipeline import run_episode
from gplan.planner import Planner
from gplan.spec import Spec

ITEMS = {'items': [{'id': 'A', 'price': 10}, {'id': 'B', 'price': 30}]}


def chain_spec(n=6, extra=()):
    slots = {f's{k}': {'kind': 'ref', 'catalog': 'items'} for k in range(n)}
    cons = [{'id': f'f{k}', 'check': ['filled', ['cell', f's{k}']]} for k in range(n)]
    cons.append({'id': 'first_is_B', 'check': ['eq', ['cell', 's0'], ['const', 'B']]})
    cons.extend(extra)
    return Spec.from_dict(dict(name='chain', description='independent slots', requirements={},
                               catalogs={'items': {'key': 'id', 'fields': ['id', 'price']}}, dims={},
                               slots=slots, constraints=cons))


def policy(n, fix_after):
    """Every decision says A; s0 says B once the construction is over (a repair)."""
    seen = {'calls': 0, 'contexts': []}

    def reply(task, payload):
        if task != 'decide':
            return {}
        seen['calls'] += 1
        seen['contexts'].append(json.dumps(payload['context'], sort_keys=True))
        name = payload['step']['slots'][0]['name']
        return {name: 'B' if name == 's0' and seen['calls'] > fix_after else 'A'}
    return PolicyModel(reply), seen


def build(spec, mode, n=6):
    model, seen = policy(n, fix_after=len(spec.slots))
    planner = Planner(spec, model, track_provenance=True, prune=False, context_provenance=mode)
    return planner, planner.construct('q', ITEMS, {}), seen


def gold(spec):
    return [dict(catalogs=ITEMS, reqs={}, plan={c: ('B' if c == 's0' else 'A') for c in spec.slots})]


class SelectiveClosureTests(unittest.TestCase):

    def test_closure_follows_declared_dependencies_only(self):
        spec = chain_spec()
        _, conservative, _ = build(spec, 'observed')
        _, selective, _ = build(spec, 'evidence')
        self.assertEqual(closure_nodes(conservative, spec, {'s0'}), tuple(f's{k}' for k in range(6)))
        self.assertEqual(closure_nodes(selective, spec, {'s0'}), ('s0',))

    def test_declared_coupling_stays_in_the_closure(self):
        """With strategy chain a constraint linking s0 and s3 is a DAG edge: selective keeps it.

        With strategy guards it is not an edge; a conflict a repair creates is then
        seen by the kernel on the trial and localized in a later round (soundness
        does not depend on the closure).
        """
        spec = chain_spec(extra=[{'id': 'differ', 'check': ['neq', ['cell', 's0'], ['cell', 's3']]}])
        model, _ = policy(6, fix_after=6)
        planner = Planner(spec, model, 'chain', track_provenance=True, prune=False,
                          context_provenance='evidence')
        run = planner.construct('q', ITEMS, {})
        self.assertIn(('s0', 's3'), run.graph.edges)
        clo = closure_nodes(run, spec, {'s0'})
        self.assertIn('s3', clo)
        self.assertLess(len(clo), 6)
        _, guards_run, _ = build(spec, 'evidence')
        self.assertEqual(closure_nodes(guards_run, spec, {'s0'}), ('s0',))

    def test_selective_repair_is_cheap_and_certified(self):
        spec = chain_spec()
        q = qualify_spec(spec, gold(spec))
        self.assertTrue(q.qualified, q.reasons)
        planner, run, _ = build(spec, 'evidence')
        result = repair_historical(planner, run, call_budget=1, qualification=q)
        self.assertEqual(result.calls, 1)
        self.assertTrue(result.certified)
        self.assertEqual(result.certificate.state, CERTIFIED_UNDER_ASSUMPTIONS)
        self.assertEqual(result.plan['s0'], 'B')

    def test_conservative_ablation_needs_the_suffix(self):
        spec = chain_spec()
        planner, run, _ = build(spec, 'observed')
        result = repair_historical(planner, run, call_budget=1, qualification=qualify_spec(spec, gold(spec)))
        self.assertEqual(result.calls, 0)
        self.assertFalse(result.certified)
        self.assertEqual(result.status, 'wallet_insufficient_for_candidates')

    def test_construction_is_identical_in_both_modes(self):
        """The mode changes only what the registry records, never prompts or S0."""
        spec = chain_spec()
        _, a, seen_a = build(spec, 'observed')
        _, b, seen_b = build(spec, 'evidence')
        self.assertEqual(a.plan, b.plan)
        self.assertEqual(seen_a['contexts'], seen_b['contexts'])

    def test_context_is_kept_as_evidence(self):
        spec = chain_spec()
        _, run, _ = build(spec, 'evidence')
        current = run.registry.current()
        for k in range(1, 6):
            art = current[f's{k}']
            self.assertEqual(tuple(art.observed), ())
            self.assertIn('observed_context', {kind for kind, _ in art.evidence_hashes})

    def test_mixed_modes_are_refused(self):
        spec = chain_spec()
        _, run, _ = build(spec, 'observed')
        planner = Planner(spec, policy(6, 6)[0], track_provenance=True, prune=False,
                          context_provenance='evidence')
        with self.assertRaises(ValueError):
            repair_historical(planner, run, call_budget=1)

    def test_unknown_mode_is_refused(self):
        with self.assertRaises(ValueError):
            Planner(chain_spec(), PolicyModel(lambda t, p: {}), context_provenance='none')


class SoundnessTests(unittest.TestCase):
    """Optimistic reuse never turns a wrong plan into a certificate."""

    SPEC = Spec.from_dict(dict(
        name='derived', description='x', requirements={},
        catalogs={'items': {'key': 'id', 'fields': ['id', 'price']}}, dims={},
        slots={'a': {'kind': 'ref', 'catalog': 'items'}, 'b': {'kind': 'ref', 'catalog': 'items'},
               'total': {'kind': 'number', 'derive': ['add', ['get', ['row', ['cell', 'a']], 'price'],
                                                      ['get', ['row', ['cell', 'b']], 'price']]}},
        constraints=[{'id': 'fa', 'check': ['filled', ['cell', 'a']]},
                     {'id': 'fb', 'check': ['filled', ['cell', 'b']]},
                     {'id': 'budget', 'check': ['le', ['cell', 'total'], 30]}]))

    def _run(self, mode, replies):
        counter = {'n': 0}

        def reply(task, payload):
            if task != 'decide':
                return {}
            counter['n'] += 1
            name = payload['step']['slots'][0]['name']
            return {name: replies(name, counter['n'])}
        planner = Planner(self.SPEC, PolicyModel(reply), track_provenance=True, prune=False,
                          context_provenance=mode)
        return planner, planner.construct('q', ITEMS, {})

    def test_derived_values_are_recomputed_after_selective_repair(self):
        q = qualify_spec(self.SPEC, [dict(catalogs=ITEMS, reqs={}, plan={'a': 'A', 'b': 'A'})],
                         [dict(catalogs=ITEMS, reqs={}, plan={'a': 'B', 'b': 'B'})])
        self.assertTrue(q.qualified, q.reasons)
        # S0: a=B, b=B (total 60 > 30); a repair of either slot fixes it
        planner, run = self._run('evidence', lambda name, n: 'B' if n <= 2 else 'A')
        result = repair_historical(planner, run, call_budget=4, qualification=q)
        self.assertTrue(result.certified, (result.status, result.plan))
        fresh = certify(Bundle(self.SPEC, ITEMS, records_for(self.SPEC, {}, None), result.plan))
        self.assertEqual(fresh.state, 'OPERATIONAL_PASS')
        self.assertLessEqual(result.plan['total'], 30)

    def test_every_certificate_is_a_fresh_kernel_pass(self):
        """I3 across modes and budgets: certified implies a from-scratch kernel pass."""
        q = qualify_spec(self.SPEC, [dict(catalogs=ITEMS, reqs={}, plan={'a': 'A', 'b': 'A'})],
                         [dict(catalogs=ITEMS, reqs={}, plan={'a': 'B', 'b': 'B'})])
        scripts = [lambda name, n: 'B' if n <= 2 else 'A',
                   lambda name, n: 'B',
                   lambda name, n: 'A' if name == 'a' else ('B' if n <= 3 else 'A'),
                   lambda name, n: ['A', 'B'][n % 2]]
        for mode in ('observed', 'evidence'):
            for script in scripts:
                for budget in range(0, 4):
                    planner, run = self._run(mode, script)
                    result = repair_historical(planner, run, call_budget=budget, qualification=q)
                    if result.certified:
                        fresh = certify(Bundle(self.SPEC, ITEMS, records_for(self.SPEC, {}, None),
                                               result.plan))
                        self.assertEqual(fresh.state, 'OPERATIONAL_PASS', (mode, budget, result.plan))


class PipelineSelectiveTests(unittest.TestCase):

    def _episode(self, mode, budget):
        spec = chain_spec()
        q = qualify_spec(spec, gold(spec))
        model, _ = policy(6, fix_after=6)
        inst = SimpleNamespace(id='1', query='q', constants={}, issues=[], catalogs=ITEMS)
        bench = SimpleNamespace(spec=spec, export_template={'format': 'json'})
        return run_episode(bench, inst, model, conditions=('guards',), arms=('R5-P1',),
                           call_budget=budget, protocol='kernel_v1', qualification=q, closure_mode=mode)

    def test_selective_mode_reaches_a_certificate_the_ablation_cannot(self):
        sel = self._episode('selective', 1)
        con = self._episode('conservative', 1)
        self.assertEqual(sel['closure_mode'], 'selective')
        self.assertEqual(con['closure_mode'], 'conservative')
        self.assertEqual(sel['conditions']['guards']['construction']['export'],
                         con['conditions']['guards']['construction']['export'])
        r_sel = sel['conditions']['guards']['repair']['R5-P1']
        r_con = con['conditions']['guards']['repair']['R5-P1']
        self.assertTrue(r_sel['certified'])
        self.assertFalse(r_con['certified'])
        self.assertLessEqual(r_sel['cost']['calls'], 1)

    def test_unknown_closure_mode_is_refused(self):
        with self.assertRaises(ValueError):
            self._episode('optimistic', 1)


if __name__ == '__main__':
    unittest.main()
