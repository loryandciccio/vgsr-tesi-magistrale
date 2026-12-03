"""Regression tests for the P0 findings of the independent A5 kernel audit (22 Nov 2026).

Offline only: PolicyModel, no network, no sealed data. Each test reproduces an
audit counterexample that produced certified=True (or a kernel PASS) for a plan
that violates a hard constraint, or for inputs that were not grounded.
"""
import json
import unittest

from gplan.historical_v2 import repair_historical
from gplan.kernel import (Bundle, EXTRACTION_FAILED, GROUNDING_STRONG, GROUNDING_WEAK,
                          OPERATIONAL_PASS, ReqRecord, STATED, certify, qualify_spec,
                          requirement_records)
from gplan.model import PolicyModel
from gplan.planner import Planner
from gplan.spec import Spec

# Every ==, !=, in, not in of the kernel, reviewed for A5-KR-03 (22-23 Nov 2026): each one
# compares control data (states, statuses, names, keys of dicts, lengths) or typed keys,
# never two plan/catalog/requirement values with Python equality (True == 1).
# A new comparison fails test_kernel_value_comparisons_are_reviewed until it is reviewed here.
REVIEWED_COMPARISONS = {
    'certify.py': {
        'entry[1] != _verdict_digest(v)',         # attestation digests (strings)
        'entry[2] == bundle_digest(bundle)',
        'a == float(exact(b))',                   # A5-C-01: stored float is the nearest float to the exact value
        "'where' in con",
        '_slot_of_key(k) not in unsized',
        'bundle.requirements[n].status == EXTRACTION_FAILED',
        "c['id'] not in active",
        "f.state == 'FAIL'",
        "f.state == 'UNKNOWN'",
        'f.state == state',
        'k not in expected',
        'k not in plan',
        'name in read_reqs',
        'name not in read_reqs',
        'rec.grounding != GROUNDING_NA',
        'rec.status == EXTRACTION_FAILED',
        'rec.status in (STATED, NOT_STATED)',
        'self.state == OPERATIONAL_PASS',
        'slot.dim in ev._dim_cache',
        "state == 'UNKNOWN'",
    },
    'evaluate.py': {
        'v.denominator == 1',                     # A5-C-08: integral rational as a count
        "'positional argument' in str(exc)",
        "('dim', dim) in self._in_progress",
        '_key(r.get(keyf)) == wanted',
        '_key(r.get(name)) == _key(fv)',
        '_key(rows[0].get(n)) == _key(fv)',
        '_key(self) == _key(other)',
        '_key(v) == _key(o)',
        '_key(w) != _key(v)',
        '_key(x) != _key(y)',
        '_key(x) == _key(y)',
        'catalog not in k.catalogs',
        'catalog not in self.catalogs',
        "cell_expr[0] == 'cell'",
        'cell_expr[1] not in k.spec.slots',
        'dim not in self._dim_cache',
        'dim not in self.spec.dims',
        'env[var] == 1',
        'env[var] == n',
        'h in seen',
        'k in self._in_progress',
        'k not in self._derived_cache',
        'k not in self.plan',
        'key not in drop',
        'len(rows) != 1',
        'len(rows) == 1',
        'len(value) == 1',
        'name == partition',
        'name not in row',
        "policy == 'null'",
        "policy == 'zero'",
        'rec.status == EXTRACTION_FAILED',
        'slot not in k.spec.slots',
        'slot.catalog not in k.catalogs',
        "value in ('', '-')",
        'exact(y) == 0',
    },
    'grounding.py': {
        "before != ''",
        "before in '.,'",
        'before in _MINUS',
        'exact_number(item) in _numbers(ev)',
        'exact_number(value) not in _numbers(ev)',
        "kind == 'bool'",
        "kind == 'enum'",
        "kind == 'list'",
        "kind == 'number'",
        "kind == 'text'",
        'name in issues',
        'name not in query_reqs',
        'len(numbers) == 1',
        "w != '_'",
        "w not in ('zero', 'ten')",
    },
    'qualify.py': {
        'ev.rendered(k).strip() == v',            # A5-C-09: two strings, v checked str
        "c['id'] not in active",
        "c['id'] not in falsified",
        'mv.state == OPERATIONAL_PASS',
        'gv.state == OPERATIONAL_PASS',
        'n in query',
        'nv.state == OPERATIONAL_PASS',
        'rec.grounding == GROUNDING_NA',
        'rec.status == NOT_STATED',
        'self.seal == _seal(self.spec_hash, self.qualified, self.reasons, self.report)',
        '_ISSUED.get(self) == _attestation(self)',
        'self.spec_hash == spec_hash(spec)',
        "ex.get('id') != rid",                    # record ids: type(rid) is str is checked first
        "e.get('id') == rid",                     # (strings, no numeric coercion) (check 6, N04)
        "sum((e.get('id') == rid for e in examples)) != 1",   # an int count: the id is unique
        'v.state == OPERATIONAL_PASS',            # verdict state constants (the example's gold)
        "_canonical(g.get('catalogs')) != _canonical(ex.get('catalogs'))",   # canonical JSON strings:
        "_canonical(g.get('reqs')) != _canonical(ex.get('reqs'))",           # True/1 and 1.0/1 stay distinct
        "spec.objective['sense'] == 'max'",       # a string Spec.from_dict checks to be max|min
        'slot.catalog in spec.catalogs',
        "slot.kind != 'ref'",
        "slot.kind == 'ref'",
        'verdict.state == OPERATIONAL_PASS',
        'k in plan',
        'v.denominator == 1',
        'v.state != OPERATIONAL_PASS',
    },
    'values.py': {
        'self.grounding != GROUNDING_NA',
        'self.grounding == GROUNDING_ABSENCE',
        'self.grounding not in (GROUNDING_NA, GROUNDING_ABSENCE, GROUNDING_UNVERIFIED)',
        'self.grounding not in GROUNDINGS',
        'self.status == EXTRACTION_FAILED',
        'self.status == NOT_STATED',
        'self.status == STATED',
        'self.status not in REQ_STATUSES',
        'typed_key(a) == typed_key(b)',
        'v.denominator == 1',
    },
}

