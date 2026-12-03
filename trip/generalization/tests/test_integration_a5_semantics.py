"""A5 RED/GREEN: model output contracts, unknown semantics and model isolation."""
import json
import unittest
from types import SimpleNamespace

from gplan.model import Meter, PolicyModel
from gplan.planner import Planner
from gplan.spec import Spec, derived_values_match
from gplan.integration_v2 import assert_fresh, audit_development
from gplan.historical_v2 import repair_historical
from gplan.pipeline import run_episode, run_campaign
from gplan.verify import verify, score


CATS = {'items': [{'id': 'A'}, {'id': 'B'}]}


def make_spec(derive=None, two=False):
    slots = {'a': {'kind': 'ref', 'catalog': 'items'}}
    constraints = [{'id': 'required_a', 'check': ['filled', ['cell', 'a']]}]
    if two:
        slots['b'] = {'kind': 'ref', 'catalog': 'items'}
        constraints.append({'id': 'required_b', 'check': ['filled', ['cell', 'b']]})
    if derive is not None:
        slots['d'] = {'kind': 'text', 'derive': derive}
        constraints.append({'id': 'known_d', 'check': ['known', ['cell', 'd']]})
    return Spec.from_dict(dict(name='contract', description='synthetic task',
        requirements={}, catalogs={'items': {'key': 'id', 'fields': ['id']}},
        dims={}, slots=slots, constraints=constraints))


def audit_for(spec, run):
    reference = {c: ('A' if c in ('a', 'b') else None)
                 for c in run.graph.cell_node}
    negative = dict(reference, a=None)
    return audit_development(
        spec, run, reference, mandatory_slots=('a',), mandatory_requirements=(),
        hard_negatives=({'catalogs': run.catalogs, 'reqs': run.reqs,
                         'plan': negative},),
        coverage_attested=True, evidence_origin='synthetic')


def backend(outputs):
    counter = {'a': 0, 'b': 0}
    def reply(task, payload):
        if task != 'decide':
            return {}
        name = payload['step']['slots'][0]['name']
        counter[name] += 1
        return outputs(name, counter[name])
    return PolicyModel(reply)


def setup_run(spec, outputs):
    planner = Planner(spec, backend(outputs), track_provenance=True, prune=False)
    return planner, planner.construct('synthetic', CATS, {})


class ContractA5Tests(unittest.TestCase):
    def test_invalid_extra_key_cannot_certify_s0(self):
        spec = make_spec()
        planner, run = setup_run(spec, lambda name, attempt: {'a': 'A', 'forbidden': 'nonsense'})
        audit, evidence = audit_for(spec, run)
        self.assertTrue(audit.certifiable, audit.as_dict())
        result = repair_historical(planner, run, call_budget=0, audit=audit, evidence=evidence)
        self.assertFalse(result.certified)
        self.assertFalse(result.operational_pass)

    def test_clean_output_still_certifies(self):
        spec = make_spec()
        planner, run = setup_run(spec, lambda name, attempt: {'a': 'A'})
        audit, evidence = audit_for(spec, run)
        result = repair_historical(planner, run, call_budget=0, audit=audit, evidence=evidence)
        self.assertTrue(result.certified)

    def test_repair_of_invalid_output_recertifies_new_version(self):
        spec = make_spec()
        planner, run = setup_run(spec, lambda name, attempt:
            {'a': 'A', 'forbidden': 'x'} if attempt == 1 else {'a': 'A'})
        audit, evidence = audit_for(spec, run)
        result = repair_historical(planner, run, call_budget=1, audit=audit, evidence=evidence)
        self.assertEqual(result.calls, 1)
        self.assertTrue(result.certified)
        self.assertEqual(result.registry.current()['a'].version, 2)
        self.assertEqual(run.registry.current()['a'].version, 1)

    def test_errors_other_nodes_do_not_disappear_by_repairing_one(self):
        spec = make_spec(two=True)
        planner, run = setup_run(spec, lambda name, attempt:
            {name: 'A', 'forbidden': name} if attempt == 1 else {name: 'A'})
        audit, evidence = audit_for(spec, run)
        result = repair_historical(planner, run, call_budget=1, max_rounds=2,
                                   audit=audit, evidence=evidence)
        self.assertFalse(result.certified)
        self.assertFalse(result.operational_pass)
        self.assertEqual(result.calls, 1)

    def test_no_candidates_is_not_a_contract_violation(self):
        spec = make_spec()
        empty = {'items': []}
        p = Planner(spec, PolicyModel(lambda task, payload: {}), track_provenance=True)
        run = p.construct('synthetic', empty, {})
        assert_fresh(run, spec, run.plan)
        self.assertEqual(run.events[0]['errors'], ['no_candidates'])
        self.assertFalse(any(run.output_contracts.values()))

    def test_bad_co_output_invalidates_entire_node(self):
        spec = Spec.from_dict(dict(name='cooutput', description='two slots',
            requirements={}, catalogs={'items': {'key': 'id', 'fields': ['id']}},
            dims={}, groups={'both': ['a', 'b']},
            slots={'a': {'kind': 'ref','catalog':'items'},
                   'b': {'kind': 'ref','catalog':'items'}},
            constraints=[{'id':'both', 'check':['and',
                ['filled',['cell','a']],['filled',['cell','b']]]}]))
        planner = Planner(spec, PolicyModel(lambda task,payload:
            {'a':'A','b':'B','forbidden':'x'} if task=='decide' else {}),
            track_provenance=True, prune=False)
        run = planner.construct('synthetic', CATS, {})
        audit,evidence = audit_for(spec,run)
        result=repair_historical(planner,run,call_budget=0,audit=audit,evidence=evidence)
        self.assertFalse(result.certified)
        self.assertFalse(result.operational_pass)


