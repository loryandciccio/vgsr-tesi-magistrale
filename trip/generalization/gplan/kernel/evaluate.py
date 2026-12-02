"""Kernel evaluator: the constraint language with typed values and full read tracking.

Independent of ``gplan.dsl`` on purpose: the kernel is the trusted base and must
not share code with the components it checks. It reads a ``Spec`` only as data.

Differences from the legacy evaluator, all deliberate:

* catalog fields that are ``None`` are ``Unknown('null_field')`` unless the
  catalog declares ``null_means: {field: "zero" | "null"}`` (I2);
* logical positions (``not``, ``and``, ``or``, ``implies``, ``if``, where-clauses)
  accept only booleans; anything else is ``Unknown('non_boolean')``;
* a requirement whose extraction failed is ``Unknown('extraction_failed')`` for
  ``req``, ``given`` and every dimension it sizes (I5);
* a dimension whose size is not a known non-negative integer is ``Unknown``,
  never 0, so quantifiers over it cannot be vacuously true (I4);
* derived cells are recomputed from their expression; the stored value is never
  read (claim e, freshness, is checked separately);
* type errors are ``Unknown('type_error')``, never an exception;
* a bool is never a number: equality, membership, sets, ``distinct``, catalog
  lookups and ``run_length`` compare typed keys (``_key``), so ``True`` never
  equals ``1``; an operation that mixes bools and numbers is
  ``Unknown('type_error')``; ordered comparisons need two numbers or two
  strings (A5 P0-5, A5-KR-03);
* a non-finite float (NaN, infinity, which JSON replies may carry) anywhere in
  the value of an expression, nested ones included, is ``Unknown('non_finite')``;
  the check sits at the single exit of ``Evaluator.ev`` (A5 P0-4, A5-KR-02).
"""
import math
from fractions import Fraction

from .values import (NULL, Unknown, Reads, ReqRecord, EXTRACTION_FAILED, first_unknown,
                     is_bool, is_unknown, typed_key as _key, is_number as _is_number, exact, plain)


class KernelSpecError(ValueError):
    pass


def cell_key(slot, index=None):
    return slot if index is None else f'{slot}[{index}]'


def _non_finite(value):
    return isinstance(value, float) and not math.isfinite(value)


def _count(v):
    """An integral number as an int (3, 3.0 and Fraction(3, 1) alike), anything else unchanged.

    Used for every count and index path: dimension sizes, ``cell``/``nth``/``run_length``
    indices (confirmation A5-C-08). A bool is never a count.
    """
    if isinstance(v, bool):
        return v
    if isinstance(v, float) and math.isfinite(v) and v.is_integer():
        return int(v)
    if isinstance(v, Fraction) and v.denominator == 1:
        return int(v)
    return v


def _normalize(value):
    if value is None:
        return NULL
    if _non_finite(value):
        return Unknown('non_finite')
    if isinstance(value, str):
        value = value.strip()
        return NULL if value in ('', '-') else value
    if isinstance(value, list):
        items = [v for v in (_normalize(x) for x in value) if v is not NULL]
        return items or NULL
    return value


_INTERNAL_UNKNOWN = '__gplan_internal_derived_unknown_v1__'


def _decode_stored(value):
    """Stored plan value -> kernel value. The legacy UNKNOWN marker stays Unknown."""
    if isinstance(value, dict) and value.get(_INTERNAL_UNKNOWN) is True and len(value) == 1:
        return Unknown('stored_unknown')
    if isinstance(value, list):
        return [_decode_stored(v) for v in value]
    return value


class _Tracker:
    __slots__ = ('cells', 'derived_inputs', 'requirements', 'rows', 'dims')

    def __init__(self):
        self.cells, self.derived_inputs = set(), set()
        self.requirements, self.rows, self.dims = set(), set(), set()

    def merge(self, other, *, as_derived=False):
        if as_derived:
            self.derived_inputs |= other.cells | other.derived_inputs
        else:
            self.cells |= other.cells
            self.derived_inputs |= other.derived_inputs
        self.requirements |= other.requirements
        self.rows |= other.rows
        self.dims |= other.dims

    def freeze(self):
        return Reads(frozenset(self.cells), frozenset(self.derived_inputs),
                     frozenset(self.requirements), frozenset(self.rows), frozenset(self.dims))