PRICE = ['get', ['row', ['cell', 'a']], 'price']
CATS = {'items': [{'id': 'CHEAP', 'price': 10}, {'id': 'LUX', 'price': 900}]}
QUERY = 'Pick one item, my budget is 50 dollars.'


def budget_spec(budget_constraint, req=None):
    return Spec.from_dict(dict(
        name='budget', description='pick an item within budget',
        requirements={'budget': req or {'type': 'number'}},
        catalogs={'items': {'key': 'id', 'fields': ['id', 'price']}},
        dims={}, slots={'a': {'kind': 'ref', 'catalog': 'items'}},
        constraints=[{'id': 'filled_a', 'check': ['filled', ['cell', 'a']]},
                     {'id': 'grounded_a', 'check': ['grounded', ['cell', 'a']]}, budget_constraint]))


def certify_episode(spec, query, extract_reply, choice='LUX'):
    """Qualified spec, tracked construction, final kernel certificate."""
    qualification = qualify_spec(spec, [dict(catalogs=CATS, reqs={'budget': 50}, plan={'a': 'CHEAP'})],
                                 [dict(catalogs=CATS, reqs={'budget': 50}, plan={'a': 'LUX'})])
    assert qualification.qualified, qualification.reasons
    planner = Planner(spec, PolicyModel(lambda t, p: extract_reply if t == 'extract' else {'a': choice}),
                      track_provenance=True, prune=False)
    reqs, _ = planner.extract(query)
    run = planner.construct(query, CATS, reqs)
    return repair_historical(planner, run, call_budget=0, qualification=qualification)


def small_spec(**kw):
    base = dict(name='t', description='x', requirements={}, catalogs={}, dims={}, slots={}, constraints=[])
    base.update(kw)
    return Spec.from_dict(base)


class FailedRequirementOutsideFindings(unittest.TestCase):
    """P0-1: a failed extraction read where no finding is produced still blocks."""

    def test_where_known_on_a_failed_requirement_blocks(self):
        spec = budget_spec({'id': 'budget', 'where': ['known', ['req', 'budget']],
                            'check': ['le', PRICE, ['req', 'budget']]})
        res = certify_episode(spec, QUERY, {'budget': {'value': 50, 'evidence': 'budget fifty'}})
        self.assertFalse(res.certified)
        self.assertIn('reads_failed_requirement:budget', res.certificate.blocking)
        self.assertIs(res.certificate.claims['inputs_grounded'], False)

    def test_dimension_sized_by_known_or_on_a_failed_requirement_blocks(self):
        spec = small_spec(requirements={'k': {'type': 'number'}}, dims={'d': ['known_or', ['req', 'k'], 0]},
                          catalogs={'items': {'key': 'id', 'fields': ['id']}},
                          slots={'x': {'dim': 'd', 'kind': 'ref', 'catalog': 'items'}},
                          constraints=[{'id': 'each', 'forall': [['i', 'd']],
                                        'check': ['filled', ['cell', 'x', ['var', 'i']]]}])
        v = certify(Bundle(spec, {'items': [{'id': 'A'}]}, {'k': ReqRecord(EXTRACTION_FAILED)}, {}))
        self.assertNotEqual(v.state, OPERATIONAL_PASS)
        self.assertIn('reads_failed_requirement:k', v.blocking)

    def test_where_false_from_the_plan_alone_is_still_legitimate_vacuity(self):
        spec = small_spec(slots={'f': {'kind': 'number'}},
                          constraints=[{'id': 'c', 'where': ['gt', ['cell', 'f'], 5], 'check': False}])
        self.assertEqual(certify(Bundle(spec, {}, {}, {'f': 1})).state, OPERATIONAL_PASS)


class NumberRoleAndAbsence(unittest.TestCase):
    """P0-2 and P0-3: unbound numbers and claimed absences are assumptions, never silent truth."""

    def test_number_without_role_is_weak_and_reported(self):
        q = 'Pick one item for our 1000 day anniversary, my budget is 50 dollars.'
        spec = budget_spec({'id': 'budget', 'check': ['le', PRICE, ['req', 'budget']]})
        res = certify_episode(spec, q, {'budget': {'value': 1000, 'evidence': '1000'}})
        self.assertIsNone(res.certificate.claims['inputs_grounded'])
        self.assertIn('requirement_grounding_weak:budget', res.certificate.assumptions)

    def test_number_cut_from_a_longer_number_is_rejected(self):
        spec = budget_spec({'id': 'budget', 'check': ['le', PRICE, ['req', 'budget']]})
        recs = requirement_records(spec, {'budget': 50}, {}, {'budget': {'value': 50, 'evidence': '50'}},
                                   'my budget is 500 dollars')
        self.assertEqual(recs['budget'].status, EXTRACTION_FAILED)

    def test_a_number_is_never_strong_whatever_cue_is_near(self):
        # P0-N2: no deterministic rule binds a number to its role, so numbers are
        # always weak (an explicit assumption), cue or no cue
        req = {'type': 'number', 'cues': ['budget']}
        q = 'Budget for 1000-day anniversary, maximum 50 dollars.'
        from gplan.kernel import grounding_strength
        self.assertEqual(grounding_strength(req, 1000, 'Budget for 1000-day anniversary', q)[0], GROUNDING_WEAK)
        self.assertEqual(grounding_strength(req, 50, 'maximum 50 dollars', q)[0], GROUNDING_WEAK)

    def test_correct_number_certifies_with_its_assumption(self):
        spec = budget_spec({'id': 'budget', 'check': ['le', PRICE, ['req', 'budget']]})
        res = certify_episode(spec, QUERY, {'budget': {'value': 50, 'evidence': 'budget is 50'}}, 'CHEAP')
        self.assertTrue(res.certified)
        self.assertIsNone(res.certificate.claims['inputs_grounded'])
        self.assertEqual(res.certificate.assumptions, ('requirement_grounding_weak:budget',))

    def test_claimed_absence_of_a_query_requirement_is_an_assumption(self):
        spec = budget_spec({'id': 'budget', 'check': ['implies', ['given', 'budget'],
                                                      ['le', PRICE, ['req', 'budget']]]})
        res = certify_episode(spec, QUERY, {'budget': {'value': None, 'evidence': ''}})
        self.assertIsNone(res.certificate.claims['inputs_grounded'])
        self.assertIn('requirement_grounding_absence_unverified:budget', res.certificate.assumptions)


