"""TravelPlanner node catalogue v4.3: v4.2 plus transport consistency and cost-aware producers.

Train findings v4.2 (``docs/decomposer_v4_2_live_20261110.md``):

1. Conflicting legs (self-driving out, flight back): the legs are independent
   nodes and the v4.0 Structural Validator forbids transport <- transport.
   v4.3: transport may read an earlier leg (validator with ``ALLOWED``); the fixed
   topologies (D-fixed, D-chain) link each leg to the previous one; every transfer
   receives the public rule (benchmark ``is_valid_transportation``: self-driving is
   never combined with flight or taxi) and the deterministic option table of all
   legs with the minimum whole-trip cost of each admissible mode family.
2. ``valid_cost`` was the bottleneck: day bundles ignored the meals ceiling and,
   without a budget node, no producer saw any ceiling. v4.3, deterministic, only
   when the query states a budget ceiling:
   * transfer and lodging without a budget node get an implicit ceiling: budget
     minus the cost of the visible selections and the floors of the rest;
   * day bundles get the remaining meals budget (the budget node's meals ceiling,
     or the implicit one) minus the meals of visible bundles, the mandatory meal
     slots still open (3 per stay day not covered by visible bundles) and the
     resulting per-person cap; candidates are sorted by cost with the cost for the
     whole party.
   No new rejection; costs use the public convention (``COST_RULES``).

Grounding, verifier v2.0 and export v1.4 are unchanged; the Structural Validator
differs from v4.0 only in ``ALLOWED`` (transport <- transport).
"""
from dataclasses import replace
from decimal import Decimal
import json
import math

from ... import rq0_v13 as v13
from ...operational_verifier_v2 import PublicReferences, road
from ...rq0_v4_contracts import Node, validate_json
from ...rq0_v7_dag import numeric
from ...rq0_v8_dag import envelope
from . import decomposer_v40 as v40, decomposer_v41 as v41, decomposer_v42 as v42
from .cohort_profile_v23 import _text
from .decomposer_v40 import BASE, ID, KIND, TYPES, TaskGraphError, budget_ceiling, legs_of, stays_of

CATALOGUE = 'tp-catalogue-v4.3-task-graph-v1'
ALLOWED = dict(v40.ALLOWED_INPUTS, transport=('budget_allocation', 'transport'))
MODE_RULE = ("PUBLIC RULE (benchmark is_valid_transportation): self-driving can NEVER be combined with a flight or a "
             "taxi anywhere in the trip; the whole trip is either self-driving only, or flights and/or taxis only.\n")


# Structural Validator (v4.0 with ALLOWED) --------------------------------------------------------
def validate_task_graph(value, spec, route):
    """v4.0 Structural Validator; only the allowed input types differ (transport <- transport)."""
    try:
        validate_json(value, v40.schema('task_graph'))
    except ValueError:
        raise TaskGraphError('schema') from None
    if (value['artifact_id'] != 'task_graph' or value['artifact_version'] != 1 or value['status'] != 'complete'
            or value['unknowns']):
        raise TaskGraphError('envelope')
    nodes = value['data']['nodes']
    days = len(route); legs = legs_of(route); stays = stays_of(route)
    if not nodes or len(nodes) > 1+len(legs)+len(stays)+days:
        raise TaskGraphError('node_count')
    ids = [n['id'] for n in nodes]
    if len(set(ids)) != len(ids) or not all(ID.match(i) for i in ids):
        raise TaskGraphError('identifiers')
    by_id = {n['id']: n for n in nodes}
    for n in nodes:
        if n['type'] not in TYPES:
            raise TaskGraphError('unknown_type')
        if n['days'] != sorted(set(n['days'])) or any(not 1 <= d <= days for d in n['days']):
            raise TaskGraphError('scope_days')
        refs = n['inputs']
        if len(set(refs)) != len(refs) or any(not r.startswith('$') or r[1:] not in by_id for r in refs):
            raise TaskGraphError('unresolved_placeholder')
        if any(r[1:] == n['id'] for r in refs):
            raise TaskGraphError('cycle')
        if any(by_id[r[1:]]['type'] not in ALLOWED[n['type']] for r in refs):
            raise TaskGraphError('input_type_not_allowed')
    of = {t: [n for n in nodes if n['type'] == t] for t in TYPES}
    if sorted(tuple(n['days']) for n in of['transport']) != [(d,) for d in legs]:
        raise TaskGraphError('transport_coverage')
    if sorted(tuple(n['days']) for n in of['lodging']) != sorted(tuple(nights) for _, nights in stays):
        raise TaskGraphError('lodging_coverage')
    covered = sorted(d for n in of['day_bundle'] for d in n['days'])
    if covered != list(range(1, days+1)) or any(not n['days'] for n in of['day_bundle']):
        raise TaskGraphError('day_bundle_coverage')
    if of['budget_allocation']:
        if len(of['budget_allocation']) > 1 or of['budget_allocation'][0]['days'] or budget_ceiling(spec) is None:
            raise TaskGraphError('budget_allocation_scope')
    order, placed = [], set()
    while len(order) < len(nodes):
        ready = [n for n in nodes if n['id'] not in placed and all(r[1:] in placed for r in n['inputs'])]
        if not ready:
            raise TaskGraphError('cycle')
        order.append(ready[0]); placed.add(ready[0]['id'])
    return order


