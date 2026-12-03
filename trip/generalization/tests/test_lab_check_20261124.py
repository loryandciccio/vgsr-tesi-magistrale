"""Check of 24/11/2026 on a small job-shop lab (offline only, synthetic data written for the test).

Jobs made of operations with precedences, finite catalog alternatives (machine, start, end,
cost), no overlap on a machine, budget and horizon, whole jobs only; feasibility variant:
the mandatory jobs are done; optimization variant: maximize the value of the jobs done.
An independent evaluator, written from the problem statement in plain Python, is the
reference.

* D1: a feasibility search (``objective_search='first'``) took an empty step as a dead end,
  so with optional choices it found no plan although 8 exist and none fills every
  operation. ``empty_choice='last'`` (opt-in, default ``never`` byte-identical) makes the
  empty step the last alternative of a decision.
* D2: Global (and the legacy selective arms) treated a plan with a hard UNKNOWN and no FAIL
  as valid: no fix round. Now only a plan without FAIL and UNKNOWN is improved.
* D3: the search with an objective kept every row a guard refused, only ordered last (M1-C1-N01),
  also the rows of other operations: 5,265 steps for four operations. A row is now left out
  when a hard check fails on it and every cell that evaluation read is fixed.
"""
import random
import copy
from pathlib import Path
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from gplan.kernel.certify import Bundle, certify  # noqa: E402
from gplan.kernel.qualify import as_records, complete_derived  # noqa: E402
from gplan.model import Meter, PolicyModel  # noqa: E402
from gplan.pipeline import run_episode  # noqa: E402
from gplan.planner import Planner  # noqa: E402
from gplan.repair import global_repair  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan import preregistration as prereg  # noqa: E402
from gplan.verify import score, verify  # noqa: E402
from itertools import product

def C(o): return ['cell', 'alt', o]
def R(o, f): return ['get', ['row', C(o)], f]
O = ['var', 'o']; K = ['var', 'k']
PA = ['get', ['var', 'p'], 'a']; PB = ['get', ['var', 'p'], 'b']
RI = ['get', ['var', 'r'], 'id']; SI = ['get', ['var', 's'], 'id']

def spec(objective=True, mandatory=False):
    cons = [
        {'id': 'alt_of_op', 'forall': [['o', 'op']], 'label': 'op {o}: alternative of another op',
         'check': ['implies', ['filled', C(O)], ['eq', R(O, 'op'), O]]},
        {'id': 'precedence', 'label': 'precedence violated',
         'check': ['forall_rows', 'p', 'prec',
                   ['and', ['implies', ['filled', C(PB)], ['filled', C(PA)]],
                    ['implies', ['and', ['filled', C(PA)], ['filled', C(PB)]], ['le', R(PA, 'end'), R(PB, 'start')]]]]},
        {'id': 'no_overlap', 'forall': [['o', 'op'], ['k', 'op']], 'where': ['lt', O, K],
         'label': 'ops {o} and {k} overlap on a machine',
         'check': ['implies', ['and', ['filled', C(O)], ['filled', C(K)], ['eq', R(O, 'machine'), R(K, 'machine')]],
                   ['or', ['le', R(O, 'end'), R(K, 'start')], ['le', R(K, 'end'), R(O, 'start')]]]},
        {'id': 'budget', 'label': 'over budget',
         'check': ['le', ['sum', 'o', 'op', ['default', R(O, 'cost'), ['const', 0]]], ['req', 'budget']]},
        {'id': 'horizon', 'forall': [['o', 'op']], 'label': 'op {o} after the horizon',
         'check': ['implies', ['filled', C(O)], ['le', R(O, 'end'), ['req', 'horizon']]]},
        {'id': 'whole_job', 'label': 'a job is partly done',
         'check': ['forall_rows', 'r', 'ops', ['forall_rows', 's', 'ops',
                   ['implies', ['eq', ['get', ['var', 'r'], 'job'], ['get', ['var', 's'], 'job']],
                    ['eq', ['filled', C(RI)], ['filled', C(SI)]]]]]},
    ]
    if mandatory:
        cons.append({'id': 'mandatory', 'label': 'a mandatory job is not done',
                     'check': ['forall_rows', 'r', 'ops', ['implies', ['eq', ['get', ['var', 'r'], 'mandatory'], ['const', 1]],
                                                           ['filled', C(RI)]]]})
    s = dict(name='lab', description='Schedule lab operations on machines.',
             requirements={'budget': {'type': 'number', 'description': 'budget', 'source': 'context'},
                           'horizon': {'type': 'number', 'description': 'last minute', 'source': 'context'},
                           'n_ops': {'type': 'number', 'description': 'operations', 'source': 'context'}},
             catalogs={'alts': {'key': 'id', 'fields': ['id', 'op', 'machine', 'start', 'end', 'cost', 'v']},
                       'prec': {'key': 'id', 'fields': ['id', 'a', 'b']},
                       'ops': {'key': 'id', 'fields': ['id', 'job', 'mandatory']}},
             dims={'op': ['req', 'n_ops']},
             slots={'alt': {'dim': 'op', 'kind': 'ref', 'catalog': 'alts', 'description': 'alternative for the op'}},
             constraints=cons)
    if objective:
        s['objective'] = {'sense': 'max', 'label': 'value of completed jobs',
                          'value': ['sum', 'o', 'op', ['default', R(O, 'v'), ['const', 0]]]}
    return s

