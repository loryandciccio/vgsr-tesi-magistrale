"""Declarative domain specification: the only domain-specific artifact of the system.

A spec declares requirements (what to extract from the request), catalogs (the
reference data the plan must be grounded in), dimensions (e.g. days, meetings),
slots (the cells of a plan), constraints (DSL expressions) and, optionally, an
objective (``{"sense": "max"|"min", "value": expr, "label": str}``) when the task asks
for the best valid plan (most meetings, lowest cost, earliest time). Everything else
(decomposition, prompts, verification, blame, repair) is derived from it.
"""
from dataclasses import dataclass, field

from .dsl import OPS, SpecError, UNK, Ctx, ev, key, encode_unknown
from .language import arity_error

REQ_TYPES = ('number', 'text', 'enum', 'bool', 'list')
SLOT_KINDS = ('ref', 'number', 'text')


def canonical_expr(e):
    """Unambiguous shorthands rewritten to the canonical form (applied before checking).

    ``["get", ["row", cell, "field"]]`` (the field placed inside ``row``) means
    ``["get", ["row", cell], "field"]``: ``row`` takes one argument, so there is no other reading.
    """
    if not isinstance(e, list):
        return e
    e = [canonical_expr(x) for x in e]
    if (len(e) == 2 and e[0] == 'get' and isinstance(e[1], list) and len(e[1]) == 3
            and e[1][0] in ('row', 'rows') and isinstance(e[1][2], str)):
        return ['get', [e[1][0], e[1][1]], e[1][2]]
    return e


def implicit_constraints(spec):
    """Constraints every benchmark has, added by the core: a decided ref cell names a catalog key.

    Without them an invented value only makes the dependent checks UNKNOWN; with them it is a FAIL
    on the cell itself. They are marked ``implicit`` (ids start with "_").
    """
    out, ids = [], {c.get('id') for c in spec.constraints}
    for name, slot in spec.slots.items():
        if slot.kind != 'ref' or slot.derive is not None or slot.catalog is None or f'_grounded_{name}' in ids:
            continue
        cell = ['cell', name, ['var', 'i']] if slot.dim else ['cell', name]
        con = {'id': f'_grounded_{name}', 'implicit': True, 'check': ['grounded', cell],
               'label': f'{name}' + (' {i}' if slot.dim else '') + f' is a key of catalog {slot.catalog}'}
        if slot.dim:
            con['forall'] = [['i', slot.dim]]
        out.append(con)
    return out


def canonical_spec(d):
    """Copy of a spec dict with every expression in canonical form."""
    if not isinstance(d, dict):
        return d
    d = dict(d)
    if isinstance(d.get('constraints'), list):
        d['constraints'] = [{k: (canonical_expr(v) if k in ('where', 'check') else
                                 [canonical_expr(x) for x in v] if k == 'uses' and isinstance(v, list) else v)
                             for k, v in c.items()} if isinstance(c, dict) else c for c in d['constraints']]
    if isinstance(d.get('slots'), dict):
        d['slots'] = {n: ({**s, 'derive': canonical_expr(s['derive'])} if isinstance(s, dict) and 'derive' in s else s)
                      for n, s in d['slots'].items()}
    if isinstance(d.get('dims'), dict):
        d['dims'] = {k: canonical_expr(v) for k, v in d['dims'].items()}
    if isinstance(d.get('objective'), dict) and 'value' in d['objective']:
        d['objective'] = {**d['objective'], 'value': canonical_expr(d['objective']['value'])}
    return d


@dataclass
class Slot:
    name: str
    dim: str | None = None
    kind: str = 'ref'
    catalog: str | None = None
    many: bool = False          # list of catalog keys (e.g. several attractions per day)
    derive: list | None = None  # deterministic expression; no model call
    prefer: list | None = None  # e.g. ["min", "price"]: candidate order and repair fallback
    description: str = ''


