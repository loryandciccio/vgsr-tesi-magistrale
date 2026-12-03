"""Phase 1: trusted kernel -- differential, property and counterexample tests.

Offline only. The kernel is compared with the legacy evaluator on the five toy
benchmarks and the three reference domains; every divergence must fall in a
documented class (docs/kernel_invariants.md, section "Divergenze ammesse").
"""
import ast
import copy
import json
import random
import re
import unittest
from pathlib import Path

from domains import car, meetings, travel
from gplan.benchmark import Benchmark
from gplan.induce import _with_derivations, mutations
from gplan.kernel import (Bundle, EXTRACTION_FAILED, GROUNDING_STRONG, GROUNDING_WEAK, INCONCLUSIVE, NOT_STATED,
                          NULL, OPERATIONAL_PASS, REJECTED, ReqRecord, STATED, Unknown, certify,
                          findings, grounding_strength, requirement_records)
from gplan.kernel.evaluate import Evaluator
from gplan.spec import Spec, references
from gplan.verify import verify

ROOT = Path(__file__).resolve().parents[1]
BENCHMARKS = ('blocksworld', 'car', 'meetings', 'natural_plan_trip', 'travel')
# natural_plan_trip encodes "no event in this city" as a NULL window: under the
# kernel that meaning must be declared (divergence class D2).
NULL_DECLARATIONS = {'natural_plan_trip': {'cities': {'window_start': 'null', 'window_end': 'null'}}}


def stated(spec, reqs):
    return {n: ReqRecord(STATED, reqs.get(n)) if reqs.get(n) is not None else ReqRecord(NOT_STATED)
            for n in spec.requirements}


def with_null_declarations(spec_dict, name):
    d = copy.deepcopy(spec_dict)
    for catalog, policy in NULL_DECLARATIONS.get(name, {}).items():
        d['catalogs'][catalog]['null_means'] = policy
    return Spec.from_dict(d)


# random inputs ------------------------------------------------------------

def sample_reqs(spec, inst, rng):
    out = {}
    nums = [x for x in (int(y) for y in re.findall(r'\d+', inst.query)) if x <= 6] or [2]
    for n, r in spec.requirements.items():
        if r.get('source', 'query') == 'context':
            out[n] = inst.constants.get(n, r.get('default'))
            continue
        if rng.random() < 0.1:
            out[n] = None
            continue
        t = r['type']
        out[n] = (rng.choice(nums + [0, 1, 2, 3]) if t == 'number' else
                  rng.choice(r.get('values') or [None]) if t == 'enum' else
                  rng.random() < 0.5 if t == 'bool' else [] if t == 'list' else
                  rng.choice(inst.query.split()))
    return out


def sample_plan(spec, cats, reqs, rng, gold):
    plan = {}
    for c in spec.cells(cats, reqs):
        s = spec.slots[c.split('[')[0]]
        if s.derive is not None or rng.random() < 0.15:
            continue
        if c in gold and rng.random() < 0.5:
            plan[c] = gold[c]
        elif rng.random() < 0.1:
            plan[c] = None
        elif s.kind == 'ref':
            keyf = spec.catalogs[s.catalog]['key']
            keys = [r.get(keyf) for r in cats.get(s.catalog, [])] + ['INVENTED']
            plan[c] = rng.sample(keys, min(len(keys), rng.randint(1, 2))) if s.many else rng.choice(keys)
        elif s.kind == 'number':
            plan[c] = rng.randint(0, 30)
        else:
            plan[c] = rng.choice(['a', 'b', '10:00', 'x'])
    return _with_derivations(spec, cats, reqs, plan)


def cases(trials=120):
    """(name, spec, catalogs, reqs, plan) over benchmarks and reference domains."""
    for name in BENCHMARKS:
        b = Benchmark.load(ROOT / 'domains' / 'benchmarks' / name / 'benchmark.json')
        spec = with_null_declarations(b.spec_dict, name)
        for inst in b.instances():
            rng = random.Random(f'{name}:{inst.id}')
            for _ in range(trials):
                reqs = sample_reqs(spec, inst, rng)
                yield name, spec, inst.catalogs, reqs, sample_plan(spec, inst.catalogs, reqs, rng, inst.gold or {})
    for mod in (car, meetings, travel):
        spec, ex = Spec.from_dict(mod.SPEC), mod.EXAMPLE
        gold = _with_derivations(spec, ex['catalogs'], ex['reqs'], ex['plan'])
        yield mod.SPEC['name'], spec, ex['catalogs'], ex['reqs'], gold
        for _, _, mutated in mutations(spec, ex['catalogs'], ex['reqs'], gold):
            yield mod.SPEC['name'], spec, ex['catalogs'], ex['reqs'], mutated