def _link_legs(value):
    """Each transport also reads the previous leg (fixed topologies v4.3)."""
    legs = sorted(n['days'][0] for n in value['data']['nodes'] if n['type'] == 'transport')
    previous = dict(zip(legs[1:], legs))
    nodes = [dict(n, inputs=n['inputs']+[f"$t{previous[n['days'][0]]}"]) if n['type'] == 'transport'
             and n['days'][0] in previous else n for n in value['data']['nodes']]
    return envelope('task_graph', 1, dict(nodes=nodes))


def fixed_task_graph(route):
    return _link_legs(v40.fixed_task_graph(route))


def chained_task_graph(route):
    return _link_legs(v42.chained_task_graph(route))


# Graph -------------------------------------------------------------------------------------------
def visible_bundles(task_graph, spec, route):
    order = validate_task_graph(task_graph, spec, route)
    by_id = {n['id']: n for n in order}
    out = {}
    for n in order:
        if n['type'] != 'day_bundle':
            continue
        declared = sorted(v40.identity(by_id[r[1:]]) for r in n['inputs'] if by_id[r[1:]]['type'] == 'day_bundle')
        seen, frontier = set(), [r[1:] for r in n['inputs']]
        while frontier:
            i = frontier.pop()
            if i not in seen:
                seen.add(i); frontier.extend(r[1:] for r in by_id[i]['inputs'])
        out[v40.identity(n)] = (declared, sorted(v40.identity(by_id[i]) for i in seen if by_id[i]['type'] == 'day_bundle'))
    return out


def initial_nodes(spec, *, decomposer_execution):
    return tuple(replace(n, implementation=CATALOGUE) if n.implementation in (v40.CATALOGUE, v41.CATALOGUE, v42.CATALOGUE)
                 else n for n in v40.initial_nodes(spec, decomposer_execution=decomposer_execution))


def expanded_nodes(prefix, spec, route, task_graph, *, generative_execution='qwen'):
    """v4.0 expansion (validator v4.3) with the v4.1 transitive bundle visibility."""
    order = validate_task_graph(task_graph, spec, route)
    names = {n['id']: v40.identity(n) for n in order}
    visible = visible_bundles(task_graph, spec, route)

    def node(identity_, kind, parents=(), external=(), execution='deterministic'):
        return Node(identity_, kind, tuple(parents), tuple(external), execution, CATALOGUE)

    nodes = list(prefix)
    for d in route:
        nodes.append(node(f"window:{d['day']:02}", 'window', BASE))
    for n in order:
        windows = tuple(f'window:{d:02}' for d in n['days'])
        parents = BASE+windows+tuple(names[r[1:]] for r in n['inputs'])
        if n['type'] == 'day_bundle':
            parents += tuple(b for b in visible[names[n['id']]][1] if b not in parents)
        nodes.append(node(names[n['id']], KIND[n['type']], parents, ('reference_information',), generative_execution))
    legs = legs_of(route); stays = stays_of(route)
    bundles = {d: names[n['id']] for n in order if n['type'] == 'day_bundle' for d in n['days']}
    for d in route:
        n = d['day']
        nodes.append(node(f'transport:{n:02}', 'transport_projection',
                          (f'window:{n:02}',)+((f'transfer:{n:02}',) if n in legs else ())))
        run = next((nights for _, nights in stays if n in nights), None)
        nodes.append(node(f'stay:{n:02}', 'stay_projection', (f'window:{n:02}',)+((f'lodging:{run[0]:02}',) if run else ())))
        for kind in ('meals', 'activities'):
            nodes.append(node(f'{kind}:{n:02}', kind+'_projection', (bundles[n],)))
        nodes.append(node(f'calendar:{n:02}', 'calendar_projection',
                          (f'window:{n:02}', f'transport:{n:02}', f'stay:{n:02}', f'meals:{n:02}', f'activities:{n:02}'),
                          ('reference_information',)))
        nodes.append(node(f'boundary:{n:02}', 'boundary', (f'window:{n:02}', f'stay:{n:02}', f'calendar:{n:02}')))
    nodes.append(node('manifest', 'manifest', tuple(x.identity for x in nodes)))
    return tuple(nodes)


