"""Pure certification of a plan bundle (invariant I3).

``certify`` recomputes every finding and every derived cell from the bundle
alone: no registry, no event log, no stored derived value, no audit object. Its
verdict separates the claims that the legacy certificate conflated:

(a) ``plan_valid``      the plan satisfies the hard constraints given the inputs;
(b) ``inputs_grounded`` every requirement read by a hard constraint is grounded;
(c) ``spec_qualified``  the spec captures the intent -- assessed per spec hash
                        offline (Phase 2), always ``None`` here;
(d) ``process_contract`` model replies respected their contract -- Phase 2, ``None``;
(e) ``derived_fresh``   stored derived cells equal their recomputation.

States: ``REJECTED`` (a hard FAIL), ``INCONCLUSIVE`` (a hard UNKNOWN or a
blocking reason) and ``OPERATIONAL_PASS``. Certification proper (state
``CERTIFIED_UNDER_ASSUMPTIONS``) needs (c) and (d) and is added in Phase 2.
"""
from dataclasses import dataclass, field
from fractions import Fraction
import hashlib
import json
import weakref

from .evaluate import Evaluator, KernelSpecError, _decode_stored, _normalize, cell_key
from .values import (EXTRACTION_FAILED, GROUNDING_NA, NOT_STATED, NULL, STATED,
                     Unknown, Reads, ReqRecord, is_bool, is_unknown, typed_equal, exact, is_number, plain)

REJECTED = 'REJECTED'
INCONCLUSIVE = 'INCONCLUSIVE'
OPERATIONAL_PASS = 'OPERATIONAL_PASS'


@dataclass(frozen=True)
class Bundle:
    spec: object
    catalogs: dict
    requirements: dict          # name -> ReqRecord
    plan: dict
    query: str | None = None


@dataclass(frozen=True)
class KFinding:
    cid: str
    binding: tuple
    state: str                  # PASS | FAIL | UNKNOWN
    hard: bool
    reads: Reads
    reason: str | None = None   # Unknown reason for UNKNOWN findings


@dataclass(frozen=True)
class Verdict:
    state: str
    findings: tuple
    blocking: tuple
    assumptions: tuple
    claims: dict
    vacuous: tuple = ()
    derived_mismatches: tuple = ()
    unexpected_cells: tuple = ()
    objective: object = None

    @property
    def operational_pass(self):
        return self.state == OPERATIONAL_PASS

    def hard(self, state):
        return [f for f in self.findings if f.hard and f.state == state]


def _state(value):
    return 'PASS' if value is True else 'FAIL' if value is False else 'UNKNOWN'


def _reason(value):
    return value.reason if isinstance(value, Unknown) else ('non_boolean' if not is_bool(value) else None)


def _bindings(ev, constraint):
    """List of envs, or an Unknown when a quantified dimension has no known size."""
    envs = [{}]
    for var, dim in constraint.get('forall', []):
        n = ev.size(dim)
        if isinstance(n, Unknown):
            return n
        envs = [{**e, var: i} for e in envs for i in range(1, n + 1)]
    return envs


def findings(spec, catalogs, requirements, plan, evaluator=None):
    """Kernel findings for every constraint binding (pure).

    Requirements read while deciding that a binding is *inactive* (a dimension
    with no index, a where-clause that is False) produce no finding. They are
    kept in ``ev.inactive_requirements[cid]`` so that a failed extraction read
    there still blocks (A5 P0-1: ``where: known(req)``, ``dims: known_or(req, 0)``).
    """
    ev = evaluator or Evaluator(spec, catalogs, requirements, plan)
    ev.inactive_requirements = {}
    out = []
    for con in spec.constraints:
        hard = con.get('hard', True)
        inactive = ev.inactive_requirements.setdefault(con['id'], set())
        ev._push()
        try:
            envs = _bindings(ev, con)
        finally:
            dim_reads = ev._pop()
        if isinstance(envs, Unknown):
            out.append(KFinding(con['id'], (), 'UNKNOWN', hard, dim_reads.freeze(), envs.reason))
            continue
        inactive |= dim_reads.requirements
        for env in envs:
            if 'where' in con:
                w, wreads = ev.evaluate(con['where'], env)
                if w is False:
                    inactive |= wreads.requirements
                    continue
            else:
                w, wreads = True, Reads()
            r, rreads = ev.evaluate(con['check'], env)
            if w is not True and r is not True:
                r = w if isinstance(w, Unknown) else Unknown('non_boolean_where')
            reads = Reads(rreads.cells | wreads.cells | dim_reads.cells,
                          rreads.derived_inputs | wreads.derived_inputs | dim_reads.derived_inputs,
                          rreads.requirements | wreads.requirements | dim_reads.requirements,
                          rreads.rows | wreads.rows | dim_reads.rows,
                          rreads.dims | wreads.dims | dim_reads.dims)
            state = _state(r)
            out.append(KFinding(con['id'], tuple(sorted(env.items())), state, hard, reads,
                                _reason(r) if state == 'UNKNOWN' else None))
    return out, ev