class UnknownA5Tests(unittest.TestCase):
    def check_unknown(self, expression):
        spec = make_spec(derive=expression)
        planner, run = setup_run(spec, lambda name, attempt: {'a': 'A'})
        self.assertNotEqual(score(verify(spec, CATS, {}, run.plan)), (0, 0))
        self.assertFalse(derived_values_match(spec, CATS, {}, {'a':'A','d':None}))
        self.assertNotEqual(run.plan['d'], None)
        self.assertEqual(json.loads(json.dumps(run.plan))['d'], run.plan['d'])
        assert_fresh(run, spec, run.plan)
        audit, evidence = audit_for(spec, run)
        result=repair_historical(planner,run,call_budget=0,audit=audit,evidence=evidence)
        self.assertFalse(result.certified)

    def test_unknown_operator_not_known_null(self):
        self.check_unknown(['unknown'])

    def test_nth_out_of_range_not_known_null(self):
        self.check_unknown(['nth', ['const', ['x']], 4])

    def test_legitimate_null_is_known(self):
        spec=make_spec(derive=['const', None])
        planner,run=setup_run(spec,lambda name, attempt: {'a':'A'})
        self.assertIsNone(run.plan['d'])
        self.assertEqual(score(verify(spec,CATS,{},run.plan)), (0,0))
        self.assertTrue(derived_values_match(spec,CATS,{},run.plan))

    def test_nested_unknown_does_not_become_known(self):
        spec=make_spec(derive=['nth', ['const', ['x']], 4])
        spec.slots['d'].derive=['if', ['known', ['nth', ['const', ['x']], 4]],
                                ['const','present'], ['unknown']]
        planner,run=setup_run(spec,lambda name,attempt: {'a':'A'})
        self.assertNotEqual(score(verify(spec,CATS,{},run.plan)),(0,0))