# Instance: job J1 = ops 1 -> 2 (value 6, split 3+3), job J2 = op 3 (value 5), job J3 = op 4 (value 4)
CATALOGS = {
    'alts': [dict(id='1a', op=1, machine='M1', start=0, end=2, cost=2, v=3),
             dict(id='1b', op=1, machine='M2', start=0, end=2, cost=4, v=3),
             dict(id='2a', op=2, machine='M1', start=2, end=4, cost=2, v=3),
             dict(id='2b', op=2, machine='M2', start=3, end=5, cost=1, v=3),
             dict(id='3a', op=3, machine='M1', start=0, end=3, cost=2, v=5),
             dict(id='3b', op=3, machine='M2', start=2, end=4, cost=3, v=5),
             dict(id='4a', op=4, machine='M2', start=0, end=3, cost=2, v=4)],
    'prec': [dict(id='p1', a=1, b=2)],
    'ops': [dict(id=1, job='J1', mandatory=1), dict(id=2, job='J1', mandatory=1),
            dict(id=3, job='J2', mandatory=0), dict(id=4, job='J3', mandatory=0)],
}
REQS = dict(budget=7, horizon=5, n_ops=4)
CELLS = [f'alt[{i}]' for i in range(1, 5)]

def independent(plan, catalogs=CATALOGS, reqs=REQS, mandatory=False):
    """Feasibility and value written from the problem statement, not from the spec."""
    rows = {r['id']: r for r in catalogs['alts']}
    chosen = {}
    for i in range(1, reqs['n_ops'] + 1):
        a = plan.get(f'alt[{i}]')
        if a is None:
            continue
        r = rows.get(a)
        if r is None or r['op'] != i:
            return False, None
        chosen[i] = r
    for p in catalogs['prec']:
        if p['b'] in chosen and p['a'] not in chosen:
            return False, None
        if p['a'] in chosen and p['b'] in chosen and chosen[p['a']]['end'] > chosen[p['b']]['start']:
            return False, None
    ops = list(chosen.items())
    for x in range(len(ops)):
        for y in range(x + 1, len(ops)):
            a, b = ops[x][1], ops[y][1]
            if a['machine'] == b['machine'] and not (a['end'] <= b['start'] or b['end'] <= a['start']):
                return False, None
    if sum(r['cost'] for r in chosen.values()) > reqs['budget']:
        return False, None
    if any(r['end'] > reqs['horizon'] for r in chosen.values()):
        return False, None
    jobs = {}
    for o in catalogs['ops']:
        jobs.setdefault(o['job'], []).append(o['id'] in chosen)
    if any(len(set(v)) > 1 for v in jobs.values()):
        return False, None
    if mandatory and any(o['mandatory'] and o['id'] not in chosen for o in catalogs['ops']):
        return False, None
    return True, sum(r['v'] for r in chosen.values())

