"""Integration-level adversarial tests (synthetic, offline, no model transport)."""
import unittest

from gplan.integration_v2 import (FreshnessError, assert_fresh,
                                  audit_development, closure_nodes)
from gplan.historical_v2 import repair_historical
from gplan.model import PolicyModel
from gplan.planner import Planner
from gplan.spec import Spec
from gplan.verify import score, verify


def inventory_spec(two=False):
    if two:
        return Spec.from_dict(dict(
            name='inventory', description='assign different inventory resources',
            requirements={},
            catalogs={'items': {'key':'id', 'fields':['id']}},
            dims={},
            slots={'a': {'kind':'ref','catalog':'items'},
                   'b': {'kind':'ref','catalog':'items'}},
            constraints=[{'id':'unique', 'check':['not',
                           ['eq',['cell','a'],['cell','b']]]}]))
    return Spec.from_dict(dict(
        name='stock', description='choose one inventory item',
        requirements={},
        catalogs={'items': {'key':'id','fields':['id']}},
        dims={},slots={'item': {'kind':'ref','catalog':'items'}},
        constraints=[{'id':'must_pick', 'check':['filled',['cell','item']]}]))


class RuntimeIntegrationTests(unittest.TestCase):
    def test_initial_registry_matches_plan_and_exogenous_snapshot(self):
        s = inventory_spec()
        cats = {'items':[{'id':'A'}, {'id':'B'}]}
        p = Planner(s, PolicyModel(lambda task,payload:
                    {'item':'A'} if task=='decide' else {}),
                    track_provenance=True, context_mode='advisory')
        run = p.construct('choose an item', cats, {})
        self.assertEqual(set(run.registry.current()), {'item'})
        self.assertEqual({k for k, _ in run.registry.current()['item'].evidence_hashes},
                         {'model_request', 'model_response', 'output_contract'})
        assert_fresh(run,s,run.plan)
        self.assertTrue(run.graph_audit.certifiable)
        self.assertIn('item', closure_nodes(run,s,{'item'}))

    def test_observed_sibling_has_dependency_without_dag_edge(self):
        s = inventory_spec(two=True)
        cats = {'items':[{'id':'A'}, {'id':'B'}]}
        p = Planner(s, PolicyModel(lambda task,payload:
                    {payload['step']['slots'][0]['name']:'A'} if task=='decide' else {}),
                    track_provenance=True)
        run = p.construct('assign resources', cats, {})
        self.assertFalse(run.graph.edges)
        self.assertIn('a', {r.identity for r in run.registry.current()['b'].observed})
        self.assertEqual(closure_nodes(run,s,{'a'}), ('a','b'))
        self.assertEqual(closure_nodes(run,s,{'b'}), ('b',))

    def test_plan_tamper_or_external_change_fails_closed(self):
        s = inventory_spec()
        cats = {'items':[{'id':'A'}]}
        p = Planner(s, PolicyModel(lambda task,payload:
                    {'item':'A'} if task=='decide' else {}),track_provenance=True)
        run = p.construct('choose', cats, {})
        with self.assertRaises(FreshnessError):
            assert_fresh(run,s,{'item':'INVENTED'})
        original_relevant = run.graph.relevant
        run.graph.relevant = {}
        with self.assertRaises(FreshnessError):
            assert_fresh(run,s,run.plan)
        run.graph.relevant = original_relevant
        assert_fresh(run,s,run.plan)
        cats['items'].append({'id':'B'})
        with self.assertRaises(FreshnessError):
            assert_fresh(run,s,run.plan)

    def test_conservative_co_output_is_published_atomically(self):
        s = Spec.from_dict(dict(
            name='pair',description='two inventory cells',requirements={},
            catalogs={'items':{'key':'id','fields':['id']}},dims={},
            slots={'a':{'kind':'ref','catalog':'items'},
                   'b':{'kind':'ref','catalog':'items'}},
            groups={'both':['a','b']},
            constraints=[{'id':'filled_a','check':['filled',['cell','a']]}]))
        cats = {'items':[{'id':'A'}]}
        p = Planner(s,PolicyModel(lambda task,payload:
                    {'a':'A','b':'A'} if task=='decide' else {}),track_provenance=True)
        run=p.construct('pair',cats,{})
        self.assertEqual(set(run.registry.current()), {'a','b'})
        self.assertEqual(len(run.registry.co_output_manifests),1)
        self.assertEqual(set(run.registry.co_output_manifests[0].members),{'a','b'})
        assert_fresh(run,s,run.plan)

    def test_historical_r5_selective_repair_and_versioned_reuse(self):
        s = inventory_spec(two=True)
        cats = {'items':[{'id':'A'}, {'id':'B'}]}
        calls={'b':0}
        def policy(task,payload):
            if task!='decide': return {}
            if payload['step']['id']=='a': return {'a':'A'}
            calls['b']+=1
            return {'b':'A' if calls['b']==1 else 'B'}
        p=Planner(s,PolicyModel(policy),track_provenance=True)
        run=p.construct('allocate',cats,{})
        self.assertEqual(score(verify(s,cats,{},run.plan)),(1,0))
        result=repair_historical(p,run,policy='P1',call_budget=3)
        self.assertEqual(score(result.findings),(0,0))
        self.assertEqual(result.calls,1)
        self.assertEqual(result.plan['b'],'B')
        self.assertFalse(result.certified)  # no independent A4 evidence
        self.assertEqual(result.status,'operational_pass_not_certified')
        self.assertEqual(run.plan['b'],'A')  # original S0 remains unchanged
        assert_fresh(run,s,run.plan)
        self.assertEqual(result.registry.current()['b'].version,2)

    def test_call_budget_prevents_dispatch(self):
        s=inventory_spec(two=True)
        cats={'items':[{'id':'A'},{'id':'B'}]}
        p=Planner(s,PolicyModel(lambda task,payload:
                {payload['step']['slots'][0]['name']:'A'} if task=='decide' else {}),
                track_provenance=True)
        run=p.construct('allocate',cats,{})
        before=p.model.total_calls
        result=repair_historical(p,run,policy='P1',call_budget=0)
        self.assertEqual(p.model.total_calls,before)
        self.assertEqual(result.calls,0)
        self.assertFalse(result.certified)

    def test_untracked_state_cannot_be_mislabeled_as_historical(self):
        s=inventory_spec()
        p=Planner(s,PolicyModel(lambda task,payload:
                {'item':None} if task=='decide' else {}))
        run=p.construct('allocate',{'items':[{'id':'A'}]}, {})
        with self.assertRaises(FreshnessError):
            repair_historical(p,run,call_budget=1)

    def test_a4_development_audit_separates_operational_and_certified(self):
        s=inventory_spec()
        cats={'items':[{'id':'A'}]}
        calls=[0]
        def policy(task,payload):
            if task!='decide':return {}
            calls[0]+=1
            return {'item':None if calls[0]==1 else 'A'}
        p=Planner(s,PolicyModel(policy),track_provenance=True)
        run=p.construct('choose',cats,{})
        audit,evidence=audit_development(
            s,run,{'item':'A'}, mandatory_slots=('item',),
            mandatory_requirements=(),
            hard_negatives=({'catalogs':cats,'reqs':{},'plan':{'item':None}},),
            coverage_attested=True,evidence_origin='synthetic')
        self.assertTrue(audit.certifiable,audit.as_dict())
        result=repair_historical(p,run,policy='P1',call_budget=2,
                                 audit=audit,evidence=evidence)
        self.assertTrue(result.operational_pass)
        self.assertTrue(result.certified)
        self.assertEqual(result.status,'operational_pass')
        wrong_evidence=dict(evidence,evidence_origin='development')
        with_wrong=repair_historical(p,run,policy='P1',call_budget=0,
                                     audit=audit,evidence=wrong_evidence)
        self.assertFalse(with_wrong.certified)


    def test_invalid_catalog_output_cannot_be_accepted_as_progress(self):
        s=inventory_spec(two=True)
        cats={'items':[{'id':'A'},{'id':'B'}]}
        count={'b':0}
        def policy(task,payload):
            if task!='decide': return {}
            if payload['step']['id']=='a':return {'a':'A'}
            count['b']+=1
            return {'b':'A' if count['b']==1 else 'NOT_A_KEY'}
        planner=Planner(s,PolicyModel(policy),track_provenance=True)
        run=planner.construct('allocate',cats,{})
        result=repair_historical(planner,run,policy='P1',call_budget=1)
        self.assertEqual(result.plan['b'],'A')
        self.assertFalse(result.operational_pass)
        self.assertFalse(result.trace[0]['accepted'])
        self.assertIn('invalid_output',result.trace[0].get('error') or '')


