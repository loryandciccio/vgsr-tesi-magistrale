"""Deterministic fault injection on sealed train v4.3 states (phase B development, RQ1/RQ3).

An injected state is a **counterfactual**: a consumed, operationally RECOVERED train
construction in which exactly one producer's output is replaced by a public
alternative that violates a benchmark rule. To keep versions and provenance
consistent:

* the injected producer gets a new version, labelled deterministic, with the
  injection descriptor recorded next to the state;
* every artifact in its conservative invalidation closure gets a new version:
  deterministic projections are recomputed, and downstream generative artifacts are
  **carried forward unchanged** with updated input references, i.e. the downstream
  content is kept exactly as Qwen produced it.

Fault kinds (public tables only, fixed choice rule, no model calls):

* ``lodging_rule``: the first room of the city, in public table order, that violates
  the stay. Conditions: minimum nights greater than the contiguous nights, a house
  rule that bans a requested permission, or a room type other than the requested one.
* ``budget_overrun``: the room with the highest stay cost for the party, used only
  if it pushes the public total cost (verifier v2.1) above the budget.

Each injection is kept only if verifier v2.1 then reports a blocking FAIL. The
injected node, the symptom findings and the topological distance between them are
recorded for Recall@k/MRR and the RQ3 strata. Train only: there is never an
injection on validation.
"""
from dataclasses import asdict, replace
import math

from ...core.engine import Engine
from ...core.repair import symptoms
from ...instrumented_planning import checksum
from ...operational_verifier_v2 import PublicReferences
from ...rq0_v7_dag import numeric
from . import verifier_v21

VERSION = 'tp-injection-v1-train-only'
KINDS = ('lodging_rule', 'budget_overrun')
HOUSE_BANS = {'pets': 'No pets', 'parties': 'No parties', 'smoking': 'No smoking', 'visitors': 'No visitors',
              'children_under_10': 'No children under 10'}
ROOM_TYPES = {'entire': 'Entire home/apt', 'private': 'Private room', 'shared': 'Shared room'}


def _rooms(refs, city):
    return [r for r in refs.tables.get('Accommodations in '+city, [])
            if numeric(r.get('price')) is not None and numeric(r.get('maximum occupancy'))
            and numeric(r.get('minimum nights')) is not None]


def _violates(row, nights, constraints):
    if numeric(row['minimum nights']) > nights:
        return 'minimum_nights'
    for c in constraints:
        if c['kind'] == 'house_permission' and c.get('polarity', 'requested') == 'requested' and \
                HOUSE_BANS.get(c['value'], '\0') in str(row['house_rules']):
            return 'house_rule'
        if c['kind'] == 'room' and c.get('polarity', 'requested') == 'requested' and \
                ROOM_TYPES.get(c['value']) not in (None, row['room type']):
            return 'room_type'
    return None


def choose(kind, adapter, registry, public):
    """(lodging identity, new room name, reason) or None."""
    current = registry.current(); spec = adapter.specification(registry); party = spec['party'] or 1
    lodgings = sorted(k for k in current if k.startswith('lodging:'))
    if not lodgings:
        return None
    target = lodgings[0]
    days = current[target].value()['data']['days']
    nights = len(days)
    city = current[f"window:{days[0]['day']:02}"].value()['day']['destination']
    refs = PublicReferences(public['reference_information'])
    names = [r['NAME'] for r in _rooms(refs, city)]
    rows = [r for r in _rooms(refs, city) if names.count(r['NAME']) == 1]
    chosen = current[target].value()['data']['days'][0]['value']
    if kind == 'lodging_rule':
        constraints = current['constraints'].value()['constraints']
        for r in rows:
            reason = _violates(r, nights, constraints)
            if reason and f"{r['NAME']}, {city}" != chosen:
                return target, f"{r['NAME']}, {city}", reason
        return None
    rows = sorted(rows, key=lambda r: (-numeric(r['price'])*math.ceil(party/numeric(r['maximum occupancy'])), r['NAME']))
    return (target, f"{rows[0]['NAME']}, {city}", 'most_expensive_room') if rows else None