class NumericTypes(unittest.TestCase):
    """P0-4 and P0-5: NaN and bools never pass a numeric constraint."""

    def test_nan_cell_is_unknown(self):
        nan = json.loads('{"h": NaN}')['h']
        spec = small_spec(slots={'h': {'kind': 'number'}},
                          constraints=[{'id': 'max8', 'check': ['not', ['gt', ['cell', 'h'], 8]]},
                                       {'id': 'ne0', 'check': ['neq', ['cell', 'h'], 0]}])
        v = certify(Bundle(spec, {}, {}, {'h': nan}))
        self.assertNotEqual(v.state, OPERATIONAL_PASS)
        self.assertEqual({f.reason for f in v.hard('UNKNOWN')}, {'non_finite'})

    def test_nan_catalog_field_and_distinct(self):
        spec = small_spec(dims={'d': 2}, slots={'t': {'dim': 'd', 'kind': 'number'}},
                          constraints=[{'id': 'dist', 'check': ['distinct', 'i', 'd', ['cell', 't', ['var', 'i']]]}])
        v = certify(Bundle(spec, {}, {}, {'t[1]': float('nan'), 't[2]': float('nan')}))
        self.assertNotEqual(v.state, OPERATIONAL_PASS)
        spec = budget_spec({'id': 'budget', 'check': ['not', ['gt', PRICE, ['req', 'budget']]]})
        v = certify(Bundle(spec, {'items': [{'id': 'X', 'price': float('nan')}]},
                           {'budget': ReqRecord(STATED, 50, grounding=GROUNDING_STRONG)}, {'a': 'X'}))
        self.assertNotEqual(v.state, OPERATIONAL_PASS)

    def test_bool_is_not_a_number(self):
        spec = small_spec(slots={'n': {'kind': 'number'}},
                          requirements={'min': {'type': 'number', 'source': 'context'}},
                          constraints=[{'id': 'atleast', 'check': ['ge', ['cell', 'n'], ['req', 'min']]},
                                       {'id': 'sum', 'check': ['le', ['add', ['cell', 'n'], 1], 5]},
                                       {'id': 'eq', 'check': ['eq', ['cell', 'n'], 1]},
                                       {'id': 'in', 'check': ['not', ['in', ['cell', 'n'], 0, 2]]},
                                       {'id': 'div', 'check': ['le', ['ceil_div', ['cell', 'n'], 1], 5]}])
        v = certify(Bundle(spec, {}, {'min': ReqRecord(STATED, 1)}, {'n': True}))
        self.assertNotEqual(v.state, OPERATIONAL_PASS)
        self.assertEqual({f.cid for f in v.hard('UNKNOWN')}, {'atleast', 'sum', 'eq', 'in', 'div'})

    def test_bools_still_compare_with_bools(self):
        spec = small_spec(slots={'b': {'kind': 'number'}},
                          constraints=[{'id': 'c', 'check': ['eq', ['cell', 'b'], True]}])
        self.assertEqual(certify(Bundle(spec, {}, {}, {'b': True})).state, OPERATIONAL_PASS)


