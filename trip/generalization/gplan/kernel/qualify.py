"""Claims (c) and (d): spec qualification per spec hash, and the final certificate.

Qualification is a property of a *spec*, decided offline on development
examples, never of a test instance: no reference plan for the instance being
certified is needed (root cause RC4 of the 22 Nov review). It is semantic, not
syntactic: it runs the kernel on the examples instead of pattern-matching the
constraint text.
"""
from dataclasses import dataclass, field, replace, asdict, is_dataclass
import hashlib
import json
from fractions import Fraction
import weakref

from .certify import Bundle, OPERATIONAL_PASS, Verdict, certify
from .evaluate import Evaluator, cell_key
from .values import (GROUNDING_ABSENCE, GROUNDING_NA, NOT_STATED, NULL, STATED, ReqRecord,
                     Unknown, typed_equal)

CERTIFIED_UNDER_ASSUMPTIONS = 'CERTIFIED_UNDER_ASSUMPTIONS'
INVENTED = '__kernel_invented_value__'


def _plain(obj):
    if is_dataclass(obj):
        return {k: _plain(v) for k, v in asdict(obj).items()}
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def spec_hash(spec):
    """Stable hash of everything that defines the spec's meaning."""
    data = dict(name=spec.name, description=spec.description, requirements=spec.requirements,
                catalogs=spec.catalogs, dims=spec.dims, slots=spec.slots,
                constraints=spec.constraints, groups=spec.groups, objective=spec.objective)
    text = json.dumps(_plain(data), sort_keys=True, ensure_ascii=False, default=repr)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _seal(spec_hash_, qualified, reasons, report):
    body = json.dumps(dict(spec_hash=spec_hash_, qualified=qualified, reasons=list(reasons), report=report),
                      sort_keys=True, ensure_ascii=False, default=repr)
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


# Qualifications issued by ``qualify_spec`` in this process, each with an attestation
# of its exact state at issue time (A5 re-audits of 037b5d0 and 0b54b1c). The seal
# is a public digest, so anyone can recompute it; only an object that qualify_spec
# returned, and whose fields are still the ones it returned, is trusted by ``covers``.
# A hand-built, copied, replaced or unpickled SpecQualification is not in the
# registry; one mutated in place (``object.__setattr__``, editing ``report``) no
# longer matches its attestation.
_ISSUED = weakref.WeakKeyDictionary()


def _attestation(q):
    body = json.dumps(dict(spec_hash=q.spec_hash, qualified=q.qualified, reasons=list(q.reasons),
                           report=q.report, seal=q.seal), sort_keys=True, ensure_ascii=False, default=repr)
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def _canonical(obj):
    return json.dumps(_plain(obj), sort_keys=True, ensure_ascii=False, default=repr)


def _graded_reference(g, examples, gold_verdicts):
    """The verdict on the gold of the development example a graded entry names, or None
    when the entry names no example, has another context, or that gold does not pass with a
    computable objective (check 6 with an objective). The entry also names its record
    (``record``): it must be the id of that example, unique among the examples; the same
    catalogs and requirements do not make another record's gold the reference (M1-C1-N04)."""
    k = g.get('example')
    if type(k) is not int or not 0 <= k < len(examples):
        return None
    ex = examples[k]
    rid = g.get('record')
    if type(rid) is not str or ex.get('id') != rid or sum(e.get('id') == rid for e in examples) != 1:
        return None
    if _canonical(g.get('catalogs')) != _canonical(ex.get('catalogs')) \
            or _canonical(g.get('reqs')) != _canonical(ex.get('reqs')):
        return None
    v = gold_verdicts[k]
    return v if v.state == OPERATIONAL_PASS and v.objective is not None else None


def development_digest(spec, examples, hard_negatives, graded=()):
    """SHA-256 of the exact development data a qualification was computed on."""
    body = dict(examples=[dict(catalogs=ex.get('catalogs'), reqs=ex.get('reqs'), plan=ex.get('plan'),
                               query=ex.get('query'), id=ex.get('id')) for ex in examples],
                hard_negatives=[dict(catalogs=n.get('catalogs'), reqs=n.get('reqs'), plan=n.get('plan'))
                                for n in hard_negatives])
    if graded:
        # the example and record a graded entry names matter only to check 6 with an objective:
        # without one they leave the digest of earlier development data unchanged (M1-C1-N08)
        bound = getattr(spec, 'objective', None) is not None
        body['graded'] = [dict(catalogs=g.get('catalogs'), reqs=g.get('reqs'), plan=g.get('plan'),
                               official_pass=g.get('official_pass'), valid_alternative=g.get('valid_alternative'),
                               **({k: g.get(k) for k in ('example', 'record')} if bound else {}))
                          for g in graded]
    text = json.dumps(_plain(body), sort_keys=True, ensure_ascii=False, default=repr)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