# Deterministic costs (public convention) ---------------------------------------------------------
def mode_of(text):
    if text.startswith('Flight Number: '):
        return 'flight'
    parsed = road(text)
    return parsed['mode'] if parsed else None


def transfer_cost(text, refs, party):
    if not text or text == '-':
        return Decimal(0)
    if text.startswith('Flight Number: '):
        number = text.split('Flight Number: ')[1].split(',')[0]
        prices = [numeric(r['Price']) for s, rows in refs.tables.items() if s.startswith('Flight from ')
                  for r in rows if r.get('Flight Number') == number and numeric(r.get('Price')) is not None]
        return prices[0]*party if prices else None
    parsed = road(text)
    return parsed['cost']*math.ceil(party/(5 if parsed['mode'] == 'self-driving' else 4)) if parsed else None


def lodging_cost(value, refs, party):
    total = Decimal(0)
    for row in value['data']['days']:
        if row['value'] == '-':
            continue
        rows, _, _ = refs.entity(row['value'], 'Accommodations in ', 'NAME')
        if not rows:
            return None
        total += numeric(rows[0]['price'])*math.ceil(party/numeric(rows[0]['maximum occupancy']))
    return total


def meals_cost(bundle, refs, party):
    total = Decimal(0)
    for m in bundle['data']['meals']:
        for f in ('breakfast', 'lunch', 'dinner'):
            if m[f] != '-':
                rows, _, _ = refs.entity(m[f], 'Restaurants in ', 'Name')
                if rows and numeric(rows[0]['Average Cost']) is not None:
                    total += numeric(rows[0]['Average Cost'])*party
    return total


def leg_options(refs, day, party, constraints):
    """Cheapest public cost per mode for one leg (whole party); None if absent or excluded by a constraint."""
    avoid = v42._avoid(constraints)
    rows = refs.tables.get(f"Flight from {day['origin']} to {day['destination']} on {day['date']}", [])
    flights = [numeric(r['Price'])*party for r in rows if numeric(r.get('Price')) is not None]
    out = dict(flight=min(flights) if flights and 'avoid_flying' not in avoid else None)
    for mode, label, per in (('self-driving', 'Self-driving', 5), ('taxi', 'Taxi', 4)):
        costs = [road(t)['cost']*math.ceil(party/per) for t in refs.sections.get(f"{label} from {day['origin']} to "
                                                                                    f"{day['destination']}", []) if road(t)]
        out[mode] = min(costs) if costs and not (mode == 'self-driving' and 'avoid_self_driving' in avoid) else None
    return out


def mode_families(refs, route, party, constraints):
    legs = [d for d in route if d['origin'] != d['destination']]
    options = {d['day']: leg_options(refs, d, party, constraints) for d in legs}
    drive = [o['self-driving'] for o in options.values()]
    mixed = [min((x for x in (o['flight'], o['taxi']) if x is not None), default=None) for o in options.values()]
    total = lambda xs: _text(sum(xs, Decimal(0))) if xs and None not in xs else None
    return ({str(k): {m: _text(v) if v is not None else None for m, v in o.items()} for k, o in options.items()},
            {'self-driving only': total(drive), 'flight/taxi only': total(mixed)})