class ReauditFindings(unittest.TestCase):
    """Counterexamples of the independent re-audit of d5338ff (A5-KR-01 ... A5-KR-05)."""

    def test_kr01_sign_is_part_of_the_number(self):
        from gplan.kernel import grounding_strength
        req = {'type': 'number', 'cues': ['budget']}
        self.assertEqual(grounding_strength(req, 50, 'budget -50', 'my budget -50 dollars'),
                         (None, 'number_not_in_evidence'))
        self.assertEqual(grounding_strength(req, -50, 'budget -50', 'my budget -50 dollars')[0], GROUNDING_WEAK)
        self.assertEqual(grounding_strength({'type': 'number'}, 60, '50-60', 'between 50-60')[0], GROUNDING_WEAK)

    def test_kr01_end_to_end_negative_budget_does_not_certify(self):
        spec = budget_spec({'id': 'budget', 'check': ['le', PRICE, ['req', 'budget']]},
                           {'type': 'number', 'cues': ['budget']})
        res = certify_episode(spec, 'my budget -50 dollars', {'budget': {'value': 50, 'evidence': 'budget -50'}},
                              'CHEAP')
        self.assertFalse(res.certified)
        self.assertIn('reads_failed_requirement:budget', res.certificate.blocking)

    def _state(self, check, **spec):
        return certify(Bundle(small_spec(constraints=[{'id': 'c', 'check': check}], **spec), {}, {}, {})).state

    def test_kr02_non_finite_anywhere_is_unknown(self):
        nan = float('nan')
        for check in (['not', ['gt', ['const', nan], 0]], ['not', ['gt', nan, 0]],
                      ['not', ['in', 5, ['const', [nan]]]], ['not', ['gt', ['mul', 1e308, 10], 0]],
                      ['not', ['subset', ['const', [nan]], ['const', [1]]]]):
            self.assertNotEqual(self._state(check), OPERATIONAL_PASS, check)
        spec = small_spec(catalogs={'items': {'key': 'id', 'fields': ['id', 'p']}},
                          slots={'a': {'kind': 'ref', 'catalog': 'items'}},
                          constraints=[{'id': 'c', 'check': ['not', ['in', 5, ['get', ['row', ['cell', 'a']], 'p']]]}])
        v = certify(Bundle(spec, {'items': [{'id': 'A', 'p': [float('nan')]}]}, {}, {'a': 'A'}))
        self.assertNotEqual(v.state, OPERATIONAL_PASS)

    def test_kr03_true_never_equals_one(self):
        for check in (['eq', ['const', [True]], ['const', [1]]], ['subset', ['const', [True]], ['const', [1]]],
                      ['in', ['const', [True]], ['const', [1]]], ['lt', ['const', [True]], ['const', [2]]],
                      ['not', ['disjoint', ['const', [True]], ['const', [1]]]]):
            self.assertNotEqual(self._state(check), OPERATIONAL_PASS, check)
        # controls: numbers, bools and strings still compare among themselves
        for check in (['eq', 1, 1.0], ['eq', True, True], ['subset', ['const', ['a']], ['const', ['a', 'b']]],
                      ['lt', ['const', 'a'], ['const', 'b']]):
            self.assertEqual(self._state(check), OPERATIONAL_PASS, check)

    def test_kr03_catalog_key_and_run_length_are_typed(self):
        spec = small_spec(catalogs={'c': {'key': 'id', 'fields': ['id']}}, slots={'a': {'kind': 'ref', 'catalog': 'c'}},
                          constraints=[{'id': 'g', 'check': ['grounded', ['cell', 'a']]}])
        self.assertNotEqual(certify(Bundle(spec, {'c': [{'id': 1}]}, {}, {'a': True})).state, OPERATIONAL_PASS)
        spec = small_spec(dims={'d': 2}, slots={'t': {'dim': 'd', 'kind': 'number'}},
                          constraints=[{'id': 'r', 'check': ['eq', ['run_length', 't', 1], 1]}])
        self.assertEqual(certify(Bundle(spec, {}, {}, {'t[1]': True, 't[2]': 1})).state, OPERATIONAL_PASS)

    def test_kr04_development_absence_is_explicit(self):
        from gplan.kernel import GROUNDING_ABSENCE, as_records
        spec = budget_spec({'id': 'budget', 'check': ['implies', ['given', 'budget'],
                                                      ['le', PRICE, ['req', 'budget']]]})
        rec = as_records(spec, {'budget': None})['budget']
        self.assertEqual(rec.grounding, GROUNDING_ABSENCE)
        v = certify(Bundle(spec, CATS, as_records(spec, {'budget': None}), {'a': 'LUX'}))
        self.assertIn('requirement_grounding_absence_unverified:budget', v.assumptions)

    def test_kr05_dimension_read_only_by_soft_constraints_does_not_block(self):
        spec = small_spec(requirements={'k': {'type': 'number'}}, dims={'d': ['req', 'k']},
                          slots={'x': {'kind': 'number'}},
                          constraints=[{'id': 'h', 'check': True},
                                       {'id': 's', 'hard': False, 'forall': [['i', 'd']], 'check': True}])
        v = certify(Bundle(spec, {}, {'k': ReqRecord(EXTRACTION_FAILED)}, {'x': 1}))
        self.assertEqual(v.state, OPERATIONAL_PASS)
        self.assertIn('unchecked_failed_requirement:k', v.assumptions)
        # a slot sized by the failed requirement still blocks
        spec = small_spec(requirements={'k': {'type': 'number'}}, dims={'d': ['known_or', ['req', 'k'], 0]},
                          slots={'x': {'dim': 'd', 'kind': 'number'}}, constraints=[{'id': 'h', 'check': True}])
        v = certify(Bundle(spec, {}, {'k': ReqRecord(EXTRACTION_FAILED)}, {}))
        self.assertIn('reads_failed_requirement:k', v.blocking)