class IsolationA5Tests(unittest.TestCase):
    def fixture(self):
        spec=make_spec()
        inst=SimpleNamespace(id='1',query='synthetic',constants={},issues=[],
                             catalogs=CATS)
        bench=SimpleNamespace(name='synthetic',spec=spec,export_template={'format':'json'},
                              official=None,instances=lambda limit=None: [inst])
        return bench,inst

    def test_reused_factory_model_rejected(self):
        bench,_=self.fixture()
        shared=PolicyModel(lambda task,payload: {'a':'A'} if task=='decide' else {})
        with self.assertRaises(ValueError):
            run_campaign(bench,lambda instance:shared, isolate_models=True,
                conditions=('guards',),arms=('R4-P0','R5-P1'))

    def test_reused_underlying_model_wrapped_in_meter_rejected(self):
        bench,_=self.fixture()
        shared=PolicyModel(lambda task,payload: {'a':'A'} if task=='decide' else {})
        with self.assertRaises(ValueError):
            run_campaign(bench,lambda instance:Meter(shared),isolate_models=True,
                conditions=('guards',),arms=('R4-P0','R5-P1'))

    def test_distinct_models_are_not_attested_seed_replay_equivalent(self):
        bench,_=self.fixture()
        campaign=run_campaign(bench,lambda instance:PolicyModel(
            lambda task,payload: {'a':'A'} if task=='decide' else {}),
            isolate_models=True,conditions=('guards',),arms=('R4-P0','R5-P1'))
        self.assertNotEqual(campaign['model_isolation'],'per_condition_and_arm')
        self.assertNotEqual(campaign['episodes'][0]['historical_comparison']['model_state'],
                            'isolated_per_arm')
        self.assertFalse(campaign['episodes'][0]['historical_comparison']['paired_fairness_attested'])


class ExtendedA5AdversarialTests(unittest.TestCase):
    def test_pipeline_construction_reports_contract_fail_not_false_pass(self):
        spec = make_spec()
        inst = SimpleNamespace(id='x', query='synthetic', constants={}, issues=[], catalogs=CATS)
        bench = SimpleNamespace(spec=spec, export_template={'format': 'json'})
        ep = run_episode(bench, inst, PolicyModel(lambda task, payload:
            {'a': 'A', 'forbidden': 'nonsense'} if task == 'decide' else {}),
            conditions=('guards',), arms=('R5-P1',), call_budget=0)
        construction = ep['conditions']['guards']['construction']
        self.assertFalse(construction['operational_pass'])
        self.assertTrue(any('_output_contract:' in failure for failure in construction['fails']))
        self.assertFalse(ep['conditions']['guards']['repair']['R5-P1']['certified'])

    def test_distinct_wrappers_sharing_stateful_policy_rejected(self):
        bench, _ = IsolationA5Tests().fixture()
        state = {'count': 0}
        def shared_policy(task, payload):
            state['count'] += 1
            return {'a': 'A'} if task == 'decide' else {}
        with self.assertRaises(ValueError):
            run_campaign(bench, lambda instance: PolicyModel(shared_policy),
                isolate_models=True, conditions=('guards',), arms=('R4-P0','R5-P1'))

    def test_audit_spec_rejects_unknown_collapsed_in_reference(self):
        spec = make_spec(derive=['unknown'])
        planner, run = setup_run(spec, lambda name, attempt: {'a': 'A'})
        audit, evidence = audit_for(spec, run)
        self.assertFalse(audit.certifiable)
        self.assertIn('reference_derivations_mismatch',
                      {issue.code for issue in audit.issues})
        from gplan.spec_guard_v2 import recovered_is_certified
        findings = verify(spec, CATS, {}, {'a': 'A', 'd': None})
        self.assertFalse(recovered_is_certified(
            findings, audit, spec=spec, catalogs=CATS, reqs={},
            plan={'a':'A','d':None}, graph=run.graph, evidence=evidence))


