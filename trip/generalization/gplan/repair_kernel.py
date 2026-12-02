"""Kernel-backed repair search: dominance acceptance, Kleene screening, conflict backjump.

Phase 4. Outside the trusted base: these functions only *steer* the search.
Every certificate is still decided by ``kernel.certify`` on the final plan, so a
bug here can cost calls or recoveries, never produce a false certificate.

* Dominance (I9): a trial is accepted only if no hard finding gets worse
  (PASS < UNKNOWN < FAIL), at least one gets strictly better, and the objective
  does not regress. A count tuple would rank five UNKNOWNs above one FAIL (CE6).
* Kleene screening (I10): if a FAIL finding is still FAIL once every cell of a
  candidate's closure is UNKNOWN, no output of that candidate can repair it
  (monotonicity, I1). The proof is re-checked by an independent kernel run.
  Findings whose constraint, or any derivation, uses a non-monotone operator
  are never screened (fail-open).
* Conflict backjump: when screening proves that no ordinary candidate can
  repair a FAIL finding, search the smallest set of its upstream producers whose
  masking makes it no longer FAIL, bounded in size and by the wallet. This is
  a targeted escalation, not a global replan.
"""
from itertools import combinations

from .kernel import Bundle, NON_MONOTONE_OPS, findings as kernel_findings
from .kernel_bridge import records_for
from .repair_policy_v2 import Candidate, ExclusionProof, finding_id

STATE_RANK = {'PASS': 0, 'UNKNOWN': 1, 'FAIL': 2}
BACKJUMP_MAX_TARGETS = 3
BACKJUMP_MAX_SUBSETS = 256


def _ident(f):
    return f.cid + ''.join(f':{v}' for _, v in f.binding)


# Dominance ------------------------------------------------------------------

def status_map(spec, run, plan, extra_findings=()):
    """Hard finding ident -> state, from the kernel plus contract findings."""
    recs = records_for(spec, run.reqs, getattr(run, 'extraction', None), getattr(run, 'query', None))
    fs, _ = kernel_findings(spec, run.catalogs, recs, plan)
    out = {_ident(f): f.state for f in fs if f.hard}
    for f in extra_findings:
        if f.hard:
            out[finding_id(f)] = max(out.get(finding_id(f), 'PASS'), f.state, key=STATE_RANK.__getitem__)
    return out


def dominates(new, old, *, objective_new=None, objective_old=None, sense=None):
    """(accepted, worsened idents, improved idents)."""
    keys = set(new) | set(old)
    worse = sorted(k for k in keys if STATE_RANK[new.get(k, 'PASS')] > STATE_RANK[old.get(k, 'PASS')])
    better = sorted(k for k in keys if STATE_RANK[new.get(k, 'PASS')] < STATE_RANK[old.get(k, 'PASS')])
    objective_ok = True
    if sense is not None:
        if objective_new is None:
            objective_ok = objective_old is None
        elif objective_old is not None:
            objective_ok = objective_new >= objective_old if sense == 'max' else objective_new <= objective_old
    return (not worse and bool(better) and objective_ok), worse, better


# Kleene screening -------------------------------------------------------------

def _uses(expr, ops):
    if isinstance(expr, list):
        if expr and isinstance(expr[0], str) and expr[0] in ops:
            return True
        return any(_uses(x, ops) for x in expr)
    return False


def screenable(spec, constraint):
    """Monotone fragment only: the constraint and every derivation avoid known/known_or."""
    if _uses(constraint.get('check'), NON_MONOTONE_OPS) or _uses(constraint.get('where'), NON_MONOTONE_OPS):
        return False
    return not any(s.derive is not None and _uses(s.derive, NON_MONOTONE_OPS) for s in spec.slots.values())


