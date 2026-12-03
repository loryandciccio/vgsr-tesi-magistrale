"""Adversarial, benchmark-neutral verification of spec and graph audit gates."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gplan.decompose import decompose
from gplan.spec import Spec
from gplan.spec_guard_v2 import (audit_spec, audit_graph, recovered_is_semantically_qualified)
from gplan.verify import Finding, verify


CATALOGS = {'tokens': [{'id': 'A', 'cost': 2}, {'id': 'B', 'cost': 3}]}
REQS = {'n': 1}
PLAN = {'token[1]': 'A'}
NEGATIVE = {'catalogs': CATALOGS, 'reqs': REQS, 'plan': {'token[1]': None}}
N_WITNESS = {'catalogs': CATALOGS, 'reqs': {'n': 2},
             'plan': {'token[1]': 'A', 'token[2]': None},
             'violates_requirements': ['n']}
DEFAULT_NEGATIVES = (NEGATIVE, N_WITNESS)


def template(*, check=True):
    return {
        'name': 'neutral_items',
        'description': 'Pick named inventory tokens',
        'requirements': {'n': {'type': 'number'}},
        'catalogs': {'tokens': {'key': 'id', 'fields': ['id', 'cost']}},
        'dims': {'steps': ['req', 'n']},
        'slots': {'token': {'dim': 'steps', 'kind': 'ref', 'catalog': 'tokens'}},
        'constraints': ([{'id': 'occupied', 'forall': [['i', 'steps']],
                          'check': ['filled', ['cell', 'token', ['var', 'i']]]}]
                        if check else [{'id': 'trivial', 'check': True}]),
    }


def audited(spec=None, *, catalogs=None, reqs=None, plan=None, negatives=None, **kwargs):
    cats = CATALOGS if catalogs is None else catalogs
    if negatives is None:
        negatives = tuple(dict(case, catalogs=cats) for case in DEFAULT_NEGATIVES)
    return audit_spec(spec or Spec.from_dict(template()),
                      catalogs=cats,
                      reqs=REQS if reqs is None else reqs,
                      plan=PLAN if plan is None else plan,
                      mandatory_slots=('token',),
                      mandatory_requirements=('n',),
                      hard_negatives=negatives,
                      coverage_attested=True, evidence_origin='synthetic', **kwargs)


def codes(report):
    return {issue.code for issue in report.issues}


class SpecGuardTests(unittest.TestCase):

    def test_valid_independently_attested_reference_with_invalid_negative(self):
        result = audited()
        self.assertTrue(result.certifiable, result.as_dict())
        self.assertEqual(result.errors, ())

    def test_no_gold_only_certification_by_default(self):
        spec = Spec.from_dict(template())
        report = audit_spec(spec, catalogs=CATALOGS, reqs=REQS, plan=PLAN)
        self.assertFalse(report.certifiable)
        self.assertTrue({'coverage_not_attested', 'obligations_not_declared',
                         'hard_negatives_missing'} <= codes(report))

    def test_zero_cardinality_prevents_silent_pass(self):
        spec = Spec.from_dict(template())
        empty = {'n': 0}
        self.assertEqual(verify(spec, CATALOGS, empty, {}), [])
        report = audit_spec(spec, catalogs=CATALOGS, reqs=empty, plan={},
                            mandatory_slots=('token',), mandatory_requirements=('n',),
                            hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True)
        self.assertFalse(report.certifiable)
        self.assertIn('empty_dimension', codes(report))
        self.assertIn('empty_bindings', codes(report))

    def test_missing_required_slot_cannot_be_hidden_by_implicit_grounding(self):
        spec = Spec.from_dict(template(check=False))
        self.assertTrue(all(f.state == 'PASS' for f in verify(
            spec, CATALOGS, REQS, {'token[1]': None})))
        report = audited(spec)
        self.assertIn('mandatory_slot_false_pass', codes(report))
        self.assertIn('hard_negative_false_pass', codes(report))
        self.assertFalse(report.certifiable)

    def test_external_obligation_not_declared(self):
        result = audit_spec(Spec.from_dict(template()), catalogs=CATALOGS, reqs=REQS,
                            plan=PLAN, mandatory_slots=('token', 'missing'),
                            mandatory_requirements=('n', 'external_missing'),
                            hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True)
        self.assertIn('mandatory_slot_missing', codes(result))
        self.assertIn('required_requirement_missing', codes(result))

    def test_independent_hard_negative_cannot_be_dismissed_by_gold_pass(self):
        spec = Spec.from_dict(template())
        malformed_negative = {'catalogs': CATALOGS, 'reqs': REQS,
                              'plan': {'token[1]': 'A'}}
        result = audited(spec, negatives=(malformed_negative,))
        self.assertIn('hard_negative_false_pass', codes(result))

    def test_unknown_is_not_a_failed_negative_and_never_a_pass(self):
        candidate = template(check=False)
        candidate['constraints'][0] = {'id': 'unresolved', 'check': ['unknown']}
        spec = Spec.from_dict(candidate)
        result = audited(spec)
        self.assertIn('hard_negative_unknown', codes(result))
        self.assertNotIn('hard_negative_false_pass', codes(result))

    def test_negative_of_undecidable_dimension_is_not_certified(self):
        spec = Spec.from_dict(template())
        report = audit_spec(spec, catalogs=CATALOGS, reqs={}, plan={},
                            mandatory_slots=('token',), mandatory_requirements=('n',),
                            hard_negatives=({'catalogs': CATALOGS, 'reqs': {}, 'plan': {}},),
                            coverage_attested=True)
        self.assertIn('unknown_or_invalid_dimension', codes(report))
        self.assertFalse(report.certifiable)

    def test_where_guard_all_false_is_vacuous(self):
        base = template()
        base['constraints'][0]['where'] = False
        result = audited(Spec.from_dict(base))
        self.assertIn('all_bindings_filtered', codes(result))

    def test_implies_branch_never_covered(self):
        base = template()
        base['constraints'][0]['check'] = [
            'implies', ['eq', ['req', 'n'], 2],
            ['filled', ['cell', 'token', ['var', 'i']]]]
        result = audited(Spec.from_dict(base))
        self.assertIn('vacuous_implication', codes(result))

    def test_nested_forall_and_catalog_quantification_on_empty_sets(self):
        base = template()
        base['dims']['aux'] = 0
        base['constraints'].append({
            'id': 'nested', 'check': ['forall', 'j', 'aux', ['eq', ['var', 'j'], 1]]})
        base['catalogs']['pairs'] = {'key': 'id', 'fields': ['id']}
        base['constraints'].append({
            'id': 'rows', 'check': ['forall_rows', 'p', 'pairs',
                                    ['eq', ['get', ['var', 'p'], 'id'], ['const', 'A']]]})
        result = audited(Spec.from_dict(base), catalogs={**CATALOGS, 'pairs': []})
        self.assertIn('empty_dimension', codes(result))
        self.assertIn('empty_row_quantifier', codes(result))

    def test_duplicate_catalog_ids_invalid_and_row_permutation_invariant(self):
        base = audited()
        flipped = audited(catalogs={'tokens': list(reversed(CATALOGS['tokens']))})
        self.assertEqual(base.certifiable, flipped.certifiable)
        duplicated = audited(catalogs={'tokens': [CATALOGS['tokens'][0]] * 2})
        self.assertIn('catalog_duplicate_keys', codes(duplicated))

    def test_incomplete_requirement_reference_is_uncertifiable(self):
        base = template()
        base['requirements']['limit'] = {'type': 'number'}
        result = audit_spec(Spec.from_dict(base), catalogs=CATALOGS,
                            reqs={**REQS, 'limit': 3}, plan=PLAN,
                            mandatory_slots=('token',), mandatory_requirements=('n', 'limit'),
                            hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True)
        self.assertIn('required_requirement_unchecked', codes(result))

    def test_cleared_mutation_is_checked_per_index_metamorphic(self):
        spec = Spec.from_dict(template())
        reqs = {'n': 2}
        plan = {'token[1]': 'A', 'token[2]': 'B'}
        negatives = (
            {'catalogs': CATALOGS, 'reqs': reqs,
             'plan': {'token[1]': 'A', 'token[2]': None}},
            {'catalogs': CATALOGS, 'reqs': {'n': 3},
             'plan': {'token[1]': 'A', 'token[2]': 'B', 'token[3]': None},
             'violates_requirements': ['n']},
        )
        report = audit_spec(spec, catalogs=CATALOGS, reqs=reqs, plan=plan,
                            mandatory_slots=('token',), mandatory_requirements=('n',),
                            hard_negatives=negatives, coverage_attested=True,
                            evidence_origin='synthetic')
        self.assertTrue(report.certifiable, report.as_dict())

    def test_recovered_requires_audit_policy_and_no_unknown(self):
        spec = Spec.from_dict(template())
        graph = decompose(spec, CATALOGS, REQS)
        report = audited(spec, graph=graph)
        self.assertTrue(report.certifiable, report.as_dict())
        evidence = dict(reference_plan=PLAN, mandatory_slots=('token',),
                        mandatory_requirements=('n',), hard_negatives=DEFAULT_NEGATIVES,
                        coverage_attested=True, evidence_origin='synthetic',
                        allow_empty_dimensions=())
        current = dict(spec=spec, catalogs=CATALOGS, reqs=REQS,
                       plan=PLAN, graph=graph, evidence=evidence)
        findings = verify(spec, CATALOGS, REQS, PLAN)
        self.assertTrue(recovered_is_semantically_qualified(findings, report, **current))
        self.assertFalse(recovered_is_semantically_qualified(findings, report))
        self.assertFalse(recovered_is_semantically_qualified(
            [Finding('x', (), 'PASS', frozenset({'token[1]'}), True, 'x')],
            report, **current))
        self.assertFalse(recovered_is_semantically_qualified(
            [Finding('x', (), 'UNKNOWN', frozenset({'token[1]'}), True, 'x')],
            report, **current))
        self.assertFalse(recovered_is_semantically_qualified([], report, **current))
        self.assertFalse(recovered_is_semantically_qualified(findings, None, **current))
        with self.assertRaises(ValueError):
            recovered_is_semantically_qualified(findings, report, policy='ignore_unknown', **current)

    def test_missing_reference_plan_cannot_certify_even_with_hard_negatives(self):
        report = audit_spec(Spec.from_dict(template()), catalogs=CATALOGS, reqs=REQS,
                            mandatory_slots=('token',), mandatory_requirements=('n',),
                            hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True,
                            evidence_origin='synthetic')
        self.assertIn('reference_plan_missing', codes(report))
        self.assertFalse(report.certifiable)

    def test_missing_declared_catalog_fields_blocks_certification(self):
        report = audited(catalogs={'tokens': [{'id': 'A'}, {'id': 'B'}]})
        self.assertIn('catalog_fields_missing', codes(report))

    def test_evidence_provenance_must_be_declared_and_not_sealed(self):
        spec = Spec.from_dict(template())
        fields = dict(catalogs=CATALOGS, reqs=REQS, plan=PLAN,
                      mandatory_slots=('token',), mandatory_requirements=('n',),
                      hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True)
        self.assertIn('evidence_origin_unattested', codes(audit_spec(spec, **fields)))
        sealed = audit_spec(spec, evidence_origin='sealed', **fields)
        self.assertFalse(sealed.certifiable)
        self.assertTrue(any(i.severity == 'error' and
                            i.code == 'evidence_origin_unattested' for i in sealed.issues))

    def test_soft_only_findings_do_not_certify_recovery(self):
        soft = [Finding('note', (), 'PASS', frozenset(), False, 'note')]
        self.assertFalse(recovered_is_semantically_qualified(soft, audited()))

    def test_nested_quantifier_work_exceeds_safe_limit(self):
        raw = template()
        raw['constraints'].append({'id': 'nested_expensive',
            'check': ['forall', 'j', 'steps',
                      ['forall', 'k', 'steps', ['eq', ['var', 'j'], ['var', 'k']]]]})
        result = audit_spec(Spec.from_dict(raw), catalogs=CATALOGS, reqs={'n': 150},
                            plan={}, mandatory_slots=('token',), mandatory_requirements=('n',),
                            hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True,
                            evidence_origin='synthetic')
        self.assertIn('quantifier_work_limit', codes(result))

    def test_huge_dimension_is_rejected_before_enumeration(self):
        spec = Spec.from_dict(template())
        enormous = {'n': 10 ** 500}
        report = audit_spec(spec, catalogs=CATALOGS, reqs=enormous, plan={},
                            mandatory_slots=('token',), mandatory_requirements=('n',),
                            hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True,
                            evidence_origin='synthetic')
        self.assertIn('dimension_exceeds_audit_limit', codes(report))
        self.assertFalse(report.certifiable)

    def test_a5_p0_objective_only_mandatory_requirement_is_not_hard_covered(self):
        raw = template()
        raw['requirements']['limit'] = {'type': 'number'}
        raw['objective'] = {'sense': 'min', 'value': ['req', 'limit']}
        result = audit_spec(
            Spec.from_dict(raw), catalogs=CATALOGS, reqs={'n': 1, 'limit': 10},
            plan=PLAN, mandatory_slots=('token',), mandatory_requirements=('n', 'limit'),
            hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True,
            evidence_origin='synthetic')
        self.assertFalse(result.certifiable)
        self.assertIn('required_requirement_unchecked', codes(result))

    def test_a5_p0_soft_and_informational_only_requirements(self):
        for location in ('soft', 'uses', 'where'):
            with self.subTest(location=location):
                raw = template()
                raw['requirements']['limit'] = {'type': 'number'}
                term = ['le', ['req', 'limit'], 10]
                if location == 'soft':
                    raw['constraints'].append({'id': 'advisory', 'hard': False, 'check': term})
                elif location == 'uses':
                    raw['constraints'][0]['uses'] = [term]
                else:
                    raw['constraints'][0]['where'] = term
                result = audit_spec(
                    Spec.from_dict(raw), catalogs=CATALOGS,
                    reqs={'n': 1, 'limit': 10}, plan=PLAN,
                    mandatory_slots=('token',), mandatory_requirements=('n', 'limit'),
                    hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True,
                    evidence_origin='synthetic')
                self.assertIn('required_requirement_unchecked', codes(result))

    def test_a5_p0_audit_report_cannot_certify_foreign_spec(self):
        spec = Spec.from_dict(template())
        graph = decompose(spec, CATALOGS, REQS)
        report = audit_spec(
            spec, catalogs=CATALOGS, reqs=REQS, plan=PLAN, graph=graph,
            mandatory_slots=('token',), mandatory_requirements=('n',),
            hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True,
            evidence_origin='synthetic')
        self.assertTrue(report.certifiable, report.as_dict())
        second = Spec.from_dict(template(check=False))
        findings_s2 = verify(second, CATALOGS, REQS, PLAN)
        self.assertFalse(recovered_is_semantically_qualified(
            findings_s2, report, spec=second, catalogs=CATALOGS,
            reqs=REQS, plan=PLAN, graph=graph,
            evidence={'reference_plan': PLAN, 'mandatory_slots': ('token',),
                      'mandatory_requirements': ('n',),
                      'hard_negatives': DEFAULT_NEGATIVES, 'coverage_attested': True,
                      'evidence_origin': 'synthetic',
                      'allow_empty_dimensions': ()}))

    def test_mandatory_requirement_hard_direct_and_derived_dependency(self):
        for via_derive in (False, True):
            with self.subTest(via_derive=via_derive):
                raw = template()
                raw['requirements']['limit'] = {'type': 'number'}
                if via_derive:
                    raw['slots']['bound'] = {'kind': 'number', 'derive': ['req', 'limit']}
                rhs = ['cell', 'bound'] if via_derive else ['req', 'limit']
                raw['constraints'].append({
                    'id': 'hard_limit', 'forall': [['i', 'steps']],
                    'check': ['le', ['get', ['row', ['cell', 'token', ['var', 'i']]], 'cost'], rhs]})
                spec = Spec.from_dict(raw)
                gold = dict(PLAN)
                invalid = dict(NEGATIVE['plan'])
                if via_derive:
                    gold['bound'] = invalid['bound'] = 3
                report = audit_spec(
                    spec, catalogs=CATALOGS, reqs={'n': 1, 'limit': 3}, plan=gold,
                    mandatory_slots=('token',), mandatory_requirements=('n', 'limit'),
                    hard_negatives=(
                        {'catalogs': CATALOGS,
                         'reqs': {'n': 1, 'limit': 3}, 'plan': invalid},
                        {'catalogs': CATALOGS,
                         'reqs': {'n': 2, 'limit': 3},
                         'plan': {'token[1]': 'A', 'token[2]': None,
                                  **({'bound': 3} if via_derive else {})},
                         'violates_requirements': ['n']},
                        {'catalogs': CATALOGS,
                         'reqs': {'n': 1, 'limit': 1},
                         'plan': {'token[1]': 'A',
                                  **({'bound': 1} if via_derive else {})},
                         'violates_requirements': ['limit']},
                    ),
                    coverage_attested=True, evidence_origin='synthetic')
                self.assertTrue(report.certifiable, report.as_dict())

    def test_given_only_is_not_a_hard_value_constraint(self):
        raw = template()
        raw['requirements']['limit'] = {'type': 'number'}
        raw['constraints'].append({'id': 'presence', 'check': ['given', 'limit']})
        report = audit_spec(
            Spec.from_dict(raw), catalogs=CATALOGS, reqs={'n': 1, 'limit': 3},
            plan=PLAN, mandatory_slots=('token',),
            mandatory_requirements=('n', 'limit'),
            hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True,
            evidence_origin='synthetic')
        self.assertIn('required_requirement_unchecked', codes(report))

    def test_recovery_fingerprint_detects_independent_snapshot_mutations(self):
        spec = Spec.from_dict(template())
        graph = decompose(spec, CATALOGS, REQS)
        evidence = {'reference_plan': PLAN, 'mandatory_slots': ('token',),
                    'mandatory_requirements': ('n',),
                    'hard_negatives': DEFAULT_NEGATIVES, 'coverage_attested': True,
                    'evidence_origin': 'synthetic', 'allow_empty_dimensions': ()}
        audit = audit_spec(spec, catalogs=CATALOGS, reqs=REQS, plan=PLAN,
                           graph=graph, mandatory_slots=('token',),
                           mandatory_requirements=('n',),
                           hard_negatives=DEFAULT_NEGATIVES, coverage_attested=True,
                           evidence_origin='synthetic')
        self.assertTrue(audit.certifiable, audit.as_dict())
        self.assertEqual(len(audit.fingerprint), 64)
        findings = verify(spec, CATALOGS, REQS, PLAN)
        context = dict(spec=spec, catalogs=CATALOGS, reqs=REQS, plan=PLAN,
                       graph=graph, evidence=evidence)
        self.assertTrue(recovered_is_semantically_qualified(findings, audit, **context))
        for field, replacement in (
            ('spec', Spec.from_dict(template(check=False))),
            ('catalogs', {'tokens': [{'id': 'A', 'cost': 99}, {'id': 'B', 'cost': 3}]}),
            ('reqs', {'n': 2}),
            ('plan', {'token[1]': None}),
            ('graph', copy.deepcopy(graph)),
            ('evidence', dict(evidence, mandatory_requirements=())),
            ('evidence', dict(evidence, hard_negatives=())),
            ('evidence', dict(evidence, coverage_attested=False)),
            ('evidence', dict(evidence, evidence_origin='development')),
            ('evidence', dict(evidence, reference_plan={'token[1]': 'B'})),
            ('evidence', {k: v for k, v in evidence.items() if k != 'allow_empty_dimensions'}),
        ):
            with self.subTest(field=field, candidate=str(replacement)[:60]):
                if field == 'graph':
                    replacement.strategy = 'chain'
                changed = dict(context, **{field: replacement})
                self.assertFalse(recovered_is_semantically_qualified(findings, audit, **changed))
        # Semantically identical freshly reconstructed inputs may reuse the audit.
        equivalent = dict(context, spec=Spec.from_dict(template()),
                          graph=decompose(Spec.from_dict(template()), CATALOGS, REQS),
                          catalogs=copy.deepcopy(CATALOGS),
                          reqs=copy.deepcopy(REQS), evidence=copy.deepcopy(evidence))
        self.assertTrue(recovered_is_semantically_qualified(findings, audit, **equivalent))

    def test_final_p1_tautological_hard_or_requires_targeted_negative(self):
        raw = {
            'name': 'inventory', 'description': 'subject to a limit',
            'requirements': {'cost': {'type': 'number'}, 'limit': {'type': 'number'}},
            'catalogs': {'items': {'key': 'id', 'fields': ['id']}},
            'dims': {}, 'slots': {'item': {'kind': 'ref', 'catalog': 'items'}},
            'constraints': [
                {'id': 'present', 'check': ['filled', ['cell', 'item']]},
                {'id': 'budget', 'check': ['or', True,
                    ['le', ['req', 'cost'], ['req', 'limit']]]}],
        }
        spec = Spec.from_dict(raw)
        cats = {'items': [{'id': 'A'}]}
        reqs = {'cost': 1, 'limit': 5}
        gold = {'item': 'A'}
        negatives = ({'catalogs': cats, 'reqs': reqs, 'plan': {'item': None}},)
        report = audit_spec(
            spec, catalogs=cats, reqs=reqs, plan=gold,
            mandatory_slots=('item',), mandatory_requirements=('cost', 'limit'),
            hard_negatives=negatives, coverage_attested=True,
            evidence_origin='synthetic')
        self.assertFalse(report.certifiable)
        self.assertIn('required_negative_witness_missing', codes(report))
        bad_cost = verify(spec, cats, {'cost': 100, 'limit': 5}, gold)
        self.assertTrue(all(f.state == 'PASS' for f in bad_cost if f.hard))

    def test_final_p1_unrelated_fail_cannot_mask_targeted_requirement(self):
        raw = {
            'name': 'inventory', 'description': 'a limit',
            'requirements': {'cost': {'type': 'number'}, 'limit': {'type': 'number'}},
            'catalogs': {'items': {'key': 'id', 'fields': ['id']}},
            'dims': {}, 'slots': {'item': {'kind': 'ref', 'catalog': 'items'}},
            'constraints': [{'id': 'present', 'check': ['filled', ['cell', 'item']]},
                            {'id': 'budget', 'check': ['or', True,
                                ['le', ['req', 'cost'], ['req', 'limit']]]}],
        }
        spec = Spec.from_dict(raw)
        cats = {'items': [{'id': 'A'}]}
        reqs = {'cost': 1, 'limit': 5}
        labelled = ({'catalogs': cats, 'reqs': {'cost': 100, 'limit': 5},
                     'plan': {'item': None},
                     'violates_requirements': ['cost', 'limit']},)
        report = audit_spec(
            spec, catalogs=cats, reqs=reqs, plan={'item': 'A'},
            mandatory_slots=('item',), mandatory_requirements=('cost', 'limit'),
            hard_negatives=labelled, coverage_attested=True,
            evidence_origin='synthetic')
        self.assertFalse(report.certifiable)
        self.assertIn('required_negative_witness_missing', codes(report))

    def test_final_valid_conditional_with_independent_targeted_negatives(self):
        raw = {
            'name': 'conditional_inventory', 'description': 'optional decision with hard limit',
            'requirements': {'cost': {'type': 'number'}, 'limit': {'type': 'number'}},
            'catalogs': {'items': {'key': 'id', 'fields': ['id']}},
            'dims': {}, 'slots': {'item': {'kind': 'ref', 'catalog': 'items'}},
            'constraints': [
                {'id': 'present', 'check': ['filled', ['cell', 'item']]},
                {'id': 'budget', 'check': ['implies', ['filled', ['cell', 'item']],
                    ['le', ['req', 'cost'], ['req', 'limit']]]}],
        }
        cats = {'items': [{'id': 'A'}]}
        positive_reqs = {'cost': 1, 'limit': 5}
        negatives = (
            {'catalogs': cats, 'reqs': positive_reqs, 'plan': {'item': None}},
            {'catalogs': cats, 'reqs': {'cost': 9, 'limit': 5},
             'plan': {'item': 'A'}, 'violates_requirements': ['cost']},
            {'catalogs': cats, 'reqs': {'cost': 1, 'limit': 0},
             'plan': {'item': 'A'}, 'violates_requirements': ['limit']},
        )
        result = audit_spec(Spec.from_dict(raw), catalogs=cats,
                            reqs=positive_reqs, plan={'item': 'A'},
                            mandatory_slots=('item',),
                            mandatory_requirements=('cost', 'limit'),
                            hard_negatives=negatives, coverage_attested=True,
                            evidence_origin='synthetic')
        self.assertTrue(result.certifiable, result.as_dict())

    def test_final_same_hard_check_cannot_hide_unrelated_conjunct(self):
        raw = {
            'name': 'masked_check', 'description': 'unrelated failure inside one check',
            'requirements': {'cost': {'type': 'number'}, 'limit': {'type': 'number'}},
            'catalogs': {'items': {'key': 'id', 'fields': ['id']}},
            'dims': {}, 'slots': {'item': {'kind': 'ref', 'catalog': 'items'}},
            'constraints': [{'id': 'combined', 'check': ['and',
                ['filled', ['cell', 'item']],
                ['or', True, ['le', ['req', 'cost'], ['req', 'limit']]]]}],
        }
        cats = {'items': [{'id': 'A'}]}
        positive_reqs = {'cost': 1, 'limit': 5}
        negatives = ({'catalogs': cats, 'reqs': {'cost': 9, 'limit': 5},
                      'plan': {'item': None}, 'violates_requirements': ['cost']},)
        result = audit_spec(Spec.from_dict(raw), catalogs=cats, reqs=positive_reqs,
                            plan={'item': 'A'}, mandatory_slots=('item',),
                            mandatory_requirements=('cost',), hard_negatives=negatives,
                            coverage_attested=True, evidence_origin='synthetic')
        self.assertFalse(result.certifiable)
        self.assertIn('required_negative_witness_missing', codes(result))

    def test_raw_invalid_spec_returns_issue_instead_of_crashing(self):
        broken = template()
        broken['constraints'][0]['check'] = ['not_existing_operator', True]
        report = audit_spec(broken)
        self.assertIn('invalid_spec', codes(report))
        self.assertFalse(report.certifiable)


def dynamic_spec(*, derived=False):
    d = {
        'name': 'dynamic_inventory',
        'description': 'Select a cell by a prior decision',
        'requirements': {},
        'catalogs': {'tokens': {'key': 'id', 'fields': ['id']}},
        'dims': {'steps': 2},
        'slots': {
            'selector': {'kind': 'number'},
            'item': {'dim': 'steps', 'kind': 'ref', 'catalog': 'tokens'},
        },
        'constraints': [{'id': 'dynamic',
                         'check': ['filled', ['cell', 'item', ['cell', 'selector']]]}],
    }
    if derived:
        d['slots']['chosen'] = {
            'kind': 'text', 'derive': ['cell', 'item', ['cell', 'selector']]}
    return Spec.from_dict(d)


class GraphGuardTests(unittest.TestCase):
    def test_dynamic_index_detected_and_graph_edges_missing(self):
        spec = dynamic_spec()
        graph = decompose(spec, {'tokens': [{'id': 'A'}]}, {}, strategy='guards')
        # Integration now builds the missing guards; corrupt the graph explicitly.
        graph.guard_edges = set()
        graph.edges = set()
        graph.relevant = {}
        issues = audit_graph(spec, graph, catalogs={'tokens': [{'id': 'A'}]}, reqs={})
        self.assertIn('dynamic_guard_missing', codes(issues))
        self.assertIn('dynamic_relevance_missing', codes(issues))
        self.assertFalse(issues.certifiable)
        spec_report = audit_spec(spec, catalogs={'tokens': [{'id': 'A'}]}, reqs={},
                                 plan={'selector': 1, 'item[1]': 'A', 'item[2]': 'A'},
                                 mandatory_slots=('item',), mandatory_requirements=(),
                                 hard_negatives=({'catalogs': {'tokens': [{'id': 'A'}]},
                                                  'reqs': {}, 'plan': {'selector': 1,
                                                                        'item[1]': None,
                                                                        'item[2]': 'A'}},),
                                 coverage_attested=True)
        self.assertIn('dynamic_index_unverified', codes(spec_report))

    def test_restoring_all_dynamic_guards_and_relevance_covers_index(self):
        spec = dynamic_spec()
        catalogs = {'tokens': [{'id': 'A'}]}
        graph = decompose(spec, catalogs, {}, strategy='guards')
        for target in ('item[1]', 'item[2]'):
            graph.guard_edges.add(('selector', target))
            graph.edges.add(('selector', target))
            graph.relevant.setdefault(target, []).append((spec.constraints[0], {}))
        graph.relevant.setdefault('selector', []).append((spec.constraints[0], {}))
        # The patched order is valid: the scalar selector precedes indexed items.
        self.assertLess(graph.order.index('selector'), graph.order.index('item[1]'))
        self.assertTrue(audit_graph(spec, graph, catalogs=catalogs, reqs={}).certifiable)

    def test_guard_edges_not_scheduled_cannot_prove_dynamic_index(self):
        spec = dynamic_spec()
        catalogs = {'tokens': [{'id': 'A'}]}
        graph = decompose(spec, catalogs, {}, strategy='guards')
        for target in ('item[1]', 'item[2]'):
            graph.guard_edges.add(('selector', target))
            graph.edges.discard(('selector', target))  # force unsafe scheduler
            graph.relevant.setdefault(target, []).append((spec.constraints[0], {}))
        report = audit_graph(spec, graph, catalogs=catalogs, reqs={})
        self.assertIn('dynamic_guard_not_ordered', codes(report))

    def test_dynamic_derived_index_must_invalidate_derived_consumer(self):
        spec = dynamic_spec(derived=True)
        graph = decompose(spec, {'tokens': [{'id': 'A'}]}, {}, strategy='guards')
        graph.guard_edges = set()
        graph.edges = set()
        report = audit_graph(spec, graph, catalogs={'tokens': [{'id': 'A'}]}, reqs={})
        self.assertIn('dynamic_guard_missing', codes(report))
        self.assertIn('dynamic_derived_dependency_missing', codes(report))

    def test_missing_instantiated_graph_cell_is_certain_error(self):
        spec = dynamic_spec()
        cats = {'tokens': [{'id': 'A'}]}
        graph = decompose(spec, cats, {}, strategy='guards')
        graph.cell_node.pop('item[2]')
        report = audit_graph(spec, graph, catalogs=cats, reqs={})
        self.assertIn('graph_cell_missing', codes(report))

    def test_a5_p1_static_derive_guard_is_required(self):
        raw = {
            'name': 'static_derivation', 'description': 'A source and a copy',
            'requirements': {}, 'catalogs': {}, 'dims': {},
            'slots': {'source': {'kind': 'number'},
                      'dependent': {'kind': 'number', 'derive': ['cell', 'source']}},
            'constraints': [{'id': 'complete', 'check': ['filled', ['cell', 'dependent']]}],
        }
        spec = Spec.from_dict(raw)
        graph = decompose(spec, {}, {}, strategy='guards')
        self.assertIn(('source', 'dependent'), graph.guard_edges)
        graph.guard_edges.remove(('source', 'dependent'))
        graph.edges.remove(('source', 'dependent'))
        broken = audit_graph(spec, graph, catalogs={}, reqs={})
        self.assertFalse(broken.certifiable)
        self.assertIn('static_derived_guard_missing', codes(broken))

    def test_static_derived_guard_must_be_enforced_and_legitimate_graph_passes(self):
        raw = {'name': 'copy', 'description': 'two numeric outputs',
               'requirements': {}, 'catalogs': {}, 'dims': {},
               'slots': {'source': {'kind': 'number'},
                         'dependent': {'kind': 'number', 'derive': ['cell', 'source']}},
               'constraints': [{'id': 'filled', 'check': ['filled', ['cell', 'dependent']]}]}
        spec = Spec.from_dict(raw)
        healthy = decompose(spec, {}, {}, strategy='guards')
        self.assertTrue(audit_graph(spec, healthy, catalogs={}, reqs={}).certifiable)
        unexecuted = copy.deepcopy(healthy)
        unexecuted.edges.remove(('source', 'dependent'))
        self.assertIn('static_guard_not_ordered',
                      codes(audit_graph(spec, unexecuted, catalogs={}, reqs={})))

    def test_static_constraint_guard_from_implication_is_checked(self):
        raw = {'name': 'conditional', 'description': 'dependent decision',
               'requirements': {}, 'catalogs': {}, 'dims': {},
               'slots': {'source': {'kind': 'number'},
                         'dependent': {'kind': 'number'}},
               'constraints': [{
                   'id': 'dependency', 'check': [
                       'implies', ['filled', ['cell', 'source']],
                       ['filled', ['cell', 'dependent']]]}]}
        spec = Spec.from_dict(raw)
        graph = decompose(spec, {}, {}, strategy='guards')
        self.assertIn(('source', 'dependent'), graph.guard_edges)
        self.assertTrue(audit_graph(spec, graph, catalogs={}, reqs={}).certifiable)
        graph.guard_edges.clear()
        graph.edges.clear()
        self.assertIn('static_constraint_guard_missing',
                      codes(audit_graph(spec, graph, catalogs={}, reqs={})))

    def test_final_p0_run_length_selector_stale_recovery(self):
        spec = Spec.from_dict({
            'name': 'streak', 'description': 'count runs',
            'requirements': {'n': {'type': 'number', 'source': 'context'}},
            'catalogs': {}, 'dims': {'steps': ['req', 'n']},
            'slots': {'item': {'kind': 'text', 'dim': 'steps'},
                      'selector': {'kind': 'number'},
                      'streak': {'kind': 'number',
                                 'derive': ['run_length', 'item', ['cell', 'selector']]}},
            'constraints': [{'id': 'must_be_two',
                             'check': ['ge', ['cell', 'streak'], 2]}]})
        cats, reqs = {}, {'n': 3}
        graph = decompose(spec, cats, reqs, 'guards')
        stale = {'item[1]': 'A', 'item[2]': 'A', 'item[3]': 'B',
                 'selector': 3, 'streak': 2}
        fresh = dict(stale, streak=1)
        self.assertEqual({f.state for f in verify(spec, cats, reqs, stale)}, {'PASS'})
        self.assertIn('FAIL', {f.state for f in verify(spec, cats, reqs, fresh)})
        self.assertIn(('selector', 'streak'), graph.guard_edges)
        self.assertIn('streak', graph.descendants({'selector'}))
        graph.guard_edges.discard(('selector', 'streak'))
        graph.edges.discard(('selector', 'streak'))
        report = audit_graph(spec, graph, catalogs=cats, reqs=reqs)
        self.assertFalse(report.certifiable)
        self.assertIn('run_length_selector_guard_missing', codes(report))

    def test_final_p0_nested_run_length_index_must_be_tracked(self):
        spec = Spec.from_dict({
            'name': 'nested', 'description': 'nested run length',
            'requirements': {}, 'catalogs': {}, 'dims': {'d': 2},
            'slots': {'item': {'kind': 'text', 'dim': 'd'},
                      'selector': {'kind': 'number'},
                      'derived': {'kind': 'number', 'derive': [
                          'add', 0, ['run_length', 'item', ['cell', 'selector']]]}},
            'constraints': [{'id': 'assert', 'check': ['ge', ['cell', 'derived'], 1]}]})
        graph = decompose(spec, {}, {}, 'guards')
        self.assertIn(('selector', 'derived'), graph.guard_edges)
        graph.guard_edges.discard(('selector', 'derived'))
        graph.edges.discard(('selector', 'derived'))
        report = audit_graph(spec, graph, catalogs={}, reqs={})
        self.assertFalse(report.certifiable)
        self.assertIn('run_length_selector_guard_missing', codes(report))

    def test_final_p2_relevant_cannot_be_emptied(self):
        spec = Spec.from_dict(template())
        graph = decompose(spec, CATALOGS, REQS, 'guards')
        self.assertTrue(graph.relevant)
        graph.relevant = {}
        result = audit_graph(spec, graph, catalogs=CATALOGS, reqs=REQS)
        self.assertFalse(result.certifiable)
        self.assertIn('constraint_relevance_missing', codes(result))

    def test_final_stale_run_length_recovery_denied_even_if_verify_passes(self):
        spec = Spec.from_dict({
            'name': 'stale', 'description': 'derived outcome',
            'requirements': {}, 'catalogs': {}, 'dims': {'d': 2},
            'slots': {'item': {'kind': 'text', 'dim': 'd'},
                      'selector': {'kind': 'number'},
                      'streak': {'kind': 'number', 'derive': [
                          'run_length', 'item', ['cell', 'selector']]}},
            'constraints': [{'id': 'must', 'check': ['ge', ['cell', 'streak'], 2]}]})
        graph = decompose(spec, {}, {}, 'guards')
        stale = {'item[1]': 'A', 'item[2]': 'B', 'selector': 2, 'streak': 2}
        failed = dict(stale, streak=1)
        findings = verify(spec, {}, {}, stale)
        self.assertTrue(all(f.state == 'PASS' for f in findings))
        negatives = ({'catalogs': {}, 'reqs': {}, 'plan': failed},)
        report = audit_spec(spec, catalogs={}, reqs={}, plan=stale, graph=graph,
                            mandatory_slots=(), mandatory_requirements=(),
                            hard_negatives=negatives, coverage_attested=True,
                            evidence_origin='synthetic')
        self.assertFalse(report.certifiable)
        evidence = dict(reference_plan=stale, mandatory_slots=(),
                        mandatory_requirements=(), hard_negatives=negatives,
                        coverage_attested=True, evidence_origin='synthetic',
                        allow_empty_dimensions=())
        self.assertFalse(recovered_is_semantically_qualified(
            findings, report, spec=spec, catalogs={}, reqs={}, plan=stale,
            graph=graph, evidence=evidence))

    def test_final_run_length_same_dimension_bound_var_is_certifiable(self):
        spec = Spec.from_dict({
            'name': 'per_item_runs', 'description': 'bound index',
            'requirements': {}, 'catalogs': {}, 'dims': {'d': 2},
            'slots': {'item': {'kind': 'text', 'dim': 'd'},
                      'streak': {'kind': 'number', 'dim': 'd',
                                 'derive': ['run_length', 'item', ['var', 'i']]}},
            'constraints': [{'id': 'filled', 'forall': [['i', 'd']],
                             'check': ['filled', ['cell', 'streak', ['var', 'i']]]}]})
        graph = decompose(spec, {}, {}, 'guards')
        report = audit_graph(spec, graph, catalogs={}, reqs={})
        self.assertTrue(report.certifiable, report.as_dict())

    def test_final_cooutput_dynamic_index_needs_separate_bound_proof(self):
        spec = Spec.from_dict({
            'name': 'cooutput', 'description': 'grouped derived selector and run',
            'requirements': {}, 'catalogs': {}, 'dims': {'d': 2},
            'slots': {'item': {'kind': 'text', 'dim': 'd'},
                      'selector': {'kind': 'number', 'derive': ['const', 1]},
                      'streak': {'kind': 'number', 'derive': [
                          'run_length', 'item', ['cell', 'selector']]}},
            'groups': {'derived_pair': ['selector', 'streak']},
            'constraints': [{'id': 'must', 'check': ['filled', ['cell', 'streak']]}]})
        graph = decompose(spec, {}, {}, 'guards')
        report = audit_graph(spec, graph, catalogs={}, reqs={})
        self.assertFalse(report.certifiable)
        self.assertIn('run_length_index_unproven', codes(report))

    def test_final_run_length_fixed_index_is_certifiable(self):
        spec = Spec.from_dict({
            'name': 'fixed_streak', 'description': 'count runs at 2',
            'requirements': {}, 'catalogs': {}, 'dims': {'d': 3},
            'slots': {'item': {'kind': 'text', 'dim': 'd'},
                      'streak': {'kind': 'number',
                                 'derive': ['run_length', 'item', 2]}},
            'constraints': [{'id': 'must', 'check': ['ge', ['cell', 'streak'], 1]}]})
        graph = decompose(spec, {}, {}, 'guards')
        report = audit_graph(spec, graph, catalogs={}, reqs={})
        self.assertTrue(report.certifiable, report.as_dict())

    def test_final_out_of_range_run_length_index_blocks_certification(self):
        spec = Spec.from_dict({
            'name': 'out_of_bounds', 'description': 'invalid index',
            'requirements': {}, 'catalogs': {}, 'dims': {'d': 2},
            'slots': {'item': {'kind': 'text', 'dim': 'd'},
                      'streak': {'kind': 'number', 'derive': ['run_length', 'item', 100]}},
            'constraints': [{'id': 'must', 'check': ['ge', ['cell', 'streak'], 1]}]})
        graph = decompose(spec, {}, {}, 'guards')
        self.assertIn('run_length_index_unproven',
                      codes(audit_graph(spec, graph, catalogs={}, reqs={})))

    def test_final_run_length_inside_constraint_requires_selector_relevance(self):
        spec = Spec.from_dict({
            'name': 'streak_constraint', 'description': 'dynamic check',
            'requirements': {}, 'catalogs': {}, 'dims': {'d': 2},
            'slots': {'item': {'kind': 'text', 'dim': 'd'},
                      'selector': {'kind': 'number'}},
            'constraints': [{'id': 'length', 'check': [
                'ge', ['run_length', 'item', ['cell', 'selector']], 1]}]})
        graph = decompose(spec, {}, {}, 'guards')
        graph.relevant.pop('selector', None)
        report = audit_graph(spec, graph, catalogs={}, reqs={})
        self.assertIn('constraint_relevance_missing', codes(report))
        self.assertIn('run_length_index_unproven', codes(report))

    def test_final_relevance_rejects_foreign_constraint_with_same_id(self):
        spec = Spec.from_dict(template())
        graph = decompose(spec, CATALOGS, REQS, 'guards')
        graph.relevant['token[1]'] = [
            (dict(con, check=True), env) if con['id'] == 'occupied' else (con, env)
            for con, env in graph.relevant['token[1]']]
        report = audit_graph(spec, graph, catalogs=CATALOGS, reqs=REQS)
        self.assertIn('constraint_relevance_missing', codes(report))

    def test_final_relevance_requires_correct_binding_not_only_constraint_id(self):
        spec = Spec.from_dict(template())
        reqs = {'n': 2}
        graph = decompose(spec, CATALOGS, reqs, 'guards')
        slot_relevant = graph.relevant['token[2]']
        graph.relevant['token[2]'] = [
            (con, {'i': 1}) if con['id'] == 'occupied' else (con, env)
            for con, env in slot_relevant]
        report = audit_graph(spec, graph, catalogs=CATALOGS, reqs=reqs)
        self.assertIn('constraint_relevance_missing', codes(report))

    def test_graph_invalid_edge_and_order(self):
        spec = dynamic_spec()
        graph = decompose(spec, {'tokens': [{'id': 'A'}]}, {}, strategy='guards')
        graph.edges.add(('missing', 'selector'))
        self.assertIn('dangling_edge', codes(audit_graph(
            spec, graph, catalogs={'tokens': [{'id': 'A'}]}, reqs={})))

    def test_spec_report_issues_have_stable_structured_shape(self):
        issue = audited(Spec.from_dict(template(check=False))).as_dict()
        self.assertFalse(issue['certifiable'])
        self.assertTrue(all(set(x) == {'code', 'severity', 'location', 'message'}
                            for x in issue['issues']))


if __name__ == '__main__':
    unittest.main()
