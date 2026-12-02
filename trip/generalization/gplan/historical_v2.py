"""Offline-only opt-in integration of the historical R4/P0 and R5/P1 policies.

Both policies share candidates, support, conservative invalidation and screen.
No evaluator feedback, model transport or benchmark-specific heuristics.
The existing gplan cost_aware baseline is deliberately not replaced.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from time import perf_counter

from .integration_v2 import (assert_fresh, closure_nodes, FreshnessError,
                             contract_findings, assert_contract_valid,
                             blocking_contract_errors)
from .model import RunStop
from .planner import Run
from .repair_policy_v2 import (Support, RetryState, admit, after_round,
                               candidate_options, finding_support, rank_candidates,
                               record_attempt, previous_attempt_feedback)
from .verify import score, verify


@dataclass
class HistoricalResult:
    plan: dict
    findings: list
    registry: object
    trace: list = field(default_factory=list)
    status: str = 'unresolved'
    certified: bool = False
    certificate: object = None          # kernel Verdict with claims (a)-(e)
    qualification_source: str | None = None
    calls: int = 0
    units_in: int = 0          # Meter character units; NOT provider tokens
    units_out: int = 0         # Meter character units; NOT provider tokens

    @property
    def operational_pass(self):
        return score(self.findings) == (0, 0)


def _support(run, finding):
    """Merge declared DAG support with all prior observed artifact dependencies."""
    graph = run.graph
    initial = finding_support(graph, finding)
    current = run.registry.current()
    seen = set()
    stack = [c for c in finding.scope if c in current]
    while stack:
        c = stack.pop()
        if c in seen:
            continue
        seen.add(c)
        stack.extend(r.identity for r in current[c].inputs() if r.identity not in seen)
    producers = {graph.cell_node[c] for c in seen
                 if c in graph.cell_node and
                 not graph.nodes[graph.cell_node[c]].deterministic}
    mapped = all(c in current for c in finding.scope)
    return Support(frozenset(set(initial.producers) | producers),
                   initial.complete and mapped,
                   initial.reason if not initial.complete else
                   ('unmapped_finding_scope' if not mapped else ''))


def _legacy_recovery(result, planner, run, audit, evidence):
    """The pre-kernel A4 instance certificate (kept as one qualification source)."""
    if (audit is None or evidence is None or not result.operational_pass
            or run.graph_audit is None or not run.graph_audit.certifiable):
        return False
    try:
        assert_contract_valid(run)
    except FreshnessError:
        return False
    from .spec_guard_v2 import recovered_is_certified
    return recovered_is_certified(
        result.findings, audit, spec=planner.spec, catalogs=run.catalogs,
        reqs=run.reqs, plan=result.plan, graph=run.graph, evidence=evidence,
        policy='conservative', runtime=run,
    )


def _process_contract(run, spec):
    """Claim (d): the tracked execution is fresh and every reply met its contract."""
    if run.graph_audit is None or not run.graph_audit.certifiable:
        return False
    try:
        assert_fresh(run, spec, run.plan, run.graph.cell_node)
        assert_contract_valid(run)
    except FreshnessError:
        return False
    except Exception:
        return False
    return True


def _audit_recovery(result, planner, run, audit, evidence, qualification=None):
    """Final certificate: the trusted kernel verdict plus claims (c) and (d).

    ``certified`` needs the kernel's OPERATIONAL_PASS (it re-derives every
    finding and derived cell and blocks on failed extractions), a qualified
    spec -- per spec hash (``qualification``) or the legacy per-instance A4
    audit -- and a valid process contract. The legacy certificate can no
    longer certify on its own.
    """
    from .kernel_bridge import bundle_for, certificate, certify
    bundle = bundle_for(planner.spec, run, result.plan)
    verdict = certify(bundle)
    legacy = _legacy_recovery(result, planner, run, audit, evidence)
    by_hash = qualification is not None and qualification.covers(planner.spec)
    process = legacy or _process_contract(run, planner.spec)
    result.certificate = certificate(verdict, bundle=bundle, spec_qualified=legacy or by_hash,
                                     process_contract=process)
    result.qualification_source = 'instance_audit' if legacy else 'spec_hash' if by_hash else None
    return result.certificate.state == 'CERTIFIED_UNDER_ASSUMPTIONS'


def repair_historical(planner, run, *, policy='P1', call_budget=12,
                      max_rounds=12, audit=None, evidence=None, qualification=None,
                      acceptance='count', screening=False, backjump=False,
                      retire_unchanged=False, worsened_feedback=False,
                      swap_on_collision=False, suffix_escalation=False):
    """Attempt conservative selective repair of a *recorded* DAG S0.

    The wallet counts actual model invocations, including failed/discarded
    rounds. The candidate C is an upper bound on generative-node invocations,
    checked against remaining wallet before dispatch. Character units are not
    token estimates. A full operational PASS is not a certified recovery until
    the independently evidenced A4 gate also approves the current snapshot.
    """
    if policy not in ('P0', 'P1'):
        raise ValueError('historical policy must be P0 or P1')
    # Phase 4 search options (defaults reproduce the historical R4/R5 loop):
    # acceptance='dominance' accepts a trial only if no hard finding worsens, one
    # improves and the objective does not regress (I9, CE6); screening=True drops
    # candidates with a kernel-checked Kleene proof (I10); backjump=True escalates
    # to the smallest upstream intervention when every ordinary candidate is
    # proven useless. None of them affects how a certificate is decided.
    # Options of the v3.4 TravelPlanner repair (opt-in, 24/11/2026; the defaults reproduce the
    # earlier loop): acceptance='graded' accepts a strict lexicographic improvement of (hard
    # FAILs, hard UNKNOWNs, total excess of the failing numeric comparisons); retire_unchanged
    # sets aside an invalidation closure whose trial left its cells unchanged, until the next
    # accepted trial; worsened_feedback tells the next attempt which checks the discarded one
    # broke. Every accepted plan is still verified, and certified only by the kernel.
    # Moves beyond a single cell (opt-in, 25/11/2026; gplan/repair_moves.py): swap_on_collision
    # lets a step under a declared ``distinct`` take a value used elsewhere and swaps the two;
    # suffix_escalation reopens the decisions from the earliest upstream producer of a FAIL
    # after repeated non-accepted trials or when no ordinary candidate is admitted.
    if acceptance not in ('count', 'dominance', 'graded'):
        raise ValueError('acceptance must be count, dominance or graded')
    if not isinstance(call_budget, int) or call_budget < 0:
        raise ValueError('call_budget must be a nonnegative integer')
    if not isinstance(max_rounds, int) or max_rounds < 0:
        raise ValueError('max_rounds must be a nonnegative integer')
    if not planner.track_provenance or getattr(run, 'registry', None) is None:
        raise FreshnessError('historical policy requires tracked DAG construction, not direct/global')
    if planner.context_provenance != run.context_provenance:
        raise ValueError('repair planner and S0 must record decision context the same way '
                         f'({planner.context_provenance} vs {run.context_provenance})')
    spec, graph = planner.spec, run.graph
    best = Run(run.query, run.catalogs, run.reqs, graph, dict(run.plan),
               registry=run.registry, external_fingerprint=run.external_fingerprint,
               graph_audit=run.graph_audit,
               output_contracts=dict(run.output_contracts),
               extraction=run.extraction, context_provenance=run.context_provenance)
    assert_fresh(best, spec, best.plan, graph.cell_node)
    findings = verify(spec, run.catalogs, run.reqs, best.plan) + contract_findings(best)
    result = HistoricalResult(dict(best.plan), findings, best.registry)
    spent, retry, previous = 0, RetryState(), None
    retired = set()
    groups, stalled = {}, 0
    if swap_on_collision or suffix_escalation:
        from . import repair_moves as moves
    if swap_on_collision:
        groups = moves.group_nodes(graph, moves.distinct_slots(spec))
        groups = {s: n for s, n in groups.items() if len(n) > 1}

    def graded_key(plan, found):
        from .verify import violation
        return tuple(score(found)) + (sum(violation(spec, run.catalogs, run.reqs, plan, f) for f in found),)

    for round_ in range(1, max_rounds + 1):
        if score(findings) == (0, 0):
            result.status = 'operational_pass'
            break
        hooks = {}
        if screening:
            from .repair_kernel import kleene_screen, kleene_validate
            hooks = dict(screen=kleene_screen(spec, best, best.plan, graph),
                         validate_proof=kleene_validate(spec, best, best.plan, graph))
        batch = candidate_options(
            graph, findings,
            invalidation=lambda target: closure_nodes(best, spec, target),
            support=lambda finding: _support(best, finding), **hooks,
        )
        ranked = rank_candidates(batch, policy)
        if retire_unchanged and retired:
            from .repair_policy_v2 import CandidateBatch
            ranked = CandidateBatch(tuple(c for c in ranked.options if frozenset(c.invalid) not in retired),
                                    ranked.unresolved, ranked.diagnostics)
        chosen, reason = admit(ranked, call_budget - spent, retry)
        jumped = escalated = False
        escalation_note = None
        if suffix_escalation and chosen is not None and stalled >= moves.SUFFIX_AFTER:
            suffix, escalation_note = moves.suffix_candidate(
                graph, findings, lambda target: closure_nodes(best, spec, target), call_budget - spent)
            if suffix is not None:
                chosen, escalated, stalled = suffix, True, 0
        if chosen is None and backjump and reason in (
                'no_localizable_target', 'candidates_exhausted', 'wallet_insufficient_for_candidates'):
            from .repair_kernel import backjump_candidate
            from .repair_policy_v2 import MAX_ATTEMPTS
            exhausted = {t for t, n in retry.counts if n >= MAX_ATTEMPTS}
            chosen, notes = backjump_candidate(
                spec, best, best.plan, graph, findings,
                lambda target: closure_nodes(best, spec, target), call_budget - spent, exhausted)
            jumped = chosen is not None
            if not jumped:
                result.trace.append(dict(round=round_, status='backjump_none', notes=list(notes)))
        if chosen is None and suffix_escalation:
            suffix, escalation_note = moves.suffix_candidate(
                graph, findings, lambda target: closure_nodes(best, spec, target), call_budget - spent)
            if suffix is not None:
                chosen, escalated, stalled = suffix, True, 0
        if chosen is None:
            result.status = reason
            result.trace.append(dict(round=round_, status=reason,
                                     unresolved=list(batch.unresolved),
                                     remaining_calls=call_budget-spent))
            break
        retry = record_attempt(retry, chosen)  # before any model dispatch
        cleared = set(chosen.invalid)
        trial_plan = {c: v for c, v in best.plan.items()
                      if graph.cell_node.get(c) not in cleared}
        trial = Run(best.query, best.catalogs, best.reqs, graph, trial_plan,
                    registry=best.registry,
                    external_fingerprint=best.external_fingerprint,
                    graph_audit=best.graph_audit,
                    output_contracts=dict(best.output_contracts),
                    extraction=best.extraction, context_provenance=best.context_provenance)
        before = planner.model.snapshot()
        start = perf_counter()
        error = None
        swaps = []
        try:
            # A stale cost estimate must never authorize more dispatches than
            # the remaining wallet. Count thrown/uncertain attempts as spent.
            with planner.model.limit_calls(min(chosen.cost, call_budget - spent)):
                for nid in chosen.invalid:
                    node = graph.nodes[nid]
                    # an escalated suffix step sees every open finding: its cause may be downstream
                    feedback = [planner.feedback_text(best, best.plan, f) for f in findings
                                if f.hard and f.state in ('FAIL', 'UNKNOWN')
                                and (escalated and not node.deterministic or f.scope & set(node.cells))]
                    if previous is not None and nid in chosen.targets:
                        feedback.append(previous_attempt_feedback(nid, previous))
                    note = moves.swap_note(spec, graph, trial_plan, node, groups) if groups else None
                    if note is not None:
                        feedback.append(note)
                    planner.run_node(trial, trial_plan, node, feedback)
                swaps = (moves.apply_swaps(planner, trial, trial_plan, best.plan, graph, groups, chosen,
                                           lambda target: closure_nodes(best, spec, target))
                         if groups else [])
            invalid = [f"{e['node']}: {msg}" for e in trial.events
                       for msg in blocking_contract_errors(e.get('errors', ()))]
            if invalid:
                raise ValueError('invalid_output: ' + '; '.join(invalid)[:200])
            assert_fresh(trial, spec, trial_plan, graph.cell_node)
            trial_findings = (verify(spec, run.catalogs, run.reqs, trial_plan)
                              + contract_findings(trial))
        except RunStop:
            raise           # the infrastructure stopped the run: not a rejected trial
        except Exception as exc:
            # Any unexpected reply, transport error or uncertain POST is
            # a rejected trial. The original S0/best state stays immutable.
            error = type(exc).__name__ + ': ' + str(exc)[:240]
            trial_findings = None

        after = planner.model.snapshot()
        calls = after['total_calls'] - before['total_calls']
        spent += calls
        result.calls = spent
        result.units_in += after['units_in'] - before['units_in']
        result.units_out += after['units_out'] - before['units_out']
        elapsed = perf_counter() - start
        if calls > chosen.cost or spent > call_budget:
            raise FreshnessError('actual dispatch exceeded reserved generative wallet')
        old_score = score(findings)
        new_score = score(trial_findings) if trial_findings is not None else None
        worsened, improved = [], []
        if acceptance == 'dominance':
            accepted = False
            if error is None:
                from .repair_kernel import dominates, status_map
                from .verify import objective_value
                sense = spec.objective['sense'] if spec.objective is not None else None
                accepted, worsened, improved = dominates(
                    status_map(spec, trial, trial_plan, contract_findings(trial)),
                    status_map(spec, best, best.plan, contract_findings(best)),
                    objective_new=objective_value(spec, run.catalogs, run.reqs, trial_plan),
                    objective_old=objective_value(spec, run.catalogs, run.reqs, best.plan),
                    sense=sense)
        elif acceptance == 'graded':
            old_key = graded_key(best.plan, findings)
            new_key = graded_key(trial_plan, trial_findings) if trial_findings is not None else None
            accepted = error is None and new_key < old_key
        else:
            accepted = (error is None and new_score <= old_score)
        unchanged = all(trial_plan.get(c) == best.plan.get(c) for nid in chosen.invalid
                        for c in graph.nodes[nid].cells) and not any(s['applied'] for s in swaps)
        broke = []
        if worsened_feedback and trial_findings is not None and not accepted:
            before_bad = {f.ident for f in findings if f.hard and f.state in ('FAIL', 'UNKNOWN')}
            broke = [dict(constraint=f.label, state=f.state,
                          symptom_producers=sorted({graph.cell_node[c] for c in f.scope if c in graph.cell_node}))
                     for f in trial_findings if f.hard and f.state in ('FAIL', 'UNKNOWN') and f.ident not in before_bad]
        result.trace.append(dict(
            round=round_, policy=policy, targets=list(chosen.targets),
            invalid=list(chosen.invalid), utility=chosen.utility,
            cost_estimate=chosen.cost, calls=calls,
            units_in=after['units_in']-before['units_in'],
            units_out=after['units_out']-before['units_out'],
            elapsed_seconds=elapsed,
            before=list(old_score), after=list(new_score) if new_score else None,
            accepted=accepted, error=error, remaining_calls=call_budget-spent,
            **({'acceptance': acceptance, 'worsened': worsened, 'improved': improved}
               if acceptance == 'dominance' else {}),
            **({'backjump': True} if jumped else {}),
            **({'screened_out': list(chosen.screened_out)} if screening else {}),
            **({'graded_before': [str(x) for x in old_key], 'graded_after': [str(x) for x in new_key]
                if new_key is not None else None} if acceptance == 'graded' else {}),
            **({'unchanged': unchanged, 'retired_closures': len(retired)} if retire_unchanged else {}),
            **({'swaps': swaps} if swap_on_collision else {}),
            **({'escalated': escalated, 'escalation': escalation_note} if suffix_escalation else {}),
        ))
        stalled = 0 if accepted else stalled + 1
        if retire_unchanged:
            if accepted:
                retired.clear()
            elif unchanged and error is None:
                retired.add(frozenset(chosen.invalid))
        if accepted:
            if acceptance in ('dominance', 'graded'):
                retry = RetryState((), retry.epoch + 1)  # dominance is strict progress
                previous = None
            else:
                retry = after_round(retry, old_score, new_score, accepted=True)
                previous = None if new_score < old_score else dict(
                    round=round_, reason='no_strict_progress', worsened=[])
            best, findings = trial, trial_findings
        else:
            previous = dict(round=round_, reason='invalid_output' if error else 'regression',
                            identity=chosen.targets[0], output=None,
                            validator_reason=error, worsened=broke)
        if spent >= call_budget:
            result.status = 'call_budget_exhausted'
            break
    else:
        result.status = 'max_rounds_exhausted'

    result.plan = dict(best.plan)
    result.findings = findings
    result.registry = best.registry
    assert_fresh(best, spec, best.plan, graph.cell_node)
    if result.operational_pass:
        result.status = 'operational_pass'
    result.certified = _audit_recovery(result, planner, best, audit, evidence, qualification)
    if result.operational_pass and not result.certified:
        result.status = 'operational_pass_not_certified'
    return result