@dataclass(frozen=True, eq=False)
class SpecQualification:
    """Outcome of ``qualify_spec``. ``seal`` binds the verdict to its report.

    ``covers`` accepts only a qualification that ``qualify_spec`` issued in this
    process (registry), with every check on, internally consistent (spec hash,
    no reasons, at least one example, seal of the report). The report carries the
    digest of the development data, so the seal changes with any example. The
    seal is a public digest: a frozen protocol records it and a run compares it
    (``gplan.experiment``); it is not what makes the object trusted.
    """
    spec_hash: str
    qualified: bool
    reasons: tuple = ()
    report: dict = field(default_factory=dict)
    seal: str = ''

    def sealed(self):
        return bool(self.seal) and self.seal == _seal(self.spec_hash, self.qualified, self.reasons, self.report)

    def issued(self):
        """Returned by ``qualify_spec`` and unchanged since."""
        return _ISSUED.get(self) == _attestation(self)

    def covers(self, spec):
        checks = self.report.get('checks') or {}
        return (self.issued() and self.qualified is True and not self.reasons and self.sealed()
                and checks.get('mutation_detection') is True and checks.get('falsification') is True
                and not self.report.get('exempt_unfalsified')
                and (self.report.get('examples') or 0) >= 1 and self.spec_hash == spec_hash(spec))


def as_records(spec, reqs):
    """Plain development requirements -> records, for ``qualify_spec`` only.

    Trust boundary: development values are attested by whoever wrote the
    examples, so a stated value is ``not_applicable`` (no span to check). An
    absent query requirement is still ``absence_unverified`` (A5-KR-04): a
    verdict built from these records never hides that absence. Runtime
    certificates must use ``requirement_records`` / ``kernel_bridge.records_for``.
    """
    query = spec.query_requirements()

    def record(n):
        if isinstance(reqs.get(n), ReqRecord):
            rec = reqs[n]
            if rec.status == NOT_STATED and n in query and rec.grounding == GROUNDING_NA:
                return replace(rec, grounding=GROUNDING_ABSENCE)
            return rec
        if reqs.get(n) is not None:
            return ReqRecord(STATED, reqs[n])
        return ReqRecord(NOT_STATED, grounding=GROUNDING_ABSENCE if n in query else GROUNDING_NA)
    return {n: record(n) for n in spec.requirements}


def _json_value(v):
    """A kernel value in plain JSON form (a non-integral Fraction becomes its float)."""
    if isinstance(v, Fraction):
        return int(v) if v.denominator == 1 else float(v)
    if isinstance(v, list):
        return [_json_value(x) for x in v]
    if isinstance(v, dict):
        return {k: _json_value(x) for k, x in v.items()}
    return v


def complete_derived(spec, catalogs, records, plan):
    """Copy of ``plan`` with every derived cell set to the kernel's recomputation.

    Semantic value and textual rendering are kept apart (A5 final audit F-08,
    confirmation A5-C-09). A stored derived value equal to its recomputation is kept
    as stored. A missing or different one is replaced by the recomputation: a text
    cell is written exactly as its derivation renders it (a trailing newline the
    export needs is kept), any other value in the kernel's exact form, then JSON.
    """
    from .certify import _same, _stored_view
    ev = Evaluator(spec, catalogs, records, plan)
    out = dict(plan)
    for name, slot in spec.slots.items():
        if slot.derive is None:
            continue
        n = ev.size(slot.dim) if slot.dim else None
        if isinstance(n, Unknown):
            continue
        for i in ([None] if slot.dim is None else range(1, n + 1)):
            v = ev.cell(name, i)
            k = cell_key(name, i)
            if isinstance(v, Unknown):
                out[k] = {'__gplan_internal_derived_unknown_v1__': True}
            elif k in plan and _same(_stored_view(plan[k], slot), v):
                out[k] = plan[k]
            elif isinstance(v, str) and ev.rendered(k) is not None and ev.rendered(k).strip() == v:
                out[k] = ev.rendered(k)
            else:
                out[k] = None if v is NULL else _json_value(v)
    return out


def _single_cell_variants(spec, catalogs, plan):
    """Plans that differ from ``plan`` in one decided cell: empty, or another catalog key."""
    for k, value in sorted(plan.items()):
        slot = spec.slots.get(k.split('[', 1)[0])
        if slot is None or slot.derive is not None:
            continue
        yield k, dict(plan, **{k: None})
        if slot.kind == 'ref' and slot.catalog in spec.catalogs:
            keyf = spec.catalogs[slot.catalog]['key']
            for row in catalogs.get(slot.catalog, []):
                key = row.get(keyf) if isinstance(row, dict) else None
                if key is not None and not typed_equal(key, value):
                    yield k, dict(plan, **{k: [key] if slot.many else key})