UNKNOWN_MARKER = {'__gplan_internal_derived_unknown_v1__': True}


def collapsed_derived(spec, plan, ev):
    """Class D1: derived cells the legacy materialized as a known value (None included)
    although their recomputation is UNKNOWN -- directly, or through an earlier collapse."""
    out = set()
    for k, v in plan.items():
        slot = spec.slots.get(k.split('[')[0])
        if (slot is not None and slot.derive is not None and v != UNKNOWN_MARKER
                and isinstance(ev.recomputed(k), Unknown)):
            out.add(k)
    return out


# ---------------------------------------------------------------------------

class DifferentialTests(unittest.TestCase):

    def test_agreement_with_legacy_up_to_documented_classes(self):
        compared = agreed = d1 = 0
        for name, spec, cats, reqs, plan in cases():
            legacy = {(f.cid, f.binding): f.state for f in verify(spec, cats, reqs, plan)}
            kf, ev = findings(spec, cats, stated(spec, reqs), plan)
            kernel = {(f.cid, f.binding): f for f in kf}
            collapsed = collapsed_derived(spec, plan, ev)
            for key in set(legacy) | set(kernel):
                compared += 1
                a = legacy.get(key, '-')
                b = kernel[key].state if key in kernel else '-'
                if a == b:
                    agreed += 1
                    continue
                f = kernel.get(key)
                # D1: the legacy read a derived None that is really UNKNOWN
                self.assertTrue(f is not None and b == 'UNKNOWN'
                                and (f.reads.cells | f.reads.derived_inputs) & collapsed,
                                f'{name} {key}: legacy {a} vs kernel {b} '
                                f'({getattr(f, "reason", None)}) plan={json.dumps(plan, default=str)[:400]}')
                d1 += 1
        self.assertGreater(compared, 10000)
        self.assertGreater(agreed / compared, 0.97)

    def test_exact_agreement_without_collapsed_derivations(self):
        for name, spec, cats, reqs, plan in cases(60):
            kf, ev = findings(spec, cats, stated(spec, reqs), plan)
            if collapsed_derived(spec, plan, ev):
                continue
            legacy = {(f.cid, f.binding): f.state for f in verify(spec, cats, reqs, plan)}
            self.assertEqual(legacy, {(f.cid, f.binding): f.state for f in kf}, name)

    def test_undeclared_null_field_is_unknown(self):
        """D2: without null_means the same natural_plan_trip window is UNKNOWN, not 'no event'."""
        b = Benchmark.load(ROOT / 'domains' / 'benchmarks' / 'natural_plan_trip' / 'benchmark.json')
        inst = b.instances()[0]
        city = next(r['name'] for r in inst.catalogs['cities'] if r.get('window_start') is None)
        reqs = {'cities': 1, 'days': 3}
        plan = _with_derivations(b.spec, inst.catalogs, reqs, {'city[1]': city, 'stay[1]': 3})
        legacy = [f.state for f in verify(b.spec, inst.catalogs, reqs, plan) if f.cid == 'event_window']
        undeclared = copy.deepcopy(b.spec_dict)
        undeclared['catalogs']['cities'].pop('null_means', None)
        undeclared = Spec.from_dict(undeclared)
        raw = [f for f in findings(undeclared, inst.catalogs, stated(undeclared, reqs), plan)[0]
               if f.cid == 'event_window']
        declared = with_null_declarations(b.spec_dict, 'natural_plan_trip')
        ok = [f.state for f in findings(declared, inst.catalogs, stated(declared, reqs), plan)[0]
              if f.cid == 'event_window']
        self.assertEqual(legacy, [])                       # where False: skipped
        self.assertEqual([(f.state, f.reason) for f in raw], [('UNKNOWN', 'null_field')])
        self.assertEqual(ok, [])                           # declared NULL: skipped, as legacy


