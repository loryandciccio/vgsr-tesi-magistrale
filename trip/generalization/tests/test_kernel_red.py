"""Phase 0 of the trusted-kernel migration: RED suite and invariant guards.

Offline only: no network, no model, no sealed data.

Structure
---------
* ``scenario_*`` functions build one counterexample (CE) against the current
  code and return a plain dict of observations. They contain no assertions.
* ``TestRedTargets`` states the behaviour the kernel must have; a test is
  ``expectedFailure`` while its defect is still open (none since Phase 4).
* ``TestDefectCharacterization`` pins the defective observation of the legacy
  protocol (kept for byte parity) and of the still-open defects, so a RED test
  fails for its stated reason and not because the scenario crashed.
* ``TestInvariantGuards`` are property/metamorphic checks that already hold
  and must keep holding through the migration.

Invariant ids (I1..I10) refer to docs/kernel_invariants.md.
"""
import json
import random
import unittest
from types import SimpleNamespace

from gplan.dsl import UNK
from gplan.historical_v2 import repair_historical
from gplan.integration_v2 import audit_development, closure_nodes
from gplan.model import Meter, PolicyModel
from gplan.pipeline import run_episode
from gplan.planner import Planner, ground_requirement
from gplan.spec import Spec
from gplan.verify import Finding, score, verify


# ---------------------------------------------------------------------------
# helpers

def _states(spec, catalogs, reqs, plan, cid):
    return [f.state for f in verify(spec, catalogs, reqs, plan) if f.cid == cid]


def _certify(spec, planner, run, reference, negatives, mandatory_slots=(),
             mandatory_reqs=()):
    audit, evidence = audit_development(
        spec, run, reference, mandatory_slots=mandatory_slots,
        mandatory_requirements=mandatory_reqs, hard_negatives=negatives,
        coverage_attested=True, evidence_origin='synthetic')
    res = repair_historical(planner, run, call_budget=0, audit=audit,
                            evidence=evidence)
    return audit, res


PRICE = ['get', ['row', ['cell', 'a']], 'price']
BUDGET_FORMS = {
    'implies_given': ['implies', ['given', 'budget'], ['le', PRICE, ['req', 'budget']]],
    'or_not_given': ['or', ['not', ['given', 'budget']], ['le', PRICE, ['req', 'budget']]],
    'default_inf': ['le', PRICE, ['default', ['req', 'budget'], 1000000]],
}


# ---------------------------------------------------------------------------
# scenarios (CE numbering follows the 22 Nov review)

def scenario_ce1_failed_extraction(form):
    """Budget 50 is stated, the extraction is rejected, the plan costs 900."""
    spec = Spec.from_dict(dict(
        name='budget', description='pick an item within budget',
        requirements={'budget': {'type': 'number'}},
        catalogs={'items': {'key': 'id', 'fields': ['id', 'price']}},
        dims={}, slots={'a': {'kind': 'ref', 'catalog': 'items'}},
        constraints=[{'id': 'filled_a', 'check': ['filled', ['cell', 'a']]},
                     {'id': 'budget', 'check': BUDGET_FORMS[form]}]))
    cats = {'items': [{'id': 'CHEAP', 'price': 10}, {'id': 'LUX', 'price': 900}]}
    query = 'Pick one item, my budget is 50 dollars.'

    def policy(task, payload):
        if task == 'extract':  # right value, paraphrased evidence -> rejected
            return {'budget': {'value': 50, 'evidence': 'budget fifty'}}
        return {'a': 'LUX'}

    planner = Planner(spec, PolicyModel(policy), track_provenance=True, prune=False)
    reqs, issues = planner.extract(query)
    run = planner.construct(query, cats, reqs)
    audit, res = _certify(spec, planner, run, {'a': 'CHEAP'},
                          [{'catalogs': cats, 'reqs': reqs, 'plan': {'a': None}}],
                          mandatory_slots=('a',))
    return dict(reqs=reqs, issue_codes=sorted({str(getattr(i, 'code', i)) for i in issues}),
                plan=res.plan, audit_certifiable=audit.certifiable,
                blockers=sorted(b.code for b in audit.blockers),
                certified=bool(res.certified))


