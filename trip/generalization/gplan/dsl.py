"""Domain-agnostic constraint language: three-valued (Kleene) evaluation with read tracking.

A plan is a mapping ``cell key -> value``. A key that is absent means *undecided*
(UNK); a present ``None`` means *decided empty*. Every evaluation records the cells
it read: that set is the scope of a finding, which is what makes blame and repair
generic. Expressions are JSON lists ``[op, *args]``; strings must be wrapped in
``["const", ...]`` so a spec can never silently mean something else.
"""


class _Unknown:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self):
        return 'UNK'

    def __bool__(self):
        raise TypeError('UNK has no truth value; use Kleene operators')


UNK = _Unknown()

# JSON-safe internal marker, never a legitimate scalar slot value.  Only
# tracked deterministic outputs use this wire representation; legacy plans
# retain their original None materialization.
UNKNOWN_VALUE = {'__gplan_internal_derived_unknown_v1__': True}


def contains_unknown(value):
    if value is UNK or value == UNKNOWN_VALUE:
        return True
    if isinstance(value, (list, tuple)):
        return any(contains_unknown(v) for v in value)
    if isinstance(value, dict):
        return any(contains_unknown(v) for v in value.values())
    return False


def encode_unknown(value):
    if value is UNK:
        return dict(UNKNOWN_VALUE)
    if isinstance(value, list):
        return [encode_unknown(v) for v in value]
    if isinstance(value, tuple):
        return [encode_unknown(v) for v in value]
    if isinstance(value, dict):
        return {k: encode_unknown(v) for k, v in value.items()}
    return value


def decode_unknown(value):
    if isinstance(value, dict):
        if value == UNKNOWN_VALUE:
            return UNK
        return {k: decode_unknown(v) for k, v in value.items()}
    if isinstance(value, list):
        return [decode_unknown(v) for v in value]
    return value


class SpecError(ValueError):
    pass


def key(slot, index=None):
    return slot if index is None else f'{slot}[{index}]'


def normalize(value):
    if isinstance(value, str):
        value = value.strip()
        return None if value in ('', '-') else value
    if isinstance(value, list):
        items = [v for v in (normalize(x) for x in value) if v is not None]
        return items or None
    return value


class Ctx:
    """Evaluation context. ``reads`` collects every cell key touched."""

    def __init__(self, spec, catalogs, reqs, plan):
        self.spec, self.catalogs, self.reqs, self.plan = spec, catalogs, reqs, plan
        self.reads = set()
        self.narrow = None  # set by operators that can pinpoint the faulty cells

    def size(self, dim):
        n = ev(self.spec.dims[dim], self, {})
        if n is UNK or n is None:
            return 0
        return int(n)

    def cell(self, slot, index):
        k = key(slot, index)
        self.reads.add(k)
        if k not in self.plan:
            return UNK
        value = decode_unknown(self.plan[k])
        if self.spec.slots[slot].many and isinstance(value, str):
            value = value.split(';')  # list slots may arrive as "a; b; c"
        return normalize(value)

    def lookup(self, catalog, value):
        spec = self.spec.catalogs[catalog]
        return [r for r in self.catalogs.get(catalog, []) if r.get(spec['key']) == value]


def _all_known(*values):
    return all(not contains_unknown(v) for v in values)


def _kleene_and(values):
    values = list(values)
    if any(v is False for v in values):
        return False
    return True if all(v is True for v in values) else UNK


def _kleene_or(values):
    values = list(values)
    if any(v is True for v in values):
        return True
    return False if all(v is False for v in values) else UNK


def _cmp(fn):
    def op(c, env, a, b):
        x, y = ev(a, c, env), ev(b, c, env)
        if not _all_known(x, y) or x is None or y is None:
            return UNK
        try:
            return fn(x, y)
        except TypeError:
            return UNK
    return op


def _arith(fn):
    def op(c, env, *args):
        values = [ev(a, c, env) for a in args]
        if not _all_known(*values) or any(v is None for v in values):
            return UNK
        out = values[0]
        for v in values[1:]:
            out = fn(out, v)
        return out
    return op


def _cell(c, env, slot, index=None):
    if slot not in c.spec.slots:
        raise SpecError(f'unknown slot {slot!r}')
    i = None if index is None else ev(index, c, env)
    if contains_unknown(i):
        return UNK
    dim = c.spec.slots[slot].dim
    if dim is not None and (type(i) is not int or not 1 <= i <= c.size(dim)):
        return UNK  # invalid selector is unknown, not a known-null cell
    return c.cell(slot, i)


def _slot_of(cell_expr):
    if not (isinstance(cell_expr, list) and cell_expr and cell_expr[0] == 'cell'):
        raise SpecError('row/rows/grounded need a ["cell", ...] argument')
    return cell_expr[1]


def _row(c, env, cell_expr):
    slot = c.spec.slots[_slot_of(cell_expr)]
    v = ev(cell_expr, c, env)
    if contains_unknown(v) or v is None:
        return UNK if contains_unknown(v) else None
    if isinstance(v, list):
        raise SpecError(f'slot {slot.name!r} holds a list; use "rows"')
    rows = c.lookup(slot.catalog, v)
    return rows[0] if len(rows) == 1 else UNK


