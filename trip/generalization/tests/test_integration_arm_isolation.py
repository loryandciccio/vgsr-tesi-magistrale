"""Offline model-isolation controls for paired R4/R5 comparisons."""
import unittest
from types import SimpleNamespace

from gplan.model import PolicyModel
from gplan.pipeline import run_episode
from gplan.spec import Spec


def pair_fixture():
    spec = Spec.from_dict({
        'name': 'fairness', 'description': 'assign distinct resources',
        'requirements': {},
        'catalogs': {'items': {'key': 'id', 'fields': ['id']}},
        'dims': {},
        'slots': {'a': {'kind': 'ref', 'catalog': 'items'},
                  'b': {'kind': 'ref', 'catalog': 'items'}},
        'constraints': [{'id': 'different', 'check':
                         ['not', ['eq', ['cell', 'a'], ['cell', 'b']]]}],
    })
    bench = SimpleNamespace(spec=spec, export_template={'format': 'json'})
    instance = SimpleNamespace(id='pair1', query='assign',
        constants={}, issues=[], catalogs={'items': [{'id': 'A'}, {'id': 'B'}]})
    return bench, instance


def construction_model():
    def policy(task, payload):
        if task != 'decide':
            return {}
        name = payload['step']['slots'][0]['name']
        return {name: 'A'}
    return PolicyModel(policy)


def repair_model():
    def policy(task, payload):
        if task != 'decide':
            return {}
        name = payload['step']['slots'][0]['name']
        return {name: 'B' if name == 'b' else 'A'}
    return PolicyModel(policy)


class ArmIsolationTests(unittest.TestCase):
    def test_isolated_r4_r5_same_s0_calls_and_order_independent(self):
        bench, inst = pair_fixture()
        def run(arms):
            created = []
            def factory(arm, condition, instance):
                created.append((arm, condition, instance.id))
                return repair_model()
            ep = run_episode(bench, inst, construction_model(),
                conditions=('guards',), arms=arms, call_budget=1,
                historical_round_limit=1, arm_model_factory=factory)
            rec = ep['conditions']['guards']
            self.assertEqual(rec['construction']['score'], [1, 0])
            self.assertEqual(set(created), {(arm, 'guards', inst.id) for arm in arms})
            return {k: (rec['repair'][k]['score'],
                        rec['repair'][k]['wallet_calls'],
                        rec['repair'][k]['status']) for k in arms}
        forward = run(('R4-P0', 'R5-P1'))
        backward = run(('R5-P1', 'R4-P0'))
        self.assertEqual(forward, backward)
        for score, calls, _ in forward.values():
            self.assertEqual(score, [0, 0])
            self.assertEqual(calls, 1)

    def test_condition_model_factory_fresh_per_condition(self):
        bench, inst = pair_fixture()
        instances = []
        def cond_factory(condition, instance):
            instances.append(condition)
            return construction_model()
        ep = run_episode(bench, inst, construction_model(),
            conditions=('none', 'guards'), arms=(),
            condition_model_factory=cond_factory)
        self.assertEqual(instances, ['none', 'guards'])
        self.assertEqual(ep['conditions']['none']['construction']['export'],
                         ep['conditions']['guards']['construction']['export'])

    def test_explicitly_shared_model_can_be_order_sensitive(self):
        # This is a diagnostic demonstration, not a promise that a stateful
        # shared model is safe for scientific comparisons.
        bench, inst = pair_fixture()
        def once_model():
            calls = {'b': 0}
            def policy(task, payload):
                if task != 'decide':
                    return {}
                name = payload['step']['slots'][0]['name']
                if name == 'a':
                    return {'a': 'A'}
                calls['b'] += 1
                return {'b': 'B' if calls['b'] == 2 else 'A'}
            return PolicyModel(policy)
        def run(arms):
            ep = run_episode(bench, inst, once_model(), conditions=('guards',),
                             arms=arms, call_budget=1, historical_round_limit=1)
            return {k: ep['conditions']['guards']['repair'][k]['score'] for k in arms}
        forward = run(('R4-P0', 'R5-P1'))
        backward = run(('R5-P1', 'R4-P0'))
        self.assertNotEqual(forward['R5-P1'], backward['R5-P1'])


    def test_campaign_isolation_creates_independent_models(self):
        from gplan.pipeline import run_campaign
        bench, inst = pair_fixture()
        bench.name, bench.official = 'fairness', None
        bench.instances = lambda limit=None: [inst]
        created = []
        def fresh(instance):
            created.append(instance.id)
            return construction_model()
        campaign = run_campaign(bench, fresh, isolate_models=True,
            conditions=('guards',), arms=('R4-P0', 'R5-P1'),
            historical_round_limit=1, call_budget=1)
        self.assertEqual(len(created), 4)  # extraction, S0, two arms
        self.assertEqual(campaign['model_isolation'], 'distinct_objects_state_unattested')
        repair = campaign['episodes'][0]['conditions']['guards']['repair']
        self.assertEqual(repair['R4-P0']['score'], repair['R5-P1']['score'])
        self.assertEqual(repair['R4-P0']['wallet_calls'],
                         repair['R5-P1']['wallet_calls'])


if __name__ == '__main__':
    unittest.main()