def qualify_spec(spec, examples, hard_negatives=(), *, graded=(), require_mutation_detection=True,
                 require_falsification=True):
    """Qualify a spec on development examples.

    ``examples``: dicts with ``catalogs``, ``reqs`` (plain or records) and a gold ``plan``.
    ``hard_negatives``: dicts with the same keys whose plan must NOT pass.

    Qualified iff
      1. every gold plan is OPERATIONAL_PASS (no false FAIL, no UNKNOWN, no blocking);
      2. every hard constraint is active (has an evaluated binding) on some example,
         unless it declares ``allow_vacuous: true`` (I4);
      3. an invented value in any decided ref cell of a gold plan is detected;
      4. no hard negative passes;
      5. every hard constraint can fail on the development data (A5 P1): it is
         FAIL on a hard negative or on a single-cell variant of a gold plan
         (the cell emptied, or set to another catalog key), unless it declares
         ``allow_unfalsified: true``. A tautology such as ``price <= budget + 10**6``
         never fails and does not qualify.

    6. on ``graded`` development plans (dicts with ``catalogs``, ``reqs``, ``plan`` and the
       benchmark's own verdict ``official_pass``), the kernel never passes a plan the
       benchmark rejects (``false_accept_on_graded``). This is the only check that can see a
       constraint the spec *misses*: every other check tests the spec against itself. A
       false reject (the kernel is stricter) is reported, not refused. A benchmark scored by
       exact match rejects every valid plan but its gold one: a graded plan the official
       metric rejects but that was adjudicated valid (``valid_alternative: true``, written in
       the development data and sealed with it) is reported, not counted as a false accept.
       With an objective in the spec the benchmark asks for the best plan, so the kernel
       accepts a graded plan only if it passes and its objective is not worse than the one of
       the gold plan of its own development example. Every graded entry names that example
       (``example``, its index in ``examples``); the reference is never a plan the caller
       supplies (M1-Q6-01). The entry must have the example's catalogs and requirements, and
       the example's gold must pass with a computable objective; otherwise the entry is refused
       (``graded_reference_invalid``), whatever its own verdict (M1-Q6-02). Without an
       objective nothing changes. Boundary (C2-N02): the kernel checks that an entry's
       ``record`` and ``example`` agree; that the official grade belongs to that record is a
       property of the development data, not something this function can see. For an onboarded
       benchmark it is checked on load against the benchmark manifest
       (``onboard_bridge.check_attested_development``); for hand-written development data it is
       its author's, sealed by the development digest and the frozen file hash.

    Turning a check off (``require_*=False``) or exempting a constraint that never
    failed (``allow_unfalsified``) is allowed for diagnosis, but such a
    qualification never ``covers`` a spec: it cannot back a certificate.
    """
    examples, hard_negatives, graded = list(examples), list(hard_negatives), list(graded)
    reasons, report = [], dict(examples=len(examples), explicit_negatives=len(hard_negatives), gold=[],
                               never_active=[], undetected_mutations=[], passing_negatives=[],
                               unfalsified=[], exempt_unfalsified=[],
                               checks=dict(mutation_detection=bool(require_mutation_detection),
                                           falsification=bool(require_falsification)),
                               development_sha256=development_digest(spec, examples, hard_negatives, graded))
    if not examples:
        reasons.append('no_development_examples')
    active, falsified = set(), set()
    gold_verdicts = []
    for n, ex in enumerate(examples):
        recs = as_records(spec, ex['reqs'])
        plan = complete_derived(spec, ex['catalogs'], recs, ex['plan'])
        v = certify(Bundle(spec, ex['catalogs'], recs, plan))
        gold_verdicts.append(v)
        report['gold'].append(dict(example=n, state=v.state, blocking=list(v.blocking),
                                   fails=sorted(f.cid for f in v.hard('FAIL')),
                                   unknown=sorted(f.cid for f in v.hard('UNKNOWN'))))
        if v.state != OPERATIONAL_PASS:
            reasons.append(f'gold_not_passing:{n}')
        active |= {f.cid for f in v.findings if f.hard}
        if require_mutation_detection:
            for k, value in sorted(ex['plan'].items()):
                slot = spec.slots.get(k.split('[', 1)[0])
                if slot is None or slot.kind != 'ref' or slot.derive is not None or value is None:
                    continue
                mutated = complete_derived(spec, ex['catalogs'], recs, dict(ex['plan'], **{k: INVENTED}))
                mv = certify(Bundle(spec, ex['catalogs'], recs, mutated))
                falsified |= {f.cid for f in mv.hard('FAIL')}
                if mv.state == OPERATIONAL_PASS:
                    report['undetected_mutations'].append(dict(example=n, cell=k))
        if require_falsification:
            for _, variant in _single_cell_variants(spec, ex['catalogs'], ex['plan']):
                vv = certify(Bundle(spec, ex['catalogs'], recs,
                                    complete_derived(spec, ex['catalogs'], recs, variant)))
                falsified |= {f.cid for f in vv.hard('FAIL')}
    for c in spec.constraints:
        if c.get('hard', True) and c['id'] not in active and not c.get('allow_vacuous', False):
            report['never_active'].append(c['id'])
    if report['never_active']:
        reasons.append('never_active_constraints')
    if report['undetected_mutations']:
        reasons.append('undetected_mutations')
    for n, neg in enumerate(hard_negatives):
        recs = as_records(spec, neg['reqs'])
        plan = complete_derived(spec, neg['catalogs'], recs, neg['plan'])
        nv = certify(Bundle(spec, neg['catalogs'], recs, plan))
        falsified |= {f.cid for f in nv.hard('FAIL')}
        if nv.state == OPERATIONAL_PASS:
            report['passing_negatives'].append(n)
    if report['passing_negatives']:
        reasons.append('hard_negative_passes')
    if graded:
        report.update(graded=len(graded), false_accepts=[], false_rejects=[], valid_alternatives=[])
        if spec.objective is not None:
            report.update(worse_than_reference=[], graded_reference_invalid=[])
        for n, g in enumerate(graded):
            recs = as_records(spec, g['reqs'])
            gv = certify(Bundle(spec, g['catalogs'], recs, complete_derived(spec, g['catalogs'], recs, g['plan'])))
            passes = gv.state == OPERATIONAL_PASS
            if spec.objective is not None:
                rv = _graded_reference(g, examples, gold_verdicts)
                if rv is None:
                    report['graded_reference_invalid'].append(n)
                    passes = False
                elif passes and (gv.objective is None or (gv.objective < rv.objective if spec.objective['sense'] == 'max'
                                                          else gv.objective > rv.objective)):
                    report['worse_than_reference'].append(n)
                    passes = False
            if passes and g.get('official_pass') is not True:
                report['valid_alternatives' if g.get('valid_alternative') is True else 'false_accepts'].append(n)
            elif not passes and g.get('official_pass') is True:
                report['false_rejects'].append(n)
        if report['false_accepts']:
            reasons.append('false_accept_on_graded')
        if report.get('graded_reference_invalid'):
            reasons.append('graded_reference_invalid')
    if require_falsification:
        report['unfalsified'] = sorted(c['id'] for c in spec.constraints
                                       if c.get('hard', True) and c['id'] not in falsified
                                       and not c.get('allow_unfalsified', False))
        if report['unfalsified']:
            reasons.append('unfalsified_constraints')
        report['exempt_unfalsified'] = sorted(c['id'] for c in spec.constraints
                                              if c.get('hard', True) and c['id'] not in falsified
                                              and c.get('allow_unfalsified', False))
    h, ok, why = spec_hash(spec), not reasons, tuple(reasons)
    q = SpecQualification(h, ok, why, report, _seal(h, ok, why, report))
    _ISSUED[q] = _attestation(q)
    return q