def _masked_state(spec, run, plan, graph, ident, closure):
    masked_cells = {c for n in closure for c in graph.nodes[n].cells}
    masked = {c: v for c, v in plan.items() if c not in masked_cells}
    recs = records_for(spec, run.reqs, getattr(run, 'extraction', None), getattr(run, 'query', None))
    fs, _ = kernel_findings(spec, run.catalogs, recs, masked)
    states = [f.state for f in fs if f.hard and _ident(f) == ident]
    return states[0] if states else None, sorted(masked_cells)


def kleene_screen(spec, run, plan, graph):
    """``screen`` hook for candidate_options: an ExclusionProof or None."""
    by_id = {c['id']: c for c in spec.constraints}

    def screen(finding, targets, closure):
        ident = finding_id(finding)
        con = by_id.get(getattr(finding, 'cid', None))
        if con is None or getattr(finding, 'state', None) != 'FAIL' or not screenable(spec, con):
            return None
        state, masked = _masked_state(spec, run, plan, graph, ident, closure)
        if state != 'FAIL':
            return None
        return ExclusionProof('kleene_monotone_fail', dict(ident=ident, masked=masked))
    return screen


def kleene_validate(spec, run, plan, graph):
    """``validate_proof`` hook: an independent kernel re-check of the witness."""
    by_id = {c['id']: c for c in spec.constraints}

    def validate(finding, targets, closure, proof):
        con = by_id.get(getattr(finding, 'cid', None))
        if (proof.reason != 'kleene_monotone_fail' or con is None or not screenable(spec, con)
                or proof.evidence.get('ident') != finding_id(finding)):
            return False
        expected = sorted({c for n in closure for c in graph.nodes[n].cells})
        if proof.evidence.get('masked') != expected:
            return False
        state, _ = _masked_state(spec, run, plan, graph, finding_id(finding), closure)
        return state == 'FAIL'
    return validate


# Conflict backjump ------------------------------------------------------------

def backjump_candidate(spec, run, plan, graph, findings, invalidation, remaining_calls, tried=()):
    """Smallest affordable upstream intervention that can still repair a screened FAIL.

    Returns (Candidate or None, diagnostics). Candidates whose targets are in
    ``tried`` (retry-exhausted) are skipped.
    """
    by_id = {c['id']: c for c in spec.constraints}
    recs = records_for(spec, run.reqs, getattr(run, 'extraction', None), getattr(run, 'query', None))
    fs, _ = kernel_findings(spec, run.catalogs, recs, plan)
    position = {n: i for i, n in enumerate(graph.order)}
    best, notes = None, []
    for f in fs:
        if not f.hard or f.state != 'FAIL' or not screenable(spec, by_id[f.cid]):
            continue
        cells = set(f.reads.cells) | set(f.reads.derived_inputs)
        producers = sorted({graph.cell_node[c] for c in cells if c in graph.cell_node
                            and not graph.nodes[graph.cell_node[c]].deterministic},
                           key=position.__getitem__)
        explored = 0
        for size in range(1, min(BACKJUMP_MAX_TARGETS, len(producers)) + 1):
            for targets in combinations(producers, size):
                explored += 1
                if explored > BACKJUMP_MAX_SUBSETS:
                    break
                if tuple(targets) in tried:
                    continue
                closure = tuple(n for n in graph.order if n in set(invalidation(frozenset(targets))))
                cost = sum(not graph.nodes[n].deterministic for n in closure)
                if cost > remaining_calls:
                    continue
                state, _ = _masked_state(spec, run, plan, graph, _ident(f), closure)
                if state == 'FAIL':
                    continue  # still provably unrepairable
                cand = Candidate(tuple(targets), tuple(position[n] for n in targets), closure, cost,
                                 1, (_ident(f),), ())
                key = (cost, len(targets), cand.positions)
                if best is None or key < (best.cost, len(best.targets), best.positions):
                    best = cand
            if best is not None:
                break  # smallest size that works for this finding
        notes.append(f'{_ident(f)}:producers={len(producers)}:explored={explored}')
    return best, tuple(notes)
