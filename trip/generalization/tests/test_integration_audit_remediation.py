"""RED/GREEN regressions for independently reproduced integration P0/P1."""
import copy
import unittest
from types import SimpleNamespace

from gplan.model import Meter, PolicyModel
from gplan.spec import Spec
from gplan.planner import Planner
from gplan.pipeline import run_episode
from gplan.historical_v2 import repair_historical
from gplan.integration_v2 import assert_fresh, FreshnessError
from gplan.verify import score, verify


def pair_spec():
    return Spec.from_dict(dict(
        name='pair', description='assign two distinct items', requirements={},
        catalogs={'items': {'key': 'id', 'fields': ['id']}}, dims={},
        slots={'a': {'kind': 'ref', 'catalog': 'items'},
               'b': {'kind': 'ref', 'catalog': 'items'}},
        constraints=[{'id': 'different', 'check': ['not', ['eq', ['cell', 'a'], ['cell', 'b']]]}]))


def bag_spec():
    return Spec.from_dict(dict(
        name='bag', description='choose at least two members', requirements={},
        catalogs={'items': {'key': 'id', 'fields': ['id']}}, dims={},
        slots={'bag': {'kind': 'ref', 'catalog': 'items', 'many': True}},
        constraints=[{'id': 'two', 'check': ['ge', ['size_of', ['cell', 'bag']], 2]}]))


CATS = {'items': [{'id': 'A'}, {'id': 'B'}]}