def _floors(body, inputs):
    refs = PublicReferences(body['external']['reference_information'])
    return refs, v42.minimum_costs(refs, inputs['segments']['data']['days'], inputs['specification'],
                                   inputs['constraints']['constraints'])


def _visible_cost(inputs, refs, party, floors, route):
    """Transport and lodging cost: visible selections at their cost, the rest at its per-item floor."""
    constraints = inputs['constraints']['constraints']
    transport = Decimal(0)
    for d in route:
        if d['origin'] == d['destination']:
            continue
        key = f"transfer:{d['day']:02}"
        cost = transfer_cost(inputs[key]['data']['days'][0]['value'], refs, party) if key in inputs else None
        transport += cost if cost is not None else (v42.leg_minimum(refs, d, party, constraints) or Decimal(0))
    lodging = Decimal(0)
    for city, nights in stays_of(route):
        key = f'lodging:{nights[0]:02}'
        cost = lodging_cost(inputs[key], refs, party) if key in inputs else None
        if cost is None:
            rooms = v41.eligible_rooms(refs, city, len(nights), party, constraints)
            cost = Decimal(rooms[0]['stay_cost']) if rooms else Decimal(0)
        lodging += cost
    return transport, lodging


# Prompts -----------------------------------------------------------------------------------------
def task_graph_instructions(body):
    text = v41.task_graph_instructions(body)
    old = "Allowed: transport <- budget_allocation; "
    assert text.count(old) == 1
    return text.replace(old, "Allowed: transport <- budget_allocation, transport (an earlier or later leg); ")+MODE_RULE


def _transfer_block(node, body, inputs):
    refs, floors = _floors(body, inputs)
    route = inputs['segments']['data']['days']; spec = inputs['specification']; party = spec['party'] or 1
    options, families = mode_families(refs, route, party, inputs['constraints']['constraints'])
    used = sorted({mode_of(v['data']['days'][0]['value']) for k, v in inputs.items() if k.startswith('transfer:')
                   and v['data']['days'][0]['value'] != '-'} - {None})
    text = (MODE_RULE + "LEG OPTIONS (deterministic minimum public cost per mode for the whole party, all legs; "
            "null = unavailable or excluded by the user's constraints): " + json.dumps(options) + ". WHOLE-TRIP "
            "MINIMUM BY ADMISSIBLE FAMILY: " + json.dumps(families) + ". Choose a mode whose family is available "
            "on every leg.\n")
    if used:
        text += (f"EARLIER LEGS IN YOUR INPUTS USE: {used}. You MUST stay in the same family "
                 f"({'self-driving only' if 'self-driving' in used else 'flight/taxi only'}).\n")
    ceiling = budget_ceiling(spec)
    if ceiling is not None and 'budget' not in inputs:
        _, lodging = _visible_cost(inputs, refs, party, floors, route)
        others = lodging+Decimal(floors['meals'] or 0)
        this_leg = int(node.identity.split(':')[1])
        rest = sum((Decimal(transfer_cost(inputs[k]['data']['days'][0]['value'], refs, party) or 0)
                    for k in inputs if k.startswith('transfer:')), Decimal(0))
        rest += sum((v42.leg_minimum(refs, d, party, inputs['constraints']['constraints']) or Decimal(0)) for d in route
                    if d['origin'] != d['destination'] and d['day'] != this_leg and f"transfer:{d['day']:02}" not in inputs)
        text += (f"IMPLICIT BUDGET (deterministic): trip ceiling {ceiling} USD minus lodging {_text(lodging)} and minimum "
                 f"meals {floors['meals']} and the other legs {_text(rest)} leaves at most {_text(ceiling-others-rest)} "
                 f"USD for this leg ({v40.COST_RULES}).\n")
    return text


def _lodging_block(node, body, inputs):
    spec = inputs['specification']; ceiling = budget_ceiling(spec)
    if ceiling is None or 'budget' in inputs:
        return ''
    refs, floors = _floors(body, inputs)
    route = inputs['segments']['data']['days']; party = spec['party'] or 1
    transport, _ = _visible_cost(inputs, refs, party, floors, route)
    others = sum((Decimal(lodging_cost(inputs[k], refs, party) or 0) for k in inputs if k.startswith('lodging:')), Decimal(0))
    left = ceiling-transport-Decimal(floors['meals'] or 0)-others
    return (f"IMPLICIT BUDGET (deterministic): trip ceiling {ceiling} USD minus transport {_text(transport)} and minimum "
            f"meals {floors['meals']} leaves at most {_text(left)} USD for this stay; choose the cheapest eligible room "
            "if none fits.\n")