def all_plans(catalogs=CATALOGS, reqs=REQS):
    doms = [[r['id'] for r in catalogs['alts'] if r['op'] == i] + [None] for i in range(1, reqs['n_ops'] + 1)]
    for vals in product(*doms):
        yield dict(zip([f'alt[{i}]' for i in range(1, reqs['n_ops'] + 1)], vals))


def kernel(S, plan, catalogs=CATALOGS, reqs=REQS):
    recs = as_records(S, reqs)
    return certify(Bundle(S, catalogs, recs, complete_derived(S, catalogs, recs, plan)))


def first_candidate():
    def policy(task, p):
        if task == 'decide':
            rows = p['candidates'].get('alt') or []
            return {'alt': rows[0]['id'] if rows else None}
        return {}
    return Meter(PolicyModel(policy))


class LabRepresentation(unittest.TestCase):

    def test_kernel_agrees_with_the_independent_evaluator_on_every_plan(self):
        ids = [r['id'] for r in CATALOGS['alts']] + [None]
        from itertools import product
        for mandatory in (False, True):
            S = Spec.from_dict(spec(objective=True, mandatory=mandatory))
            for vals in product(ids, repeat=4):
                plan = dict(zip(CELLS, vals))
                ok, value = independent(plan, mandatory=mandatory)
                v = kernel(S, plan)
                self.assertEqual(v.state == 'OPERATIONAL_PASS', ok, plan)
                self.assertEqual(score(verify(S, CATALOGS, REQS, plan)) == (0, 0), ok, plan)
                if ok:
                    self.assertEqual(v.objective, value, plan)


class D1EmptyChoice(unittest.TestCase):

    def setUp(self):
        self.S = Spec.from_dict(spec(objective=False, mandatory=True))
        self.feasible = [p for p in all_plans() if independent(p, mandatory=True)[0]]

    def test_the_lab_needs_an_empty_choice(self):
        self.assertEqual(len(self.feasible), 8)
        self.assertFalse(any(all(v is not None for v in p.values()) for p in self.feasible))

    def build(self, mode, empty_choice, reqs=REQS):
        planner = Planner(self.S, first_candidate(), 'guards', construction=mode, construction_budget=500,
                          candidates='binding', **({'empty_choice': empty_choice} if empty_choice else {}))
        return planner, planner.construct('lab', CATALOGS, reqs)

    def test_without_the_setting_the_search_finds_nothing(self):
        for mode in ('search', 'backtrack'):
            planner, run = self.build(mode, None)
            self.assertEqual(planner.last_search['outcome'], 'no_alternative')
            self.assertNotIn('empty_choices', planner.last_search)          # earlier records unchanged

    def test_with_the_empty_choice_last_the_search_finds_a_feasible_plan(self):
        for mode in ('search', 'backtrack'):
            planner, run = self.build(mode, 'last')
            self.assertEqual(planner.last_search['outcome'], 'complete', mode)
            self.assertTrue(independent(run.plan, mandatory=True)[0], run.plan)
            self.assertEqual(kernel(self.S, run.plan).state, 'OPERATIONAL_PASS')
            self.assertGreater(planner.last_search['empty_choices'], 0)

    def test_without_a_solution_it_still_ends_without_a_plan(self):
        planner, run = self.build('search', 'last', dict(REQS, horizon=1))
        self.assertEqual(planner.last_search['outcome'], 'no_alternative')
        self.assertNotEqual(kernel(self.S, run.plan, reqs=dict(REQS, horizon=1)).state, 'OPERATIONAL_PASS')

    def test_the_setting_is_validated_and_needs_a_search(self):
        for bad in ('always', None, True):
            with self.assertRaises(ValueError):
                Planner(self.S, first_candidate(), construction='search', construction_budget=5, empty_choice=bad)
        with self.assertRaises(ValueError):
            Planner(self.S, first_candidate(), empty_choice='last')            # greedy
        self.assertIn('empty_choice', prereg.PIPELINE_KEYS)
        with self.assertRaises(ValueError):
            run_episode(None, None, None, construction='greedy', empty_choice='last')