def _rows(c, env, cell_expr):
    slot = c.spec.slots[_slot_of(cell_expr)]
    v = ev(cell_expr, c, env)
    if contains_unknown(v) or v is None:
        return UNK if contains_unknown(v) else None
    out = []
    for item in (v if isinstance(v, list) else [v]):
        rows = c.lookup(slot.catalog, item)
        if len(rows) != 1:
            return UNK
        out.append(rows[0])
    return out


def _get(c, env, row_expr, field):
    r = ev(row_expr, c, env)
    if contains_unknown(r) or r is None:
        return UNK if contains_unknown(r) else None
    if isinstance(r, list):
        return [row[field] if isinstance(row, dict) and field in row else UNK
                for row in r]
    return r[field] if isinstance(r, dict) and field in r else UNK


def _sum_field(c, env, rows_expr, field):
    """Sum of a field over a list of rows (for list slots)."""
    rows = ev(rows_expr, c, env)
    if contains_unknown(rows):
        return UNK
    if rows is None:
        return 0
    if any(not isinstance(r, dict) or field not in r for r in rows):
        return UNK
    return sum(r[field] or 0 for r in rows)


def _default(c, env, expr, value):
    v = ev(expr, c, env)
    return ev(value, c, env) if v is None else v


def _filled(c, env, expr):
    v = ev(expr, c, env)
    if contains_unknown(v):
        return UNK
    return v is not None


def _size_of(c, env, expr):
    v = ev(expr, c, env)
    if contains_unknown(v):
        return UNK
    if v is None:
        return 0
    return len(v) if isinstance(v, list) else 1


def _grounded(c, env, cell_expr, *filters):
    """Every value of the cell names exactly one catalog row satisfying the filters.

    If the catalog declares ``partition: field`` and a filter asks for a partition
    value the catalog does not cover at all, the answer is UNKNOWN, not FAIL.
    """
    slot = c.spec.slots[_slot_of(cell_expr)]
    v = ev(cell_expr, c, env)
    if contains_unknown(v):
        return UNK
    if v is None:
        return True  # emptiness is a separate requirement ("filled")
    wanted = []
    for field, expr in filters:
        fv = ev(expr, c, env)
        if fv is UNK or fv is None:
            return UNK
        wanted.append((field, fv))
    partition = c.spec.catalogs[slot.catalog].get('partition')
    for f, fv in wanted:  # open world outside the covered partitions (e.g. a city with no table)
        if f == partition and not any(r.get(f) == fv for r in c.catalogs.get(slot.catalog, [])):
            return UNK
    results = []
    for item in (v if isinstance(v, list) else [v]):
        rows = c.lookup(slot.catalog, item)
        results.append(len(rows) == 1 and all(rows[0].get(f) == fv for f, fv in wanted))
    return all(results)


def _bindings(c, var, dim):
    return [(var, i) for i in range(1, c.size(dim) + 1)]


def _quant(reducer):
    def op(c, env, var, dim, expr):
        return reducer(ev(expr, c, {**env, var: i}) for _, i in _bindings(c, var, dim))
    return op


def _sum(c, env, var, dim, expr):
    values = [ev(expr, c, {**env, var: i}) for _, i in _bindings(c, var, dim)]
    if not _all_known(*values):
        return UNK
    return sum(v or 0 for v in values)


def _count(c, env, var, dim, expr):
    values = [ev(expr, c, {**env, var: i}) for _, i in _bindings(c, var, dim)]
    if not _all_known(*values):
        return UNK
    return sum(v is True for v in values)


def _forall_rows(c, env, var, catalog, expr):
    return _kleene_and(ev(expr, c, {**env, var: r}) for r in c.catalogs.get(catalog, []))


def _exists_rows(c, env, var, catalog, expr):
    """Some row of the catalog satisfies the expression (e.g. a direct connection between two steps)."""
    return _kleene_or(ev(expr, c, {**env, var: r}) for r in c.catalogs.get(catalog, []))


def _distinct(c, env, var, dim, *exprs):
    """No repeated value among the expressions over the dimension (lists are flattened).

    On failure the finding is narrowed to the cells holding the duplicates.
    """
    seen, unknown, dup_reads = {}, False, set()
    for _, i in _bindings(c, var, dim):
        for e in exprs:
            saved, c.reads = c.reads, set()
            v = ev(e, c, {**env, var: i})
            reads, c.reads = c.reads, saved | c.reads  # cells of this element only
            if contains_unknown(v):
                unknown = True
                continue
            for item in (v if isinstance(v, list) else [v] if v is not None else []):
                if item in seen:
                    dup_reads |= seen[item] | reads
                else:
                    seen[item] = reads
    if dup_reads:
        c.narrow = dup_reads
        return False
    return UNK if unknown else True


