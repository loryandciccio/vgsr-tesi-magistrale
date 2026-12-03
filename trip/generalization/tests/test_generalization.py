"""Offline tests: one core, three unrelated domains. No network, no real model.

The policy model below is a deterministic stand-in (first candidate, optional
injected mistakes). Passing tests show that the mechanics are domain-agnostic;
they are not evidence about how well any real LLM plans.
"""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domains import car, meetings, travel  # noqa: E402
from gplan.decompose import decompose  # noqa: E402
from gplan.dsl import UNK, SpecError, ev  # noqa: E402
from gplan.induce import induce, validate_spec  # noqa: E402
from gplan.model import Meter, PolicyModel  # noqa: E402
from gplan.planner import Planner, ground_requirement  # noqa: E402
from gplan.repair import global_repair, options, repair  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan.verify import score, verify  # noqa: E402

DOMAINS = (travel, meetings, car)


def greedy(example, mistakes=None, replan=None):
    """First candidate everywhere; ``mistakes[node_id]`` overrides that node's first call."""
    mistakes, seen = dict(mistakes or {}), set()

    def policy(task, payload):
        if task == 'extract':
            return example['extraction']
        if task == 'edges':
            return {'edges': []}
        if task == 'replan':
            return replan(payload) if replan else {c: v['current'] for c, v in payload['cells'].items()}
        step = payload['step']
        if step['id'] in mistakes and step['id'] not in seen:
            seen.add(step['id'])
            return mistakes[step['id']]
        out, used = {}, set()
        for s in step['slots']:  # candidates are pruned per slot; siblings of one step are not
            rows = [r for r in payload['candidates'].get(s['name']) or [] if r[first_key(r)] not in used]
            first = rows[0][first_key(rows[0])] if rows else None
            used.add(first)
            out[s['name']] = [first] if s['many'] and first is not None else first
        return out
    return PolicyModel(policy)


def first_key(row):
    return next(iter(row))


class LanguageTests(unittest.TestCase):
    def setUp(self):
        self.spec = Spec.from_dict(travel.SPEC)

    def ctx(self, plan):
        return self.spec.ctx(travel.CATALOGS, travel.REQS, plan)

    def test_undecided_is_unknown_and_decided_empty_is_false(self):
        e = ['filled', ['cell', 'transport', 1]]
        self.assertIs(ev(e, self.ctx({}), {}), UNK)
        self.assertIs(ev(e, self.ctx({'transport[1]': '-'}), {}), False)

    def test_kleene_implication_reads_only_what_it_needs(self):
        c = self.ctx({'from[2]': 'Milan', 'to[2]': 'Milan'})
        e = ['implies', ['neq', ['cell', 'from', 2], ['cell', 'to', 2]], ['filled', ['cell', 'transport', 2]]]
        self.assertIs(ev(e, c, {}), True)
        self.assertEqual(c.reads, {'from[2]', 'to[2]'})

    def test_list_slot_is_grounded_item_by_item(self):
        """The class of bug found in the frozen verifier cannot arise: lists are split first."""
        plan = {'from[2]': 'Milan', 'to[2]': 'Milan',
                'attractions[2]': 'Castello Sforzesco; Pinacoteca di Brera'}
        e = travel.SPEC['constraints'][10]['check']
        self.assertEqual(travel.SPEC['constraints'][10]['id'], 'attractions_grounded')
        self.assertIs(ev(e, self.ctx(plan), {'d': 2}), True)

    def test_distinct_narrows_scope_to_duplicates(self):
        plan = dict(travel.GOLD, **{'dinner[2]': 'Forno Campo'})
        f = [x for x in verify(self.spec, travel.CATALOGS, travel.REQS, plan) if x.cid == 'distinct_restaurants'][0]
        self.assertEqual(f.state, 'FAIL')
        self.assertEqual(f.scope, {'breakfast[1]', 'dinner[2]'})

    def test_type_check_rejects_unknown_names(self):
        bad = copy.deepcopy(car.SPEC)
        bad['constraints'].append({'id': 'x', 'check': ['ge', ['get', ['row', ['cell', 'boat']], 'seats'], 1]})
        with self.assertRaises(SpecError):
            Spec.from_dict(bad)