class Evaluator:
    """One evaluator per (spec, catalogs, requirements, plan) bundle. Pure w.r.t. its inputs."""

    MAX_STEPS = 2_000_000

    def __init__(self, spec, catalogs, requirements, plan):
        self.spec = spec
        self.catalogs = catalogs
        self.requirements = requirements  # name -> ReqRecord
        self.plan = plan
        self._dim_cache = {}       # dim -> (value, tracker)
        self._derived_cache = {}   # key -> (value, tracker)
        self._rendered = {}        # key -> derived text before normalization (export layout)
        self._in_progress = set()
        self._stack = [_Tracker()]
        self._steps = 0

    # tracking -------------------------------------------------------------
    @property
    def _t(self):
        return self._stack[-1]

    def _push(self):
        self._stack.append(_Tracker())

    def _pop(self):
        return self._stack.pop()

    def evaluate(self, expr, env=None):
        """Value of ``expr`` and everything it read."""
        self._push()
        try:
            value = self.ev(expr, dict(env or {}))
        finally:
            reads = self._pop()
        self._t.merge(reads)
        return value, reads.freeze()

    # inputs ---------------------------------------------------------------
    def requirement(self, name):
        self._t.requirements.add(name)
        rec = self.requirements.get(name)
        if rec is None:
            return Unknown('requirement_missing')
        if not isinstance(rec, ReqRecord):
            raise KernelSpecError(f'requirement {name!r} is not a ReqRecord')
        if rec.status == EXTRACTION_FAILED:
            return Unknown('extraction_failed')
        return _normalize(rec.value)

    def size(self, dim):
        if dim not in self.spec.dims:
            raise KernelSpecError(f'unknown dimension {dim!r}')
        self._t.dims.add(dim)
        if dim not in self._dim_cache:
            if ('dim', dim) in self._in_progress:
                return Unknown('dimension_cycle')
            self._in_progress.add(('dim', dim))
            self._push()
            try:
                v = self.ev(self.spec.dims[dim], {})
            finally:
                tracker = self._pop()
                self._in_progress.discard(('dim', dim))
            if v is NULL:
                v = 0  # a requirement the user did not state sizes nothing
            else:
                v = _count(v)
            if isinstance(v, Unknown):
                pass
            elif type(v) is not int or v < 0:
                v = Unknown('dimension_not_a_count')
            self._dim_cache[dim] = (v, tracker)
        value, tracker = self._dim_cache[dim]
        self._t.merge(tracker)
        return value

    def cell(self, slot_name, index):
        slot = self.spec.slots[slot_name]
        if slot.dim is not None:
            n = self.size(slot.dim)
            if isinstance(n, Unknown):
                return n
            index = _count(index)
            if type(index) is not int or not 1 <= index <= n:
                return Unknown('index_out_of_range')
        k = cell_key(slot_name, index)
        self._t.cells.add(k)
        if slot.derive is not None:
            return self._derived(slot, k, index)
        if k not in self.plan:
            return Unknown('missing_cell')
        value = _decode_stored(self.plan[k])
        if slot.many and isinstance(value, str):
            value = value.split(';')
        return _normalize(value)

    def _derived(self, slot, k, index):
        if k not in self._derived_cache:
            if k in self._in_progress:
                return Unknown('derive_cycle')
            self._in_progress.add(k)
            self._push()
            try:
                v = self.ev(slot.derive, {'i': index} if slot.dim else {})
            finally:
                tracker = self._pop()
                self._in_progress.discard(k)
            if not isinstance(v, Unknown):
                if isinstance(v, str):
                    self._rendered[k] = v   # layout the export needs (A5-C-09); never compared
                v = _normalize(v)
                if slot.many and isinstance(v, str):
                    v = _normalize(v.split(';'))
            self._derived_cache[k] = (v, tracker)
        value, tracker = self._derived_cache[k]
        self._t.merge(tracker, as_derived=True)
        return value

    def rendered(self, k):
        """The derived text of cell ``k`` exactly as its derivation wrote it (trailing newline
        included), or None. Only for writing a plan back (``complete_derived``), never for a verdict."""
        return self._rendered.get(k)

    def recomputed(self, k):
        """Recomputed value of a derived cell key (after it has been read)."""
        return self._derived_cache.get(k, (None,))[0]

    def lookup(self, catalog, value):
        if catalog not in self.catalogs:
            return Unknown('catalog_missing')
        keyf = self.spec.catalogs[catalog]['key']
        self._t.rows.add((catalog, _hashable(value)))
        wanted = _key(value)
        return [r for r in self.catalogs[catalog] if isinstance(r, dict) and _key(r.get(keyf)) == wanted]

    def field(self, catalog, row, name):
        if not isinstance(row, dict) or name not in row:
            return Unknown('field_missing')
        v = row[name]
        if v is None:
            policy = (self.spec.catalogs.get(catalog, {}).get('null_means') or {}).get(name, 'unknown')
            if policy == 'zero':
                return 0
            if policy == 'null':
                return NULL
            return Unknown('null_field')
        if _non_finite(v):
            return Unknown('non_finite')
        return v

    # expressions ----------------------------------------------------------
    def ev(self, e, env):
        value = self._ev(e, env)
        return Unknown('non_finite') if _contains_non_finite(value) else value

    def _ev(self, e, env):
        self._steps += 1
        if self._steps > self.MAX_STEPS:
            raise KernelSpecError('evaluation exceeds bounded work')
        if e is None:
            return NULL
        if isinstance(e, (bool, int, float)):
            return e
        if not isinstance(e, list) or not e or not isinstance(e[0], str):
            raise KernelSpecError(f'malformed expression {e!r}')
        fn = _OPS.get(e[0])
        if fn is None:
            raise KernelSpecError(f'unknown operator {e[0]!r}')
        try:
            return fn(self, env, *e[1:])
        except TypeError as exc:
            if 'positional argument' in str(exc):
                raise KernelSpecError(f'{e[0]}: wrong arity') from exc
            return Unknown('type_error')
        except (ValueError, ArithmeticError):
            return Unknown('type_error')


