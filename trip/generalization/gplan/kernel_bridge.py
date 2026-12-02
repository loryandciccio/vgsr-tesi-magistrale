"""Adapter between the planner/pipeline runtime and the trusted kernel.

Everything here is *outside* the trusted base: it only gathers inputs for
``kernel.certify`` and never decides a verdict itself. A bug here can make the
kernel see fewer facts (making it more conservative), but the kernel re-derives
every finding and derived value from what it receives.
"""
from .kernel import Bundle, certify, certificate, requirement_records
from .kernel.values import EXTRACTION_FAILED, NOT_STATED, ReqRecord, typed_equal


def records_for(spec, reqs, extraction=None, query=None):
    """Requirement records for the kernel.

    The extraction record is used only if it belongs to this run: same
    requirements (typed) and, when ``query`` is given, the same request. Its raw
    answers are passed as they are (``None`` keeps stated values ``unverified``).

    Without a usable record a query requirement that is None cannot be told
    apart from a failed extraction, so it fails closed: ``extraction_failed``
    (``extraction_record_missing``), which blocks any hard constraint that reads
    it. Stated values stay ``unverified`` assumptions.
    """
    if (extraction is not None and typed_equal(extraction.get('reqs'), reqs)
            and (query is None or extraction.get('query') == query)):
        return requirement_records(spec, reqs, extraction.get('issues') or {},
                                   extraction.get('answers'), extraction.get('query'))
    recs = requirement_records(spec, reqs, {}, None, None)
    query_reqs = spec.query_requirements()
    return {n: (ReqRecord(EXTRACTION_FAILED, None, None, 'extraction_record_missing')
                if n in query_reqs and r.status == NOT_STATED else r)
            for n, r in recs.items()}


def bundle_for(spec, run, plan):
    recs = records_for(spec, run.reqs, getattr(run, 'extraction', None), run.query)
    return Bundle(spec, run.catalogs, recs, plan, run.query)


def verdict_for(spec, run, plan):
    return certify(bundle_for(spec, run, plan))


def json_number(v):
    """A kernel number in JSON without loss (A5-C-07): an int, a float only when it is the
    exact value (1/4, 0.5), otherwise the exact fraction as text ``"p/q"``."""
    from fractions import Fraction
    if isinstance(v, Fraction):
        if v.denominator == 1:
            return int(v)
        try:
            f = float(v)
        except OverflowError:
            return f'{v.numerator}/{v.denominator}'
        return f if Fraction(repr(f)) == v else f'{v.numerator}/{v.denominator}'
    return v


def summary(verdict):
    """JSON-friendly view of a kernel verdict (for episode records)."""
    return dict(state=verdict.state, kernel_pass=verdict.state in ('OPERATIONAL_PASS',
                                                                   'CERTIFIED_UNDER_ASSUMPTIONS'),
                blocking=list(verdict.blocking), assumptions=list(verdict.assumptions),
                claims=dict(verdict.claims), vacuous=list(verdict.vacuous),
                fails=sorted(f'{f.cid}{"".join(f":{v}" for _, v in f.binding)}' for f in verdict.hard('FAIL')),
                unknown=sorted(f'{f.cid}{"".join(f":{v}" for _, v in f.binding)}:{f.reason}'
                               for f in verdict.hard('UNKNOWN')),
                objective=json_number(verdict.objective))


__all__ = ['records_for', 'bundle_for', 'verdict_for', 'summary', 'certificate']
