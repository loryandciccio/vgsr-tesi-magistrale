"""Independent, conservative audit of declarative specifications and derived DAGs.

This module does not rewrite a specification, infer domain rules, or certify semantic
coverage from gold examples. External obligations and labelled hard negatives are
required for a development gate; PASS on a gold is not evidence of completeness.
"""
import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass

from .dsl import UNK, ev, key
from .spec import Spec, derived_values_match, references
from .verify import verify

# Refuse to enumerate unbounded LLM-proposed dimensions during audit.
MAX_AUDIT_DIMENSION = 4096
MAX_AUDIT_WORK = 20000  # conservative upper bound on quantified evaluations


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str           # error | cannot_certify | warning
    location: str
    message: str


@dataclass(frozen=True)
class AuditReport:
    issues: tuple
    fingerprint: str | None = None

    @property
    def certifiable(self):
        return not any(i.severity in ('error', 'cannot_certify') for i in self.issues)

    @property
    def errors(self):
        return tuple(i for i in self.issues if i.severity == 'error')

    @property
    def blockers(self):
        return tuple(i for i in self.issues if i.severity != 'warning')

    def as_dict(self):
        return dict(certifiable=self.certifiable, fingerprint=self.fingerprint,
                    issues=[vars(i).copy() for i in self.issues])


def _report(issues, fingerprint=None):
    # An issue at the same site is never made stronger by counting it twice.
    return AuditReport(tuple(dict.fromkeys(issues)), fingerprint)


def _expressions(spec):
    for name, expr in spec.dims.items():
        yield f'dims.{name}', expr, None, None
    for name, slot in spec.slots.items():
        if slot.derive is not None:
            yield f'slots.{name}.derive', slot.derive, name, None
    for con in spec.constraints:
        cid = con['id']
        for part in ('where', 'check'):
            if part in con:
                yield f'constraints.{cid}.{part}', con[part], None, cid
        for n, expr in enumerate(con.get('uses', [])):
            yield f'constraints.{cid}.uses[{n}]', expr, None, cid
    if spec.objective:
        yield 'objective.value', spec.objective['value'], None, None


def _children(expr):
    if not isinstance(expr, list) or not expr:
        return ()
    op, *args = expr
    if op in ('const', 'req', 'given', 'var', 'size', 'is_first', 'is_last', 'unknown'):
        return ()
    if op == 'grounded':
        return (args[0],) + tuple(f[1] for f in args[1:] if isinstance(f, list) and len(f) == 2)
    if op in ('get', 'sum_field'):
        return args[:1]
    if op in ('forall', 'exists', 'sum', 'count', 'distinct'):
        return args[2:]
    if op in ('forall_rows', 'exists_rows'):
        return args[2:3]
    if op == 'run_length':
        return args[1:2]
    if op == 'cell':
        return args[1:]
    return args


def _walk(expr):
    if not isinstance(expr, list) or not expr:
        return
    yield expr
    for child in _children(expr):
        yield from _walk(child)


def _cell_slots(expr):
    return {e[1] for e in _walk(expr) if e[0] == 'cell' and len(e) > 1 and isinstance(e[1], str)}


def _dynamic_indices(spec):
    for location, expr, owner, cid in _expressions(spec):
        for term in _walk(expr):
            if term[0] != 'cell' or len(term) < 3:
                continue
            sources = _cell_slots(term[2])
            if sources:
                yield location, term[1], frozenset(sources), owner, cid


def _safe_eval(expr, spec, catalogs, reqs, plan=None, env=None):
    try:
        return ev(expr, spec.ctx(catalogs, reqs, plan or {}), env or {})
    except (TypeError, ValueError, KeyError, IndexError, OverflowError, ZeroDivisionError):
        return UNK


def _cell_keys(spec, catalogs, reqs, slot):
    try:
        return spec.indices(slot, catalogs, reqs)
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def _hard_states(spec, catalogs, reqs, plan):
    findings = verify(spec, catalogs, reqs, plan)
    return findings, [f for f in findings if f.hard and f.state == 'FAIL'], [
        f for f in findings if f.hard and f.state == 'UNKNOWN']


def _instances_of(spec, dim, catalogs, reqs):
    value = _safe_eval(spec.dims[dim], spec, catalogs, reqs)
    if value is UNK or value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if not isinstance(value, float) or not value.is_integer():
        return None
    return int(value)


def _work_bound(spec, catalogs, reqs):
    # Estimate worst-case quantifier iterations, including nested bodies and
    # a constraint's outer forall bindings, before running the interpreter.
    sizes = {d: _instances_of(spec, d, catalogs, reqs) or 0 for d in spec.dims}
    lengths = {c: len(v) if isinstance(v, list) else 0 for c, v in catalogs.items()}
    by_id = {c['id']: c for c in spec.constraints}

    def cost(expr):
        if not isinstance(expr, list) or not expr:
            return 1
        op = expr[0]
        factor = 1
        if op in ('forall', 'exists', 'sum', 'count', 'distinct') and len(expr) > 2:
            factor = sizes.get(expr[2], 0)
        elif op in ('forall_rows', 'exists_rows') and len(expr) > 2:
            factor = lengths.get(expr[2], 0)
        return max(1, factor) * max((cost(child) for child in _children(expr)), default=1)

    for location, expr, owner, cid in _expressions(spec):
        multiplier = 1
        if owner is not None and spec.slots[owner].dim:
            multiplier = sizes.get(spec.slots[owner].dim, 0)
        if cid is not None:
            for _, dim in by_id[cid].get('forall', []):
                multiplier *= sizes.get(dim, 0)
        work = multiplier * cost(expr)
        if work > MAX_AUDIT_WORK:
            return location, work
    return None