class ReadCoverageTests(unittest.TestCase):
    """I6: the cells a finding reads are a subset of the static references()."""

    def test_dynamic_reads_within_static_references(self):
        checked = 0
        for name, spec, cats, reqs, plan in cases(40):
            by_id = {c['id']: c for c in spec.constraints}
            kf, _ = findings(spec, cats, stated(spec, reqs), plan)
            for f in kf:
                con, env = by_id[f.cid], dict(f.binding)
                static = set()
                for part in ('where', 'check'):
                    if part in con:
                        static |= {k for k, _ in references(spec, con[part], cats, reqs, env)}
                self.assertLessEqual(set(f.reads.cells), static, (name, f.cid, f.binding))
                checked += 1
        self.assertGreater(checked, 5000)


class CounterexampleTests(unittest.TestCase):
    """The RED counterexamples, decided by the kernel alone (pipeline wiring is Phase 2)."""

    BUDGET = Spec.from_dict(dict(
        name='budget', description='pick an item within budget',
        requirements={'budget': {'type': 'number'}},
        catalogs={'items': {'key': 'id', 'fields': ['id', 'price']}},
        dims={}, slots={'a': {'kind': 'ref', 'catalog': 'items'}},
        constraints=[{'id': 'filled_a', 'check': ['filled', ['cell', 'a']]},
                     {'id': 'budget', 'check': ['or', ['not', ['given', 'budget']],
                                                ['le', ['get', ['row', ['cell', 'a']], 'price'],
                                                 ['req', 'budget']]]}]))
    CATS = {'items': [{'id': 'CHEAP', 'price': 10}, {'id': 'LUX', 'price': 900}]}
    QUERY = 'Pick one item, my budget is 50 dollars.'

    def _budget_verdict(self, answer, plan):
        reqs = {'budget': None}
        issues = {}
        strength, issue = grounding_strength({'type': 'number'}, answer['value'], answer['evidence'], self.QUERY)
        if issue:
            issues['budget'] = issue
        else:
            reqs['budget'] = answer['value']
        recs = requirement_records(self.BUDGET, reqs, issues, {'budget': answer}, self.QUERY)
        return certify(Bundle(self.BUDGET, self.CATS, recs, plan, self.QUERY))

    def test_ce1_failed_extraction_blocks_every_spelling(self):
        price = ['get', ['row', ['cell', 'a']], 'price']
        spellings = {
            'implies': ['implies', ['given', 'budget'], ['le', price, ['req', 'budget']]],
            'or_not': ['or', ['not', ['given', 'budget']], ['le', price, ['req', 'budget']]],
            'default': ['le', price, ['default', ['req', 'budget'], 1000000]],
            'known_or': ['le', price, ['known_or', ['req', 'budget'], 1000000]],
        }
        recs = {'budget': ReqRecord(EXTRACTION_FAILED, issue='evidence_not_in_request')}
        for label, check in spellings.items():
            spec = Spec.from_dict(dict(
                name='b', description='x', requirements={'budget': {'type': 'number'}},
                catalogs={'items': {'key': 'id', 'fields': ['id', 'price']}}, dims={},
                slots={'a': {'kind': 'ref', 'catalog': 'items'}},
                constraints=[{'id': 'budget', 'check': check}]))
            v = certify(Bundle(spec, self.CATS, recs, {'a': 'LUX'}))
            self.assertNotEqual(v.state, OPERATIONAL_PASS, label)
            self.assertIn('reads_failed_requirement:budget', v.blocking, label)

    def test_ce1_end_to_end_records(self):
        v = self._budget_verdict({'value': 50, 'evidence': 'budget fifty'}, {'a': 'LUX'})
        self.assertEqual(v.state, INCONCLUSIVE)
        self.assertFalse(v.claims['inputs_grounded'])

    def test_ce1_positive_controls(self):
        good = {'value': 50, 'evidence': 'budget is 50 dollars'}
        self.assertEqual(self._budget_verdict(good, {'a': 'CHEAP'}).state, OPERATIONAL_PASS)
        self.assertEqual(self._budget_verdict(good, {'a': 'LUX'}).state, REJECTED)

    def _null_spec(self, policy=None):
        cat = {'key': 'id', 'fields': ['id', 'price', 'meat']}
        if policy:
            cat['null_means'] = policy
        return cat

    def test_ce_null_sum_is_unknown_unless_declared(self):
        def spec(policy):
            return Spec.from_dict(dict(name='n', description='x',
                requirements={'budget': {'type': 'number', 'source': 'context'}},
                catalogs={'items': self._null_spec(policy)}, dims={},
                slots={'a': {'kind': 'ref', 'catalog': 'items', 'many': True}},
                constraints=[{'id': 'budget', 'check': ['le', ['sum_field', ['rows', ['cell', 'a']], 'price'],
                                                        ['req', 'budget']]}]))
        cats = {'items': [{'id': 'NOPRICE', 'price': None, 'meat': None}]}
        recs = {'budget': ReqRecord(STATED, 50)}
        v = certify(Bundle(spec(None), cats, recs, {'a': ['NOPRICE']}))
        self.assertEqual(v.state, INCONCLUSIVE)
        self.assertEqual(v.hard('UNKNOWN')[0].reason, 'null_field')
        declared = certify(Bundle(spec({'price': 'zero'}), cats, recs, {'a': ['NOPRICE']}))
        self.assertEqual(declared.state, OPERATIONAL_PASS)

    def test_ce2_null_is_judged_alike_by_every_operator(self):
        cats = {'items': [{'id': 'X', 'price': None, 'meat': None}, {'id': 'P', 'price': 1, 'meat': True}]}
        recs = {'budget': ReqRecord(STATED, 50)}
        price = ['get', ['row', ['cell', 'a']], 'price']
        meat = ['get', ['row', ['cell', 'a']], 'meat']
        checks = {
            'direct': (['le', price, ['req', 'budget']], {'a': 'X'}, False),
            'sum_field': (['le', ['sum_field', ['rows', ['cell', 'a']], 'price'], ['req', 'budget']],
                          {'a': ['X']}, True),
            'not': (['not', meat], {'a': 'X'}, False),
            'count': (['le', ['count', 'i', 'd', ['get', ['row', ['cell', 's', ['var', 'i']]], 'meat']], 1],
                      {'s[1]': 'P', 's[2]': 'X'}, False),
        }
        for label, (check, plan, many) in checks.items():
            spec = Spec.from_dict(dict(name='n', description='x',
                requirements={'budget': {'type': 'number', 'source': 'context'}},
                catalogs={'items': self._null_spec()}, dims={'d': 2},
                slots={'a': {'kind': 'ref', 'catalog': 'items', 'many': many},
                       's': {'dim': 'd', 'kind': 'ref', 'catalog': 'items'}},
                constraints=[{'id': 'c', 'check': check}]))
            states = [(f.state, f.reason) for f in findings(spec, cats, recs, plan)[0] if f.cid == 'c']
            self.assertEqual(states, [('UNKNOWN', 'null_field')], label)

    def test_logical_positions_reject_null(self):
        """`not`/`if` on a decided-empty value is UNKNOWN, not Python truthiness."""
        cats = {'items': [{'id': 'P', 'price': 1, 'meat': True}]}
        meat = ['get', ['row', ['cell', 'a']], 'meat']
        for label, check in {'not': ['not', meat], 'if': ['if', meat, False, True]}.items():
            spec = Spec.from_dict(dict(name='n', description='x', requirements={},
                catalogs={'items': self._null_spec()}, dims={},
                slots={'a': {'kind': 'ref', 'catalog': 'items'}},
                constraints=[{'id': 'c', 'check': check}]))
            states = [(f.state, f.reason) for f in findings(spec, cats, {}, {'a': None})[0] if f.cid == 'c']
            self.assertEqual(states, [('UNKNOWN', 'non_boolean')], label)

    def test_ce3_grounding_strength(self):
        q = 'I need a vegetarian menu and a pet-friendly room.'
        self.assertNotEqual(grounding_strength({'type': 'bool'}, False, 'a', q)[0], GROUNDING_STRONG)
        self.assertIsNotNone(grounding_strength({'type': 'list'}, ['Atlantis'], 'room', q)[1])
        self.assertNotEqual(grounding_strength({'type': 'list'}, [], 'I', q)[0], GROUNDING_STRONG)
        self.assertNotEqual(grounding_strength({'type': 'number'}, 2, '2 adults, 900 dollars',
                                               '2 adults, 900 dollars')[0], GROUNDING_STRONG)
        # a number without a declared role cue next to it is weak (A5 P0-2)
        self.assertEqual(grounding_strength({'type': 'number'}, 50, 'budget is 50', 'my budget is 50')[0],
                         GROUNDING_WEAK)
        # a number is weak even next to a role cue (A5 P0-N2); positive control below
        self.assertEqual(grounding_strength({'type': 'number', 'cues': ['budget']}, 50, 'budget is 50',
                                            'my budget is 50')[0], GROUNDING_WEAK)
        # a matched span is never strong: it proves the word is there, not its role (re-audit of b3448ea)
        self.assertEqual(grounding_strength({'type': 'list'}, ['vegetarian'], 'a vegetarian menu', q)[0],
                         GROUNDING_WEAK)

    def test_weak_grounding_is_an_explicit_assumption(self):
        spec = Spec.from_dict(dict(name='w', description='x', requirements={'n': {'type': 'number'}},
            catalogs={}, dims={}, slots={'x': {'kind': 'number'}},
            constraints=[{'id': 'c', 'check': ['le', ['cell', 'x'], ['req', 'n']]}]))
        q = '2 adults, 900 dollars'
        recs = requirement_records(spec, {'n': 2}, {}, {'n': {'value': 2, 'evidence': q}}, q)
        v = certify(Bundle(spec, {}, recs, {'x': 1}, q))
        self.assertEqual(v.state, OPERATIONAL_PASS)
        self.assertIn('requirement_grounding_weak:n', v.assumptions)
        self.assertIsNone(v.claims['inputs_grounded'])

    def test_ce7_unknown_dimension_is_not_a_pass(self):
        spec = Spec.from_dict(dict(name='dim', description='x', requirements={'n': {'type': 'number'}},
            catalogs={'items': {'key': 'id', 'fields': ['id']}}, dims={'d': ['req', 'n']},
            slots={'s': {'dim': 'd', 'kind': 'ref', 'catalog': 'items'}, 'z': {'kind': 'ref', 'catalog': 'items'}},
            constraints=[{'id': 'fill', 'forall': [['i', 'd']], 'check': ['filled', ['cell', 's', ['var', 'i']]]},
                         {'id': 'z', 'check': ['filled', ['cell', 'z']]}]))
        recs = {'n': ReqRecord(EXTRACTION_FAILED, issue='number_not_in_evidence')}
        v = certify(Bundle(spec, {'items': [{'id': 'A'}]}, recs, {'z': 'A'}))
        self.assertEqual(v.state, INCONCLUSIVE)
        self.assertIn('fill', {f.cid for f in v.hard('UNKNOWN')})
        self.assertIn('dimension_unknown:d', v.blocking)
        # not stated (no failure): zero days is a legitimate, reported vacuity
        v0 = certify(Bundle(spec, {'items': [{'id': 'A'}]}, {'n': ReqRecord(NOT_STATED)}, {'z': 'A'}))
        self.assertEqual(v0.state, OPERATIONAL_PASS)
        self.assertIn('fill', v0.vacuous)