class AuditRemediationTests(unittest.TestCase):
    def test_p0_attempts_are_counted_on_exceptions(self):
        attempts = []
        def failing(task, payload):
            attempts.append(task)
            raise TimeoutError('uncertain response')
        meter = Meter(PolicyModel(failing))
        for _ in range(2):
            with self.assertRaises(TimeoutError):
                meter.complete('decide', {})
        snap = meter.snapshot()
        self.assertEqual(attempts, ['decide', 'decide'])
        self.assertEqual(snap['total_calls'], 2)
        self.assertEqual(snap['completed_calls'], 0)
        self.assertEqual(snap['failed_calls'], 2)
        self.assertEqual(snap['uncertain_calls'], 2)
        self.assertEqual(len(meter.log), 2)

    def test_p0_repair_exception_debits_budget_and_keeps_best(self):
        count = {'b': 0}
        def policy(task, payload):
            if task != 'decide':
                return {}
            name = payload['step']['slots'][0]['name']
            if name == 'a':
                return {'a': 'A'}
            count['b'] += 1
            if count['b'] == 1:
                return {'b': 'A'}
            raise TimeoutError('uncertain response')
        planner = Planner(pair_spec(), PolicyModel(policy), track_provenance=True)
        run = planner.construct('pair', copy.deepcopy(CATS), {})
        initial = copy.deepcopy(run.plan)
        before = planner.model.snapshot()
        result = repair_historical(planner, run, call_budget=1, max_rounds=5)
        after = planner.model.snapshot()
        self.assertEqual(after['total_calls'] - before['total_calls'], 1)
        self.assertEqual(after['failed_calls'] - before['failed_calls'], 1)
        self.assertEqual(result.calls, 1)
        self.assertEqual(count['b'], 2)  # one construction, one attempted repair
        self.assertEqual(result.plan, initial)
        self.assertEqual(run.plan, initial)
        self.assertFalse(result.operational_pass)
        self.assertFalse(result.trace[0]['accepted'])

    def test_p0_advisory_many_pruning_is_not_hard(self):
        seen = []
        def policy(task, payload):
            if task == 'decide':
                seen.append(payload)
                return {'bag': ['A', 'B']}
            return {}
        spec = bag_spec()
        planner = Planner(spec, PolicyModel(policy), context_mode='advisory',
                          track_provenance=False)
        run = planner.construct('bag', copy.deepcopy(CATS), {})
        self.assertEqual([x['id'] for x in seen[0]['candidates']['bag']], ['A', 'B'])
        self.assertEqual(run.plan['bag'], ['A', 'B'])
        self.assertEqual(score(verify(spec, run.catalogs, {}, run.plan)), (0, 0))

    def test_p1_s0_identical_with_and_without_historical_arms(self):
        spec = bag_spec()
        inst = SimpleNamespace(id='test', query='choose members', constants={},
                               issues=[], catalogs=copy.deepcopy(CATS))
        bench = SimpleNamespace(spec=spec, export_template=None)
        def episode(arms):
            inputs = []
            def policy(task, payload):
                if task == 'decide':
                    inputs.append(copy.deepcopy(payload))
                    return {'bag': ['A', 'B']}
                return {}
            result = run_episode(bench, inst, PolicyModel(policy),
                                 conditions=('guards',), arms=arms,
                                 integration_context='advisory', call_budget=0)
            return result['conditions']['guards']['construction'], inputs
        baseline, base_inputs = episode(('global',))
        extended, ext_inputs = episode(('global', 'R4-P0', 'R5-P1'))
        self.assertEqual(extended, baseline)
        self.assertEqual(ext_inputs, base_inputs)

    def test_p1_graph_fingerprint_includes_semantic_node_and_topology(self):
        spec = pair_spec()
        planner = Planner(spec, PolicyModel(lambda task, payload:
                          {payload['step']['slots'][0]['name']: 'A'} if task == 'decide' else {}),
                          track_provenance=True)
        run = planner.construct('pair', copy.deepcopy(CATS), {})
        assert_fresh(run, spec, run.plan)
        node = run.graph.nodes['a']
        for field, value in [('index', 10), ('group', 'changed'),
                             ('slots', ['b']), ('cells', ['other'])]:
            with self.subTest(field=field):
                original = getattr(node, field)
                setattr(node, field, value)
                try:
                    with self.assertRaises(FreshnessError):
                        assert_fresh(run, spec, run.plan)
                finally:
                    setattr(node, field, original)
        for field, value in [('strategy', 'chain'), ('cell_node', {}),
                             ('guard_edges', {('a', 'b')}),
                             ('edges', {('a', 'b')}), ('relevant', {}),
                             ('rejected', [('a', 'b')])]:
            with self.subTest(field=field):
                original = getattr(run.graph, field)
                setattr(run.graph, field, value)
                try:
                    with self.assertRaises(FreshnessError):
                        assert_fresh(run, spec, run.plan)
                finally:
                    setattr(run.graph, field, original)
        assert_fresh(run, spec, run.plan)

    def test_p1_malformed_response_rejected_without_crashing_or_partial_acceptance(self):
        count = {'b': 0}
        previous = []
        def policy(task, payload):
            if task != 'decide':
                return {}
            s = payload['step']['slots'][0]['name']
            if s == 'a':
                return {'a': 'A'}
            count['b'] += 1
            if count['b'] == 1:
                return {'b': 'A'}
            previous.append(copy.deepcopy(payload.get('feedback', [])))
            return [{'b': 'B'}] if count['b'] == 2 else {'b': 'B'}
        spec = pair_spec()
        planner = Planner(spec, PolicyModel(policy), track_provenance=True)
        run = planner.construct('pair', copy.deepcopy(CATS), {})
        result = repair_historical(planner, run, call_budget=2, max_rounds=3)
        self.assertEqual(result.calls, 2)
        self.assertEqual(result.trace[0]['accepted'], False)
        self.assertEqual(result.trace[1]['accepted'], True)
        self.assertEqual(result.plan['b'], 'B')
        self.assertEqual(run.plan['b'], 'A')
        self.assertTrue(any(isinstance(f, dict) and f.get('discarded_because') == 'invalid_output'
                            for f in previous[1]))
        self.assertEqual(score(result.findings), (0, 0))

    def test_p1_missing_slot_output_not_accepted_as_repair(self):
        spec = pair_spec()
        tries = {'b': 0}
        def policy(task, payload):
            if task != 'decide':
                return {}
            name = payload['step']['slots'][0]['name']
            if name == 'a':
                return {'a': 'A'}
            tries['b'] += 1
            return {'b': 'A'} if tries['b'] == 1 else {}
        planner = Planner(spec, PolicyModel(policy), track_provenance=True)
        run = planner.construct('pair', copy.deepcopy(CATS), {})
        result = repair_historical(planner, run, call_budget=1)
        self.assertFalse(result.trace[0]['accepted'])
        self.assertEqual(result.plan, run.plan)