def _run_length(c, env, slot, index):
    """Length of the run of equal, non-empty values of ``slot`` containing ``index``."""
    i = ev(index, c, env)
    if contains_unknown(i) or type(i) is not int:
        return UNK
    dim = c.spec.slots[slot].dim
    n = c.size(dim)
    if not 1 <= i <= n:
        return UNK
    v = c.cell(slot, i)
    if contains_unknown(v):
        return UNK
    if v is None:
        return 0
    length = 1
    for step in (-1, 1):
        j = i + step
        while 1 <= j <= n:
            w = c.cell(slot, j)
            if contains_unknown(w):
                return UNK
            if w != v:
                break
            length += 1
            j += step
    return length


def _implies(c, env, a, b):
    x = ev(a, c, env)
    if x is False:
        return True  # consequent not read: a vacuous PASS does not widen the scope
    y = ev(b, c, env)
    if x is True:
        return y
    return True if y is True else UNK


def _not(c, env, a):
    x = ev(a, c, env)
    return UNK if contains_unknown(x) else (not x)


def _if(c, env, cond, then, other):
    x = ev(cond, c, env)
    if contains_unknown(x):
        return UNK
    return ev(then if x else other, c, env)


def _in(c, env, x, *options):
    v = ev(x, c, env)
    values = [ev(o, c, env) for o in options]
    if contains_unknown(v) or v is None or contains_unknown(values):
        return UNK
    return v in values


def _known(c, env, expr):
    return not contains_unknown(ev(expr, c, env))


def _known_or(c, env, expr, value):
    """Lower-bound helper: an unresolvable term counts as ``value`` (e.g. 0 for costs)."""
    v = ev(expr, c, env)
    return ev(value, c, env) if contains_unknown(v) or v is None else v


def _ceil_div(c, env, a, b):
    x, y = ev(a, c, env), ev(b, c, env)
    if not _all_known(x, y) or x is None or not y:
        return UNK
    return -(-x // y)


def _nth(c, env, seq, index):
    xs, i = ev(seq, c, env), ev(index, c, env)
    if (not _all_known(xs, i) or xs is None or not isinstance(xs, list)
            or type(i) is not int or not 1 <= i <= len(xs)):
        return UNK
    return xs[i - 1]


def _as_set(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _setop(fn):
    def op(c, env, *args):
        values = [ev(a, c, env) for a in args]
        if not _all_known(*values):
            return UNK
        return fn(*[_as_set(v) for v in values])
    return op


def _concat(c, env, *args):
    values = [ev(a, c, env) for a in args]
    if not _all_known(*values):
        return UNK
    return ''.join('' if v is None else str(v) for v in values)


OPS = {
    # sets of facts (action/state planning): lists treated as sets, empty/None = []
    'union': _setop(lambda *xs: sorted(set().union(*map(set, xs)))),
    'minus': _setop(lambda a, *bs: sorted(set(a) - set().union(*map(set, bs)))),
    'subset': _setop(lambda a, b: set(a) <= set(b)),
    'disjoint': _setop(lambda a, b: not set(a) & set(b)),
    'concat': _concat,
    'known': _known, 'known_or': _known_or, 'unknown': lambda c, env: UNK,
    'ceil_div': _ceil_div, 'nth': _nth,
    'const': lambda c, env, v: v,
    'req': lambda c, env, name: c.reqs[name] if name in c.reqs else UNK,
    'given': lambda c, env, name: c.reqs.get(name) is not None,
    'var': lambda c, env, name: env[name],
    'size': lambda c, env, dim: c.size(dim),
    'is_first': lambda c, env, var: env[var] == 1,
    'is_last': lambda c, env, var, dim: env[var] == c.size(dim),
    'cell': _cell, 'row': _row, 'rows': _rows, 'get': _get, 'sum_field': _sum_field,
    'default': _default, 'filled': _filled, 'size_of': _size_of, 'grounded': _grounded,
    'add': _arith(lambda x, y: x + y), 'sub': _arith(lambda x, y: x - y),
    'mul': _arith(lambda x, y: x * y),
    'eq': _cmp(lambda x, y: x == y), 'neq': _cmp(lambda x, y: x != y),
    'lt': _cmp(lambda x, y: x < y), 'le': _cmp(lambda x, y: x <= y),
    'gt': _cmp(lambda x, y: x > y), 'ge': _cmp(lambda x, y: x >= y),
    'and': lambda c, env, *a: _kleene_and(ev(x, c, env) for x in a),
    'or': lambda c, env, *a: _kleene_or(ev(x, c, env) for x in a),
    'not': _not, 'implies': _implies, 'if': _if, 'in': _in,
    'forall': _quant(_kleene_and), 'exists': _quant(_kleene_or),
    'sum': _sum, 'count': _count, 'forall_rows': _forall_rows, 'exists_rows': _exists_rows,
    'distinct': _distinct, 'run_length': _run_length,
}


def ev(e, c, env):
    if e is None or isinstance(e, (bool, int, float)):
        return e
    if not isinstance(e, list) or not e or not isinstance(e[0], str):
        raise SpecError(f'malformed expression {e!r} (strings need ["const", ...])')
    op = OPS.get(e[0])
    if op is None:
        raise SpecError(f'unknown operator {e[0]!r}')
    return op(c, env, *e[1:])
