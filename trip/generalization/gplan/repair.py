"""Generic blame and budgeted, cost-aware selective repair.

Blame: a FAIL finding names the cells it read; their producer nodes are the
suspects. A deterministic suspect is traced to its nearest generative ancestors
(a derived value is wrong only if its inputs are). Each option is a target set;
its closure is the targets plus every descendant, which must be recomputed.

Selectors rank options by (estimated) benefit and cost, with nothing
domain-specific: benefit = FAIL findings whose scope meets the closure (and
UNKNOWNs that the recomputation may resolve); cost = model calls of the closure.
With an objective in the spec, valid states are then improved step by step, and a state
is kept only if strictly better by (FAILs, UNKNOWNs, objective).
"""
from dataclasses import dataclass, field

from .model import RunStop
from .spec import references
from .verify import rank, score, verify

SELECTORS = {
    'coverage': lambda o: (-o['fails_hit'], -o['unknown_hit'], o['targets']),
    'cost_aware': lambda o: (-o['fails_hit'], o['calls'], -o['unknown_hit'], o['targets']),
    'ratio': lambda o: (-o['fails_hit'] / max(o['calls'], 1), o['calls'], o['targets']),
}


def _generative_sources(graph, nid):
    """Nearest non-deterministic ancestors of a node (itself if generative)."""
    if not graph.nodes[nid].deterministic:
        return {nid}
    edges = graph.edges | graph.guard_edges
    found, frontier, seen = set(), {nid}, set()
    while frontier:
        parents = {a for a, b in edges if b in frontier} - seen
        seen |= parents
        found |= {p for p in parents if not graph.nodes[p].deterministic}
        frontier = {p for p in parents if graph.nodes[p].deterministic}
    return found


def options(graph, findings, *, fallback_nodes=frozenset()):
    fails = [f for f in findings if f.state == 'FAIL' and f.hard]
    unknown = [f for f in findings if f.state == 'UNKNOWN' and f.hard]
    target_sets = set()
    for f in fails:
        suspects = set()
        for cell in f.scope:
            if cell in graph.cell_node:
                suspects |= _generative_sources(graph, graph.cell_node[cell])
        target_sets |= {frozenset([s]) for s in suspects}
        if len(suspects) > 1:
            target_sets.add(frozenset(suspects))
    out = []
    for targets in target_sets:
        closure = graph.descendants(targets)
        cells = {c for n in closure for c in graph.nodes[n].cells}
        calls = sum(1 for n in closure if not graph.nodes[n].deterministic and n not in (targets & fallback_nodes))
        out.append(dict(targets=sorted(targets), closure=sorted(closure, key=graph.order.index), calls=calls,
                        fails_hit=sum(bool(f.scope & cells) for f in fails),
                        unknown_hit=sum(bool(f.scope & cells) for f in unknown)))
    return out


@dataclass
class RepairResult:
    plan: dict
    findings: list
    trace: list = field(default_factory=list)

    @property
    def recovered(self):
        return score(self.findings)[0] == 0


def _fallback_capable(planner, graph):
    """Nodes whose every slot declares a preference: fillable without a model call."""
    spec = planner.spec
    return frozenset(n for n in graph.order if not graph.nodes[n].deterministic
                     and all(spec.slots[s].prefer and spec.slots[s].catalog for s in graph.nodes[n].slots))


def _improvement_options(planner, run, graph, plan, fallback_nodes):
    """Objective improvement, once no hard FAIL is left: one generative step at a time.

    Steps with an empty decided cell come first (filling one can add value, e.g. one more
    meeting), then steps whose cells the objective reads, then the others, in graph order.
    """
    spec = planner.spec
    reads = {cell for cell, _ in references(spec, spec.objective['value'], run.catalogs, run.reqs, {})}
    out = []
    for nid in graph.order:
        node = graph.nodes[nid]
        if node.deterministic:
            continue
        empty = any(plan.get(c) in (None, [], '') for c in node.cells)
        closure = graph.descendants({nid})
        calls = sum(1 for n in closure if not graph.nodes[n].deterministic and n not in fallback_nodes)
        out.append(dict(targets=[nid], closure=sorted(closure, key=graph.order.index), calls=calls,
                        priority=(not empty, not set(node.cells) & reads, graph.order.index(nid))))
    return sorted(out, key=lambda o: o['priority'])


def _objective_feedback(planner, run, plan):
    hint = planner.objective_hint(run, plan)
    return (f"No constraint is violated. Objective: {hint['sense']} {hint['label']}, current value "
            f"{hint['current']}. Change this step only if it makes the objective better and keeps every constraint.")