class DecompositionTests(unittest.TestCase):
    def test_dependencies_are_derived_from_constraints(self):
        spec = Spec.from_dict(car.SPEC)
        g = decompose(spec, car.CATALOGS, car.REQS, 'guards')
        self.assertEqual(g.guard_edges, {('car', 'insurance'), ('car', 'dealer')})
        spec = Spec.from_dict(travel.SPEC)
        g = decompose(spec, travel.CATALOGS, travel.REQS, 'guards')
        self.assertIn(('to[1]', 'accommodation[1]'), g.guard_edges)
        self.assertIn(('from[1]', 'transport[1]'), g.guard_edges)
        self.assertLess(g.order.index('to[2]'), g.order.index('accommodation[2]'))

    def test_chain_adds_coupling_edges_and_stays_acyclic(self):
        spec = Spec.from_dict(meetings.SPEC)
        guards = decompose(spec, meetings.CATALOGS, meetings.REQS, 'guards')
        chain = decompose(spec, meetings.CATALOGS, meetings.REQS, 'chain')
        self.assertEqual(guards.edges, set())
        self.assertEqual(chain.edges, {('start[1]', 'start[2]')})

    def test_auto_rejects_cycles_and_unknown_nodes(self):
        spec = Spec.from_dict(car.SPEC)
        g = decompose(spec, car.CATALOGS, car.REQS, 'auto',
                      [('insurance', 'car'), ('dealer', 'insurance'), ('car', 'boat')])
        self.assertIn(('dealer', 'insurance'), g.edges)
        self.assertEqual({r for _, r in g.rejected}, {'would_create_cycle', 'unknown_node_or_self_edge'})

    def test_mutually_guarding_slots_are_rejected(self):
        bad = copy.deepcopy(car.SPEC)
        bad['constraints'].append({'id': 'loop', 'check': ['grounded', ['cell', 'car'],
                                                           ['class', ROW_INS_CLASS]]})
        with self.assertRaises(SpecError):
            decompose(Spec.from_dict(bad), car.CATALOGS, car.REQS, 'guards')


ROW_INS_CLASS = ['get', ['row', ['cell', 'insurance']], 'class']


class ExtractionTests(unittest.TestCase):
    def test_values_must_be_written_in_the_request(self):
        r = {'type': 'number'}
        q = 'Budget of $3,100 for two'
        self.assertEqual(ground_requirement(r, {'value': 3100, 'evidence': 'Budget of $3,100'}, q), (3100, None))
        self.assertEqual(ground_requirement(r, {'value': 3000, 'evidence': 'Budget of $3,100'}, q)[1],
                         'number_not_in_evidence')
        self.assertEqual(ground_requirement(r, {'value': 3100, 'evidence': 'budget 3100'}, q)[1],
                         'evidence_not_in_request')

    def test_each_domain_extracts_its_own_requirements(self):
        for mod in DOMAINS:
            planner = Planner(Spec.from_dict(mod.SPEC), greedy(mod.EXAMPLE))
            reqs, issues = planner.extract(mod.QUERY)
            self.assertEqual((reqs, issues), (mod.REQS, {}), mod.SPEC['name'])


