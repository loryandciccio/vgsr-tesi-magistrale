"""Phase 2: the trusted kernel wired into certification and pipeline metrics.

Offline only: PolicyModel and the public toy benchmarks; no sealed data.
"""
import copy
import hashlib
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from domains import car
from gplan.benchmark import Benchmark
from gplan.fake import greedy_model
from gplan.historical_v2 import repair_historical
from gplan.kernel import (CERTIFIED_UNDER_ASSUMPTIONS, OPERATIONAL_PASS, qualify_spec, spec_hash)
from gplan.model import PolicyModel
from gplan.pipeline import run_campaign, run_episode
from gplan.planner import Planner
from gplan.spec import Spec

ROOT = Path(__file__).resolve().parents[1]
CATS = {'items': [{'id': 'A', 'price': 10}, {'id': 'B', 'price': 99}]}


def spec_dict(limit=50):
    return dict(name='pick', description='pick an item', requirements={},
                catalogs={'items': {'key': 'id', 'fields': ['id', 'price']}}, dims={},
                slots={'a': {'kind': 'ref', 'catalog': 'items'}},
                constraints=[{'id': 'filled_a', 'check': ['filled', ['cell', 'a']]},
                             {'id': 'cheap', 'check': ['le', ['get', ['row', ['cell', 'a']], 'price'], limit]}])


DEV = [dict(catalogs=CATS, reqs={}, plan={'a': 'A'})]
NEG = [dict(catalogs=CATS, reqs={}, plan={'a': 'B'})]


def construct(spec, choice, extra=None):
    reply = {'a': choice, **(extra or {})}
    planner = Planner(spec, PolicyModel(lambda t, p: reply if t == 'decide' else {}),
                      track_provenance=True, prune=False)
    return planner, planner.construct('q', CATS, {})


class QualificationTests(unittest.TestCase):

    def test_spec_hash_tracks_meaning(self):
        self.assertEqual(spec_hash(Spec.from_dict(spec_dict())), spec_hash(Spec.from_dict(spec_dict())))
        self.assertNotEqual(spec_hash(Spec.from_dict(spec_dict())), spec_hash(Spec.from_dict(spec_dict(60))))

    def test_qualified_spec_certifies_without_an_instance_reference(self):
        spec = Spec.from_dict(spec_dict())
        q = qualify_spec(spec, DEV, NEG)
        self.assertTrue(q.qualified, q.reasons)
        planner, run = construct(spec, 'A')
        result = repair_historical(planner, run, call_budget=0, qualification=q)
        self.assertTrue(result.certified)
        self.assertEqual(result.qualification_source, 'spec_hash')
        self.assertEqual(result.certificate.state, CERTIFIED_UNDER_ASSUMPTIONS)
        self.assertTrue(result.certificate.claims['spec_qualified'])
        self.assertTrue(result.certificate.claims['process_contract'])

    def test_qualification_of_another_spec_does_not_transfer(self):
        q = qualify_spec(Spec.from_dict(spec_dict()), DEV, NEG)
        other = Spec.from_dict(spec_dict(60))
        planner, run = construct(other, 'A')
        result = repair_historical(planner, run, call_budget=0, qualification=q)
        self.assertFalse(result.certified)
        self.assertEqual(result.certificate.state, OPERATIONAL_PASS)
        self.assertFalse(result.certificate.claims['spec_qualified'])

    def test_failing_plan_is_never_certified(self):
        spec = Spec.from_dict(spec_dict())
        planner, run = construct(spec, 'B')
        result = repair_historical(planner, run, call_budget=0, qualification=qualify_spec(spec, DEV, NEG))
        self.assertFalse(result.certified)
        self.assertEqual(result.certificate.state, 'REJECTED')

    def test_contract_violation_blocks_certificate(self):
        spec = Spec.from_dict(spec_dict())
        planner, run = construct(spec, 'A', {'forbidden': 'nonsense'})
        result = repair_historical(planner, run, call_budget=0, qualification=qualify_spec(spec, DEV, NEG))
        self.assertFalse(result.certified)
        # the plan itself is fine: only claim (d) blocks
        self.assertEqual(result.certificate.state, OPERATIONAL_PASS)
        self.assertFalse(result.certificate.claims['process_contract'])

    def test_qualification_rejects_weak_specs(self):
        # a never-active constraint (vacuous on every example) is not qualified
        d = spec_dict()
        d['dims'] = {'k': 0}
        d['slots']['s'] = {'dim': 'k', 'kind': 'number'}
        d['constraints'].append({'id': 'never', 'forall': [['i', 'k']], 'check': ['le', ['cell', 's', ['var', 'i']], 1]})
        q = qualify_spec(Spec.from_dict(d), DEV)
        self.assertFalse(q.qualified)
        self.assertIn('never_active_constraints', q.reasons)
        # a hard negative that passes means the spec misses the intent
        q2 = qualify_spec(Spec.from_dict(spec_dict(1000)), DEV, NEG)
        self.assertIn('hard_negative_passes', q2.reasons)
        # a gold plan that does not pass
        q3 = qualify_spec(Spec.from_dict(spec_dict(5)), DEV)
        self.assertIn('gold_not_passing:0', q3.reasons)

    def test_reference_domain_qualifies(self):
        # the gold car is the dearest admissible one: no single-cell variant breaks the
        # budget, so qualification needs an explicit negative for it (A5 P1, falsification)
        self.assertIn('unfalsified_constraints',
                      qualify_spec(Spec.from_dict(car.SPEC), [car.EXAMPLE]).reasons)
        tight = dict(car.EXAMPLE, reqs=dict(car.EXAMPLE['reqs'], budget=30000))
        q = qualify_spec(Spec.from_dict(car.SPEC), [car.EXAMPLE], [tight])
        self.assertTrue(q.qualified, q.reasons)
        self.assertTrue(q.covers(Spec.from_dict(car.SPEC)))