def repair(planner, run, selector='cost_aware', max_rounds=3, call_budget=None, fallback=False, improve_rounds=2):
    """Selective repair, then (if the spec has an objective) selective improvement.

    Up to ``max_rounds`` rounds remove hard FAILs; then up to ``improve_rounds`` rounds try
    to improve the objective. A new state is kept only if strictly better by ``rank``
    (FAILs, UNKNOWNs, objective); without an objective this is the plain score.
    """
    spec, graph = planner.spec, run.graph
    plan = dict(run.plan)
    findings = verify(spec, run.catalogs, run.reqs, plan)
    result = RepairResult(plan, findings)
    tried, improve_tried = set(), set()
    spent = fix_rounds = improve_used = 0
    fallback_nodes = _fallback_capable(planner, graph) if fallback else frozenset()
    while True:
        # improve only a plan without hard FAIL and without hard UNKNOWN: an UNKNOWN plan is not
        # valid, so it gets fix rounds like a failing one (check D2 of 24/11/2026)
        improving = score(findings) == (0, 0)
        if improving and (spec.objective is None or improve_used >= improve_rounds):
            break
        if not improving and fix_rounds >= max_rounds:
            break
        if improving:
            opts = [o for o in _improvement_options(planner, run, graph, plan, fallback_nodes)
                    if tuple(o['targets']) not in improve_tried]
        else:
            opts = [o for o in options(graph, findings, fallback_nodes=fallback_nodes)
                    if tuple(o['targets']) not in tried]
        if call_budget is not None:
            opts = [o for o in opts if spent + o['calls'] <= call_budget]
        round_ = fix_rounds + improve_used + 1
        if not opts:
            result.trace.append(dict(round=round_, phase='improve' if improving else 'fix',
                                     status='no_eligible_option'))
            break
        if improving:
            choice = opts[0]
            improve_tried.add(tuple(choice['targets']))
            improve_used += 1
        else:
            choice = min(opts, key=SELECTORS[selector])
            tried.add(tuple(choice['targets']))
            fix_rounds += 1
        before = planner.model.total_calls
        event_start = len(run.events)
        trial = {c: v for c, v in plan.items()
                 if graph.cell_node.get(c) not in set(choice['closure'])}
        old_rank = rank(spec, run.catalogs, run.reqs, plan, findings)
        try:
            with planner.model.limit_calls(choice['calls']):
                for nid in choice['closure']:
                    node = graph.nodes[nid]
                    if improving:
                        feedback = [_objective_feedback(planner, run, plan)] if nid in choice['targets'] else []
                    else:
                        feedback = [planner.feedback_text(run, plan, f) for f in findings
                                    if f.state == 'FAIL' and f.scope & set(node.cells)]
                    planner.run_node(run, trial, node, feedback,
                                     deterministic_choice=nid in choice['targets'] and nid in fallback_nodes)
            errors = [msg for event in run.events[event_start:]
                      for msg in event.get('errors', ())
                      if msg != 'no_candidates' and 'outside_pruned_candidates' not in msg]
            if errors:
                raise ValueError('invalid_output: ' + '; '.join(errors)[:200])
            new = verify(spec, run.catalogs, run.reqs, trial)
            new_rank = rank(spec, run.catalogs, run.reqs, trial, new)
        except RunStop:
            raise           # the infrastructure stopped the run: not a rejected trial
        except Exception as exc:
            spent += planner.model.total_calls - before
            result.trace.append(dict(round=round_, phase='improve' if improving else 'fix',
                                     selector=selector,
                                     **{k: v for k, v in choice.items() if k != 'priority'},
                                     actual_calls=planner.model.total_calls - before,
                                     before=list(old_rank), after=None, accepted=False,
                                     error='invalid_trial: ' + type(exc).__name__ + ': ' + str(exc)[:200]))
            continue
        accepted = new_rank < old_rank
        spent += planner.model.total_calls - before
        result.trace.append(dict(round=round_, phase='improve' if improving else 'fix', selector=selector,
                                 **{k: v for k, v in choice.items() if k != 'priority'},
                                 actual_calls=planner.model.total_calls - before,
                                 before=list(old_rank), after=list(new_rank), accepted=accepted))
        if accepted:
            plan, findings = trial, new
    result.plan, result.findings = plan, findings
    return result


def global_repair(planner, run, max_rounds=3, improve_rounds=2):
    """Baseline: the model rewrites the whole plan from the feedback (then, with an objective, to improve it)."""
    spec = planner.spec
    plan = dict(run.plan)
    findings = verify(spec, run.catalogs, run.reqs, plan)
    result = RepairResult(plan, findings)
    fix_rounds = improve_used = 0
    while True:
        # improve only a plan without hard FAIL and without hard UNKNOWN: an UNKNOWN plan is not
        # valid, so it gets fix rounds like a failing one (check D2 of 24/11/2026)
        improving = score(findings) == (0, 0)
        if improving and (spec.objective is None or improve_used >= improve_rounds):
            break
        if not improving and fix_rounds >= max_rounds:
            break
        if improving:
            improve_used += 1
        else:
            fix_rounds += 1
        current = type(run)(run.query, run.catalogs, run.reqs, run.graph, plan)
        before = planner.model.total_calls
        extra = [_objective_feedback(planner, run, plan)] if improving else []
        old_rank = rank(spec, run.catalogs, run.reqs, plan, findings)
        try:
            trial = planner.replan(current, findings, extra_feedback=extra)
            new = verify(spec, run.catalogs, run.reqs, trial)
            new_rank = rank(spec, run.catalogs, run.reqs, trial, new)
        except RunStop:
            raise           # the infrastructure stopped the run: not a rejected trial
        except Exception as exc:
            # A malformed/incomplete rewrite is never a successful repair.
            result.trace.append(dict(round=fix_rounds + improve_used,
                                     phase='improve' if improving else 'fix',
                                     selector='global', actual_calls=planner.model.total_calls - before,
                                     before=list(old_rank), after=None, accepted=False,
                                     error='invalid_replan: ' + type(exc).__name__ + ': ' + str(exc)[:200]))
            continue
        accepted = new_rank < old_rank
        result.trace.append(dict(round=fix_rounds + improve_used, phase='improve' if improving else 'fix',
                                 selector='global', actual_calls=planner.model.total_calls - before,
                                 before=list(old_rank), after=list(new_rank), accepted=accepted))
        if accepted:
            plan, findings = trial, new
    result.plan, result.findings = plan, findings
    return result