def inject(kind, adapter, registry, public):
    """(injected registry, descriptor) or None when the kind does not apply to this state."""
    picked = choose(kind, adapter, registry, public)
    if picked is None:
        return None
    target, name, reason = picked
    e = Engine(adapter); graph = e.graph(registry, True); by_id = {n.identity: n for n in graph}
    current = registry.current()
    old = current[target].value()
    value = dict(old, status='complete', unknowns=[], data=dict(days=[dict(row, value=name) for row in old['data']['days']]))
    node = by_id[target]

    def labelled(art, note):
        # An identity keeps its producer label (registry invariant); the counterfactual is stated in the provenance.
        label = registry.current()[art.identity].producer
        return replace(art, producer=label, provenance=replace(art.provenance, note=note))
    reg = registry.append(labelled(e.artifact(node, value, registry, {k: public[k] for k in node.external},
                                              version=current[target].version+1),
                                   f'INJECTED counterfactual ({VERSION}, {kind}); not a model output.'))
    closure = adapter.invalidation(registry, [target], graph)
    carried = []
    for n in graph:
        if n.identity == target or n.identity not in closure:
            continue
        version = reg.current()[n.identity].version+1
        if e.is_generative(n):
            reg = reg.append(labelled(e.artifact(n, reg.current()[n.identity].value(), reg,
                                                 {k: public[k] for k in n.external}, version=version),
                                      f'CARRIED FORWARD unchanged after injection ({VERSION}); inputs updated.'))
            carried.append(n.identity)
        else:
            out, external = adapter.deterministic(n, reg, public)
            reg = reg.append(e.artifact(n, out, reg, external, version=version))
    adapter.assert_fresh(reg)
    report = adapter.verify(reg, public)
    blocking = [f for f in symptoms(report, adapter.unknown_by_construction) if f['state'] == 'FAIL']
    if not blocking:
        return None
    if kind == 'budget_overrun' and not any(f['id'] == 'budget' for f in blocking):
        return None
    parents = {n.identity: n.parents for n in graph}

    def distance(producer):
        """Edges from the injected producer to the nearest owner of the symptom (0 = same node)."""
        frontier, seen, d = {target}, set(), 0
        while frontier:
            if producer in frontier:
                return d
            seen |= frontier
            frontier = {i for i, ps in parents.items() if set(ps) & frontier and i not in seen}
            d += 1
        return None
    symptom_owners = sorted({p for f in blocking for p in f['symptom_producers']})
    descriptor = dict(version=VERSION, kind=kind, injected_node=target, new_value=name, reason=reason,
                      previous_value=old['data']['days'][0]['value'], carried_forward=carried,
                      symptoms=sorted(f['id'] for f in blocking), symptom_owners=symptom_owners,
                      distance_to_nearest_owner=min((d for d in map(distance, symptom_owners) if d is not None), default=None),
                      verifier=verifier_v21.VERSION)
    return reg, descriptor


def injected_s0(kind, adapter, base, s0, prepared):
    """A sealed S0-shaped record for an injected state, or None. ``base`` is the construction adapter."""
    from ...rq0_v4_contracts import restore_registry
    registry = restore_registry(s0['snapshot'])
    out = inject(kind, adapter, registry, prepared['public'])
    if out is None:
        return None
    reg, descriptor = out
    _, export, _ = base.finalize(reg, prepared['public'])
    return dict(status='completed', phase='B', mode=s0['mode'], export=export, prepared_sha256=s0['prepared_sha256'],
                snapshot=[asdict(x) for x in reg.history], verification=base.verify(reg, prepared['public']),
                protocol_sha256=checksum([s0['protocol_sha256'], descriptor]), injection=descriptor,
                source_s0_sha256=checksum(s0), note='COUNTERFACTUAL injected state (train only); not a model output')


__all__ = ('KINDS', 'VERSION', 'choose', 'inject', 'injected_s0')