class EndToEndTests(unittest.TestCase):
    def build(self, mod, mistakes=None, strategy='guards', replan=None):
        planner = Planner(Spec.from_dict(mod.SPEC), greedy(mod.EXAMPLE, mistakes, replan), strategy=strategy)
        reqs, _ = planner.extract(mod.QUERY)
        return planner, planner.construct(mod.QUERY, mod.CATALOGS, reqs)

    def test_same_core_builds_valid_plans_in_three_domains(self):
        for mod in DOMAINS:
            for strategy in ('none', 'guards', 'chain'):
                planner, run = self.build(mod, strategy=strategy)
                findings = verify(planner.spec, run.catalogs, run.reqs, run.plan)
                self.assertEqual(score(findings), (0, 0), (mod.SPEC['name'], strategy,
                                 [f.label for f in findings if f.state != 'PASS']))

    def test_travel_selective_repair_targets_the_producer(self):
        planner, run = self.build(travel, {'accommodation[1]': {'accommodation': 'Duomo Suites'}})
        fails = {f.cid for f in verify(planner.spec, run.catalogs, run.reqs, run.plan) if f.state == 'FAIL'}
        self.assertEqual(fails, {'room_type', 'budget'})
        before = planner.model.total_calls
        result = repair(planner, run, 'cost_aware')
        self.assertTrue(result.recovered)
        self.assertEqual(result.trace[0]['targets'], ['accommodation[1]'])
        self.assertEqual(planner.model.total_calls - before, 1)

    def test_chain_makes_the_same_repair_more_expensive(self):
        planner, run = self.build(travel, {'accommodation[1]': {'accommodation': 'Duomo Suites'}}, 'chain')
        best = min(options(run.graph, verify(planner.spec, run.catalogs, run.reqs, run.plan)),
                   key=lambda o: (-o['fails_hit'], o['calls']))
        self.assertEqual(best['targets'], ['accommodation[1]'])
        self.assertGreater(best['calls'], 1)  # coupled downstream decisions are recomputed too

    def test_global_baseline_uses_one_large_call(self):
        planner, run = self.build(travel, {'accommodation[1]': {'accommodation': 'Duomo Suites'}})
        units = planner.model.units_in
        result = global_repair(planner, run, max_rounds=1)  # stubborn stand-in: rewrites the same plan
        self.assertFalse(result.recovered)
        self.assertEqual(result.trace[0]['actual_calls'], 1)
        self.assertGreater(planner.model.units_in - units, max(e['units_in'] for e in planner.model.log[:-1]))

    def test_meetings_overlap_is_repaired(self):
        planner, run = self.build(meetings, {'start[2]': {'start': '10:00'}})
        fails = {f.cid for f in verify(planner.spec, run.catalogs, run.reqs, run.plan) if f.state == 'FAIL'}
        self.assertEqual(fails, {'meetings_disjoint'})
        result = repair(planner, run, 'cost_aware')
        self.assertTrue(result.recovered)
        self.assertEqual(result.trace[0]['actual_calls'], 1)

    def test_car_repair_propagates_to_derived_dependants(self):
        planner, run = self.build(car, {'car': {'car': 'Volt City'}})
        self.assertEqual(run.plan['insurance'], 'Basic B')  # consistent with the wrong car
        result = repair(planner, run, 'cost_aware')
        self.assertTrue(result.recovered)
        self.assertEqual(result.trace[0]['closure'], ['car', 'insurance', 'dealer'])
        self.assertEqual(result.plan, car.GOLD)

    def test_deterministic_fallback_saves_the_target_call(self):
        planner, run = self.build(car, {'car': {'car': 'Volt City'}})
        result = repair(planner, run, 'cost_aware', fallback=True)
        self.assertTrue(result.recovered)
        self.assertEqual((result.trace[0]['calls'], result.trace[0]['actual_calls']), (2, 2))

    def test_invented_values_are_never_kept(self):
        planner, run = self.build(car, {'car': {'car': 'Flying Car'}})
        self.assertIsNone(run.plan['car'])
        self.assertTrue(any(e['errors'] for e in run.events if e['kind'] == 'decide'))

    def test_call_budget_is_respected(self):
        planner, run = self.build(car, {'car': {'car': 'Volt City'}})
        result = repair(planner, run, 'cost_aware', call_budget=2)
        self.assertFalse(result.recovered)
        self.assertEqual(result.trace[-1]['status'], 'no_eligible_option')