def _coherent_pass(verdict):
    """An OPERATIONAL_PASS whose own content says so: claims (a) and (e) true, (b) not
    false, no blocking reason, no hard FAIL or UNKNOWN finding."""
    c = verdict.claims
    return (verdict.state == OPERATIONAL_PASS and c.get('plan_valid') is True and c.get('derived_fresh') is True
            and c.get('inputs_grounded') is not False and not verdict.blocking
            and not verdict.hard('FAIL') and not verdict.hard('UNKNOWN'))


def certificate(verdict, *, bundle, spec_qualified, process_contract):
    """Fill claims (c) and (d); upgrade to CERTIFIED_UNDER_ASSUMPTIONS only if all hold.

    Only a verdict issued by ``certify`` for this ``bundle``, both unchanged since, is
    accepted (A5 final audit F-03, confirmation A5-C-02): a hand-built or edited
    Verdict (its findings' reads included), a verdict of another bundle, or a bundle
    edited after certification raises. Certified requires a
    coherent OPERATIONAL_PASS (claims a and e true, b not false, nothing blocking,
    no hard FAIL or UNKNOWN), a qualified spec (c) and a valid process contract (d).
    """
    from .certify import attested
    if not isinstance(verdict, Verdict):
        raise TypeError('certificate needs a kernel Verdict')
    if not attested(verdict, bundle):
        raise ValueError('certificate needs a verdict issued by certify for this bundle, both unchanged since')
    claims = dict(verdict.claims, spec_qualified=spec_qualified is True,
                  process_contract=process_contract is True)
    state = verdict.state
    if _coherent_pass(verdict) and spec_qualified is True and process_contract is True:
        state = CERTIFIED_UNDER_ASSUMPTIONS
    return replace(verdict, state=state, claims=claims)