def scenario_ce_null_sum():
    """A NULL catalog price is summed as 0 under a mandatory budget."""
    spec = Spec.from_dict(dict(
        name='nullprice', description='x',
        requirements={'budget': {'type': 'number', 'source': 'context'}},
        catalogs={'items': {'key': 'id', 'fields': ['id', 'price']}}, dims={},
        slots={'a': {'kind': 'ref', 'catalog': 'items', 'many': True}},
        constraints=[{'id': 'fill', 'check': ['filled', ['cell', 'a']]},
                     {'id': 'budget', 'check': ['le', ['sum_field', ['rows', ['cell', 'a']], 'price'],
                                                ['req', 'budget']]}]))
    cats = {'items': [{'id': 'OK', 'price': 10}, {'id': 'NOPRICE', 'price': None},
                      {'id': 'LUX', 'price': 900}]}
    planner = Planner(spec, PolicyModel(lambda t, p: {'a': ['NOPRICE']} if t == 'decide' else {}),
                      track_provenance=True, prune=False)
    run = planner.construct('q', cats, {'budget': 50})
    neg = [{'catalogs': cats, 'reqs': {'budget': 5}, 'plan': {'a': ['OK']},
            'violates_requirements': ['budget']}]
    audit, res = _certify(spec, planner, run, {'a': ['OK']}, neg,
                          mandatory_slots=('a',), mandatory_reqs=('budget',))
    return dict(plan=res.plan, audit_certifiable=audit.certifiable,
                budget_state=_states(spec, cats, {'budget': 50}, res.plan, 'budget'),
                certified=bool(res.certified))


def _null_specs():
    base = dict(name='null', description='x',
                requirements={'budget': {'type': 'number', 'source': 'context'}},
                catalogs={'items': {'key': 'id', 'fields': ['id', 'price', 'meat']}}, dims={})
    direct = Spec.from_dict(dict(base, slots={'a': {'kind': 'ref', 'catalog': 'items'}},
        constraints=[{'id': 'c', 'check': ['le', PRICE, ['req', 'budget']]}]))
    agg = Spec.from_dict(dict(base, slots={'a': {'kind': 'ref', 'catalog': 'items', 'many': True}},
        constraints=[{'id': 'c', 'check': ['le', ['sum_field', ['rows', ['cell', 'a']], 'price'],
                                           ['req', 'budget']]}]))
    cnt = Spec.from_dict(dict(base, dims={'d': 2},
        slots={'s': {'dim': 'd', 'kind': 'ref', 'catalog': 'items'}},
        constraints=[{'id': 'c', 'check': ['le', ['count', 'i', 'd',
            ['get', ['row', ['cell', 's', ['var', 'i']]], 'meat']], 1]}]))
    neg = Spec.from_dict(dict(base, slots={'a': {'kind': 'ref', 'catalog': 'items'}},
        constraints=[{'id': 'c', 'check': ['not', ['get', ['row', ['cell', 'a']], 'meat']]}]))
    return direct, agg, cnt, neg


def scenario_ce2_null_semantics():
    """The same NULL is judged by four operators."""
    direct, agg, cnt, neg = _null_specs()
    cats = {'items': [{'id': 'X', 'price': None, 'meat': None},
                      {'id': 'P', 'price': 1, 'meat': True}]}
    reqs = {'budget': 50}
    return dict(
        direct_compare=_states(direct, cats, reqs, {'a': 'X'}, 'c'),
        sum_field=_states(agg, cats, reqs, {'a': ['X']}, 'c'),
        count_null_flag=_states(cnt, cats, reqs, {'s[1]': 'P', 's[2]': 'X'}, 'c'),
        not_null_flag=_states(neg, cats, reqs, {'a': 'X'}, 'c'))


def scenario_ce3_grounding():
    q = 'I need a vegetarian menu and a pet-friendly room.'
    out = {
        'bool_flipped': ground_requirement({'type': 'bool'}, {'value': False, 'evidence': 'a'}, q),
        'list_hallucinated': ground_requirement({'type': 'list'}, {'value': ['Atlantis'], 'evidence': 'room'}, q),
        'list_emptied': ground_requirement({'type': 'list'}, {'value': [], 'evidence': 'I'}, q),
        'number_misbound': ground_requirement({'type': 'number'},
                                              {'value': 2, 'evidence': '2 adults, 900 dollars'},
                                              '2 adults, 900 dollars'),
    }
    # ground_requirement returns (value, issue); issue None means "accepted"
    return {k: dict(value=v[0], accepted=v[1] is None) for k, v in out.items()}