class FreshnessAndContractTests(unittest.TestCase):
    SPEC = Spec.from_dict(dict(name='f', description='x', requirements={},
        catalogs={'items': {'key': 'id', 'fields': ['id', 'price']}}, dims={'d': 2},
        slots={'a': {'kind': 'ref', 'catalog': 'items'},
               'p': {'kind': 'number', 'derive': ['get', ['row', ['cell', 'a']], 'price']},
               's': {'dim': 'd', 'kind': 'number'}},
        constraints=[{'id': 'cheap', 'check': ['le', ['cell', 'p'], 20]}]))
    CATS = {'items': [{'id': 'A', 'price': 10}, {'id': 'B', 'price': 99}]}

    def test_stale_derived_value_cannot_pass(self):
        v = certify(Bundle(self.SPEC, self.CATS, {}, {'a': 'B', 'p': 10, 's[1]': 1, 's[2]': 1}))
        self.assertEqual(v.state, REJECTED)          # judged on the recomputed 99
        self.assertIn(('p', 'stale'), v.derived_mismatches)
        self.assertFalse(v.claims['derived_fresh'])

    def test_fresh_plan_passes_and_extra_cells_block(self):
        plan = {'a': 'A', 'p': 10, 's[1]': 1, 's[2]': 2}
        self.assertEqual(certify(Bundle(self.SPEC, self.CATS, {}, plan)).state, OPERATIONAL_PASS)
        v = certify(Bundle(self.SPEC, self.CATS, {}, dict(plan, **{'s[3]': 0})))
        self.assertEqual(v.state, INCONCLUSIVE)
        self.assertEqual(v.unexpected_cells, ('s[3]',))

    def test_stored_unknown_marker_stays_unknown(self):
        marker = {'__gplan_internal_derived_unknown_v1__': True}
        v = certify(Bundle(self.SPEC, self.CATS, {}, {'p': marker, 's[1]': 1, 's[2]': 1}))
        self.assertNotEqual(v.state, OPERATIONAL_PASS)