@dataclass
class Spec:
    name: str
    description: str
    requirements: dict
    catalogs: dict
    dims: dict
    slots: dict
    constraints: list
    groups: dict = field(default_factory=dict)
    objective: dict | None = None

    @classmethod
    def from_dict(cls, d):
        d = canonical_spec(d)
        try:
            slots = {name: Slot(name=name, **s) for name, s in d['slots'].items()}
            spec = cls(name=d['name'], description=d['description'], requirements=d.get('requirements', {}),
                       catalogs=d.get('catalogs', {}), dims=d.get('dims', {}), slots=slots,
                       constraints=d['constraints'], groups=d.get('groups', {}),
                       objective=d.get('objective'))
        except (KeyError, TypeError) as exc:
            raise SpecError(f'malformed spec: {exc}') from exc
        errors = spec.check()
        if errors:
            raise SpecError('; '.join(errors))
        spec.constraints = list(spec.constraints) + implicit_constraints(spec)
        return spec

    # Static checks ---------------------------------------------------------
    def check(self):
        errors = []
        for name, r in self.requirements.items():
            if r.get('type') not in REQ_TYPES:
                errors.append(f'requirement {name}: type must be one of {REQ_TYPES}')
            if r.get('source', 'query') not in ('query', 'context'):
                errors.append(f'requirement {name}: source must be query or context')
        for name, c in self.catalogs.items():
            if c.get('key') not in c.get('fields', []):
                errors.append(f'catalog {name}: key {c.get("key")!r} must be one of its fields {c.get("fields")}, and '
                              f'for rows identified by several values add a field (e.g. "id") that the extraction '
                              f'rules fill with a template such as "{{a}}|{{b}}"')
            if c.get('partition') is not None and c['partition'] not in c.get('fields', []):
                errors.append(f'catalog {name}: partition must be one of its fields')
            for f, policy in (c.get('null_means') or {}).items():
                if f not in c.get('fields', []) or policy not in ('null', 'zero'):
                    errors.append(f'catalog {name}: null_means maps a field to "null" or "zero"')
        for name, s in self.slots.items():
            if s.kind not in SLOT_KINDS:
                errors.append(f'slot {name}: kind must be one of {SLOT_KINDS}')
            if s.dim is not None and s.dim not in self.dims:
                errors.append(f'slot {name}: unknown dimension {s.dim!r}')
            if s.kind == 'ref' and s.derive is None and s.catalog not in self.catalogs:
                errors.append(f'slot {name}: ref slot needs a known catalog')
            if s.prefer is not None and (s.catalog is None or s.prefer[1] not in self.catalogs[s.catalog]['fields']):
                errors.append(f'slot {name}: prefer field unknown')
        grouped = [s for members in self.groups.values() for s in members]
        if len(grouped) != len(set(grouped)) or not set(grouped) <= self.slots.keys():
            errors.append('groups: each slot at most once, only known slots')
        for gname, members in self.groups.items():
            dims = {self.slots[s].dim for s in members if s in self.slots}
            derived = {self.slots[s].derive is not None for s in members if s in self.slots}
            if len(dims) > 1 or len(derived) > 1:
                errors.append(f'group {gname}: members must share dimension and be all derived or all decided')
        ids = [c.get('id') for c in self.constraints]
        if len(ids) != len(set(ids)) or None in ids:
            errors.append('constraints need unique ids')
        for c in self.constraints:
            for var, dim in c.get('forall', []):
                if dim not in self.dims:
                    errors.append(f'constraint {c.get("id")}: unknown dimension {dim!r}')
            bound = {v for v, _ in c.get('forall', [])}
            for part in ('where', 'check'):
                if part in c:
                    errors.extend(f'constraint {c.get("id")}.{part}: {e}' for e in self._check_expr(c[part], bound))
            for n, expr in enumerate(c.get('uses', [])):  # declared informational inputs (guards)
                errors.extend(f'constraint {c.get("id")}.uses[{n}]: {e}' for e in self._check_expr(expr, bound))
            if 'check' not in c:
                errors.append(f'constraint {c.get("id")}: missing check')
        for name, s in self.slots.items():
            if s.derive is not None:
                bound = {'i'} if s.dim else set()
                errors.extend(f'slot {name}.derive: {e}' for e in self._check_expr(s.derive, bound))
        for dim, expr in self.dims.items():
            errors.extend(f'dim {dim}: {e}' for e in self._check_expr(expr, set()))
        if self.objective is not None:
            o = self.objective
            if not isinstance(o, dict) or o.get('sense') not in ('max', 'min') or 'value' not in o:
                errors.append('objective: needs sense max|min and a value expression')
            else:
                errors.extend(f'objective.value: {e}' for e in self._check_expr(o['value'], set()))
        return errors

    def _check_expr(self, e, bound):
        errors = []

        def walk(x, bound):
            if x is None or isinstance(x, (bool, int, float)):
                return
            if isinstance(x, str) and not x.replace('_', '').isalnum():
                errors.append(f'text {x!r} is not an expression: every expression is a JSON array '
                              f'[operator, arguments...], e.g. ["le", ["sum", "j", "d", ["cell", "s", ["var", "j"]]], '
                              f'["req", "budget"]]; never infix or function-call text')
                return
            if isinstance(x, str):
                errors.append(f'bare name {x!r} where an expression is expected: a cell is ["cell", slot, index], '
                              f'a requirement ["req", name], a string literal ["const", "text"]')
                return
            if not isinstance(x, list) or not x or not isinstance(x[0], str):
                errors.append(f'malformed {x!r}: an expression is a JSON array [operator, arguments...], '
                              f'strings are ["const", "text"], e.g. ["eq", ["req", "n"], 3]')
                return
            op, *a = x
            if op not in OPS:
                errors.append(f'unknown operator {op!r}; operators: {sorted(OPS)}')
                return
            shape = arity_error(op, a)
            if shape:
                errors.append(shape)
                return
            if op == 'const':
                return
            if op in ('req', 'given'):
                if a[0] not in self.requirements:
                    errors.append(f'unknown requirement {a[0]!r}')
                return
            if op == 'var':
                if a[0] not in bound:
                    errors.append(f'unbound variable {a[0]!r}')
                return
            if op in ('size',):
                if a[0] not in self.dims:
                    errors.append(f'unknown dimension {a[0]!r}')
                return
            if op == 'is_first':
                return
            if op == 'is_last':
                if a[1] not in self.dims:
                    errors.append(f'unknown dimension {a[1]!r}')
                return
            if op == 'cell':
                if a[0] not in self.slots and a[0] in self.catalogs:
                    errors.append(f'{a[0]!r} is a catalog, not a slot: inside exists_rows/forall_rows read the row '
                                  f'with ["get", ["var", v], field]')
                elif a[0] not in self.slots:
                    errors.append(f'unknown slot {a[0]!r} (slots: {sorted(self.slots)})')
                elif (len(a) > 1) != (self.slots[a[0]].dim is not None):
                    errors.append(f'slot {a[0]!r}: index required iff the slot has a dimension')
                for y in a[1:]:
                    walk(y, bound)
                return
            if op in ('get', 'sum_field'):
                walk(a[0], bound)
                return
            if op == 'grounded':
                walk(a[0], bound)
                if isinstance(a[0], list) and a[0][:1] == ['cell'] and a[0][1] in self.slots:
                    catalog = self.slots[a[0][1]].catalog
                    if catalog not in self.catalogs:
                        errors.append(f'grounded needs a slot with a catalog, got {a[0][1]!r}')
                    fields = self.catalogs.get(catalog, {}).get('fields', [])
                    for f in a[1:]:
                        if not (isinstance(f, list) and len(f) == 2) or f[0] not in fields:
                            errors.append(f'grounded filter {f!r}: unknown field of {catalog!r}')
                        else:
                            walk(f[1], bound)
                return
            if op in ('forall', 'exists', 'sum', 'count', 'distinct'):
                var, dim, *rest = a
                if dim not in self.dims and dim in self.catalogs:
                    errors.append(f'{dim!r} is a catalog, not a dimension: {op} ranges over the indices of a dimension, while '
                                  f'catalog rows are ranged over with exists_rows or forall_rows')
                elif dim not in self.dims:
                    errors.append(f'unknown dimension {dim!r} (dimensions: {sorted(self.dims)})')
                for y in rest:
                    walk(y, bound | {var})
                return
            if op in ('forall_rows', 'exists_rows'):
                var, catalog, expr = a
                if catalog not in self.catalogs:
                    errors.append(f'unknown catalog {catalog!r}')
                walk(expr, bound | {var})
                return
            if op == 'run_length':
                if a[0] not in self.slots or self.slots[a[0]].dim is None:
                    errors.append(f'run_length needs an indexed slot, got {a[0]!r}')
                walk(a[1], bound)
                return
            for y in a:
                walk(y, bound)

        walk(e, bound)
        return errors

    # Instantiation ---------------------------------------------------------
    def query_requirements(self):
        return {n: r for n, r in self.requirements.items() if r.get('source', 'query') == 'query'}

    def ctx(self, catalogs, reqs, plan):
        return Ctx(self, catalogs, reqs, plan)

    def indices(self, slot, catalogs, reqs):
        s = self.slots[slot]
        if s.dim is None:
            return [None]
        return list(range(1, self.ctx(catalogs, reqs, {}).size(s.dim) + 1))

    def cells(self, catalogs, reqs):
        return [key(s, i) for s in self.slots for i in self.indices(s, catalogs, reqs)]

    def bindings(self, constraint, catalogs, reqs):
        envs = [{}]
        c = self.ctx(catalogs, reqs, {})
        for var, dim in constraint.get('forall', []):
            envs = [{**e, var: i} for e in envs for i in range(1, c.size(dim) + 1)]
        return envs

    def group_of(self, slot):
        for g, members in self.groups.items():
            if slot in members:
                return g
        return slot