def meals_budget(body, inputs):
    """Remaining meals budget, open mandatory slots and per-person cap for one bundle, or None without a budget."""
    spec = inputs['specification']; ceiling = budget_ceiling(spec)
    if ceiling is None:
        return None
    refs, floors = _floors(body, inputs)
    route = inputs['segments']['data']['days']; party = spec['party'] or 1
    if 'budget' in inputs:
        meals, source = Decimal(inputs['budget']['data']['meals']), "budget node 'meals' ceiling"
    else:
        transport, lodging = _visible_cost(inputs, refs, party, floors, route)
        meals, source = ceiling-transport-lodging, 'trip ceiling minus transport and lodging (visible or minimum)'
    seen = [k for k in inputs if k.startswith('bundle:')]
    spent = sum((meals_cost(inputs[k], refs, party) for k in seen), Decimal(0))
    covered = {d for k in seen for d in v40.bundle_days(k)}
    slots = 3*sum(1 for d in route if d['origin'] == d['destination'] and d['day'] not in covered)
    remaining = meals-spent
    cap = remaining/(party*slots) if slots else remaining/party
    return dict(source=source, meals_ceiling=_text(meals), spent_in_visible_bundles=_text(spent),
                remaining=_text(remaining), open_mandatory_slots=slots,
                per_meal_cap_per_person=_text(cap.quantize(Decimal('0.01'))))


def _bundle_text(node, body, inputs):
    """v4.0 bundle scope + v4.1 lists (candidates sorted by cost, cost for the party) + v4.2 rules + meals budget."""
    refs = PublicReferences(body['external']['reference_information'])
    party = inputs['specification']['party'] or 1
    used = v41.used_names(inputs)
    windows = v40._windows(inputs)
    cities = list(dict.fromkeys(c for w in windows for c in v13.allowed_entity_cities(w)))
    lists = v41.candidates(refs, cities, used)
    for city in lists.values():
        for r in city['restaurants']:
            r['cost_for_party'] = _text(numeric(r['average_cost_per_person'])*party)
        city['restaurants'].sort(key=lambda r: (numeric(r['average_cost_per_person']), r['name']))
    missing = v41.uncovered_cuisines(inputs, refs, used)
    budget = meals_budget(body, inputs)
    travel = any(w['origin'] != w['destination'] for w in windows)
    text = (v40.node_instructions(node, body)
            + "ALREADY USED in visible bundles (forbidden): " + json.dumps(used, ensure_ascii=False) + ".\n"
            + "CANDIDATES (exact strings to copy, per city, restaurants cheapest first; already used and ambiguous "
              "names removed): " + json.dumps(lists, ensure_ascii=False) + ". Choose every restaurant and attraction "
              "from these lists, copying the string exactly; each at most once in your output.\n"
            + (f"REQUESTED CUISINES not yet covered by visible bundles: {missing}; whole-trip public rule: each "
               "requested cuisine must appear at least once, so prefer restaurants that cover them.\n" if missing else "")
            + v42.COPY_RULE)
    if budget is not None:
        text += ("MEALS BUDGET (deterministic; supersedes any proportional share above): " + json.dumps(budget) + ". "
                 "On stay days choose restaurants whose average_cost_per_person does not exceed "
                 "per_meal_cap_per_person, so that the open mandatory meals stay within 'remaining'; if none fits, choose the "
                 "cheapest listed restaurants.\n")
        if travel:
            text += v42.TRAVEL_DAY_MEALS
    return text


def node_instructions(node, body):
    inputs = {k: v['value'] for k, v in body['inputs'].items()}
    if node.kind == 'task_graph':
        return task_graph_instructions(body)
    if node.kind == 'day_bundle':
        return _bundle_text(node, body, inputs)
    text = v42.node_instructions(node, body)
    if node.kind == 'transfer':
        return text+_transfer_block(node, body, inputs)
    if node.kind == 'lodging':
        return text+_lodging_block(node, body, inputs)
    return text