if __name__ == '__main__':
    unittest.main()


class UnexpectedReplyAndBudgetTests(unittest.TestCase):
    def test_global_repair_does_not_admit_partial_whole_plan(self):
        from gplan.repair import global_repair
        def policy(task, payload):
            if task == 'decide':
                return {payload['step']['slots'][0]['name']: 'A'}
            if task == 'replan':
                return {'a': 'A'}  # b omitted: NOT a valid full replacement
            return {}
        spec = pair_spec()
        planner = Planner(spec, PolicyModel(policy))
        run = planner.construct('pair', copy.deepcopy(CATS), {})
        self.assertEqual(score(verify(spec, run.catalogs, {}, run.plan)), (1, 0))
        result = global_repair(planner, run, max_rounds=1)
        self.assertEqual(result.plan, run.plan)
        self.assertFalse(result.trace[0]['accepted'])
        self.assertIn('invalid', result.trace[0].get('error', 'invalid'))

    def test_structured_malformed_on_auto_edges_and_extract(self):
        spec = pair_spec()
        planner = Planner(spec, PolicyModel(lambda task, payload:
                          ['not', 'an', 'object'] if task == 'edges' else {}), strategy='auto')
        with self.assertRaises(ValueError):
            planner.construct('pair', copy.deepcopy(CATS), {})
        extra_spec = Spec.from_dict(dict(
            name='requirements', description='extract', requirements={
                'count': {'type': 'number', 'source': 'query'}},
            catalogs={}, dims={}, slots={'answer': {'kind': 'number'}},
            constraints=[{'id': 'required', 'check': ['filled', ['cell', 'answer']]}]))
        extractor = Planner(extra_spec, PolicyModel(lambda task, payload: ['bad']))
        reqs, issues = extractor.extract('count 2', {})
        self.assertEqual(reqs['count'], None)
        self.assertEqual(issues['count'], 'invalid_extraction_response')

    def test_repair_rejects_unexpected_reply_keys(self):
        spec = pair_spec()
        calls = {'b': 0}
        def policy(task, payload):
            if task != 'decide':
                return {}
            s = payload['step']['slots'][0]['name']
            if s == 'a':
                return {'a': 'A'}
            calls['b'] += 1
            return {'b': 'A'} if calls['b'] == 1 else {'b': 'B', 'invented': 'x'}
        planner = Planner(spec, PolicyModel(policy), track_provenance=True)
        run = planner.construct('pair', copy.deepcopy(CATS), {})
        result = repair_historical(planner, run, call_budget=1)
        self.assertFalse(result.trace[0]['accepted'])
        self.assertEqual(result.plan, run.plan)

    def test_concurrent_pre_dispatch_wallet_is_atomic(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier = Barrier(8)
        actual = []
        meter = Meter(PolicyModel(lambda task, payload: actual.append(task) or {}))
        def attempt(_):
            barrier.wait()
            try:
                meter.complete('decide', {})
                return True
            except RuntimeError:
                return False
        with meter.limit_calls(1):
            with ThreadPoolExecutor(max_workers=8) as workers:
                outcomes = list(workers.map(attempt, range(8)))
        self.assertEqual(sum(outcomes), 1)
        self.assertEqual(len(actual), 1)
        self.assertEqual(meter.snapshot()['attempted_calls'], 1)

    def test_historical_retry_is_bounded_on_two_uncertain_attempts(self):
        calls = {'b': 0}
        def policy(task, payload):
            if task != 'decide':
                return {}
            s = payload['step']['slots'][0]['name']
            if s == 'a':
                return {'a': 'A'}
            calls['b'] += 1
            if calls['b'] == 1:
                return {'b': 'A'}
            raise TimeoutError('uncertain')
        spec = pair_spec()
        planner = Planner(spec, PolicyModel(policy), track_provenance=True)
        run = planner.construct('pair', copy.deepcopy(CATS), {})
        result = repair_historical(planner, run, call_budget=6, max_rounds=8)
        # Different repair targets are permitted; each target is attempted at most twice.
        self.assertLessEqual(result.calls, 6)
        self.assertEqual(result.calls, sum(t.get('calls', 0) for t in result.trace))
        self.assertEqual(sum(t.get('accepted', False) for t in result.trace), 0)
        from collections import Counter
        self.assertTrue(all(n <= 2 for n in Counter(tuple(t['targets'])
                      for t in result.trace if 'targets' in t).values()))
        self.assertEqual(result.plan, run.plan)

    def test_s0_four_domains_direct_guards_chain(self):
        from pathlib import Path
        from gplan.benchmark import Benchmark
        from gplan.fake import greedy_model
        base = Path(__file__).resolve().parents[1] / 'domains' / 'benchmarks'
        for domain in ('car', 'meetings', 'blocksworld', 'travel'):
            bench = Benchmark.load(base/domain/'benchmark.json')
            inst = bench.instances()[0]
            def run(arms):
                model = greedy_model({inst.query: inst.raw.get('_oracle_extraction', {})})
                return run_episode(bench, inst, model,
                    conditions=('direct', 'guards', 'chain'),
                    arms=arms, integration_context='advisory', call_budget=0)
            old = run(('global', 'cost_aware'))
            new = run(('global', 'cost_aware', 'R4-P0', 'R5-P1'))
            for condition in ('direct', 'guards', 'chain'):
                with self.subTest(domain=domain, condition=condition):
                    self.assertEqual(
                        old['conditions'][condition]['construction'],
                        new['conditions'][condition]['construction'])


class LegacyRepairSafetyTests(unittest.TestCase):
    def test_selective_baseline_cannot_accept_missing_slot_as_progress(self):
        from gplan.repair import repair
        counts = {'a': 0, 'b': 0}
        def policy(task, payload):
            if task != 'decide':
                return {}
            name = payload['step']['slots'][0]['name']
            counts[name] += 1
            return {name: 'A'} if counts[name] == 1 else {}
        spec = pair_spec()
        planner = Planner(spec, PolicyModel(policy))
        run = planner.construct('pair', copy.deepcopy(CATS), {})
        self.assertEqual(score(verify(spec, run.catalogs, {}, run.plan)), (1, 0))
        result = repair(planner, run, 'cost_aware', max_rounds=1, call_budget=1)
        self.assertEqual(result.plan, run.plan)
        self.assertFalse(result.trace[0]['accepted'])
        self.assertIn('invalid', result.trace[0]['error'])


class NestedWalletRaceTests(unittest.TestCase):
    def test_concurrent_scopes_must_release_their_own_limits(self):
        meter = Meter(PolicyModel(lambda task, payload: {}))
        wide = meter.limit_calls(5)
        tight = meter.limit_calls(1)
        wide.__enter__()
        tight.__enter__()
        try:
            wide.__exit__(None, None, None)  # independent scope ends first
            meter.complete('decide', {})
            with self.assertRaises(RuntimeError):
                meter.complete('decide', {})
            self.assertEqual(meter.total_calls, 1)
        finally:
            tight.__exit__(None, None, None)