class PipelineProtocolTests(unittest.TestCase):

    def _campaign(self, name, protocol):
        bench = Benchmark.load(ROOT / 'domains' / 'benchmarks' / name / 'benchmark.json')
        return run_campaign(
            bench, lambda inst: greedy_model({inst.query: inst.raw.get('_oracle_extraction', {})}),
            limit=1, conditions=('direct', 'guards', 'chain'), arms=('global', 'cost_aware'),
            max_rounds=2, protocol=protocol)

    def test_legacy_protocol_output_has_no_kernel_fields(self):
        data = json.dumps(self._campaign('car', 'legacy'), sort_keys=True, default=str)
        self.assertNotIn('"kernel"', data)
        self.assertNotIn('requirement_status', data)

    def test_kernel_protocol_judges_every_state_alike(self):
        for name in ('car', 'meetings', 'blocksworld', 'travel'):
            camp = self._campaign(name, 'kernel_v1')
            for ep in camp['episodes']:
                if ep.get('extraction_failed'):
                    continue
                self.assertEqual(ep['protocol'], 'kernel_v1')
                self.assertFalse(ep['s0_depends_on_arms'])
                for cond, rec in ep['conditions'].items():
                    self.assertIn('kernel', rec['construction'], (name, cond))
                    for arm, r in rec['repair'].items():
                        if 'score' in r:
                            self.assertIn('kernel', r, (name, cond, arm))

    def test_kernel_pass_never_exceeds_legacy_pass_without_collapse(self):
        """The kernel is stricter: on these benchmarks it never passes a state the legacy fails."""
        for name in ('car', 'meetings', 'blocksworld', 'travel'):
            camp = self._campaign(name, 'kernel_v1')
            for ep in camp['episodes']:
                for rec in ep['conditions'].values():
                    states = [rec['construction']] + [r for r in rec['repair'].values() if 'score' in r]
                    for st in states:
                        if st['kernel']['kernel_pass']:
                            self.assertTrue(st['no_fail'], (name, st['kernel']))

    def test_unknown_protocol_is_refused(self):
        bench = Benchmark.load(ROOT / 'domains' / 'benchmarks' / 'car' / 'benchmark.json')
        inst = bench.instances(1)[0]
        with self.assertRaises(ValueError):
            run_episode(bench, inst, greedy_model({}), protocol='kernel_v0')

    def test_historical_arm_reports_certificate_and_source(self):
        spec = Spec.from_dict(spec_dict())
        q = qualify_spec(spec, DEV, NEG)
        inst = SimpleNamespace(id='1', query='q', constants={}, issues=[], catalogs=CATS)
        bench = SimpleNamespace(spec=spec, export_template={'format': 'json'})
        ep = run_episode(bench, inst, PolicyModel(lambda t, p: {'a': 'A'} if t == 'decide' else {}),
                         conditions=('guards',), arms=('global', 'R5-P1'), call_budget=0,
                         protocol='kernel_v1', qualification=q)
        r5 = ep['conditions']['guards']['repair']['R5-P1']
        self.assertTrue(r5['certified'])
        self.assertEqual(r5['qualification_source'], 'spec_hash')
        self.assertEqual(r5['certificate']['state'], CERTIFIED_UNDER_ASSUMPTIONS)
        self.assertTrue(r5['kernel']['kernel_pass'])


if __name__ == '__main__':
    unittest.main()