class ThirdRoundFindings(unittest.TestCase):
    """Counterexamples of the independent re-audit of ffcb920."""

    def test_sign_is_read_whatever_precedes_it(self):
        from gplan.kernel import grounding_strength
        req = {'type': 'number', 'cues': ['budget']}
        for ev in ('budget,-50', 'budget-50', 'budget -50', 'budget \u221250'):
            self.assertEqual(grounding_strength(req, 50, ev, 'my ' + ev + ' dollars'),
                             (None, 'number_not_in_evidence'), ev)
            self.assertEqual(grounding_strength(req, -50, ev, 'my ' + ev + ' dollars')[0], GROUNDING_WEAK, ev)
        self.assertEqual(grounding_strength({'type': 'number'}, 60, '50-60', 'between 50-60')[0], GROUNDING_WEAK)

    def test_end_to_end_comma_minus_does_not_certify(self):
        spec = budget_spec({'id': 'budget', 'check': ['le', PRICE, ['req', 'budget']]},
                           {'type': 'number', 'cues': ['budget']})
        res = certify_episode(spec, 'my budget,-50 dollars', {'budget': {'value': 50, 'evidence': 'budget,-50'}},
                              'CHEAP')
        self.assertFalse(res.certified)
        self.assertIn('reads_failed_requirement:budget', res.certificate.blocking)

    def test_numeric_list_items_use_the_number_reader(self):
        from gplan.kernel import grounding_strength
        self.assertEqual(grounding_strength({'type': 'list'}, [50], '-50', 'x -50'),
                         (None, 'list_item_not_in_evidence'))
        self.assertEqual(grounding_strength({'type': 'list'}, [True], 'true', 'it is true'),
                         (None, 'list_item_not_in_evidence'))
        self.assertEqual(grounding_strength({'type': 'list'}, [50, 'rome'], 'rome 50', 'to rome 50')[0],
                         GROUNDING_WEAK)
        self.assertEqual(grounding_strength({'type': 'list'}, ['rome'], 'rome 50', 'to rome 50')[0],
                         GROUNDING_WEAK)

    def test_non_finite_field_inside_a_row(self):
        spec = small_spec(catalogs={'items': {'key': 'id', 'fields': ['id', 'amount']}},
                          slots={'a': {'kind': 'ref', 'catalog': 'items'}},
                          constraints=[{'id': 'c', 'check': ['eq', ['rows', ['cell', 'a']], ['rows', ['cell', 'a']]]}])
        for bad in (float('nan'), float('inf')):
            v = certify(Bundle(spec, {'items': [{'id': 'A', 'amount': bad}]}, {}, {'a': 'A'}))
            self.assertNotEqual(v.state, OPERATIONAL_PASS, bad)

    def test_stored_derived_value_is_compared_typed(self):
        for derive, stored in ((['const', [1]], [True]), (['const', 1], True), (['const', [1, 2]], [True, 2])):
            spec = small_spec(slots={'x': {'kind': 'number'}, 'd': {'kind': 'number', 'derive': derive}},
                              constraints=[{'id': 'c', 'check': True}])
            v = certify(Bundle(spec, {}, {}, {'x': 1, 'd': stored}))
            self.assertNotEqual(v.state, OPERATIONAL_PASS, stored)
            self.assertFalse(v.claims['derived_fresh'], stored)
            self.assertIn(('d', 'stale'), v.derived_mismatches)
        # control: 1 and 1.0 are the same number
        spec = small_spec(slots={'x': {'kind': 'number'}, 'd': {'kind': 'number', 'derive': ['const', 1]}},
                          constraints=[{'id': 'c', 'check': True}])
        self.assertEqual(certify(Bundle(spec, {}, {}, {'x': 1, 'd': 1.0})).state, OPERATIONAL_PASS)

    def test_explicit_not_stated_development_record_is_an_absence(self):
        from gplan.kernel import GROUNDING_ABSENCE, NOT_STATED, as_records
        spec = budget_spec({'id': 'budget', 'check': ['implies', ['given', 'budget'],
                                                      ['le', PRICE, ['req', 'budget']]]})
        recs = as_records(spec, {'budget': ReqRecord(NOT_STATED)})
        self.assertEqual(recs['budget'].grounding, GROUNDING_ABSENCE)
        v = certify(Bundle(spec, CATS, recs, {'a': 'LUX'}))
        self.assertIn('requirement_grounding_absence_unverified:budget', v.assumptions)

    def test_enum_and_reply_comparisons_are_typed(self):
        from gplan.kernel import grounding_strength
        self.assertEqual(grounding_strength({'type': 'enum', 'values': [1]}, True, 'true', 'it is true')[1],
                         'enum_not_in_evidence')
        spec = small_spec(requirements={'n': {'type': 'number', 'cues': ['n']}})
        rec = requirement_records(spec, {'n': 1}, {}, {'n': {'value': True, 'evidence': 'n 1'}}, 'n 1')['n']
        self.assertEqual((rec.status, rec.issue), (EXTRACTION_FAILED, 'value_differs_from_reply'))

    def test_extraction_record_attaches_only_on_typed_equal_reqs(self):
        from gplan.kernel_bridge import records_for
        spec = small_spec(requirements={'b': {'type': 'bool'}})
        recs = records_for(spec, {'b': 1}, dict(query='q', reqs={'b': True}, issues={}, answers={}))
        self.assertEqual(recs['b'].grounding, 'unverified')   # the record was not used

    def test_kernel_value_comparisons_are_reviewed(self):
        import ast
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / 'gplan' / 'kernel'
        for path in sorted(root.glob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            found = {ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Compare)
                     and any(isinstance(o, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)) for o in n.ops)}
            self.assertEqual(found - REVIEWED_COMPARISONS.get(path.name, set()), set(), path.name)