class A4RuntimeBindingTests(unittest.TestCase):
    def test_a4_runtime_gate_rejects_invalid_contract_and_tampering(self):
        from gplan.spec_guard_v2 import recovered_is_certified
        spec=make_spec()
        planner,run=setup_run(spec,lambda name,attempt: {'a':'A','forbidden':'x'})
        audit,evidence=audit_for(spec,run)
        findings=verify(spec,CATS,{},run.plan)
        self.assertTrue(audit.certifiable)
        self.assertFalse(recovered_is_certified(
            findings,audit,spec=spec,catalogs=CATS,reqs={},
            plan=run.plan,graph=run.graph,evidence=evidence,runtime=run))
        run.output_contracts.clear()  # erasing the ledger cannot launder proof
        self.assertFalse(recovered_is_certified(
            findings,audit,spec=spec,catalogs=CATS,reqs={},
            plan=run.plan,graph=run.graph,evidence=evidence,runtime=run))

    def test_a4_runtime_gate_accepts_clean_bound_snapshot(self):
        from gplan.spec_guard_v2 import recovered_is_certified
        spec=make_spec()
        planner,run=setup_run(spec,lambda name,attempt: {'a':'A'})
        audit,evidence=audit_for(spec,run)
        self.assertTrue(recovered_is_certified(
            verify(spec,CATS,{},run.plan),audit,spec=spec,catalogs=CATS,
            reqs={},plan=run.plan,graph=run.graph,evidence=evidence,runtime=run))


class MissingDataFailClosedTests(unittest.TestCase):
    def test_missing_catalog_field_is_unknown_not_known_null(self):
        spec=Spec.from_dict(dict(name='fields',description='missing field',
            requirements={},catalogs={'items':{'key':'id','fields':['id','cost']}},
            dims={},slots={'a':{'kind':'ref','catalog':'items'},
                           'd':{'kind':'number','derive':['get',['row',['cell','a']],'cost']}},
            constraints=[{'id':'required','check':['filled',['cell','a']]},
                         {'id':'value_known','check':['known',['cell','d']]}]))
        planner=Planner(spec,PolicyModel(lambda task,p: {'a':'A'} if task=='decide' else {}),
                        track_provenance=True,prune=False)
        run=planner.construct('synthetic',{'items':[{'id':'A'}]}, {})
        self.assertNotEqual(score(verify(spec,run.catalogs,{},run.plan)), (0,0))

    def test_missing_requirement_is_unknown_not_null(self):
        spec=Spec.from_dict(dict(name='req',description='missing req',
            requirements={'limit':{'type':'number','source':'context'}},
            catalogs={'items':{'key':'id','fields':['id']}},dims={},
            slots={'a':{'kind':'ref','catalog':'items'},
                   'd':{'kind':'number','derive':['req','limit']}},
            constraints=[{'id':'required','check':['filled',['cell','a']]},
                         {'id':'value_known','check':['known',['cell','d']]}]))
        planner=Planner(spec,PolicyModel(lambda task,p: {'a':'A'} if task=='decide' else {}),
                        track_provenance=True,prune=False)
        run=planner.construct('synthetic',CATS,{})
        self.assertNotEqual(score(verify(spec,CATS,{},run.plan)),(0,0))

    def test_sum_field_does_not_treat_missing_column_as_zero(self):
        spec=Spec.from_dict(dict(name='sumfield',description='missing sum field',
            requirements={},catalogs={'items':{'key':'id','fields':['id','cost']}},
            dims={},slots={'a':{'kind':'ref','catalog':'items','many':True},
                           'd':{'kind':'number','derive':
                                ['sum_field',['rows',['cell','a']],'cost']}},
            constraints=[{'id':'required','check':['filled',['cell','a']]},
                         {'id':'value_known','check':['known',['cell','d']]}]))
        planner=Planner(spec,PolicyModel(lambda task,p: {'a':['A']} if task=='decide' else {}),
                        track_provenance=True,prune=False)
        run=planner.construct('synthetic',{'items':[{'id':'A'}]}, {})
        self.assertNotEqual(score(verify(spec,run.catalogs,{},run.plan)),(0,0))


class NoUnattestedCertificationTests(unittest.TestCase):
    def test_direct_a4_call_without_runtime_provenance_is_not_final_certificate(self):
        from gplan.spec_guard_v2 import recovered_is_certified
        spec=make_spec()
        _,run=setup_run(spec,lambda name,attempt: {'a':'A'})
        audit,evidence=audit_for(spec,run)
        self.assertTrue(audit.certifiable)
        self.assertFalse(recovered_is_certified(
            verify(spec,CATS,{},run.plan),audit,spec=spec,catalogs=CATS,
            reqs={},plan=run.plan,graph=run.graph,evidence=evidence))