class InductionTests(unittest.TestCase):
    def test_reference_specs_pass_their_own_gold(self):
        for mod in DOMAINS:
            report, _ = validate_spec(mod.SPEC, [mod.EXAMPLE])
            self.assertTrue(report['accept'], (mod.SPEC['name'], report))

    def test_gold_check_catches_a_list_lookup_bug(self):
        """A spec that treats the attraction list as one name is rejected on gold data."""
        buggy = copy.deepcopy(travel.SPEC)
        buggy['slots']['attractions']['many'] = False
        report, _ = validate_spec(buggy, [travel.EXAMPLE])
        self.assertFalse(report['accept'])
        self.assertIn('attractions_grounded:2', {f['finding'] for f in report['false_fails']})

    def test_grounding_of_ref_cells_is_implicit(self):
        """Without its explicit grounding check a spec still detects invented keys: the core adds it."""
        weak = copy.deepcopy(car.SPEC)
        weak['constraints'] = [c for c in weak['constraints'] if c['id'] not in ('car_grounded',)]
        report, _ = validate_spec(weak, [car.EXAMPLE])
        self.assertTrue(report['accept'], report)
        self.assertEqual(report['invented_detected'], report['invented_total'])
        self.assertIn('_grounded_car', {c['id'] for c in Spec.from_dict(weak).constraints})

    def test_induction_loop_feeds_the_report_back(self):
        buggy = copy.deepcopy(travel.SPEC)
        buggy['slots']['attractions']['many'] = False
        reports = []

        def policy(task, payload):
            reports.append(payload['previous_report'])
            return buggy if payload['previous_report'] is None else travel.SPEC
        meter = Meter(PolicyModel(policy))
        spec, history = induce(meter, 'plan a trip', {}, [travel.EXAMPLE])
        self.assertIsNotNone(spec)
        self.assertEqual([h['report']['accept'] for h in history], [False, True])
        self.assertTrue(reports[1]['false_fails'])


if __name__ == '__main__':
    unittest.main()

class GenericDecideContextTests(unittest.TestCase):
    """A DAG dependency is not the only reason to remember prior decisions."""

    def make_spec(self):
        return Spec.from_dict(dict(
            name='shelves', description='Choose distinct products for two shelves',
            requirements={}, catalogs={'products': {'key': 'sku', 'fields': ['sku']}},
            dims={'shelf': ['const', 2]},
            slots={'product': {'kind': 'ref', 'catalog': 'products', 'dim': 'shelf'}},
            constraints=[{'id': 'unique', 'check':
                          ['distinct', 'i', 'shelf', ['cell', 'product', ['var', 'i']]]}]))

    def test_decide_sees_existing_partial_plan_without_dependency_edges(self):
        payloads = []
        def policy(task, payload):
            payloads.append(payload)
            return {'product': 'a' if len(payloads) == 1 else 'b'}
        planner = Planner(self.make_spec(), PolicyModel(policy))
        run = planner.construct('Select distinct items', {'products': [{'sku': 'a'}, {'sku': 'b'}]}, {})
        self.assertEqual(len(payloads), 2)
        self.assertFalse(run.graph.edges)
        self.assertEqual(payloads[1]['context']['product[1]'], 'a')
        self.assertEqual(run.plan['product[2]'], 'b')

    def test_choice_outside_pruned_candidates_is_reported_for_repair(self):
        payloads = []
        def policy(task, payload):
            payloads.append(payload)
            return {'product': 'a'}
        planner = Planner(self.make_spec(), PolicyModel(policy))
        run = planner.construct('Select distinct items', {'products': [{'sku': 'a'}, {'sku': 'b'}]}, {})
        self.assertEqual([r['sku'] for r in payloads[1]['candidates']['product']], ['b'])
        self.assertEqual(run.plan['product[2]'], 'a')
        self.assertIn('product: outside_pruned_candidates', run.events[-1]['errors'])
        self.assertEqual({f.cid for f in verify(planner.spec, run.catalogs, run.reqs, run.plan)
                          if f.state == 'FAIL'}, {'unique'})

    def test_empty_candidate_set_does_not_call_model(self):
        calls = []
        def policy(task, payload):
            calls.append(payload)
            return {'product': 'a'}
        planner = Planner(self.make_spec(), PolicyModel(policy))
        run = planner.construct('Select distinct items', {'products': [{'sku': 'a'}]}, {})
        self.assertEqual(len(calls), 1)
        self.assertIsNone(run.plan['product[2]'])
        self.assertTrue(run.events[-1]['skipped_model_call'])
        self.assertIn('no_candidates', run.events[-1]['errors'])