class FourthRoundFindings(unittest.TestCase):
    """Counterexamples of the independent re-audit of a71e0ca (P0-N1 ... P0-N5) and the P1 closures."""

    def test_n1_integers_are_exact(self):
        from gplan.kernel import grounding_strength
        q = 'my budget is 9007199254740992 dollars'
        self.assertEqual(grounding_strength({'type': 'number'}, 9007199254740993, '9007199254740992', q),
                         (None, 'number_not_in_evidence'))
        self.assertEqual(grounding_strength({'type': 'list'}, [9007199254740993], '9007199254740992', q),
                         (None, 'list_item_not_in_evidence'))
        self.assertEqual(grounding_strength({'type': 'number'}, 0.1, '0.10000000000000001', 'x 0.10000000000000001'),
                         (None, 'number_not_in_evidence'))

    def test_n1_end_to_end_big_budget_does_not_certify(self):
        spec = budget_spec({'id': 'budget', 'check': ['le', PRICE, ['req', 'budget']]})
        cats = {'items': [{'id': 'CHEAP', 'price': 10}, {'id': 'LUX', 'price': 9007199254740993}]}
        qualification = qualify_spec(spec, [dict(catalogs=cats, reqs={'budget': 50}, plan={'a': 'CHEAP'})],
                                     [dict(catalogs=cats, reqs={'budget': 50}, plan={'a': 'LUX'})])
        q = 'my budget is 9007199254740992 dollars'
        reply = {'budget': {'value': 9007199254740993, 'evidence': '9007199254740992'}}
        planner = Planner(spec, PolicyModel(lambda t, p: reply if t == 'extract' else {'a': 'LUX'}),
                          track_provenance=True, prune=False)
        reqs, _ = planner.extract(q)
        res = repair_historical(planner, planner.construct(q, cats, reqs), call_budget=0, qualification=qualification)
        self.assertFalse(res.certified)

    def test_n2_numbers_are_always_assumptions(self):
        spec = budget_spec({'id': 'budget', 'check': ['le', PRICE, ['req', 'budget']]},
                           {'type': 'number', 'cues': ['budget']})
        q = 'Budget for 1000-day anniversary, maximum 50 dollars.'
        res = certify_episode(spec, q, {'budget': {'value': 1000, 'evidence': 'Budget for 1000-day anniversary'}})
        self.assertIn('requirement_grounding_weak:budget', res.certificate.assumptions)
        self.assertIsNone(res.certificate.claims['inputs_grounded'])

    def test_n3_dict_keys_keep_their_type(self):
        from gplan.kernel.values import typed_equal
        self.assertFalse(typed_equal({1: 'A'}, {'1': 'A'}))
        self.assertFalse(typed_equal({True: 'A'}, {1: 'A'}))
        self.assertTrue(typed_equal({1: 'A'}, {1.0: 'A'}))
        spec = small_spec(slots={'x': {'kind': 'number'}, 'd': {'kind': 'number', 'derive': ['const', {1: 'A'}]}},
                          constraints=[{'id': 'c', 'check': True}])
        v = certify(Bundle(spec, {}, {}, {'x': 1, 'd': {'1': 'A'}}))
        self.assertFalse(v.claims['derived_fresh'])

    def test_n4_numeric_enum_keeps_the_sign(self):
        from gplan.kernel import grounding_strength
        req = {'type': 'enum', 'values': [50, -50]}
        self.assertEqual(grounding_strength(req, 50, '-50', 'Budget is -50 dollars.'), (None, 'enum_not_in_evidence'))
        self.assertEqual(grounding_strength(req, -50, '-50', 'Budget is -50 dollars.')[0], GROUNDING_WEAK)

    def test_n5_non_finite_dict_keys(self):
        for check in (['eq', ['const', {float('nan'): 1}], ['const', {float('nan'): 1}]],
                      ['not', ['eq', ['const', {float('inf'): 1}], ['const', {}]]]):
            self.assertNotEqual(self._state(check), OPERATIONAL_PASS, check)

    def _state(self, check):
        return certify(Bundle(small_spec(constraints=[{'id': 'c', 'check': check}]), {}, {}, {})).state

    def test_record_invariants_are_enforced(self):
        from gplan.kernel import NOT_STATED
        for args in ((NOT_STATED, None, None, None, 'strong'), (EXTRACTION_FAILED, 5),
                     (STATED, 1, None, None, 'absence_unverified'), (STATED, 1, None, None, 'bogus')):
            with self.assertRaises(ValueError, msg=str(args)):
                ReqRecord(*args)

    def test_extraction_record_must_belong_to_the_run(self):
        from gplan.kernel_bridge import records_for
        spec = small_spec(requirements={'b': {'type': 'number'}})
        rec = dict(query='other request', reqs={'b': 5}, issues={}, answers={'b': {'value': 5, 'evidence': 'b 5'}})
        self.assertEqual(records_for(spec, {'b': 5}, rec, 'b 5')['b'].grounding, 'unverified')
        # without a record an absent query requirement fails closed
        self.assertEqual(records_for(spec, {'b': None})['b'].status, EXTRACTION_FAILED)
        # answers=None keeps a stated value unverified; a value without a reply is not a default
        self.assertEqual(records_for(spec, {'b': 5}, dict(rec, query='q', answers=None), 'q')['b'].grounding,
                         'unverified')
        self.assertEqual(requirement_records(spec, {'b': 5}, {}, {}, 'q')['b'].issue, 'value_without_reply')

    def test_qualification_needs_falsification_and_a_valid_seal(self):
        import dataclasses
        from gplan.kernel import SpecQualification, spec_hash
        taut = small_spec(requirements={'b': {'type': 'number', 'source': 'context'}},
                          catalogs={'i': {'key': 'id', 'fields': ['id', 'p']}}, slots={'a': {'kind': 'ref', 'catalog': 'i'}},
                          constraints=[{'id': 'g', 'check': ['grounded', ['cell', 'a']]},
                                       {'id': 'taut', 'check': ['le', ['get', ['row', ['cell', 'a']], 'p'],
                                                                ['add', ['req', 'b'], 1000000]]}])
        q = qualify_spec(taut, [dict(catalogs={'i': [{'id': 'A', 'p': 1}, {'id': 'B', 'p': 900}]}, reqs={'b': 50},
                                     plan={'a': 'A'})])
        self.assertIn('unfalsified_constraints', q.reasons)
        spec = small_spec(slots={'x': {'kind': 'number'}}, constraints=[{'id': 'c', 'check': ['le', ['cell', 'x'], 5]}])
        self.assertFalse(SpecQualification(spec_hash(spec), True, (), {'examples': 1}).covers(spec))
        good = qualify_spec(spec, [dict(catalogs={}, reqs={}, plan={'x': 1})], [dict(catalogs={}, reqs={}, plan={'x': 9})])
        self.assertTrue(good.covers(spec))
        self.assertFalse(dataclasses.replace(good, report=dict(good.report, examples=99)).covers(spec))



def code_spec(req):
    return Spec.from_dict(dict(
        name='code', description='set a code', requirements={'code': req},
        catalogs={'c': {'key': 'id', 'fields': ['id']}}, dims={}, slots={'a': {'kind': 'ref', 'catalog': 'c'}},
        constraints=[{'id': 'g', 'check': ['grounded', ['cell', 'a']]},
                     {'id': 'eq', 'check': ['eq', ['get', ['row', ['cell', 'a']], 'id'], ['req', 'code']]}]))


CODES = {'c': [{'id': '50'}, {'id': '-50'}, {'id': '7'}]}


def certify_code(spec, query, reply, choice):
    q = qualify_spec(spec, [dict(catalogs=CODES, reqs={'code': '7'}, plan={'a': '7'})],
                     [dict(catalogs=CODES, reqs={'code': '7'}, plan={'a': '50'})])
    assert q.covers(spec), q.reasons
    planner = Planner(spec, PolicyModel(lambda t, p: reply if t == 'extract' else {'a': choice}),
                      track_provenance=True, prune=False)
    reqs, _ = planner.extract(query)
    return repair_historical(planner, planner.construct(query, CODES, reqs), call_budget=0, qualification=q)