def scenario_ce2_kernel():
    from gplan.kernel import ReqRecord, STATED, findings
    direct, agg, cnt, neg = _null_specs()
    cats = {'items': [{'id': 'X', 'price': None, 'meat': None},
                      {'id': 'P', 'price': 1, 'meat': True}]}
    recs = {'budget': ReqRecord(STATED, 50)}

    def states(spec, plan):
        return [f.state for f in findings(spec, cats, recs, plan)[0] if f.cid == 'c']
    return dict(direct_compare=states(direct, {'a': 'X'}), sum_field=states(agg, {'a': ['X']}),
                count_null_flag=states(cnt, {'s[1]': 'P', 's[2]': 'X'}),
                not_null_flag=states(neg, {'a': 'X'}))


def scenario_ce3_kernel_records():
    """The same four replies, through the kernel's requirement records."""
    from gplan.kernel import requirement_records
    q = 'I need a vegetarian menu and a pet-friendly room.'
    cases = {
        'bool_flipped': ({'type': 'bool'}, {'value': False, 'evidence': 'a'}, q),
        'list_hallucinated': ({'type': 'list'}, {'value': ['Atlantis'], 'evidence': 'room'}, q),
        'list_emptied': ({'type': 'list'}, {'value': [], 'evidence': 'I'}, q),
        'number_misbound': ({'type': 'number'}, {'value': 2, 'evidence': '2 adults, 900 dollars'},
                            '2 adults, 900 dollars'),
    }
    out = {}
    for label, (req, answer, query) in cases.items():
        spec = Spec.from_dict(dict(name='g', description='x', requirements={'r': req}, catalogs={},
                                   dims={}, slots={'x': {'kind': 'number'}},
                                   constraints=[{'id': 'c', 'check': ['known', ['req', 'r']]}]))
        rec = requirement_records(spec, {'r': answer['value']}, {}, {'r': answer}, query)['r']
        out[label] = dict(status=rec.status, grounding=rec.grounding,
                          strong=rec.status == 'stated' and rec.grounding == 'strong')
    return out


def scenario_ce4_arm_set_changes_s0(protocol='legacy'):
    spec = Spec.from_dict(dict(name='mark', description='x', requirements={},
        catalogs={'items': {'key': 'id', 'fields': ['id']}}, dims={},
        slots={'d': {'kind': 'text', 'derive': ['nth', ['const', ['x']], 4]},
               'a': {'kind': 'ref', 'catalog': 'items'}},
        constraints=[{'id': 'fa', 'check': ['filled', ['cell', 'a']]},
                     {'id': 'kd', 'check': ['known', ['cell', 'd']]}]))
    seen = []

    def policy(task, payload):
        if task == 'decide':
            seen.append(json.dumps(payload['context'], sort_keys=True))
            return {'a': 'A'}
        return {}

    inst = SimpleNamespace(id='1', query='q', constants={}, issues=[],
                           catalogs={'items': [{'id': 'A'}]})
    bench = SimpleNamespace(spec=spec, export_template={'format': 'json'})
    e1 = run_episode(bench, inst, PolicyModel(policy), conditions=('guards',), arms=('global',),
                     protocol=protocol)
    ctx_without = seen[-1]
    e2 = run_episode(bench, inst, PolicyModel(policy), conditions=('guards',),
                     arms=('global', 'R5-P1'), call_budget=0, protocol=protocol)
    ctx_with = seen[-1]
    c1, c2 = e1['conditions']['guards']['construction'], e2['conditions']['guards']['construction']
    return dict(score_without=list(c1['score']), score_with=list(c2['score']),
                kernel_without=c1.get('kernel'), kernel_with=c2.get('kernel'),
                context_without=ctx_without, context_with=ctx_with)


def scenario_ce5_suffix_closure(n=6, mode='observed'):
    slots = {f's{k}': {'kind': 'ref', 'catalog': 'items'} for k in range(n)}
    cons = [{'id': f'f{k}', 'check': ['filled', ['cell', f's{k}']]} for k in range(n)]
    cons.append({'id': 'first_is_B', 'check': ['eq', ['cell', 's0'], ['const', 'B']]})
    spec = Spec.from_dict(dict(name='chain', description='independent slots', requirements={},
        catalogs={'items': {'key': 'id', 'fields': ['id']}}, dims={}, slots=slots,
        constraints=cons))
    policy = PolicyModel(lambda t, p: {p['step']['slots'][0]['name']: 'A'} if t == 'decide' else {})
    planner = Planner(spec, policy, track_provenance=True, prune=False, context_provenance=mode)
    run = planner.construct('q', {'items': [{'id': 'A'}, {'id': 'B'}]}, {})
    res = repair_historical(planner, run, call_budget=3)
    return dict(dag_edges=sorted(run.graph.edges | run.graph.guard_edges),
                closure_of_s0=sorted(closure_nodes(run, spec, {'s0'})),
                status=res.status)


