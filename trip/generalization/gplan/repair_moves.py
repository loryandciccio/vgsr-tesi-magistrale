"""Repair moves beyond a single cell for R4/R5 (opt-in, 25/11/2026; docs/piano_riparazione_permutazioni_20261125.md).

On NATURAL PLAN Trip v1.3 the selective repair re-decided one or two ``city`` cells while the other
stops stayed fixed: under ``distinct_cities`` the only unused city was usually the current one, and
139 of 144 one-target trials of A_greedy guards R4-P0 left the plan unchanged. Two moves:

* F1, swap on collision (``swap_on_collision``): for a decision slot under a declared ``distinct``
  constraint, a repaired step may take a value used at another index; the two indices exchange
  their values and every derived cell downstream of the partner is recomputed. No model call.
* F2, suffix escalation (``suffix_escalation``): after ``SUFFIX_AFTER`` trials in a row that are not
  accepted, or when no ordinary candidate is admitted, the next trial reopens every decision from
  the earliest upstream producer of a hard FAIL (DAG ancestry) to the end, shortened from the front
  until it fits the wallet. The suffix is re-decided step by step by the same repair loop.

Outside the trusted base: these functions only steer the repair. Every trial is verified, and a
certificate is still decided only by ``kernel.certify`` on the final plan.
"""
from .repair_policy_v2 import Candidate

SUFFIX_AFTER = 2


def distinct_slots(spec):
    """Decision slots under a plain ``['distinct', v, dim, ['cell', slot, ['var', v]]]`` constraint.

    Only an unconditioned constraint over the slot's own dimension counts, on a single-valued
    catalog slot that is decided (not derived). Anything else is left to the ordinary repair."""
    found = set()
    for con in spec.constraints:
        expr = con.get('check')
        if con.get('forall') or con.get('where') or not isinstance(expr, list) or len(expr) != 4:
            continue
        op, var, dim, body = expr
        if (op != 'distinct' or not isinstance(body, list) or len(body) != 3 or body[0] != 'cell'
                or body[2] != ['var', var]):
            continue
        slot = spec.slots.get(body[1])
        if (slot is not None and slot.kind == 'ref' and slot.catalog and not slot.many
                and slot.derive is None and slot.dim == dim):
            found.add(slot.name)
    return found


def group_nodes(graph, slots):
    """slot -> decision nodes (in graph order) whose only slot is that one."""
    out = {s: [] for s in slots}
    for nid in graph.order:
        node = graph.nodes[nid]
        if not node.deterministic and len(node.slots) == 1 and node.slots[0] in out:
            out[node.slots[0]].append(nid)
    return out


def swap_note(spec, graph, plan, node, groups):
    """Feedback telling the model that a value used elsewhere may be chosen (None if not in a group)."""
    if node.deterministic or len(node.slots) != 1 or node.slots[0] not in groups:
        return None
    slot = node.slots[0]
    used = {graph.nodes[n].cells[0]: plan.get(graph.nodes[n].cells[0])
            for n in groups[slot] if n != node.id and plan.get(graph.nodes[n].cells[0]) is not None}
    dim = spec.slots[slot].dim
    return dict(swap=used, note=(f'a {slot} already used at another {dim} may be chosen: '
                                 f'the two {dim}s then exchange their {slot}'))


def apply_swaps(planner, trial, plan, before, graph, groups, chosen, closure):
    """Exchange values after a trial when a re-decided cell took a value held outside the trial.

    ``before`` is the plan the trial started from; ``closure(nids)`` the invalidation closure.
    A swap is applied only when the partner's closure contains no other decision step (its
    derived cells are recomputed and recorded; a downstream decision would have been taken
    on the old value). Returns the list of applied and skipped swaps for the trace."""
    from .integration_v2 import record_node
    from .provenance_v2 import fingerprint
    cleared = set(chosen.invalid)
    done = []
    for nid in chosen.invalid:
        node = graph.nodes[nid]
        if node.deterministic or len(node.slots) != 1 or node.slots[0] not in groups:
            continue
        cell = node.cells[0]
        new, old = plan.get(cell), before.get(cell)
        if new is None or old is None or new == old:
            continue
        partners = [n for n in groups[node.slots[0]] if n not in cleared
                    and plan.get(graph.nodes[n].cells[0]) == new]
        if len(partners) != 1:
            continue
        pid = partners[0]
        downstream = [n for n in closure((pid,)) if n != pid]
        if any(not graph.nodes[n].deterministic for n in downstream):
            done.append(dict(step=nid, partner=pid, applied=False, reason='decision_downstream_of_partner'))
            continue
        pnode = graph.nodes[pid]
        plan[pnode.cells[0]] = old
        reads, extra = planner._context_record(set(plan) - set(pnode.cells), plan)
        record_node(trial, planner.spec, pnode, plan, context_reads=reads,
                    evidence_hashes=tuple(extra) + (('swap', fingerprint(dict(with_step=nid, value=old))),))
        trial.events.append(dict(node=pid, kind='swap', values={pnode.cells[0]: old}, with_step=nid))
        for n in graph.order:
            if n in downstream:
                planner.run_node(trial, plan, graph.nodes[n])
        cleared.add(pid)
        done.append(dict(step=nid, partner=pid, applied=True, value=new, partner_value=old))
    return done


def ancestors(graph, nids):
    edges = graph.edges | graph.guard_edges
    found, frontier = set(nids), set(nids)
    while frontier:
        frontier = {a for a, b in edges if b in frontier} - found
        found |= frontier
    return found


def suffix_candidate(graph, findings, closure, remaining_calls):
    """Reopen every decision from the earliest upstream producer of a hard FAIL to the end.

    The start moves forward until the suffix fits the wallet, but never past the latest decision
    that directly produces a cell the failing checks read. Returns (Candidate or None, note)."""
    bad = [f for f in findings if f.hard and f.state == 'FAIL']
    scope_nodes = {graph.cell_node[c] for f in bad for c in f.scope if c in graph.cell_node}
    if not scope_nodes:
        return None, 'no_fail_scope'
    position = {n: i for i, n in enumerate(graph.order)}
    decisions = [n for n in graph.order if not graph.nodes[n].deterministic]
    producers = [n for n in ancestors(graph, scope_nodes) if not graph.nodes[n].deterministic]
    if not producers:
        return None, 'no_decision_producer'
    earliest = min(producers, key=position.__getitem__)
    direct = [n for n in producers if n in scope_nodes] or producers
    latest = max(direct, key=position.__getitem__)
    for start in decisions[decisions.index(earliest):decisions.index(latest) + 1]:
        targets = tuple(n for n in decisions if position[n] >= position[start])
        invalid = tuple(closure(targets))
        cost = sum(not graph.nodes[n].deterministic for n in invalid)
        if cost <= remaining_calls:
            return Candidate(targets, tuple(position[n] for n in targets), invalid, cost, len(targets),
                             tuple(f.ident for f in bad), ()), f'suffix_from:{start}'
    return None, 'suffix_unaffordable'
