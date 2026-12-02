"""Generic operational verifier: interprets the spec constraints (and objective) over a plan."""
from dataclasses import dataclass

from .dsl import UNK, ev


@dataclass(frozen=True)
class Finding:
    cid: str
    binding: tuple
    state: str            # PASS | FAIL | UNKNOWN
    scope: frozenset      # cells read (narrowed to the culprits when the operator can)
    hard: bool
    label: str

    @property
    def ident(self):
        return self.cid + ''.join(f':{v}' for _, v in self.binding)


def check_binding(spec, constraint, catalogs, reqs, plan, env):
    return check_binding_reads(spec, constraint, catalogs, reqs, plan, env)[0]


def check_binding_reads(spec, constraint, catalogs, reqs, plan, env):
    """``check_binding`` and every cell key the evaluation read (``where`` included).

    The evaluation is a function of the requirements, the catalogs and the values of these
    cells only: any plan that agrees with ``plan`` on them gets the same finding."""
    c = spec.ctx(catalogs, reqs, plan)
    if 'where' in constraint:
        w = ev(constraint['where'], c, env)
        if w is False:
            return None, frozenset(c.reads)
    else:
        w = True
    r = ev(constraint['check'], c, env)
    if w is UNK and r is not True:
        r = UNK
    state = 'PASS' if r is True else 'FAIL' if r is False else 'UNKNOWN'
    scope = c.narrow if state == 'FAIL' and c.narrow else c.reads
    try:
        label = constraint.get('label', constraint['id']).format(**env)
    except (KeyError, IndexError):
        label = constraint.get('label', constraint['id'])
    return Finding(constraint['id'], tuple(sorted(env.items())), state, frozenset(scope),
                   constraint.get('hard', True), label), frozenset(c.reads)


def verify(spec, catalogs, reqs, plan, only=None):
    """All findings; ``only`` restricts to a list of (constraint, env) pairs."""
    pairs = only if only is not None else [(con, env) for con in spec.constraints
                                           for env in spec.bindings(con, catalogs, reqs)]
    findings = []
    for con, env in pairs:
        f = check_binding(spec, con, catalogs, reqs, plan, env)
        if f is not None:
            findings.append(f)
    return findings


def objective_value(spec, catalogs, reqs, plan):
    """Numeric objective of a plan, or None (no objective, or not computable)."""
    if spec.objective is None:
        return None
    v = ev(spec.objective['value'], spec.ctx(catalogs, reqs, plan), {})
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def rank(spec, catalogs, reqs, plan, findings):
    """Lexicographic badness: hard FAILs, hard UNKNOWNs, then the objective (lower is better).

    Without an objective this orders states exactly as ``score``. An objective that cannot
    be computed counts as the worst value.
    """
    s = score(findings)
    if spec.objective is None:
        return s
    v = objective_value(spec, catalogs, reqs, plan)
    if v is None:
        return s + (float('inf'),)
    return s + ((-v if spec.objective['sense'] == 'max' else v),)


def not_worse(spec, value, reference):
    """Objective of ``value`` at least as good as ``reference`` (True when there is no objective)."""
    if spec.objective is None:
        return True
    if value is None or reference is None:
        return False
    return value >= reference if spec.objective['sense'] == 'max' else value <= reference


def violation(spec, catalogs, reqs, plan, finding):
    """How far a hard FAIL is from passing, for a numeric comparison (0 when not measurable).

    The check (or the consequent of an ``implies``, or each part of an ``and``) of the form
    ``le/lt/ge/gt(a, b)`` with numbers on both sides counts ``a - b`` (``le``, ``lt``) or
    ``b - a`` (``ge``, ``gt``), at least 0. It lets a repair accept a trial that reduces an
    excess (a cost over the budget) before removing it, as the v3.4 TravelPlanner repair did
    with the budget excess. Not used by the kernel or by any certificate."""
    if finding.state != 'FAIL' or not finding.hard:
        return 0
    con = next((c for c in spec.constraints if c['id'] == finding.cid), None)
    if con is None:
        return 0
    c, env = spec.ctx(catalogs, reqs, plan), dict(finding.binding)

    def number(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    def amount(x):
        if not isinstance(x, list) or not x:
            return None
        op = x[0]
        if op in ('le', 'lt', 'ge', 'gt') and len(x) == 3:
            try:
                a, b = ev(x[1], c, env), ev(x[2], c, env)
            except Exception:
                return None
            if not (number(a) and number(b)):
                return None
            return max(0, a - b) if op in ('le', 'lt') else max(0, b - a)
        if op == 'implies' and len(x) == 3:
            return amount(x[2])
        if op == 'and':
            parts = [amount(y) for y in x[1:]]
            return sum(p for p in parts if p is not None) if any(p is not None for p in parts) else None
        return None

    return amount(con['check']) or 0


def score(findings):
    """Lexicographic badness: hard FAILs, then UNKNOWNs (lower is better)."""
    return (sum(f.state == 'FAIL' and f.hard for f in findings),
            sum(f.state == 'UNKNOWN' and f.hard for f in findings))