if __name__ == '__main__':
    unittest.main()


class OfflinePipelineIntegrationTests(unittest.TestCase):
    def test_explicit_r4_r5_arms_four_synthetic_domains(self):
        from pathlib import Path
        from gplan.benchmark import Benchmark
        from gplan.fake import greedy_model
        from gplan.pipeline import run_episode, ARMS
        self.assertNotIn('R5-P1', ARMS)  # never overwrite established baseline
        root=Path(__file__).resolve().parents[1]/'domains'/'benchmarks'
        for name in ('car','meetings','blocksworld','travel'):
            with self.subTest(domain=name):
                bench=Benchmark.load(root/name/'benchmark.json')
                inst=bench.instances()[0]
                model=greedy_model({inst.query:inst.raw.get('_oracle_extraction',{})})
                ep=run_episode(bench,inst,model,conditions=('guards',),
                               arms=('R4-P0','R5-P1'),call_budget=6,
                               historical_round_limit=3)
                rec=ep['conditions']['guards']
                for arm in ('R4-P0','R5-P1'):
                    result=rec['repair'][arm]
                    self.assertEqual(result['cost']['calls'],result['wallet_calls'])
                    self.assertLessEqual(result['wallet_calls'],6)
                    self.assertFalse(result['certified'])
                    self.assertTrue(result['verified_fresh'])

    def test_direct_whole_plan_is_explicitly_ineligible_for_r5(self):
        from pathlib import Path
        from gplan.benchmark import Benchmark
        from gplan.fake import greedy_model
        from gplan.pipeline import run_episode
        bench=Benchmark.load(Path(__file__).resolve().parents[1]/
                             'domains/benchmarks/car/benchmark.json')
        inst=bench.instances()[0]
        ep=run_episode(bench,inst,greedy_model({inst.query:inst.raw.get('_oracle_extraction',{})}),
                       conditions=('direct',),arms=('R5-P1',),call_budget=1)
        self.assertEqual(ep['conditions']['direct']['repair']['R5-P1']['status'],
                         'unsupported_untracked_direct')