def _contains_non_finite(v):
    """A NaN or infinity in a value, nested in its lists/dicts, or in any field of a
    catalog row it carries (A5-KR-02: a row is compared as a whole by eq/in/sets)."""
    if isinstance(v, float):
        return not math.isfinite(v)
    if isinstance(v, (list, tuple)):
        return any(_contains_non_finite(x) for x in v)
    if isinstance(v, dict):
        return any(_contains_non_finite(x) for x in v) or any(_contains_non_finite(x) for x in v.values())
    if isinstance(v, _Row):
        return _contains_non_finite(v.data)
    return False


def _has_bool(v):
    """A bool anywhere in a value: nested lists and tuples, dict keys and dict values (F-02)."""
    if is_bool(v):
        return True
    if isinstance(v, (list, tuple)):
        return any(_has_bool(x) for x in v)
    if isinstance(v, dict):
        return any(_has_bool(x) for x in v) or any(_has_bool(x) for x in v.values())
    return False


def _has_number(v):
    """A number anywhere in a value, dict keys included (F-02)."""
    if _is_number(v):
        return True
    if isinstance(v, (list, tuple)):
        return any(_has_number(x) for x in v)
    if isinstance(v, dict):
        return any(_has_number(x) for x in v) or any(_has_number(x) for x in v.values())
    return False


def _bool_number_conflict(*values):
    """Bools and numbers meet in one comparison (Python would read True as 1)."""
    return any(_has_bool(v) for v in values) and any(_has_number(v) for v in values)