def _hard_requirement_paths(spec):
    """Hard-check dataflow witnesses; objective/soft/uses/where alone do not count.

    Follow read dependencies through derived slots and dimension expressions.
    A witness is necessary, not a proof that a hard rule captures intent.
    """
    def inputs(expr, slots, dimensions):
        found = set()
        for term in _walk(expr):
            op = term[0]
            if op == 'req':
                found.add(term[1])
            elif op == 'cell':
                name = term[1]
                if name in spec.slots and name not in slots:
                    derived = spec.slots[name].derive
                    if derived is not None:
                        found.update(inputs(derived, slots | {name}, dimensions))
            elif op in ('size', 'is_last', 'forall', 'exists', 'sum',
                        'count', 'distinct'):
                dim = term[1] if op == 'size' else term[2]
                if dim in spec.dims and dim not in dimensions:
                    found.update(inputs(spec.dims[dim], slots, dimensions | {dim}))
        return found

    paths = {}
    for con in spec.constraints:
        if not con.get('hard', True):
            continue
        deps = inputs(con['check'], set(), set())
        for _, dim in con.get('forall', []):
            if dim in spec.dims:
                deps.update(inputs(spec.dims[dim], set(), {dim}))
        for requirement in deps:
            paths.setdefault(requirement, set()).add(con['id'])
    return paths


def _canonical(value):
    """Unambiguous tagged encoding. Unsupported inputs cannot be attested."""
    if value is None or isinstance(value, (str, bool, int)):
        return [type(value).__name__, value]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError('non-finite audit value')
        return ['float', value.hex()]
    if is_dataclass(value) and not isinstance(value, type):
        return ['dataclass', type(value).__module__, type(value).__qualname__,
                [[field.name, _canonical(getattr(value, field.name))]
                 for field in fields(value)]]
    if isinstance(value, Mapping):
        pairs = [(_canonical(k), _canonical(v)) for k, v in value.items()]
        pairs.sort(key=lambda pair: json.dumps(pair[0], sort_keys=True))
        return ['mapping', pairs]
    if isinstance(value, (tuple, list)):
        return [type(value).__name__, [_canonical(v) for v in value]]
    if isinstance(value, (set, frozenset)):
        elems = [_canonical(v) for v in value]
        elems.sort(key=lambda x: json.dumps(x, sort_keys=True))
        return ['set', elems]
    raise TypeError(f'unsupported identity input: {type(value).__name__}')


def _audit_evidence(reference_plan, mandatory_slots, mandatory_requirements,
                    hard_negatives, coverage_attested, evidence_origin, allow_empty_dimensions):
    return dict(reference_plan=reference_plan,
                mandatory_slots=tuple(mandatory_slots),
                mandatory_requirements=tuple(mandatory_requirements),
                hard_negatives=tuple(hard_negatives),
                coverage_attested=coverage_attested,
                evidence_origin=evidence_origin,
                allow_empty_dimensions=tuple(allow_empty_dimensions))


