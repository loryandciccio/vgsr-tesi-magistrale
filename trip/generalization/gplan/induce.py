"""Spec induction: the model writes the domain spec, deterministic checks accept it.

This automates the only domain-specific step. A proposed spec is accepted only if

1. it type-checks (known operators, slots, catalogs, fields, bound variables);
2. it is *sound* on annotated examples: gold plans produce no hard FAIL
   (a false FAIL there is a verifier bug, e.g. a list of attractions looked up
   as one name); UNKNOWNs on gold plans are reported as ``gold_unknowns``;
3. it is *sensitive*: invented catalog keys planted in gold plans are detected,
   (clearing filled cells is reported; optional cells make it informative only, so
   ``min_clear_detection`` defaults to 0).

The report of a rejected spec is fed back to the model for a bounded number of rounds.
"""
from .dsl import SpecError, key
from .language import guide
from .spec import Spec
from .verify import verify

LANGUAGE_GUIDE = guide()

INVENTED = '__not_in_any_catalog__'


def mutations(spec, catalogs, reqs, plan):
    """Yield (kind, cell, mutated plan) for generic, domain-free perturbations."""
    for cell, value in sorted(plan.items()):
        slot = spec.slots.get(cell.split('[')[0])
        if slot is None or slot.derive is not None or value in (None, '-', [], ''):
            continue
        if slot.kind == 'ref':
            planted = [INVENTED] if slot.many else INVENTED
            yield 'invented_key', cell, {**plan, cell: planted}
        yield 'cleared', cell, {**plan, cell: None}


def validate_spec(spec_dict, examples, min_clear_detection=0.0):
    """``examples``: list of dicts with catalogs, reqs and a gold plan."""
    report = dict(type_errors=[], false_fails=[], gold_unknowns=[], invented_detected=0, invented_total=0,
                  cleared_detected=0, cleared_total=0, accept=False)
    try:
        spec = Spec.from_dict(spec_dict)
    except SpecError as exc:
        report['type_errors'] = str(exc).split('; ')
        return report, None
    for n, ex in enumerate(examples):
        plan = _with_derivations(spec, ex['catalogs'], ex['reqs'], ex['plan'])
        missing = [c for c in spec.cells(ex['catalogs'], ex['reqs']) if c not in plan]
        if missing:
            report['type_errors'].append(f'example {n}: gold plan lacks cells {missing[:5]}')
            continue
        for f in verify(spec, ex['catalogs'], ex['reqs'], plan):
            if f.state == 'FAIL' and f.hard:
                report['false_fails'].append(dict(example=n, finding=f.ident, label=f.label,
                                                  cells=sorted(f.scope)))
            elif f.state == 'UNKNOWN' and f.hard:  # reported: the spec cannot decide a gold plan
                report['gold_unknowns'].append(dict(example=n, finding=f.ident))
        for kind, cell, mutated in mutations(spec, ex['catalogs'], ex['reqs'], plan):
            detected = any(f.state == 'FAIL' and f.hard and cell in f.scope
                           for f in verify(spec, ex['catalogs'], ex['reqs'], mutated))
            report[kind.split('_')[0] + '_total'] += 1
            report[kind.split('_')[0] + '_detected'] += detected
    invented_ok = report['invented_detected'] == report['invented_total']
    cleared_ok = (report['cleared_total'] == 0
                  or report['cleared_detected'] / report['cleared_total'] >= min_clear_detection)
    report['accept'] = not report['type_errors'] and not report['false_fails'] and invented_ok and cleared_ok
    return report, spec


def _with_derivations(spec, catalogs, reqs, plan):
    """Gold plans usually omit derived cells; recompute them in dependency order (graph order),
    so derivations that read other derivations (e.g. start[k] from end[k-1]) are correct."""
    from .decompose import decompose
    from .dsl import UNK, ev
    plan = dict(plan)
    graph = decompose(spec, catalogs, reqs, 'guards')
    for nid in graph.order:
        node = graph.nodes[nid]
        if not node.deterministic:
            continue
        for s, cell in zip(node.slots, node.cells):
            if cell not in plan:
                env = {'i': node.index} if node.index is not None else {}
                v = ev(spec.slots[s].derive, spec.ctx(catalogs, reqs, plan), env)
                plan[cell] = None if v is UNK else v
    return plan


def induce(model, task_description, catalog_schemas, examples, rounds=3):
    """Ask the model for a spec, validate it, feed the report back. Returns (spec, history)."""
    history, report = [], None
    for round_ in range(1, rounds + 1):
        payload = dict(task=task_description, catalogs=catalog_schemas, language=LANGUAGE_GUIDE,
                       examples=[dict(request=ex.get('query'), gold_plan=ex['plan']) for ex in examples],
                       previous_report=report)
        proposal = model.complete('induce_spec', payload)
        report, spec = validate_spec(proposal, examples)
        history.append(dict(round=round_, report=report))
        if report['accept']:
            return spec, history
    return None, history