def _expected_cells(spec, ev):
    """Every cell key the spec defines, or None for slots with an unknown dimension."""
    cells, unsized = set(), set()
    for name, slot in spec.slots.items():
        if slot.dim is None:
            cells.add(cell_key(name))
            continue
        n = ev.size(slot.dim)
        if isinstance(n, Unknown):
            unsized.add(name)
            continue
        cells.update(cell_key(name, i) for i in range(1, n + 1))
    return cells, unsized


def _slot_of_key(k):
    return k.split('[', 1)[0]


_NO_CLAIMS = dict(plan_valid=None, inputs_grounded=None, spec_qualified=None,
                  process_contract=None, derived_fresh=None)


# Verdicts issued by ``certify`` in this process, each with a digest of its whole
# content and of the bundle it judged, taken at issue time (A5 final audit F-03,
# confirmation A5-C-02). ``qualify.certificate`` composes a certificate only from
# such a verdict and only for that same bundle: a Verdict built by hand, copied,
# replaced or mutated in place (findings and their reads included), or presented
# with another or a since-edited bundle, is not attested.
_ISSUED = {}


def _canon(v):
    """Canonical, typed, order-free text form of a value (True is not 1, 1 is not 1.0)."""
    if v is None or v is NULL or isinstance(v, (bool, str)):
        return repr(v)
    if isinstance(v, (int, float, Fraction)):
        return f'{type(v).__name__}:{v!r}'
    if isinstance(v, Unknown):
        return f'Unknown:{v.reason!r}'
    if isinstance(v, dict):
        return '{' + ','.join(sorted(f'{_canon(k)}:{_canon(x)}' for k, x in v.items())) + '}'
    if isinstance(v, (set, frozenset)):
        return 'set(' + ','.join(sorted(_canon(x) for x in v)) + ')'
    if isinstance(v, (list, tuple)):
        return type(v).__name__ + '(' + ','.join(_canon(x) for x in v) + ')'
    if hasattr(v, '__dataclass_fields__'):
        return type(v).__name__ + _canon({f: getattr(v, f) for f in v.__dataclass_fields__})
    if hasattr(v, '_kernel_key'):
        return 'key:' + _canon(v._kernel_key())
    return f'{type(v).__name__}:{v!r}'


def _sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _verdict_digest(v):
    return _sha(_canon(v))


def bundle_digest(bundle):
    """Digest of everything a verdict depends on: spec meaning, catalogs, requirement records, plan, query."""
    from .qualify import spec_hash
    return _sha(_canon(dict(spec=spec_hash(bundle.spec), catalogs=bundle.catalogs,
                            requirements=bundle.requirements, plan=bundle.plan, query=bundle.query)))


def _issue(v, bundle):
    _ISSUED[id(v)] = (weakref.ref(v), _verdict_digest(v), bundle_digest(bundle))
    weakref.finalize(v, _ISSUED.pop, id(v), None)
    return v


def attested(v, bundle=None):
    """True iff ``v`` was returned by ``certify`` and is unchanged since; with ``bundle``,
    also iff it was issued for exactly that bundle, unchanged since."""
    entry = _ISSUED.get(id(v))
    if entry is None or entry[0]() is not v or entry[1] != _verdict_digest(v):
        return False
    return bundle is None or entry[2] == bundle_digest(bundle)


def certify(bundle):
    """Pure verdict for a bundle. Any unexpected internal error fails closed (INCONCLUSIVE)."""
    for name, rec in bundle.requirements.items():
        if not isinstance(rec, ReqRecord):
            raise TypeError(f'requirement {name!r}: expected ReqRecord')
    try:
        return _issue(_certify(bundle), bundle)
    except KernelSpecError as exc:
        return _issue(Verdict(INCONCLUSIVE, (), (f'spec_error:{exc}',), (), dict(_NO_CLAIMS)), bundle)
    except Exception as exc:  # never a certificate from a crashed evaluation
        return _issue(Verdict(INCONCLUSIVE, (), (f'kernel_error:{type(exc).__name__}',), (), dict(_NO_CLAIMS)), bundle)