def _snapshot_fingerprint(spec, catalogs, reqs, graph, evidence):
    record = _canonical(dict(version='spec-audit-snapshot-v2',
                             spec=spec, catalogs=catalogs, reqs=reqs,
                             graph=graph, evidence=evidence))
    payload = json.dumps(record, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def audit_spec(spec, *, catalogs=None, reqs=None, plan=None,
               mandatory_slots=None, mandatory_requirements=None,
               hard_negatives=(), coverage_attested=False, evidence_origin=None,
               graph=None, allow_empty_dimensions=()):
    """Audit a Spec or raw spec mapping with independent development evidence.

    mandatory_slots/requirements are external obligations, not inferred from the
    spec under test. plan is an independently valid reference for mutation checks;
    hard_negatives is a sequence of labelled-invalid {catalogs, reqs, plan} cases.
    coverage_attested means an external review checked requirement coverage, NOT
    that gold-only agreement established it. All missing evidence blocks certification.
    """
    issues = []
    add = lambda code, level, where, why: issues.append(Issue(code, level, where, why))
    if isinstance(spec, dict):
        try:
            spec = Spec.from_dict(spec)
        except (ValueError, TypeError, KeyError) as exc:
            return _report([Issue('invalid_spec', 'error', 'spec', str(exc))])
    if not isinstance(spec, Spec):
        return _report([Issue('invalid_spec', 'error', 'spec', 'expected Spec or specification dictionary')])
    try:
        shape = spec.check()
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        shape = [str(exc)]
    for problem in shape:
        add('invalid_spec', 'error', 'spec', problem)
    if shape:
        return _report(issues)

    if evidence_origin not in ('synthetic', 'development'):
        level = 'error' if evidence_origin in ('sealed', 'test', 'validation_test') else 'cannot_certify'
        add('evidence_origin_unattested', level, 'development',
            'Declare a synthetic or development-only evidence origin; sealed evaluator data is forbidden')
    if not coverage_attested:
        add('coverage_not_attested', 'cannot_certify', 'requirements',
            'Gold PASS cannot establish all intended constraints; independent requirement coverage is missing')
    if mandatory_slots is None or mandatory_requirements is None:
        add('obligations_not_declared', 'cannot_certify', 'requirements',
            'Supply externally audited mandatory_slots and mandatory_requirements (empty lists only if justified)')
    mandatory_slots = tuple(mandatory_slots or ())
    mandatory_requirements = tuple(mandatory_requirements or ())
    if not hard_negatives:
        add('hard_negatives_missing', 'cannot_certify', 'development',
            'No independently labelled invalid examples; gold-only soundness is insufficient')
    if plan is None:
        add('reference_plan_missing', 'cannot_certify', 'development.plan',
            'No independently valid reference plan was supplied to exercise the mandatory requirements')

    hard_paths = _hard_requirement_paths(spec)
    for name in mandatory_requirements:
        if name not in spec.requirements:
            add('required_requirement_missing', 'error', f'requirements.{name}', 'External requirement not represented')
        elif not hard_paths.get(name):
            add('required_requirement_unchecked', 'cannot_certify', f'requirements.{name}',
                'No verifiable read chain from requirement value to a hard check; '
                'objective, soft constraints, uses, where-only and given-only are insufficient')
    for name in mandatory_slots:
        if name not in spec.slots:
            add('mandatory_slot_missing', 'error', f'slots.{name}', 'External mandatory output missing from spec')

    for location, target, sources, _, _ in _dynamic_indices(spec):
        if graph is None:
            add('dynamic_index_unverified', 'cannot_certify', location,
                f'{target} is indexed by plan cells {sorted(sources)}; static references() may omit them')
        else:
            add('dynamic_index', 'warning', location,
                f'Index depends on plan cells {sorted(sources)}; graph conservativeness must be checked')

    if catalogs is None or reqs is None:
        add('instance_not_supplied', 'cannot_certify', 'development',
            'Catalog, requirement and dimension non-vacuity checks need a representative development instance')
    else:
        used_dimensions = {slot.dim for slot in spec.slots.values() if slot.dim}
        for con in spec.constraints:
            used_dimensions.update(dim for _, dim in con.get('forall', []))
        for _, expression, _, _ in _expressions(spec):
            for e in _walk(expression):
                if e[0] in ('forall', 'exists', 'sum', 'count', 'distinct') and len(e) > 2:
                    used_dimensions.add(e[2])
        oversized = False
        for dim in spec.dims:
            count = _instances_of(spec, dim, catalogs, reqs)
            if count is None or count < 0:
                add('unknown_or_invalid_dimension', 'cannot_certify', f'dims.{dim}',
                    'Dimension is undecidable, negative or not an exact non-negative integer')
            elif count > MAX_AUDIT_DIMENSION:
                oversized = True
                add('dimension_exceeds_audit_limit', 'cannot_certify', f'dims.{dim}',
                    f'{count} bindings exceed the guarded audit cap {MAX_AUDIT_DIMENSION}')
            elif count == 0 and dim in used_dimensions and dim not in allow_empty_dimensions:
                add('empty_dimension', 'cannot_certify', f'dims.{dim}',
                    'Zero bindings: forall may PASS vacuously and indexed mandatory cells disappear')

        if oversized:
            return _report(issues)  # Do not enumerate billions of bindings or mutated cells.
        excessive = _work_bound(spec, catalogs, reqs)
        if excessive:
            add('quantifier_work_limit', 'cannot_certify', excessive[0],
                f'Quantifier expansion {excessive[1]} exceeds safe audit cap {MAX_AUDIT_WORK}')
            return _report(issues)

        for cat, schema in spec.catalogs.items():
            rows = catalogs.get(cat)
            if rows is None:
                add('catalog_missing', 'cannot_certify', f'catalogs.{cat}', 'No extracted rows supplied')
                continue
            if not isinstance(rows, list):
                add('invalid_catalog', 'error', f'catalogs.{cat}', 'Expected a list of catalog rows')
                continue
            required = any(s.kind == 'ref' and s.catalog == cat for s in spec.slots.values())
            if not rows and required:
                add('empty_required_catalog', 'cannot_certify', f'catalogs.{cat}',
                    'Reference decisions cannot be grounded in an empty catalog')
            key_field = schema['key']
            keys = []
            for n, row in enumerate(rows):
                if isinstance(row, dict):
                    missing = sorted(set(schema.get('fields', ())) - set(row))
                    if missing:
                        add('catalog_fields_missing', 'cannot_certify', f'catalogs.{cat}[{n}]',
                            f'Incomplete extracted row: missing declared fields {missing}')
                if not isinstance(row, dict) or row.get(key_field) in (None, ''):
                    add('catalog_key_missing', 'error', f'catalogs.{cat}[{n}]',
                        'Catalog key is missing or empty')
                elif isinstance(row.get(key_field), (str, int, float, bool)):
                    keys.append(row[key_field])
                else:
                    add('catalog_key_invalid', 'error', f'catalogs.{cat}[{n}]',
                        'Catalog key must be hashable and stable')
            if len(set(keys)) < len(keys):
                add('catalog_duplicate_keys', 'error', f'catalogs.{cat}',
                    'Multiple rows share a key; a ref cannot resolve to exactly one row')

        for name in mandatory_requirements:
            if name in spec.requirements and reqs.get(name) is None:
                add('mandatory_requirement_unknown', 'cannot_certify', f'requirements.{name}',
                    'External requirement has no grounded runtime value')
        for con in spec.constraints:
            bindings = []
            try:
                bindings = spec.bindings(con, catalogs, reqs)
            except (TypeError, ValueError, KeyError, OverflowError):
                add('bindings_undecidable', 'cannot_certify', f'constraints.{con["id"]}',
                    'Cannot enumerate bindings safely')
            if not bindings:
                add('empty_bindings', 'cannot_certify', f'constraints.{con["id"]}',
                    'Constraint executes zero times (vacuous PASS)')
                continue
            if 'where' in con:
                values = [_safe_eval(con['where'], spec, catalogs, reqs, plan, env) for env in bindings]
                if all(v is False for v in values):
                    add('all_bindings_filtered', 'cannot_certify', f'constraints.{con["id"]}.where',
                        'Every where guard is false; this constraint never checks its consequent')
                elif all(v in (False, UNK) for v in values):
                    add('no_decidable_active_binding', 'cannot_certify', f'constraints.{con["id"]}.where',
                        'No definitely active binding is available')
            for location, expr, _, cid in _expressions(spec):
                if cid != con['id'] or not location.endswith('.check'):
                    continue
                for e in _walk(expr):
                    if e[0] == 'implies' and len(e) == 3:
                        states = [_safe_eval(e[1], spec, catalogs, reqs, plan, env) for env in bindings]
                        if all(v is False for v in states):
                            add('vacuous_implication', 'cannot_certify', location,
                                'Every observed antecedent is false; the consequent has not been exercised')

        for location, expr, _, _ in _expressions(spec):
            for e in _walk(expr):
                if e[0] in ('forall_rows', 'exists_rows') and len(e) >= 3:
                    if not catalogs.get(e[2]):
                        add('empty_row_quantifier', 'cannot_certify', location,
                            f'{e[0]} over empty catalog {e[2]} is not evidence of constraint coverage')

        if plan is not None:
            try:
                if not derived_values_match(spec, catalogs, reqs, plan):
                    add('reference_derivations_mismatch', 'cannot_certify',
                        'development.plan',
                        'Reference derived values must match exact UNKNOWN-aware DSL evaluation')
            except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                add('reference_derivations_unverifiable', 'cannot_certify',
                    'development.plan', str(exc))
            try:
                base, failed, unknown = _hard_states(spec, catalogs, reqs, plan)
            except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                add('reference_verification_error', 'error', 'development.plan', str(exc))
                base, failed, unknown = [], [], []
            if not base:
                add('no_reference_findings', 'cannot_certify', 'development.plan',
                    'Reference plan yielded no findings')
            if failed:
                add('reference_plan_fails', 'error', 'development.plan',
                    f'Independently valid reference has {len(failed)} hard FAIL findings')
            if unknown:
                add('reference_plan_unknown', 'cannot_certify', 'development.plan',
                    f'Independently valid reference has {len(unknown)} hard UNKNOWN findings')
            if base and not failed and not unknown:
                for name in mandatory_slots:
                    if name not in spec.slots:
                        continue
                    if spec.slots[name].derive is not None:
                        add('mandatory_slot_derived', 'cannot_certify', f'slots.{name}',
                            'Derived mandatory outputs need an independent derivation obligation')
                        continue
                    indices = _cell_keys(spec, catalogs, reqs, name)
                    if not indices:
                        add('mandatory_cells_absent', 'cannot_certify', f'slots.{name}',
                            'No mandatory cells instantiated for cleared-cell mutation')
                        continue
                    from .dsl import key
                    for idx in indices:
                        cell = key(name, idx)
                        if cell not in plan or plan[cell] is None:
                            add('mandatory_reference_empty', 'cannot_certify', f'plan.{cell}',
                                'Reference lacks a filled mandatory decision')
                            continue
                        candidate = dict(plan, **{cell: None})
                        try:
                            _, bad, undecided = _hard_states(spec, catalogs, reqs, candidate)
                        except (TypeError, ValueError, KeyError, IndexError, OverflowError):
                            add('mandatory_mutation_uncheckable', 'cannot_certify', f'plan.{cell}',
                                'Cleared-cell mutation cannot be evaluated')
                            continue
                        if any(cell in f.scope for f in bad):
                            continue
                        if undecided or bad:
                            add('mandatory_mutation_unlocalized', 'cannot_certify', f'plan.{cell}',
                                'Cleared-cell mutation does not yield a localized hard FAIL')
                        else:
                            add('mandatory_slot_false_pass', 'error', f'plan.{cell}',
                                'Clearing a mandatory decided cell leaves all hard findings PASS')

    witnessed_requirements = set()
    for n, case in enumerate(hard_negatives):
        location = f'hard_negatives[{n}]'
        try:
            if any((_instances_of(spec, dim, case['catalogs'], case['reqs']) or 0) > MAX_AUDIT_DIMENSION
                   for dim in spec.dims):
                add('negative_dimension_exceeds_limit', 'cannot_certify', location,
                    'Negative fixture has unbounded dimensions')
                continue
            too_large = _work_bound(spec, case['catalogs'], case['reqs'])
            if too_large:
                add('negative_work_limit', 'cannot_certify', location,
                    f'Negative fixture quantifier workload exceeds cap at {too_large[0]}')
                continue
            findings, failed, unknown = _hard_states(spec, case['catalogs'], case['reqs'], case['plan'])
        except (TypeError, ValueError, KeyError, IndexError, OverflowError) as exc:
            add('negative_uncheckable', 'cannot_certify', location, f'Invalid fixture/evaluation: {exc}')
            continue
        labels = case.get('violates_requirements', ())
        if not isinstance(labels, (list, tuple, set, frozenset)) or any(
                not isinstance(name, str) for name in labels):
            add('negative_labels_invalid', 'cannot_certify', location,
                'Targeted witness labels must be a sequence of requirement names')
            labels = ()
        if failed:
            failing_ids = {f.cid for f in failed}
            different = (case.get('reqs') != reqs or case.get('plan') != plan
                         or case.get('catalogs') != catalogs)
            for name in labels:
                dependent = hard_paths.get(name, set())
                if not (name in mandatory_requirements and different
                        and failing_ids <= dependent and failing_ids & dependent):
                    continue
                # Counterfactual isolation: only the named requirement may vary,
                # with the same catalogs and prior decided non-derived cells.
                # Restoring the original requirement must eliminate its hard FAIL.
                changed = case.get('reqs', {})
                if (not isinstance(changed, dict) or name not in reqs
                        or changed.get(name) == reqs.get(name)
                        or case.get('catalogs') != catalogs
                        or any(changed.get(k) != v for k, v in reqs.items() if k != name)
                        or any(k not in reqs for k in changed)):
                    continue
                negative_plan = case.get('plan', {})
                if not isinstance(negative_plan, dict):
                    continue
                if any(negative_plan[k] != value
                       for k, value in (plan or {}).items()
                       if k in negative_plan and
                       spec.slots[k.split('[')[0]].derive is None):
                    continue
                control_plan = dict(negative_plan)
                for cell, value in (plan or {}).items():
                    if (cell in control_plan and
                            spec.slots[cell.split('[')[0]].derive is not None):
                        control_plan[cell] = value
                try:
                    _, control_fail, control_unknown = _hard_states(
                        spec, catalogs, reqs, control_plan)
                except (TypeError, ValueError, KeyError, IndexError, OverflowError):
                    continue
                if not any(f.cid in dependent for f in control_fail + control_unknown):
                    witnessed_requirements.add(name)
            continue
        if unknown:
            add('hard_negative_unknown', 'cannot_certify', location,
                'Known-invalid example yields hard UNKNOWN but no hard FAIL')
        else:
            add('hard_negative_false_pass', 'error', location,
                'Known-invalid example has no hard FAIL (including zero findings)')

    for name in mandatory_requirements:
        if name in spec.requirements and hard_paths.get(name) and name not in witnessed_requirements:
            add('required_negative_witness_missing', 'cannot_certify', f'requirements.{name}',
                'Require an independently labelled violates_requirements negative '
                'that produces hard FAIL in its dependency path and no unrelated hard FAIL')

    if graph is not None:
        issues.extend(audit_graph(spec, graph, catalogs=catalogs, reqs=reqs).issues)
    if (catalogs is None or reqs is None or plan is None or
            mandatory_slots is None or mandatory_requirements is None):
        return _report(issues)
    try:
        evidence = _audit_evidence(plan, mandatory_slots, mandatory_requirements,
                                   hard_negatives, coverage_attested, evidence_origin,
                                   allow_empty_dimensions)
        fingerprint = _snapshot_fingerprint(spec, catalogs, reqs, graph, evidence)
    except (TypeError, ValueError, KeyError, OverflowError) as exc:
        add('audit_identity_unavailable', 'cannot_certify', 'audit.fingerprint',
            f'Cannot attest all snapshot inputs: {exc}')
        return _report(issues)
    return _report(issues, fingerprint)


def _possible_cells(spec, slot, catalogs, reqs):
    """All conservative cell instances; raise when extent cannot be certified."""
    if slot not in spec.slots:
        raise ValueError(f'unknown slot {slot!r}')
    dimension = spec.slots[slot].dim
    if dimension is not None:
        count = _instances_of(spec, dimension, catalogs, reqs)
        if count is None or count < 0 or count > MAX_AUDIT_DIMENSION:
            raise ValueError(f'unverifiable dimension {dimension!r}')
    return {key(slot, i) for i in spec.indices(slot, catalogs, reqs)}


def _augmented_reads(spec, expr, catalogs, reqs, env):
    """Conservative reads including implicit run_length and dynamic index inputs."""
    result = {cell for cell, _ in references(spec, expr, catalogs, reqs, env)}
    for term in _walk(expr):
        if term[0] == 'run_length':
            result.update(_possible_cells(spec, term[1], catalogs, reqs))
            for selector in _cell_slots(term[2]):
                result.update(_possible_cells(spec, selector, catalogs, reqs))
        elif term[0] == 'cell' and len(term) > 2 and _cell_slots(term[2]):
            result.update(_possible_cells(spec, term[1], catalogs, reqs))
            for selector in _cell_slots(term[2]):
                result.update(_possible_cells(spec, selector, catalogs, reqs))
    return result


def audit_graph(spec, graph, *, catalogs=None, reqs=None):
    """Check graph integrity and conservative coverage of plan-dependent indices.

    A dynamic slot selector can change any target index. To certify dependency
    coverage, all possible target cells must be relevant and all conservatively
    required producer -> consumer edges must be guard edges, not merely heuristics.
    """
    issues = []
    add = lambda code, level, where, why: issues.append(Issue(code, level, where, why))
    if isinstance(spec, dict):
        try:
            spec = Spec.from_dict(spec)
        except (ValueError, TypeError, KeyError) as exc:
            return _report([Issue('invalid_spec', 'error', 'spec', str(exc))])
    nodes = getattr(graph, 'nodes', {})
    edges = getattr(graph, 'edges', set())
    guards = getattr(graph, 'guard_edges', set())
    cell_node = getattr(graph, 'cell_node', {})
    order = getattr(graph, 'order', None)
    relevant = getattr(graph, 'relevant', {})
    if not isinstance(nodes, dict) or not isinstance(cell_node, dict):
        return _report([Issue('invalid_graph', 'error', 'graph', 'Missing node or cell-node mapping')])
    if not isinstance(order, list) or len(order) != len(nodes) or set(order) != set(nodes):
        add('invalid_topological_order', 'error', 'graph.order', 'Order is not a permutation of graph nodes')
    position = {nid: i for i, nid in enumerate(order or ())}
    for source, target in edges | guards:
        if source not in nodes or target not in nodes:
            add('dangling_edge', 'error', 'graph.edges', f'Unknown node on edge {source!r} -> {target!r}')
        elif (source, target) in edges and position.get(source, -1) >= position.get(target, -1):
            add('non_topological_edge', 'error', 'graph.edges', f'Execution order contradicts {source} -> {target}')
    if catalogs is None or reqs is None:
        add('graph_instance_missing', 'cannot_certify', 'graph',
            'Runtime dimension and catalog instance required to inspect dynamic references')
    else:
        sizes = [_instances_of(spec, d, catalogs, reqs) for d in spec.dims]
        if any(n is None or n < 0 or n > MAX_AUDIT_DIMENSION for n in sizes):
            add('graph_dimension_unverifiable', 'cannot_certify', 'graph',
                'Cannot safely enumerate expected cells from runtime dimensions')
        else:
            workload = _work_bound(spec, catalogs, reqs)
            if workload:
                add('graph_quantifier_limit', 'cannot_certify', workload[0],
                    'Cannot inspect dependency bindings beyond the audit work cap')
                return _report(issues)
            expected = set(spec.cells(catalogs, reqs))
            actual = set(cell_node)
            for cell in sorted(expected - actual):
                add('graph_cell_missing', 'error', f'graph.cell_node.{cell}',
                    'Required instantiated cell is absent from the graph')
            for cell in sorted(actual - expected):
                add('graph_cell_unexpected', 'error', f'graph.cell_node.{cell}',
                    'Graph maps a cell not in this specification instance')
    for cell, nid in cell_node.items():
        if nid not in nodes:
            add('graph_cell_unknown_node', 'error', f'graph.cell_node.{cell}',
                f'Cell maps to absent node {nid!r}')
    def node_ids(slot):
        return {node for cell, node in cell_node.items()
                if cell == slot or cell.startswith(slot + '[')}

    def require_guard(source, target, location, code):
        if source not in cell_node or target not in cell_node:
            add('static_reference_unmapped', 'cannot_certify', location,
                f'Static read {source} -> {target} has no complete graph mapping')
            return
        producer, consumer = cell_node[source], cell_node[target]
        if producer == consumer:
            return
        if (producer, consumer) not in guards:
            add(code, 'error', location,
                f'Mandatory guard {producer} -> {consumer} missing')
        elif ((producer, consumer) not in edges or
              position.get(producer, -1) >= position.get(consumer, -1)):
            add('static_guard_not_ordered', 'error', location,
                f'Mandatory guard {producer} -> {consumer} not enforced by execution order')

    if catalogs is not None and reqs is not None and not any(
            (n is None or n < 0 or n > MAX_AUDIT_DIMENSION)
            for n in (_instances_of(spec, d, catalogs, reqs) for d in spec.dims)):
        # Independently re-derive required static edges; do not trust graph.guard_edges.
        for name, slot in spec.slots.items():
            if slot.derive is None:
                continue
            try:
                for index in spec.indices(name, catalogs, reqs):
                    target = key(name, index)
                    env = {'i': index} if index is not None else {}
                    for source, _ in references(spec, slot.derive, catalogs, reqs, env):
                        require_guard(source, target, f'slots.{name}.derive',
                                      'static_derived_guard_missing')
            except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                add('static_derived_unverifiable', 'cannot_certify',
                    f'slots.{name}.derive', f'Cannot enumerate static dependency: {exc}')

        for con in spec.constraints:
            try:
                for env in spec.bindings(con, catalogs, reqs):
                    refs = references(spec, con['check'], catalogs, reqs, env)
                    if 'where' in con:
                        refs |= {(cell, 'guard') for cell, _ in
                                references(spec, con['where'], catalogs, reqs, env)}
                    declared = {cell for expression in con.get('uses', [])
                                for cell, _ in references(spec, expression, catalogs, reqs, env)}
                    targets = {cell for cell, role in refs if role == 'target'} - declared
                    sources = {cell for cell, role in refs
                               if role == 'guard' and
                               (cell not in targets or cell in declared)} | declared
                    for source in sources:
                        for target in targets:
                            require_guard(source, target, f'constraints.{con["id"]}',
                                          'static_constraint_guard_missing')
            except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                add('static_constraint_unverifiable', 'cannot_certify',
                    f'constraints.{con["id"]}',
                    f'Cannot enumerate static guard: {exc}')

    if catalogs is not None and reqs is not None:
        workload = _work_bound(spec, catalogs, reqs)
        if workload:
            add('graph_quantifier_limit', 'cannot_certify', workload[0],
                'Cannot exhaustively establish graph reads beyond audit work cap')
            return _report(issues)
        for location, expr, owner, cid in _expressions(spec):
            for term in _walk(expr):
                if term[0] != 'run_length':
                    continue
                try:
                    items = _possible_cells(spec, term[1], catalogs, reqs)
                    selectors = set().union(*(
                        _possible_cells(spec, name, catalogs, reqs)
                        for name in _cell_slots(term[2]))) if _cell_slots(term[2]) else set()
                    if not items:
                        add('run_length_empty_dimension', 'cannot_certify', location,
                            'Run-length expression has no possible indexed cells')
                    if owner is not None:
                        consumers = _possible_cells(spec, owner, catalogs, reqs)
                        for source in selectors:
                            for target in consumers:
                                require_guard(source, target, location,
                                              'run_length_selector_guard_missing')
                        for source in items:
                            for target in consumers:
                                require_guard(source, target, location,
                                              'static_derived_guard_missing')
                    # A plan-dependent index has no proven in-range value here.
                    if selectors:
                        add('run_length_index_unproven', 'cannot_certify', location,
                            'A selector value must be independently range-certified at runtime')
                    elif isinstance(term[2], list) and term[2][:1] == ['var']:
                        variable = term[2][1]
                        indexed_dim = spec.slots[term[1]].dim
                        proven = (owner is not None and variable == 'i'
                                  and spec.slots[owner].dim == indexed_dim)
                        if cid is not None:
                            con = next(c for c in spec.constraints if c['id'] == cid)
                            extent = _instances_of(spec, indexed_dim, catalogs, reqs)
                            proven |= any(variable == var and
                                          _instances_of(spec, dim, catalogs, reqs) <= extent
                                          for var, dim in con.get('forall', ()))
                        if not proven:
                            add('run_length_index_unproven', 'cannot_certify', location,
                                'Index variable not proven to range within the indexed slot')
                    else:
                        index_value = _safe_eval(term[2], spec, catalogs, reqs)
                        dimension = spec.slots[term[1]].dim
                        extent = _instances_of(spec, dimension, catalogs, reqs)
                        if (index_value is UNK or isinstance(index_value, bool)
                                or not isinstance(index_value, int)
                                or not 1 <= index_value <= extent):
                            add('run_length_index_unproven', 'cannot_certify', location,
                                'Run-length index is unknown, non-integral or out of range')
                except (TypeError, ValueError, KeyError, IndexError, OverflowError) as exc:
                    add('run_length_reads_unverifiable', 'cannot_certify', location, str(exc))

        # Rebuild every required (constraint, concrete binding, cell) relation.
        # An empty/stale graph.relevant cannot be accepted for selective reverify.
        for con in spec.constraints:
            try:
                for env in spec.bindings(con, catalogs, reqs):
                    required = set()
                    for expr in (con['check'], con.get('where'), *con.get('uses', ())):
                        if expr is not None:
                            required.update(_augmented_reads(spec, expr, catalogs, reqs, env))
                    for cell in sorted(required):
                        entries = relevant.get(cell, ()) if isinstance(relevant, dict) else ()
                        if not any(isinstance(pair, (tuple, list)) and len(pair) == 2
                                   and isinstance(pair[0], dict)
                                   and pair[0] == con
                                   and pair[1] == env for pair in entries):
                            add('constraint_relevance_missing', 'error',
                                f'constraints.{con["id"]}.{cell}',
                                f'Missing relevant binding {env!r} for mandatory read {cell}')
            except (TypeError, ValueError, KeyError, IndexError, OverflowError) as exc:
                add('constraint_relevance_unverifiable', 'cannot_certify',
                    f'constraints.{con["id"]}', f'Cannot enumerate required reads: {exc}')

    for location, indexed_slot, sources, owner, cid in _dynamic_indices(spec):
        targets = node_ids(indexed_slot)
        if not targets:
            add('dynamic_targets_missing', 'cannot_certify', location,
                f'No instantiated target cells for dynamic slot {indexed_slot}')
            continue
        for source_slot in sources:
            producers = node_ids(source_slot)
            if not producers:
                add('dynamic_selector_missing', 'cannot_certify', location,
                    f'No mapped producer cells for index selector {source_slot}')
                continue
            consumers = node_ids(owner) if owner is not None else targets
            for a in producers:
                for b in consumers:
                    if a != b and (a, b) not in guards:
                        add('dynamic_guard_missing', 'error', location,
                            f'No mandatory guard edge {a} -> {b} for dynamic index selector')
                    elif a != b and ((a, b) not in edges or position.get(a, -1) >= position.get(b, -1)):
                        add('dynamic_guard_not_ordered', 'error', location,
                            f'Dynamic guard {a} -> {b} is not enforced in execution order')
            if owner is not None:
                for a in targets:
                    for b in consumers:
                        if a != b and (a, b) not in guards:
                            add('dynamic_derived_dependency_missing', 'error', location,
                                f'No conservative derivation guard edge {a} -> {b}')
        if cid is not None:
            for cell in sorted(cell_node):
                if cell != indexed_slot and not cell.startswith(indexed_slot + '['):
                    continue
                if not any(c.get('id') == cid for c, _ in relevant.get(cell, ())):
                    add('dynamic_relevance_missing', 'error', location,
                        f'Constraint {cid} is not indexed as relevant to possible target {cell}')
    return _report(issues)


def recovered_is_semantically_qualified(findings, audit, *, spec=None, catalogs=None,
                                        reqs=None, plan=None, graph=None, evidence=None,
                                        policy='conservative'):
    """A4 semantic qualification only; NOT a final execution certificate.

    This checks the frozen spec/evidence/plan and independently re-verifies
    findings, but has no model-output or registry history. For an end-to-end
    certificate, use recovered_is_certified(..., runtime=tracked_run).

    evidence must contain reference_plan, mandatory_slots, mandatory_requirements,
    hard_negatives, coverage_attested, evidence_origin, allow_empty_dimensions.
    The reference plan belongs to onboarding, while plan is the current candidate.
    Findings are independently re-evaluated; a foreign or fabricated PASS cannot
    be accepted by borrowing a good development audit.
    """
    if policy != 'conservative':
        raise ValueError('Only the conservative recovery policy is supported')
    if (not isinstance(audit, AuditReport) or not audit.certifiable
            or not audit.fingerprint or spec is None or graph is None
            or catalogs is None or reqs is None or plan is None
            or not isinstance(evidence, dict) or not isinstance(findings, (list, tuple))):
        return False
    required = {'reference_plan', 'mandatory_slots', 'mandatory_requirements',
                'hard_negatives', 'coverage_attested', 'evidence_origin',
                'allow_empty_dimensions'}
    if set(evidence) != required:
        return False
    if not findings or not any(f.hard for f in findings):
        return False
    if any(f.state != 'PASS' for f in findings if f.hard):
        return False
    try:
        current_spec = Spec.from_dict(spec) if isinstance(spec, dict) else spec
        if not isinstance(current_spec, Spec):
            return False
        fingerprint = _snapshot_fingerprint(current_spec, catalogs, reqs, graph, evidence)
        if fingerprint != audit.fingerprint:
            return False
        # A perfect verifier score does not prove that deterministic artifacts
        # were recomputed after an input change. Refuse stale values even when
        # a caller presents internally consistent provenance or PASS findings.
        if not derived_values_match(current_spec, catalogs, reqs, plan):
            return False
        return list(findings) == verify(current_spec, catalogs, reqs, plan)
    except Exception:
        # Invalid/incomplete runtime inputs are not an authority to recover.
        return False


def recovered_is_certified(findings, audit, *, spec=None, catalogs=None,
                           reqs=None, plan=None, graph=None, evidence=None,
                           policy='conservative', runtime=None):
    """Final runtime certification requires an attested *current* execution.

    Standalone A4 checks use recovered_is_semantically_qualified; they cannot
    establish that a model reply obeyed its output contract. No runtime proof
    means UNKNOWN, never final certified=True.
    """
    if policy != 'conservative':
        raise ValueError('Only the conservative recovery policy is supported')
    if runtime is None or plan is None or graph is None or spec is None:
        return False
    try:
        from .integration_v2 import assert_fresh, assert_contract_valid
        if runtime.graph is not graph or runtime.plan != plan:
            return False
        current_spec = Spec.from_dict(spec) if isinstance(spec, dict) else spec
        if not isinstance(current_spec, Spec):
            return False
        assert_fresh(runtime, current_spec, plan, graph.cell_node)
        assert_contract_valid(runtime)
    except Exception:
        return False
    return recovered_is_semantically_qualified(
        findings, audit, spec=spec, catalogs=catalogs, reqs=reqs, plan=plan,
        graph=graph, evidence=evidence, policy=policy)