class FifthRoundFindings(unittest.TestCase):
    """Re-audit of 037b5d0 (23 Nov 2026)."""

    SPECS = (dict(type='text'), dict(type='enum', values=['50', '-50', '7']))

    def test_signed_string_is_not_grounded_by_its_absolute_value(self):
        for req in self.SPECS:
            r = certify_code(code_spec(req), 'Set the code to -50.',
                             {'code': {'value': '50', 'evidence': '-50'}}, '50')
            self.assertFalse(r.certified, req)
            self.assertIn('code', ' '.join(map(str, r.certificate.blocking)), r.certificate.blocking)

    def test_numeric_string_certifies_only_as_an_assumption(self):
        for req in self.SPECS:
            r = certify_code(code_spec(req), 'Set the code to -50.',
                             {'code': {'value': '-50', 'evidence': 'code to -50'}}, '-50')
            self.assertTrue(r.certified, req)
            self.assertIn('code', ' '.join(map(str, r.certificate.assumptions)))

    def test_string_spans_keep_numbers_whole(self):
        from gplan.kernel.grounding import _span_in, _literal_in
        for needle, hay in (('50', '-50'), ('50', '+50'), ('50', '1.50'), ('50', '50.5'), ('50', 'x−50'),
                            ('room 5', 'room 5.5')):
            self.assertFalse(_span_in(needle, hay), (needle, hay))
        self.assertTrue(_span_in('50', 'code 50.'))
        self.assertTrue(_literal_in('-50', 'set it to -50'))
        self.assertFalse(_literal_in('-50', 'set it to 50'))
        self.assertFalse(_literal_in('50', 'set it to -50'))
        self.assertEqual(grounding_of({'type': 'text'}, 'room 12', 'room 12'), GROUNDING_WEAK)
        self.assertEqual(grounding_of({'type': 'text'}, 'Rome', 'Rome'), GROUNDING_WEAK)
        self.assertEqual(grounding_of({'type': 'list'}, ['a1'], 'a1'), GROUNDING_WEAK)

    def test_only_issued_qualifications_with_every_check_cover(self):
        import copy
        import dataclasses
        import pickle
        from gplan.kernel import SpecQualification, spec_hash
        from gplan.kernel.qualify import _seal
        spec = small_spec(slots={'x': {'kind': 'number'}}, constraints=[{'id': 'c', 'check': ['le', ['cell', 'x'], 5]}])
        dev, neg = [dict(catalogs={}, reqs={}, plan={'x': 1})], [dict(catalogs={}, reqs={}, plan={'x': 9})]
        good = qualify_spec(spec, dev, neg)
        self.assertTrue(good.covers(spec))
        report = dict(good.report)
        forged = SpecQualification(good.spec_hash, True, (), report, _seal(good.spec_hash, True, (), report))
        self.assertTrue(forged.sealed())
        for q in (forged, dataclasses.replace(good), copy.deepcopy(good), pickle.loads(pickle.dumps(good))):
            self.assertFalse(q.covers(spec))
        self.assertFalse(qualify_spec(spec, dev, neg, require_falsification=False).covers(spec))
        self.assertFalse(qualify_spec(spec, dev, neg, require_mutation_detection=False).covers(spec))
        exempt = small_spec(slots={'x': {'kind': 'number'}},
                            constraints=[{'id': 'c', 'check': ['le', ['cell', 'x'], 5], 'allow_unfalsified': True}])
        q = qualify_spec(exempt, dev)
        self.assertTrue(q.qualified)
        self.assertEqual(q.report['exempt_unfalsified'], ['c'])
        self.assertFalse(q.covers(exempt))
        self.assertNotEqual(qualify_spec(spec, [dict(dev[0], query='other')], neg).seal, good.seal)
        good.report['examples'] = 2   # editing the report breaks the seal
        self.assertFalse(good.covers(spec))


class SixthRoundFindings(unittest.TestCase):
    """Re-audit of 0b54b1c (23 Nov 2026)."""

    def test_numeric_synonym_is_weak(self):
        req = {'type': 'enum', 'values': ['premium'], 'synonyms': {'premium': ['50', 'top']}}
        from gplan.kernel.grounding import grounding_strength
        self.assertEqual(grounding_strength(req, 'premium', '50', 'our anniversary is in 50 days')[0], GROUNDING_WEAK)
        self.assertEqual(grounding_strength(req, 'premium', 'top tier', 'top tier, 50 days')[0], GROUNDING_WEAK)
        self.assertEqual(grounding_strength(req, 'premium', 'premium', 'premium')[0], GROUNDING_WEAK)

    def test_car_fuel_from_the_budget_number_is_an_assumption(self):
        import copy
        from domains import car
        from gplan.kernel.qualify import complete_derived
        d = copy.deepcopy(car.SPEC)
        d['requirements']['fuel']['synonyms'] = {'electric': ['35000']}
        spec = Spec.from_dict(d)
        query = 'I need a car with at least 7 seats, budget 35000.'
        ex = car.EXAMPLE
        answers = {'fuel': {'value': 'electric', 'evidence': '35000'},
                   'budget': {'value': 35000, 'evidence': 'budget 35000'},
                   'min_seats': {'value': 7, 'evidence': '7 seats'}}
        recs = requirement_records(spec, dict(ex['reqs']), {}, answers, query)
        self.assertEqual(recs['fuel'].grounding, GROUNDING_WEAK)
        v = certify(Bundle(spec, ex['catalogs'], recs, complete_derived(spec, ex['catalogs'], recs, ex['plan'])))
        self.assertEqual(v.state, OPERATIONAL_PASS)
        self.assertIn('fuel', ' '.join(map(str, v.assumptions)))

    def test_issued_qualification_mutated_in_place_does_not_cover(self):
        from gplan.kernel.qualify import _seal
        spec = small_spec(slots={'x': {'kind': 'number'}}, constraints=[{'id': 'c', 'check': ['le', ['cell', 'x'], 5]}])
        q = qualify_spec(spec, [])
        self.assertTrue(q.issued())
        q.report.clear()
        q.report.update(examples=1, checks=dict(mutation_detection=True, falsification=True))
        object.__setattr__(q, 'qualified', True)
        object.__setattr__(q, 'reasons', ())
        object.__setattr__(q, 'seal', _seal(q.spec_hash, True, (), q.report))
        self.assertTrue(q.sealed())
        self.assertFalse(q.issued())
        self.assertFalse(q.covers(spec))
        good = qualify_spec(spec, [dict(catalogs={}, reqs={}, plan={'x': 1})], [dict(catalogs={}, reqs={}, plan={'x': 9})])
        self.assertTrue(good.covers(spec))
        good.report['gold'].append({})   # any in-place edit of the report breaks the attestation
        self.assertFalse(good.covers(spec))