def _certify(bundle):
    spec, plan = bundle.spec, bundle.plan
    blocking, assumptions = [], []
    fs, ev = findings(spec, bundle.catalogs, bundle.requirements, plan)

    # (e) freshness of stored derived cells, and cells outside the spec
    expected, unsized = _expected_cells(spec, ev)
    mismatches = []
    for k in sorted(expected):
        slot = spec.slots[_slot_of_key(k)]
        if slot.derive is None:
            continue
        index = None if slot.dim is None else int(k[len(slot.name) + 1:-1])
        ev._push()
        value = ev.cell(slot.name, index)
        ev._pop()
        if k not in plan:
            mismatches.append((k, 'missing'))
            continue
        if not _same(_stored_view(plan[k], slot), value):
            mismatches.append((k, 'stale'))
    unexpected = sorted(k for k in plan if k not in expected and _slot_of_key(k) not in unsized)
    if mismatches:
        blocking.append('derived_mismatch')
    if unexpected:
        blocking.append('unexpected_cells')

    hard = [f for f in fs if f.hard]
    # (b) grounding of the requirements that hard constraints read: in their
    # findings, while deciding that a binding is inactive (their own dimensions
    # included), and in the dimension of every slot, which fixes the cells the
    # plan must have. A dimension read only by soft constraints does not count
    # (A5-KR-05).
    read_reqs = set().union(*(f.reads.requirements for f in hard)) if hard else set()
    for con in spec.constraints:
        if con.get('hard', True):
            read_reqs |= ev.inactive_requirements.get(con['id'], set())
    for slot in spec.slots.values():
        if slot.dim is not None and slot.dim in ev._dim_cache:
            read_reqs |= ev._dim_cache[slot.dim][1].requirements
    failed_read = sorted(n for n in read_reqs
                         if bundle.requirements.get(n) is None
                         or bundle.requirements[n].status == EXTRACTION_FAILED)
    blocking.extend(f'reads_failed_requirement:{n}' for n in failed_read)
    for name, rec in sorted(bundle.requirements.items()):
        if rec.status == EXTRACTION_FAILED and name not in read_reqs:
            assumptions.append(f'unchecked_failed_requirement:{name}')
        # only a value nobody extracted (context data, attested development value)
        # is not an assumption; any grade a span can give, strong included, is one
        if (name in read_reqs and rec.status in (STATED, NOT_STATED)
                and rec.grounding != GROUNDING_NA):
            assumptions.append(f'requirement_grounding_{rec.grounding}:{name}')
    for name in sorted(unsized):
        blocking.append(f'dimension_unknown:{spec.slots[name].dim}')

    # non-vacuity (I4): report hard constraints with no active binding
    active = {f.cid for f in hard}
    vacuous = tuple(sorted(c['id'] for c in spec.constraints
                           if c.get('hard', True) and c['id'] not in active))

    n_fail = sum(f.state == 'FAIL' for f in hard)
    n_unk = sum(f.state == 'UNKNOWN' for f in hard)
    plan_valid = False if n_fail else (None if n_unk else True)
    grounded = (False if failed_read else
                None if any(a.startswith('requirement_grounding_') for a in assumptions) else True)
    claims = dict(plan_valid=plan_valid, inputs_grounded=grounded, spec_qualified=None,
                  process_contract=None, derived_fresh=not mismatches)
    if n_fail:
        state = REJECTED
    elif n_unk or blocking:
        state = INCONCLUSIVE
    else:
        state = OPERATIONAL_PASS

    objective = None
    if spec.objective is not None:
        v, oreads = ev.evaluate(spec.objective['value'], {})
        objective = plain(exact(v)) if is_number(v) and exact(v) is not None else None   # exact (A5-C-07)
        # inputs of the objective value (F-06): reported apart, since they do not decide validity
        for name in sorted(oreads.requirements - read_reqs):
            rec = bundle.requirements.get(name)
            if rec is None or rec.status == EXTRACTION_FAILED:
                assumptions.append(f'objective_reads_failed_requirement:{name}')
                objective = None
            elif rec.grounding != GROUNDING_NA:
                assumptions.append(f'objective_requirement_grounding_{rec.grounding}:{name}')
    return Verdict(state, tuple(fs), tuple(dict.fromkeys(blocking)), tuple(dict.fromkeys(assumptions)),
                   claims, vacuous, tuple(mismatches), tuple(unexpected), objective)


def _stored_view(raw, slot):
    """The stored value of a derived cell, read as a plain cell (no recomputation)."""
    value = _decode_stored(raw)
    if slot.many and isinstance(value, str):
        value = value.split(';')
    return _normalize(value) if not is_unknown(value) else value


def _same(a, b):
    """Stored and recomputed derived values agree (claim e); typed, so [True] is not [1]."""
    if is_unknown(a) or is_unknown(b):
        return isinstance(a, Unknown) and isinstance(b, Unknown)
    if a is NULL or b is NULL:
        return a is b
    if typed_equal(a, b):
        return True
    # A stored float is the same derivation only if it is the float nearest to the exact
    # recomputation (the one a correct JSON writer gives): representation, never arithmetic
    # noise. ``float(10**12 + 1000)`` is not ``10**12`` (confirmation A5-C-01).
    if isinstance(a, float) and is_number(b) and not isinstance(b, bool) and exact(a) is not None:
        try:
            return a == float(exact(b))
        except OverflowError:
            return False
    return False