def _hashable(v):
    if isinstance(v, list):
        return tuple(_hashable(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted((k, _hashable(x)) for k, x in v.items()))
    return v


# helpers ---------------------------------------------------------------

def _first(values, default):
    """First Unknown inside ``values``, else ``default`` (never truth-tests an Unknown)."""
    u = first_unknown(*values)
    return default if u is None else u


def _and(values):
    values = list(values)
    if any(v is False for v in values):
        return False
    if all(v is True for v in values):
        return True
    return _first(values, Unknown('non_boolean'))


def _or(values):
    values = list(values)
    if any(v is True for v in values):
        return True
    if all(v is False for v in values):
        return False
    return _first(values, Unknown('non_boolean'))


def _bool_or_unknown(x):
    if is_bool(x):
        return x
    return x if isinstance(x, Unknown) else _first([x], Unknown('non_boolean'))


def _slot_of(k, cell_expr):
    if not (isinstance(cell_expr, list) and cell_expr and cell_expr[0] == 'cell'):
        raise KernelSpecError('row/rows/grounded need a ["cell", ...] argument')
    if cell_expr[1] not in k.spec.slots:
        raise KernelSpecError(f'unknown slot {cell_expr[1]!r}')
    return k.spec.slots[cell_expr[1]]


# operators ---------------------------------------------------------------

def _op_cell(k, env, slot, index=None):
    if slot not in k.spec.slots:
        raise KernelSpecError(f'unknown slot {slot!r}')
    i = None if index is None else k.ev(index, env)
    if isinstance(i, Unknown):
        return i
    if k.spec.slots[slot].dim is None:
        if index is not None:
            raise KernelSpecError(f'slot {slot!r} has no dimension')
        return k.cell(slot, None)
    i = _count(i)
    if type(i) is not int:
        return Unknown('index_not_integer')
    return k.cell(slot, i)


def _op_row(k, env, cell_expr):
    slot = _slot_of(k, cell_expr)
    v = k.ev(cell_expr, env)
    if is_unknown(v) or v is NULL:
        return _first([v], NULL)
    if isinstance(v, list):
        raise KernelSpecError(f'slot {slot.name!r} holds a list; use "rows"')
    rows = k.lookup(slot.catalog, v)
    if isinstance(rows, Unknown):
        return rows
    return _Row(slot.catalog, rows[0]) if len(rows) == 1 else Unknown('row_not_unique')


def _op_rows(k, env, cell_expr):
    slot = _slot_of(k, cell_expr)
    v = k.ev(cell_expr, env)
    if is_unknown(v) or v is NULL:
        return _first([v], NULL)
    out = []
    for item in (v if isinstance(v, list) else [v]):
        rows = k.lookup(slot.catalog, item)
        if isinstance(rows, Unknown):
            return rows
        if len(rows) != 1:
            return Unknown('row_not_unique')
        out.append(_Row(slot.catalog, rows[0]))
    return out


class _Row:
    """A catalog row tagged with its catalog, so field NULL policy is known."""
    __slots__ = ('catalog', 'data')

    def __init__(self, catalog, data):
        self.catalog, self.data = catalog, data

    def _kernel_key(self):
        return ('row', self.catalog, _key(self.data))

    def __eq__(self, other):
        return isinstance(other, _Row) and _key(self) == _key(other)

    def __hash__(self):
        return hash(_key(self))


def _field_of(k, r, name):
    if isinstance(r, _Row):
        return k.field(r.catalog, r.data, name)
    if isinstance(r, dict):  # a raw row bound by forall_rows/exists_rows over an unknown catalog
        return k.field(None, r, name)
    return Unknown('not_a_row')


def _op_get(k, env, row_expr, name):
    r = k.ev(row_expr, env)
    if isinstance(r, Unknown) or r is NULL:
        return r
    if isinstance(r, list):
        return [_field_of(k, x, name) for x in r]
    return _field_of(k, r, name)


def _op_sum_field(k, env, rows_expr, name):
    rows = k.ev(rows_expr, env)
    if isinstance(rows, Unknown):
        return rows
    if rows is NULL:
        return 0
    if not isinstance(rows, list):
        rows = [rows]
    values = [_field_of(k, r, name) for r in rows]
    return _numeric_sum(values)


def _numeric_sum(values):
    u = first_unknown(*values)
    if u is not None:
        return u
    total = exact(0)
    for v in values:
        if v is NULL:
            continue  # a decided absence contributes nothing
        if not _is_number(v) or exact(v) is None:
            return Unknown('type_error')
        total += exact(v)      # exact: no float rounding (F-01)
    return plain(total)


def _op_default(k, env, expr, value):
    v = k.ev(expr, env)
    return k.ev(value, env) if v is NULL else v


def _op_filled(k, env, expr):
    v = k.ev(expr, env)
    if is_unknown(v):
        return first_unknown(v)
    return v is not NULL


def _op_size_of(k, env, expr):
    v = k.ev(expr, env)
    if is_unknown(v):
        return first_unknown(v)
    if v is NULL:
        return 0
    return len(v) if isinstance(v, list) else 1


def _op_grounded(k, env, cell_expr, *filters):
    slot = _slot_of(k, cell_expr)
    v = k.ev(cell_expr, env)
    if is_unknown(v):
        return first_unknown(v)
    if v is NULL:
        return True  # emptiness is a separate requirement ("filled")
    wanted = []
    for f in filters:
        name, expr = f
        fv = k.ev(expr, env)
        if isinstance(fv, Unknown):
            return fv
        if fv is NULL:
            return Unknown('null_filter')
        wanted.append((name, fv))
    if slot.catalog not in k.catalogs:
        return Unknown('catalog_missing')
    partition = k.spec.catalogs[slot.catalog].get('partition')
    for name, fv in wanted:
        if name == partition and not any(isinstance(r, dict) and _key(r.get(name)) == _key(fv)
                                         for r in k.catalogs[slot.catalog]):
            return Unknown('partition_not_covered')
    results = []
    for item in (v if isinstance(v, list) else [v]):
        rows = k.lookup(slot.catalog, item)
        results.append(len(rows) == 1 and all(_key(rows[0].get(n)) == _key(fv) for n, fv in wanted))
    return all(results)


def _bindings(k, var, dim):
    n = k.size(dim)
    if isinstance(n, Unknown):
        return n
    return list(range(1, n + 1))


def _quant(reducer):
    def op(k, env, var, dim, expr):
        idx = _bindings(k, var, dim)
        if isinstance(idx, Unknown):
            return idx
        return reducer(_bool_or_unknown(k.ev(expr, {**env, var: i})) for i in idx)
    return op


def _op_sum(k, env, var, dim, expr):
    idx = _bindings(k, var, dim)
    if isinstance(idx, Unknown):
        return idx
    values = [k.ev(expr, {**env, var: i}) for i in idx]
    return _numeric_sum(values)


def _op_count(k, env, var, dim, expr):
    idx = _bindings(k, var, dim)
    if isinstance(idx, Unknown):
        return idx
    values = [k.ev(expr, {**env, var: i}) for i in idx]
    u = first_unknown(*values)
    if u is not None:
        return u
    # NULL (e.g. a flag of an empty cell) does not count; any other non-bool is a type error
    if any(not is_bool(v) and v is not NULL for v in values):
        return Unknown('non_boolean')
    return sum(v is True for v in values)


def _rows_of(k, catalog):
    if catalog not in k.catalogs:
        return Unknown('catalog_missing')
    rows = k.catalogs[catalog]
    if any(not isinstance(r, dict) for r in rows):
        raise KernelSpecError(f'catalog {catalog!r} contains a non-row value')
    return [_Row(catalog, r) for r in rows]


def _op_forall_rows(k, env, var, catalog, expr):
    rows = _rows_of(k, catalog)
    if isinstance(rows, Unknown):
        return rows
    return _and([_bool_or_unknown(k.ev(expr, {**env, var: r})) for r in rows])


def _op_exists_rows(k, env, var, catalog, expr):
    rows = _rows_of(k, catalog)
    if isinstance(rows, Unknown):
        return rows
    return _or([_bool_or_unknown(k.ev(expr, {**env, var: r})) for r in rows])


def _op_distinct(k, env, var, dim, *exprs):
    idx = _bindings(k, var, dim)
    if isinstance(idx, Unknown):
        return idx
    seen, unknown, dup = set(), None, False
    for i in idx:
        for e in exprs:
            v = k.ev(e, {**env, var: i})
            if is_unknown(v):
                unknown = unknown if unknown is not None else first_unknown(v)
                continue
            for item in (v if isinstance(v, list) else [v] if v is not NULL else []):
                h = _key(item)
                if h in seen:
                    dup = True
                seen.add(h)
    if dup:
        return False
    return unknown if unknown is not None else True


def _op_run_length(k, env, slot, index):
    if slot not in k.spec.slots or k.spec.slots[slot].dim is None:
        raise KernelSpecError('run_length needs an indexed slot')
    i = k.ev(index, env)
    if isinstance(i, Unknown):
        return i
    i = _count(i)
    if type(i) is not int:
        return Unknown('index_not_integer')
    n = k.size(k.spec.slots[slot].dim)
    if isinstance(n, Unknown):
        return n
    if not 1 <= i <= n:
        return Unknown('index_out_of_range')
    v = k.cell(slot, i)
    if is_unknown(v):
        return first_unknown(v)
    if v is NULL:
        return 0
    length = 1
    for step in (-1, 1):
        j = i + step
        while 1 <= j <= n:
            w = k.cell(slot, j)
            if is_unknown(w):
                return first_unknown(w)
            if _key(w) != _key(v):
                break
            length += 1
            j += step
    return length


def _op_implies(k, env, a, b):
    x = _bool_or_unknown(k.ev(a, env))
    if x is False:
        return True
    y = _bool_or_unknown(k.ev(b, env))
    if x is True:
        return y
    return True if y is True else x


def _op_not(k, env, a):
    x = _bool_or_unknown(k.ev(a, env))
    return x if isinstance(x, Unknown) else (not x)


def _op_if(k, env, cond, then, other):
    x = _bool_or_unknown(k.ev(cond, env))
    if isinstance(x, Unknown):
        return x
    return k.ev(then if x else other, env)


def _op_in(k, env, x, *options):
    v = k.ev(x, env)
    values = [k.ev(o, env) for o in options]
    u = first_unknown(v, *values)
    if u is not None:
        return u
    if v is NULL:
        return Unknown('null_operand')
    if _bool_number_conflict(v, *values):
        return Unknown('type_error')
    return any(_key(v) == _key(o) for o in values)


def _op_known(k, env, expr):
    # non-monotone: excluded from sound screening (I1, I10)
    return not is_unknown(k.ev(expr, env))


def _op_known_or(k, env, expr, value):
    # non-monotone: excluded from sound screening (I1, I10)
    v = k.ev(expr, env)
    return k.ev(value, env) if is_unknown(v) or v is NULL else v


def _cmp(fn, ordered):
    def op(k, env, a, b):
        x, y = k.ev(a, env), k.ev(b, env)
        u = first_unknown(x, y)
        if u is not None:
            return u
        if x is NULL or y is NULL:
            return Unknown('null_operand')
        if isinstance(x, _Row) or isinstance(y, _Row):
            return Unknown('type_error')
        if _bool_number_conflict(x, y):
            return Unknown('type_error')
        if ordered and not (_is_number(x) and _is_number(y) or isinstance(x, str) and isinstance(y, str)):
            return Unknown('type_error')
        if ordered and _is_number(x):
            return fn(exact(x), exact(y))   # exact order: 0.1 + 0.2 > 0.3 is false (F-01)
        return fn(x, y)
    return op


def _arith(fn):
    def op(k, env, *args):
        values = [k.ev(a, env) for a in args]
        u = first_unknown(*values)
        if u is not None:
            return u
        if any(v is NULL for v in values):
            return Unknown('null_operand')
        if any(is_bool(v) for v in values):
            return Unknown('type_error')
        if not all(_is_number(v) for v in values):
            return Unknown('type_error')
        out = exact(values[0])
        for v in values[1:]:
            out = fn(out, exact(v))       # exact arithmetic (F-01)
        return plain(out)
    return op


def _op_ceil_div(k, env, a, b):
    x, y = k.ev(a, env), k.ev(b, env)
    u = first_unknown(x, y)
    if u is not None:
        return u
    if x is NULL or y is NULL:
        return Unknown('null_operand')
    if not (_is_number(x) and _is_number(y)):
        return Unknown('type_error')
    if exact(y) == 0:
        return Unknown('null_operand')
    return int(-(-exact(x) // exact(y)))   # exact ceiling (F-01)


def _op_nth(k, env, seq, index):
    xs, i = k.ev(seq, env), k.ev(index, env)
    u = first_unknown(xs, i)
    if u is not None:
        return u
    i = _count(i)
    if not isinstance(xs, list) or type(i) is not int or not 1 <= i <= len(xs):
        return Unknown('index_out_of_range')
    return xs[i - 1]


def _as_set(v):
    """{typed key: member as a plain hashable} of a set operand."""
    if v is NULL:
        return {}
    items = v if isinstance(v, (list, tuple)) else [v]
    return {_key(x): _hashable(x) for x in items}


def _setop(fn):
    def op(k, env, *args):
        values = [k.ev(a, env) for a in args]
        u = first_unknown(*values)
        if u is not None:
            return u
        if _bool_number_conflict(*values):
            return Unknown('type_error')
        return fn(*[_as_set(v) for v in values])
    return op


def _members(keyed):
    return sorted(keyed.values(), key=repr)


def _set_union(*sets):
    out = {}
    for s in sets:
        for key, member in s.items():
            out.setdefault(key, member)
    return _members(out)


def _set_minus(a, *bs):
    drop = set().union(*(b.keys() for b in bs))
    return _members({key: m for key, m in a.items() if key not in drop})


def _op_concat(k, env, *args):
    values = [k.ev(a, env) for a in args]
    u = first_unknown(*values)
    if u is not None:
        return u
    return ''.join('' if v is NULL else str(v) for v in values)


def _op_given(k, env, name):
    v = k.requirement(name)
    if isinstance(v, Unknown):
        return v
    return v is not NULL


def _op_is_last(k, env, var, dim):
    n = k.size(dim)
    return n if isinstance(n, Unknown) else env[var] == n


_OPS = {
    'union': _setop(_set_union),
    'minus': _setop(_set_minus),
    'subset': _setop(lambda a, b: a.keys() <= b.keys()),
    'disjoint': _setop(lambda a, b: not a.keys() & b.keys()),
    'concat': _op_concat,
    'known': _op_known, 'known_or': _op_known_or,
    'unknown': lambda k, env: Unknown('explicit'),
    'ceil_div': _op_ceil_div, 'nth': _op_nth,
    'const': lambda k, env, v: NULL if v is None else v,
    'req': lambda k, env, name: k.requirement(name),
    'given': _op_given,
    'var': lambda k, env, name: env[name],
    'size': lambda k, env, dim: k.size(dim),
    'is_first': lambda k, env, var: env[var] == 1,
    'is_last': _op_is_last,
    'cell': _op_cell, 'row': _op_row, 'rows': _op_rows, 'get': _op_get,
    'sum_field': _op_sum_field, 'default': _op_default, 'filled': _op_filled,
    'size_of': _op_size_of, 'grounded': _op_grounded,
    'add': _arith(lambda x, y: x + y), 'sub': _arith(lambda x, y: x - y),
    'mul': _arith(lambda x, y: x * y),
    'eq': _cmp(lambda x, y: _key(x) == _key(y), False), 'neq': _cmp(lambda x, y: _key(x) != _key(y), False),
    'lt': _cmp(lambda x, y: x < y, True), 'le': _cmp(lambda x, y: x <= y, True),
    'gt': _cmp(lambda x, y: x > y, True), 'ge': _cmp(lambda x, y: x >= y, True),
    'and': lambda k, env, *a: _and(_bool_or_unknown(k.ev(x, env)) for x in a),
    'or': lambda k, env, *a: _or(_bool_or_unknown(k.ev(x, env)) for x in a),
    'not': _op_not, 'implies': _op_implies, 'if': _op_if, 'in': _op_in,
    'forall': _quant(_and), 'exists': _quant(_or),
    'sum': _op_sum, 'count': _op_count,
    'forall_rows': _op_forall_rows, 'exists_rows': _op_exists_rows,
    'distinct': _op_distinct, 'run_length': _op_run_length,
}

NON_MONOTONE_OPS = frozenset({'known', 'known_or'})
OPERATORS = frozenset(_OPS)