ROOM = dict(name='room', description='book a room', requirements={
    'tier': {'type': 'enum', 'values': ['premium', 'economy'], 'synonyms': {'premium': ['fifty']}},
    'city': {'type': 'text'}},
    catalogs={'rooms': {'key': 'id', 'fields': ['id', 'tier', 'city']}}, dims={},
    slots={'r': {'kind': 'ref', 'catalog': 'rooms'}},
    constraints=[{'id': 'g', 'check': ['grounded', ['cell', 'r']]},
                 {'id': 'tier', 'check': ['eq', ['get', ['row', ['cell', 'r']], 'tier'], ['req', 'tier']]},
                 {'id': 'city', 'check': ['eq', ['get', ['row', ['cell', 'r']], 'city'], ['req', 'city']]}])
ROOMS = {'rooms': [{'id': 'PREM', 'tier': 'premium', 'city': 'Rome'}, {'id': 'ECON', 'tier': 'economy', 'city': 'Rome'},
                   {'id': 'MIL', 'tier': 'economy', 'city': 'Milan'}]}


class SeventhRoundFindings(unittest.TestCase):
    """Re-audit of b3448ea (23 Nov 2026): a span never proves a role."""

    def _certify(self, query, reply, room):
        spec = Spec.from_dict(ROOM)
        q = qualify_spec(spec, [dict(catalogs=ROOMS, reqs={'tier': 'economy', 'city': 'Rome'}, plan={'r': 'ECON'})],
                         [dict(catalogs=ROOMS, reqs={'tier': 'economy', 'city': 'Rome'}, plan={'r': 'PREM'}),
                          dict(catalogs=ROOMS, reqs={'tier': 'economy', 'city': 'Rome'}, plan={'r': 'MIL'})])
        self.assertTrue(q.covers(spec), q.reasons)
        planner = Planner(spec, PolicyModel(lambda t, p: reply if t == 'extract' else {'r': room}),
                          track_provenance=True, prune=False)
        reqs, _ = planner.extract(query)
        return repair_historical(planner, planner.construct(query, ROOMS, reqs), call_budget=0, qualification=q)

    def test_word_number_synonym_negation_and_wrong_role_are_assumptions(self):
        cases = (('For our fifty-day anniversary in Rome, book an economy room.',
                  {'tier': {'value': 'premium', 'evidence': 'fifty'}, 'city': {'value': 'Rome', 'evidence': 'Rome'}}, 'PREM'),
                 ('Book a room in Rome, not premium please.',
                  {'tier': {'value': 'premium', 'evidence': 'premium'}, 'city': {'value': 'Rome', 'evidence': 'Rome'}}, 'PREM'),
                 ('Flying from Milan, book an economy room in Rome.',
                  {'tier': {'value': 'economy', 'evidence': 'economy'}, 'city': {'value': 'Milan', 'evidence': 'Milan'}}, 'MIL'))
        for query, reply, room in cases:
            r = self._certify(query, reply, room)
            # the kernel cannot tell these from correct extractions: it must say so
            self.assertIn('requirement_grounding_weak:tier', r.certificate.assumptions, query)
            self.assertIn('requirement_grounding_weak:city', r.certificate.assumptions, query)
            self.assertIsNone(r.certificate.claims['inputs_grounded'], query)

    def test_no_runtime_grounding_is_strong(self):
        from gplan.kernel.grounding import grounding_strength
        q = 'premium room in Rome with wifi, 2 nights, budget 300'
        for req, value, ev in (({'type': 'enum', 'values': ['premium']}, 'premium', 'premium room'),
                               ({'type': 'text'}, 'Rome', 'in Rome'), ({'type': 'list'}, ['wifi'], 'wifi'),
                               ({'type': 'bool', 'synonyms': {'true': ['with wifi']}}, True, 'with wifi'),
                               ({'type': 'number'}, 300, 'budget 300')):
            self.assertEqual(grounding_strength(req, value, ev, q), (GROUNDING_WEAK, None), req)
        # a bool without declared cues, and an empty list, are not even weak (A5 final audit F-07)
        self.assertEqual(grounding_strength({'type': 'bool'}, True, 'with wifi', q), ('unverified', None))

    def test_a_strong_record_is_still_an_assumption(self):
        spec = Spec.from_dict(ROOM)
        recs = {'tier': ReqRecord(STATED, 'economy', 'economy', None, GROUNDING_STRONG),
                'city': ReqRecord(STATED, 'Rome', 'Rome', None, GROUNDING_STRONG)}
        v = certify(Bundle(spec, ROOMS, recs, {'r': 'ECON'}))
        self.assertEqual(v.state, OPERATIONAL_PASS)
        self.assertEqual(sorted(v.assumptions), ['requirement_grounding_strong:city', 'requirement_grounding_strong:tier'])


def grounding_of(req, value, evidence):
    from gplan.kernel.grounding import grounding_strength
    return grounding_strength(req, value, evidence, evidence)[0]


if __name__ == '__main__':
    unittest.main()