class D2GlobalUnknown(unittest.TestCase):

    def test_global_repairs_an_unknown_plan(self):
        cats = copy.deepcopy(CATALOGS)
        cats['alts'].append(dict(id='3c', op=3, machine='M3', start=1, end=None, cost=1, v=5))
        unknown = {'alt[1]': '1a', 'alt[2]': '2a', 'alt[3]': '3c', 'alt[4]': None}
        good = {'alt[1]': '1a', 'alt[2]': '2a', 'alt[3]': '3b', 'alt[4]': None}
        for objective in (False, True):
            S = Spec.from_dict(spec(objective=objective, mandatory=True))

            def policy(task, p):
                return dict(unknown) if task == 'direct' else dict(good)
            planner = Planner(S, Meter(PolicyModel(policy)), 'guards')
            run = planner.direct('lab', cats, REQS)
            self.assertEqual(score(verify(S, cats, REQS, run.plan)), (0, 1))
            self.assertEqual(kernel(S, run.plan, cats).state, 'INCONCLUSIVE')
            result = global_repair(planner, run, max_rounds=3, improve_rounds=2)
            self.assertEqual(result.trace[0]['phase'], 'fix', objective)         # was no round, or 'improve'
            self.assertEqual(kernel(S, result.plan, cats).state, 'OPERATIONAL_PASS')



def random_lab(rng):
    """A random instance of the same lab: 3 or 4 operations, 1 to 3 alternatives each."""
    alts = []
    for op in range(1, 5):
        for n in range(rng.randint(1, 3)):
            start = rng.randint(0, 4)
            alts.append(dict(id=f'{op}{"abc"[n]}', op=op, machine=rng.choice(['M1', 'M2']), start=start,
                             end=start + rng.randint(1, 3), cost=rng.randint(1, 4), v=rng.randint(1, 6)))
    cats = dict(CATALOGS, alts=alts)
    return cats, dict(REQS, budget=rng.randint(4, 10), horizon=rng.randint(4, 7))


def brute_best(cats, reqs):
    best = None
    for plan in all_plans(cats, reqs):
        ok, value = independent(plan, cats, reqs)
        if ok and (best is None or value > best):
            best = value
    return best


class D3SoundPruning(unittest.TestCase):

    def search(self, cats=CATALOGS, reqs=REQS, budget=100000):
        S = Spec.from_dict(spec(objective=True))
        planner = Planner(S, first_candidate(), 'guards', construction='search', construction_budget=budget,
                          objective_search='improve')
        run = planner.construct('lab', cats, reqs)
        return planner.last_search, run

    def test_the_lab_search_is_short_and_finds_the_best(self):
        s, run = self.search()
        self.assertEqual((s['outcome'], s['objective']), ('best_found', 11))       # brute force: 11
        self.assertLess(s['steps'], 200, s)                                         # 5,265 before the fix

    def test_class_random_labs_against_the_independent_enumeration(self):
        rng = random.Random('lab_check_d3')
        for n in range(25):
            cats, reqs = random_lab(rng)
            s, run = self.search(cats, reqs)
            best = brute_best(cats, reqs)
            self.assertEqual(s['outcome'], 'best_found', n)
            self.assertEqual(s['objective'], best, (n, cats, reqs))
            self.assertTrue(independent(run.plan, cats, reqs)[0], (n, run.plan))


if __name__ == '__main__':
    unittest.main()