def scenario_ce6_score_order():
    one_fail = [Finding('x', (), 'FAIL', frozenset(), True, '')]
    five_unknown = [Finding(f'u{k}', (), 'UNKNOWN', frozenset(), True, '') for k in range(5)]
    swapped = [Finding('y', (), 'FAIL', frozenset(), True, '')]
    return dict(unknowns_rank_better=score(five_unknown) < score(one_fail),
                fail_swap_accepted=score(swapped) <= score(one_fail))


def scenario_ce6_dominance():
    from gplan.repair_kernel import dominates
    old = {'x': 'FAIL'}
    return dict(unknowns_accepted=dominates({'x': 'PASS', **{f'u{k}': 'UNKNOWN' for k in range(5)}}, old)[0],
                fail_swap_accepted=dominates({'x': 'PASS', 'y': 'FAIL'}, {'x': 'FAIL', 'y': 'PASS'})[0])


def scenario_ce7_vacuous_operational_pass(protocol='legacy'):
    spec = Spec.from_dict(dict(name='dim', description='x',
        requirements={'n': {'type': 'number'}, 'who': {'type': 'text'}},
        catalogs={'items': {'key': 'id', 'fields': ['id']}}, dims={'d': ['req', 'n']},
        slots={'s': {'dim': 'd', 'kind': 'ref', 'catalog': 'items'},
               'z': {'kind': 'ref', 'catalog': 'items'}},
        constraints=[{'id': 'fill', 'forall': [['i', 'd']],
                      'check': ['filled', ['cell', 's', ['var', 'i']]]},
                     {'id': 'z', 'check': ['filled', ['cell', 'z']]}]))
    inst = SimpleNamespace(id='1', query='plan 3 days for bob', constants={}, issues=[],
                           catalogs={'items': [{'id': 'A'}]})
    bench = SimpleNamespace(spec=spec, export_template={'format': 'json'})
    pol = PolicyModel(lambda t, p: {'n': {'value': 3, 'evidence': 'three days'},
                                    'who': {'value': 'bob', 'evidence': 'bob'}}
                      if t == 'extract' else {'z': 'A'})
    ep = run_episode(bench, inst, pol, conditions=('guards',), arms=('global',), protocol=protocol)
    c = ep['conditions']['guards']['construction']
    return dict(reqs=ep['requirements'], operational_pass=bool(c['operational_pass']),
                kernel=c.get('kernel'), nodes=c['graph']['nodes'])


# ---------------------------------------------------------------------------
# RED: target behaviour of the trusted kernel