def references(spec, expr, catalogs, reqs, env, role='target'):
    """Concrete cell references of an expression with their role.

    ``guard`` cells condition or filter the check (antecedents, where-clauses,
    grounding filters, derivation inputs); ``target`` cells are being checked.
    The decomposition draws guard -> target edges.
    """
    out = set()
    c = spec.ctx(catalogs, reqs, {})
    # A catalog-driven quantifier can multiply nested bindings. Refuse an
    # unbounded decomposition rather than silently sampling some of its reads.
    max_reference_work = 20000
    visited = 0

    def walk(x, env, role):
        nonlocal visited
        if not isinstance(x, list) or not x:
            return
        visited += 1
        if visited > max_reference_work:
            raise SpecError('reference expansion exceeds bounded work limit')
        op, *a = x
        if op in ('const', 'req', 'given', 'var', 'size', 'is_first', 'is_last'):
            return
        if op == 'cell':
            # The selector expression is itself an observed dependency. If its
            # value is not statically known, every possible indexed cell is a
            # conservative input: silently omitting the edge permits stale derives.
            if len(a) > 1:
                walk(a[1], env, 'guard')
            try:
                i = None if len(a) == 1 else ev(a[1], c, env)
            except (TypeError, ValueError, KeyError, IndexError, OverflowError,
                    ZeroDivisionError):
                # The runtime selector may depend on missing or malformed
                # values. It must never imply an empty dependency set.
                i = UNK
            s = spec.slots[a[0]]
            if s.dim is None:
                out.add((key(a[0], None), role))
            elif isinstance(i, int) and not isinstance(i, bool):
                # A provably out-of-range integer never reads a cell in the
                # DSL evaluator. In particular state[i-1] at i=1 must not
                # create artificial future dependencies/cycles.
                if 1 <= i <= c.size(s.dim):
                    out.add((key(a[0], i), role))
            else:
                # UNKNOWN or an unprovable selector may select any cell.
                # Never silently omit reads whose selector is unavailable.
                out.update((key(a[0], j), role) for j in range(1, c.size(s.dim) + 1))
            return
        if op == 'implies':
            walk(a[0], env, 'guard')
            walk(a[1], env, role)
            return
        if op == 'if':
            walk(a[0], env, 'guard')
            walk(a[1], env, role)
            walk(a[2], env, role)
            return
        if op == 'grounded':
            walk(a[0], env, role)
            for _, f in a[1:]:
                walk(f, env, 'guard')
            return
        if op in ('get', 'sum_field'):
            walk(a[0], env, role)
            return
        if op in ('forall', 'exists', 'sum', 'count', 'distinct'):
            var, dim, *rest = a
            for i in range(1, c.size(dim) + 1):
                for y in rest:
                    walk(y, {**env, var: i}, role)
            return
        if op in ('forall_rows', 'exists_rows'):
            var, catalog, expr = a
            # The DSL evaluates every row (including when a truth value was
            # already found). Sampling the first row omits real dependencies,
            # allowing stale deterministic outputs to appear fresh.
            for row in catalogs.get(catalog, []):
                if not isinstance(row, dict):
                    raise SpecError(f'catalog {catalog!r} contains a non-row value')
                walk(expr, {**env, var: row}, role)
            return
        if op == 'run_length':
            # Run length may read the whole contiguous neighborhood of a
            # plan-dependent index. Account for both the index and every
            # possible element of the indexed sequence.
            walk(a[1], env, 'guard')
            s = spec.slots[a[0]]
            for i in range(1, c.size(s.dim) + 1):
                out.add((key(a[0], i), role))
            return
        for y in a:
            walk(y, env, role)

    walk(expr, env, role)
    return out


def derived_values_match(spec, catalogs, reqs, plan, required=None):
    """Check recorded deterministic outputs against a fresh DSL evaluation.

    Provenance alone proves that *recorded* inputs are version-consistent; it
    cannot prove a producer supplied the correct derived value. This independent
    check closes that gap at publication, acceptance and recovery certification.
    Missing derived cells and mismatched values fail closed. UNKNOWN must
    have a distinct canonical representation; NULL is a legitimate known value.
    The legacy None collapse cannot be borrowed as a certificate.
    """
    from .provenance_v2 import fingerprint

    selected = None if required is None else set(required)
    context = spec.ctx(catalogs, reqs, plan)
    for name, slot in spec.slots.items():
        if slot.derive is None:
            continue
        for index in spec.indices(name, catalogs, reqs):
            identity = key(name, index)
            if selected is not None and identity not in selected:
                continue
            if identity not in plan:
                return False
            env = {'i': index} if index is not None else {}
            value = ev(slot.derive, context, env)
            expected = encode_unknown(value)
            if fingerprint(expected) != fingerprint(plan[identity]):
                return False
    return True