def _random_expr(rng, cells, depth=3):
    if depth == 0 or rng.random() < 0.3:
        a = ['cell', rng.choice(cells)]
        b = ['const', rng.randint(0, 3)] if rng.random() < 0.6 else ['cell', rng.choice(cells)]
        return [rng.choice(['eq', 'le', 'lt']), a, b]
    op = rng.choice(['and', 'or', 'not', 'implies'])
    if op == 'not':
        return ['not', _random_expr(rng, cells, depth - 1)]
    if op == 'implies':
        return ['implies', _random_expr(rng, cells, depth - 1), _random_expr(rng, cells, depth - 1)]
    return [op] + [_random_expr(rng, cells, depth - 1) for _ in range(rng.randint(2, 3))]


class PropertyTests(unittest.TestCase):
    CELLS = ['x', 'y', 'z']

    def _spec(self, check):
        return Spec.from_dict(dict(name='p', description='x', requirements={}, catalogs={}, dims={},
            slots={c: {'kind': 'number'} for c in self.CELLS}, constraints=[{'id': 'c', 'check': check}]))

    def test_i1_monotone_refinement(self):
        rng = random.Random(1)
        for trial in range(400):
            spec = self._spec(_random_expr(rng, self.CELLS))
            full = {c: rng.choice([0, 1, 2, 3, None]) for c in self.CELLS}
            partial = {c: v for c, v in full.items() if rng.random() < 0.5}
            before = findings(spec, {}, {}, partial)[0][0].state
            after = findings(spec, {}, {}, full)[0][0].state
            if before != 'UNKNOWN':
                self.assertEqual(before, after, (trial, spec.constraints[0], partial, full))

    def test_i3_certify_is_pure(self):
        rng = random.Random(2)
        for _ in range(100):
            spec = self._spec(_random_expr(rng, self.CELLS))
            plan = {c: rng.choice([0, 1, 2, None]) for c in self.CELLS if rng.random() < 0.8}
            frozen = copy.deepcopy(plan)
            a = certify(Bundle(spec, {}, {}, plan))
            b = certify(Bundle(spec, {}, {}, plan))
            self.assertEqual(a, b)
            self.assertEqual(plan, frozen)

    def test_kernel_imports_nothing_outside_itself(self):
        for path in (ROOT / 'gplan' / 'kernel').glob('*.py'):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertTrue(node.level == 1 or node.module in ('dataclasses', 'fractions'),
                                    f'{path.name}: from {node.module}')
                elif isinstance(node, ast.Import):
                    self.assertTrue(all(a.name in ('re', 'hashlib', 'json', 'math', 'weakref', 'unicodedata') for a in node.names),
                                    path.name)

    def test_internal_errors_fail_closed(self):
        """A spec that slips past Spec.check (unbound variable) yields INCONCLUSIVE, never a crash."""
        spec = self._spec(['le', ['cell', 'x'], 1])
        spec.constraints[0]['check'] = ['eq', ['var', 'nobody'], 1]
        v = certify(Bundle(spec, {}, {}, {'x': 0, 'y': 0, 'z': 0}))
        self.assertEqual(v.state, INCONCLUSIVE)
        self.assertEqual(v.blocking, ('kernel_error:KeyError',))

    def test_no_python_truthiness_on_null(self):
        with self.assertRaises(TypeError):
            bool(NULL)
        with self.assertRaises(TypeError):
            bool(Unknown('x'))


if __name__ == '__main__':
    unittest.main()