class TestRedTargets(unittest.TestCase):
    """Target behaviour. GREEN unless marked expectedFailure.

    CE5 is fixed by closure_mode='selective' (Phase 3); the conservative mode stays
    as the ablation, characterized below.

    CE1 and CE-null are fixed on the existing path (repair_historical certificate).
    CE2, CE3, CE4 and CE7 are fixed on the new path (kernel / protocol kernel_v1);
    the legacy protocol keeps them for byte parity (see TestDefectCharacterization).
    """

    def test_ce1_or_not_given_not_certified(self):
        """I5: a hard constraint must not read a requirement whose extraction failed."""
        self.assertFalse(scenario_ce1_failed_extraction('or_not_given')['certified'])

    def test_ce1_default_not_certified(self):
        """I5 via a different syntax: the guard must be semantic, not syntactic."""
        self.assertFalse(scenario_ce1_failed_extraction('default_inf')['certified'])

    def test_ce_null_sum_not_certified(self):
        """I2: NULL is not zero unless the catalog field declares null_means=zero."""
        self.assertFalse(scenario_ce_null_sum()['certified'])

    def test_ce2_sum_of_null_agrees_with_direct(self):
        """Metamorphic: a one-element sum is judged like the element itself."""
        obs = scenario_ce2_kernel()
        self.assertEqual(obs['sum_field'], obs['direct_compare'])

    def test_ce2_count_of_null_flag_is_unknown(self):
        self.assertEqual(scenario_ce2_kernel()['count_null_flag'], ['UNKNOWN'])

    def test_ce2_not_of_null_is_unknown(self):
        """`not` must not use Python truthiness on NULL."""
        self.assertEqual(scenario_ce2_kernel()['not_null_flag'], ['UNKNOWN'])

    def test_ce3_bool_requires_grounding(self):
        self.assertFalse(scenario_ce3_kernel_records()['bool_flipped']['strong'])

    def test_ce3_list_items_must_appear_in_request(self):
        self.assertEqual(scenario_ce3_kernel_records()['list_hallucinated']['status'], 'extraction_failed')

    def test_ce3_empty_list_requires_grounding(self):
        self.assertFalse(scenario_ce3_kernel_records()['list_emptied']['strong'])

    def test_ce3_number_bound_to_its_role(self):
        """A number present in the evidence is not enough: 2 is the party size."""
        self.assertFalse(scenario_ce3_kernel_records()['number_misbound']['strong'])

    def test_ce4_s0_independent_of_arm_set(self):
        """I8: under kernel_v1 the shared S0 is identical whatever arms are requested."""
        obs = scenario_ce4_arm_set_changes_s0('kernel_v1')
        self.assertEqual(obs['context_with'], obs['context_without'])
        self.assertEqual(obs['score_with'], obs['score_without'])
        self.assertEqual(obs['kernel_with'], obs['kernel_without'])

    def test_ce5_closure_follows_dependencies(self):
        """Selective repair: with no DAG edge, the closure of s0 is {s0} (closure_mode selective)."""
        obs = scenario_ce5_suffix_closure(mode='evidence')
        self.assertEqual(obs['closure_of_s0'], ['s0'])
        self.assertNotEqual(obs['status'], 'wallet_insufficient_for_candidates')

    def test_ce6_unknowns_do_not_beat_a_fail(self):
        """I9: acceptance is per-finding dominance, not a count (acceptance='dominance')."""
        self.assertFalse(scenario_ce6_dominance()['unknowns_accepted'])

    def test_ce6_fail_swap_is_not_progress(self):
        self.assertFalse(scenario_ce6_dominance()['fail_swap_accepted'])

    def test_ce7_undecided_dimension_is_not_a_pass(self):
        """I4: under kernel_v1 an unknown dimension is never a pass, for any arm."""
        obs = scenario_ce7_vacuous_operational_pass('kernel_v1')
        self.assertFalse(obs['kernel']['kernel_pass'])
        self.assertTrue(any(u.startswith('fill') for u in obs['kernel']['unknown']), obs['kernel'])


# ---------------------------------------------------------------------------
# Characterization: the defect exists today (fails once it is fixed)

class TestDefectCharacterization(unittest.TestCase):
    """Defects the *legacy* protocol keeps on purpose (byte parity with the historical
    baselines), the conservative closure ablation (CE5) and the count score kept by
    acceptance='count' (CE6). A failure here means the
    legacy path changed: re-check the parity digest before accepting it."""
    MSG = 'legacy behaviour changed: check tests/offline_baseline_digest.py parity'

    def test_ce1_legacy_audit_alone_would_certify(self):
        # the syntactic A4 guard still catches only the `implies` spelling
        obs = scenario_ce1_failed_extraction('implies_given')
        self.assertFalse(obs['certified'])
        self.assertIn('vacuous_implication', obs['blockers'])
        for form in ('or_not_given', 'default_inf'):
            obs = scenario_ce1_failed_extraction(form)
            self.assertTrue(obs['audit_certifiable'], form)   # A4 alone is fooled...
            self.assertFalse(obs['certified'], form)          # ...the kernel is not

    def test_ce2(self):
        obs = scenario_ce2_null_semantics()
        self.assertEqual(obs['direct_compare'], ['UNKNOWN'])
        self.assertEqual(obs['sum_field'], ['PASS'], self.MSG)
        self.assertEqual(obs['count_null_flag'], ['PASS'], self.MSG)
        self.assertEqual(obs['not_null_flag'], ['PASS'], self.MSG)

    def test_ce3(self):
        obs = scenario_ce3_grounding()
        for case in ('bool_flipped', 'list_hallucinated', 'list_emptied', 'number_misbound'):
            self.assertTrue(obs[case]['accepted'], f'{case}: {self.MSG}')

    def test_ce4(self):
        obs = scenario_ce4_arm_set_changes_s0()
        self.assertNotEqual(obs['context_with'], obs['context_without'], self.MSG)
        self.assertNotEqual(obs['score_with'], obs['score_without'], self.MSG)

    def test_ce5(self):
        obs = scenario_ce5_suffix_closure()
        self.assertEqual(obs['dag_edges'], [])
        self.assertEqual(obs['closure_of_s0'], [f's{k}' for k in range(6)])
        self.assertEqual(obs['status'], 'wallet_insufficient_for_candidates')

    def test_ce6(self):
        obs = scenario_ce6_score_order()
        self.assertTrue(obs['unknowns_rank_better'])
        self.assertTrue(obs['fail_swap_accepted'])

    def test_ce7(self):
        obs = scenario_ce7_vacuous_operational_pass()
        self.assertIsNone(obs['reqs']['n'])
        self.assertTrue(obs['operational_pass'], self.MSG)


