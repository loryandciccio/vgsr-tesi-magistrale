"""Exact optimum of a spec on a small instance, by enumeration with the trusted kernel (offline only).

A reference for ``experiment.optimality_table``, outside every run: it never feeds
construction or repair. It enumerates every value of every decision cell (each catalog key
of a ``ref`` slot, plus empty) and certifies each complete plan with the kernel, derived
cells computed by the kernel. The result is the optimum *with respect to the spec*: if the
spec misses a benchmark rule, so does this optimum (the benchmark's own evaluator or an
independent solver says that). Exponential: it refuses an instance above ``max_plans``.

``spec_optimum`` returns ``dict(status, optimum, plans, valid, best_plans)``:

* ``exact``: every plan checked; ``optimum`` the best kernel objective of a passing plan
  (None if no plan passes), ``best_plans`` the plans that reach it;
* ``too_large``: more than ``max_plans`` plans, nothing computed;
* ``not_enumerable``: a decision slot that is not a single catalog choice (``many``, or a
  number/text slot), nothing computed;
* ``no_objective``: the spec has no objective (then ``valid`` still counts the passing plans).
"""
from itertools import product
from math import prod

from .decompose import decompose
from .kernel.certify import Bundle, OPERATIONAL_PASS, certify
from .kernel.qualify import as_records, complete_derived


def spec_optimum(spec, catalogs, reqs, *, max_plans=200000, keep=5):
    if not isinstance(max_plans, int) or isinstance(max_plans, bool) or max_plans < 1:
        raise ValueError('max_plans must be a positive integer')
    graph = decompose(spec, catalogs, reqs, 'guards')
    cells, domains = [], []
    for nid in graph.order:
        node = graph.nodes[nid]
        if node.deterministic:
            continue
        for slot_name, cell in zip(node.slots, node.cells):
            slot = spec.slots[slot_name]
            if slot.kind != 'ref' or slot.many:
                return dict(status='not_enumerable', optimum=None, plans=0, valid=None, best_plans=[],
                            cell=cell)
            key = spec.catalogs[slot.catalog]['key']
            cells.append(cell)
            domains.append([r[key] for r in catalogs.get(slot.catalog, [])] + [None])
    total = prod(len(d) for d in domains)
    if total > max_plans:
        return dict(status='too_large', optimum=None, plans=total, valid=None, best_plans=[])
    recs = as_records(spec, reqs)
    sense = (spec.objective or {}).get('sense')
    best, best_plans, valid = None, [], 0
    for values in product(*domains):
        plan = dict(zip(cells, values))
        v = certify(Bundle(spec, catalogs, recs, complete_derived(spec, catalogs, recs, plan)))
        if v.state != OPERATIONAL_PASS:
            continue
        valid += 1
        if sense is None or v.objective is None:
            continue
        if best is None or (v.objective > best if sense == 'max' else v.objective < best):
            best, best_plans = v.objective, [plan]
        elif v.objective == best and len(best_plans) < keep:
            best_plans.append(plan)
    return dict(status='exact' if sense is not None else 'no_objective', optimum=best, plans=total,
                valid=valid, best_plans=best_plans)
