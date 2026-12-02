"""Pure, domain-independent candidate policy port of historical R4/R5.

Historical source: core/repair_v30.py (R4=P0, R5=P1), with separately
labelled v3.4 progress and v2.4 previous-attempt primitives. This module
does NOT execute a repair, verify a plan, or certify dependency provenance.

The caller supplies the conservative invalidation closure. In particular,
Graph.descendants alone is NOT a substitute for observed dependencies and
co-output closure in applications that need those guarantees.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Any, Callable, Iterable, Mapping

EPSILON = 0.5
MAX_ATTEMPTS = 2


@dataclass(frozen=True)
class Support:
    """Generative candidate producers for one finding.

    complete=False means that support localization is untrusted; all repairable
    producers are conservatively considered. This is *not* a repairability claim.
    """
    producers: frozenset[str]
    complete: bool = True
    reason: str = ""


@dataclass(frozen=True)
class ExclusionProof:
    """An advisory witness, not a certificate until independently checked."""
    reason: str
    evidence: Any


@dataclass(frozen=True)
class Candidate:
    targets: tuple[str, ...]
    positions: tuple[int, ...]
    invalid: tuple[str, ...]
    cost: int
    utility: int
    findings: tuple[str, ...]
    screened_out: tuple[str, ...]


@dataclass(frozen=True)
class CandidateBatch:
    options: tuple[Candidate, ...]
    unresolved: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()

    @property
    def complete_localization(self) -> bool:
        return not self.unresolved


@dataclass(frozen=True)
class RetryState:
    """Attempts are counted since the last *strict improvement*, as in v3.0."""
    counts: tuple[tuple[tuple[str, ...], int], ...] = ()
    epoch: int = 0

    def count(self, targets: Iterable[str]) -> int:
        return dict(self.counts).get(tuple(targets), 0)


def finding_id(finding: Any) -> str:
    """Accept either gplan Finding or a historical-style finding mapping."""
    if isinstance(finding, Mapping):
        return str(finding.get("id", finding.get("ident", "")))
    return str(getattr(finding, "ident", getattr(finding, "id", "")))


def _field(finding: Any, name: str, default: Any = None) -> Any:
    return finding.get(name, default) if isinstance(finding, Mapping) else getattr(finding, name, default)


def _blocking(finding: Any) -> bool:
    # Unknown-by-construction is an external, predeclared verifier policy.
    return bool(_field(finding, "hard", True)) and _field(finding, "state") in ("FAIL", "UNKNOWN")


def finding_support(
    graph: Any, finding: Any, *, symptom_producers: Iterable[str] = ()
) -> Support:
    """Generative owners of finding scope and all their generative ancestors.

    Native gplan scopes name cells; historical scopes may name artifact/node IDs.
    The caller must provide an explicit Support (including co-output/observed
    provenance) if these declared graph relationships are insufficient.
    """
    owners = set(symptom_producers) | set(_field(finding, "symptom_producers", ()) or ())
    missing = []
    for scope_item in _field(finding, "scope", ()) or ():
        if scope_item in graph.nodes:
            owners.add(scope_item)
        elif scope_item in graph.cell_node:
            owners.add(graph.cell_node[scope_item])
        else:
            missing.append(str(scope_item))
    parents: dict[str, set[str]] = {nid: set() for nid in graph.nodes}
    for a, b in graph.edges | graph.guard_edges:
        if a not in graph.nodes or b not in graph.nodes:
            missing.append(f"edge:{a}->{b}")
        else:
            parents[b].add(a)
    seen: set[str] = set()
    frontier = set(owners)
    while frontier:
        node = frontier.pop()
        if node in seen:
            continue
        seen.add(node)
        if node not in graph.nodes:
            missing.append(f"producer:{node}")
            continue
        frontier.update(parents[node] - seen)
    producers = frozenset(n for n in seen if n in graph.nodes and not graph.nodes[n].deterministic)
    return Support(producers, not missing and bool(owners), ",".join(sorted(missing)) or
                   ("scope_has_no_owner" if not owners else ""))


def candidate_options(
    graph: Any,
    findings: Iterable[Any],
    *,
    invalidation: Callable[[frozenset[str]], Iterable[str]],
    repairable: Iterable[str] | None = None,
    support: Callable[[Any], Support] | None = None,
    symptom_producers: Mapping[str, Iterable[str]] | None = None,
    screen: Callable[[Any, frozenset[str], frozenset[str]], ExclusionProof | None] | None = None,
    validate_proof: Callable[[Any, frozenset[str], frozenset[str], ExclusionProof], bool] | None = None,
) -> CandidateBatch:
    """Construct the shared historical R4/R5 universe, singles and intra-finding pairs.

    U counts potentially affected *blocking* findings, not guaranteed repairs.
    A screen exclusion takes effect only with a concrete proof independently
    validated by the supplied validate_proof hook. All uncertainty fails open.
    A completely unmapped scope is reported as unresolved instead of silently
    claiming a localizable repair.
    """
    order = tuple(graph.order)
    if len(set(order)) != len(order) or set(order) != set(graph.nodes):
        raise ValueError("graph order must list every node exactly once")
    position = {nid: i for i, nid in enumerate(order)}
    allowed = (set(repairable) if repairable is not None else
               {nid for nid in order if not graph.nodes[nid].deterministic})
    if not allowed <= set(graph.nodes) or any(graph.nodes[n].deterministic for n in allowed):
        raise ValueError("repairable must contain only graph generative nodes")
    symptom_producers = symptom_producers or {}
    blocking = tuple(f for f in findings if _blocking(f))
    if len({finding_id(f) for f in blocking}) != len(blocking):
        raise ValueError("blocking finding IDs must be unique")

    unresolved: set[str] = set()
    diagnostics: set[str] = set()
    sets: set[frozenset[str]] = set()
    for f in blocking:
        fid = finding_id(f)
        supplied = (support(f) if support is not None else
                    finding_support(graph, f, symptom_producers=symptom_producers.get(fid, ())))
        if not isinstance(supplied, Support):
            raise TypeError("support hook must return Support with explicit completeness")
        unknown = set(supplied.producers) - set(graph.nodes)
        if unknown:
            diagnostics.add(f"{fid}:unknown_support_nodes:{','.join(sorted(unknown))}")
        if not supplied.complete:
            unresolved.add(fid)
            diagnostics.add(f"{fid}:support_unknown:{supplied.reason or 'incomplete'}")
        # Do not hard-prune an incompletely localized cause.
        pool = allowed if not supplied.complete else set(supplied.producers) & allowed
        ordered = sorted(pool, key=position.__getitem__)
        for size in (1, 2):
            sets.update(frozenset(c) for c in combinations(ordered, size))

    options: list[Candidate] = []
    for targets in sets:
        ordered = tuple(sorted(targets, key=position.__getitem__))
        closure = frozenset(invalidation(frozenset(ordered)))
        if not set(ordered) <= closure or not closure <= set(graph.nodes):
            raise ValueError("invalidation must include all targets and only known graph nodes")
        invalid = tuple(n for n in order if n in closure)
        cost = sum(not graph.nodes[n].deterministic for n in invalid)
        if cost <= 0:
            raise ValueError("a generative candidate cannot have zero generative invocations")
        affected = set(invalid)
        affected.update(cell for n in invalid for cell in graph.nodes[n].cells)
        useful: list[str] = []
        excluded: list[str] = []
        for f in blocking:
            fid = finding_id(f)
            if not affected.intersection(_field(f, "scope", ()) or ()):
                continue
            proof = screen(f, frozenset(ordered), closure) if screen else None
            certified = False
            if proof is not None:
                if not isinstance(proof, ExclusionProof) or not proof.reason.strip():
                    diagnostics.add(f"{fid}:invalid_screen_witness")
                elif validate_proof is None:
                    diagnostics.add(f"{fid}:unverified_screen_witness")
                else:
                    try:
                        certified = (validate_proof(f, frozenset(ordered), closure, proof) is True)
                    except Exception:
                        diagnostics.add(f"{fid}:proof_validator_error")
                    if not certified:
                        diagnostics.add(f"{fid}:screen_not_certified")
            (excluded if certified else useful).append(fid)
        # Historical R4/R5 both remove candidates with U=0.
        if useful:
            options.append(Candidate(ordered, tuple(position[n] for n in ordered),
                                     invalid, cost, len(useful), tuple(sorted(useful)),
                                     tuple(sorted(excluded))))
    return CandidateBatch(tuple(sorted(options, key=lambda c: (len(c.targets), c.positions))),
                          tuple(sorted(unresolved)), tuple(sorted(diagnostics)))


def rank_candidates(
    options: Iterable[Candidate] | CandidateBatch, policy: str
) -> tuple[Candidate, ...] | CandidateBatch:
    """P0=R4 or P1=R5, preserving localization metadata when given a batch.

    Pass the CandidateBatch from candidate_options directly to this function
    and then to admit. Flattening to options discards unresolved findings.
    The ranking and candidate universe are identical for both input forms.
    """
    batch = options if isinstance(options, CandidateBatch) else None
    candidates = batch.options if batch is not None else options
    if policy == "P0":
        ordered = tuple(sorted(candidates, key=lambda c: (-c.utility, len(c.targets), c.positions)))
    elif policy == "P1":
        ordered = tuple(sorted(candidates, key=lambda c: (-c.utility / (c.cost + EPSILON),
                                                         len(c.targets), c.positions)))
    else:
        raise ValueError("policy must be P0 or P1; gplan cost_aware is not historical R5")
    return CandidateBatch(ordered, batch.unresolved, batch.diagnostics) if batch is not None else ordered


def admit(
    ranked: Iterable[Candidate] | CandidateBatch, remaining_calls: int, retry: RetryState,
    *, output_remaining: int | None = None,
    output_reservation: Callable[[Candidate], int] | None = None,
    unresolved: Iterable[str] = (),
) -> tuple[Candidate | None, str | None]:
    """First affordable candidate below MAX_ATTEMPTS, as in historical _choose.

    A batch with unresolved hard findings returns localization_incomplete,
    *even if* some candidates were found. This is an escalation signal, never
    an UNSAT or final no-localizable-target verdict. Prefer passing the full
    CandidateBatch through rank_candidates; callers passing a plain tuple must
    explicitly supply any unresolved finding IDs.

    Optional output reservation adds a conservative gate; it is NOT part of the
    original R4/R5 ranking. Caller debits actual dispatched calls, including
    partial/discarded rounds, and enforces time/input budgets separately.
    """
    if remaining_calls < 0 or (output_remaining is not None and output_remaining < 0):
        raise ValueError("remaining wallet cannot be negative")
    if isinstance(ranked, CandidateBatch):
        unresolved = (*ranked.unresolved, *unresolved)
        ranked = ranked.options
    # Incomplete localization takes precedence over exhausted targets and wallet.
    if tuple(unresolved):
        return None, "localization_incomplete"
    ranked = tuple(ranked)
    if not ranked:
        return None, "no_localizable_target"
    open_ = tuple(c for c in ranked if retry.count(c.targets) < MAX_ATTEMPTS)
    if not open_:
        return None, "candidates_exhausted"
    for c in open_:
        if c.cost > remaining_calls:
            continue
        if output_remaining is not None:
            if output_reservation is None:
                raise ValueError("output_reservation required when output_remaining supplied")
            reserved = output_reservation(c)
            if not isinstance(reserved, int) or reserved < 0:
                raise ValueError("output reservation must be a nonnegative integer")
            if reserved > output_remaining:
                continue
        return c, None
    return None, "wallet_insufficient_for_candidates"


def record_attempt(retry: RetryState, candidate: Candidate) -> RetryState:
    """Call before a dispatch, even when the round later fails validation."""
    counts = dict(retry.counts)
    counts[candidate.targets] = counts.get(candidate.targets, 0) + 1
    return RetryState(tuple(sorted(counts.items())), retry.epoch)


def accept_score(best: tuple[int, int], trial: tuple[int, int], *, strict: bool = False) -> bool:
    """v3.0 accepts equality; v3.4 with strict_repair_progress rejects equality."""
    return trial < best if strict else trial <= best


def after_round(
    retry: RetryState, best_score: tuple[int, int], trial_score: tuple[int, int],
    *, accepted: bool
) -> RetryState:
    """Only strict improvement of accepted best state resets the retry wallet."""
    return RetryState((), retry.epoch + 1) if accepted and trial_score < best_score else retry


def previous_attempt_feedback(node: str, last: Mapping[str, Any] | None) -> dict | None:
    """Port of repair_best._previous_attempt; payload supplied by episode owner."""
    if last is None:
        return None
    out: dict[str, Any] = {
        "round": last["round"], "discarded_because": last["reason"],
        "note": ("That attempt was discarded and the plan was restored to the best state; "
                 "produce a different correction that avoids what made it worse."),
    }
    if last["reason"] == "invalid_output":
        if last["identity"] == node:
            out.update(your_rejected_output=last["output"], validator_reason=last["validator_reason"])
        else:
            out["invalid_producer"] = last["identity"]
    else:
        out["worsened_findings"] = [
            f for f in last.get("worsened", ()) if node in f.get("symptom_producers", ())
        ]
    return out


def retire_unchanged_closure(
    retry: RetryState, ranked: Iterable[Candidate], chosen: Candidate, *,
    unchanged: bool
) -> tuple[RetryState, tuple[tuple[str, ...], ...]]:
    """Disabled v3.4 optimization; retained as a harmless compatibility shim.

    Sharing an invalidation closure does not make interventions equivalent.
    Even an unchanged result from one LLM attempt does not show the same target
    cannot produce a different result on its next historical retry. No target
    is retired here. Any future retirement requires a separate, sound proof
    about the *individual intervention*, not merely a closure/value comparison.
    """
    return retry, ()