# ---------------------------------------------------------------------------
# Invariant guards that hold today and must keep holding

def _random_monotone_expr(rng, cells, depth=3):
    """Monotone Kleene fragment: and/or/not/eq/le over cells and constants."""
    if depth == 0 or rng.random() < 0.3:
        a = ['cell', rng.choice(cells)]
        b = ['const', rng.randint(0, 3)] if rng.random() < 0.6 else ['cell', rng.choice(cells)]
        return [rng.choice(['eq', 'le']), a, b]
    op = rng.choice(['and', 'or', 'not'])
    if op == 'not':
        return ['not', _random_monotone_expr(rng, cells, depth - 1)]
    return [op] + [_random_monotone_expr(rng, cells, depth - 1)
                   for _ in range(rng.randint(2, 3))]


class TestInvariantGuards(unittest.TestCase):
    CELLS = ['x', 'y', 'z']

    def _spec(self, check):
        slots = {c: {'kind': 'number'} for c in self.CELLS}
        return Spec.from_dict(dict(name='mono', description='x', requirements={},
            catalogs={}, dims={}, slots=slots, constraints=[{'id': 'c', 'check': check}]))

    def test_i1_monotonicity_on_kleene_fragment(self):
        """I1: refining an undecided cell never flips a decided verdict."""
        rng = random.Random(20261122)
        for trial in range(300):
            spec = self._spec(_random_monotone_expr(rng, self.CELLS))
            full = {c: rng.randint(0, 3) for c in self.CELLS}
            partial = {c: v for c, v in full.items() if rng.random() < 0.5}
            before = _states(spec, {}, {}, partial, 'c')
            after = _states(spec, {}, {}, full, 'c')
            if before and before[0] in ('PASS', 'FAIL'):
                self.assertEqual(before, after, f'trial {trial}: {spec.constraints}')

    def test_i3_verify_is_pure_and_idempotent(self):
        rng = random.Random(7)
        for _ in range(50):
            spec = self._spec(_random_monotone_expr(rng, self.CELLS))
            plan = {c: rng.randint(0, 3) for c in self.CELLS if rng.random() < 0.7}
            snapshot = dict(plan)
            first = [(f.cid, f.state) for f in verify(spec, {}, {}, plan)]
            second = [(f.cid, f.state) for f in verify(spec, {}, {}, plan)]
            self.assertEqual(first, second)
            self.assertEqual(plan, snapshot)

    def test_metamorphic_implies_equals_or_not(self):
        """Evaluation agrees on `implies a b` and `or (not a) b`."""
        rng = random.Random(11)
        for _ in range(200):
            a = _random_monotone_expr(rng, self.CELLS, 2)
            b = _random_monotone_expr(rng, self.CELLS, 2)
            plan = {c: rng.randint(0, 3) for c in self.CELLS if rng.random() < 0.7}
            s1 = _states(self._spec(['implies', a, b]), {}, {}, plan, 'c')
            s2 = _states(self._spec(['or', ['not', a], b]), {}, {}, plan, 'c')
            self.assertEqual(s1, s2, (a, b, plan))

    def test_i7_wallet_never_exceeded(self):
        """I7: dispatched calls never exceed the wallet, even when calls fail."""
        for budget in range(0, 5):
            calls = []

            def flaky(task, payload, calls=calls):
                calls.append(task)
                if len(calls) % 2:
                    raise RuntimeError('injected fault')
                return {}

            meter = Meter(PolicyModel(flaky))
            with meter.limit_calls(budget):
                for _ in range(budget + 3):
                    try:
                        meter.complete('decide', {})
                    except Exception:
                        pass
            self.assertLessEqual(len(calls), budget)
            self.assertEqual(meter.total_calls, len(calls))


if __name__ == '__main__':
    unittest.main()
