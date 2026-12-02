"""TravelPlanner node catalogue v4.1: v4.0 task graph with three construction fixes (train findings v4.0).

The task-graph format, Structural Validator, identities, projections, verifier
v2.0 and export v1.4 are those of v4.0 (imported, unchanged). Grounding stays
strict (``rq0_v13.validate_output``). Changes, all on the producer side and
shared by D-fixed and D-auto:

1. Visibility: a ``day_bundle`` reads every day_bundle reachable through its
   declared inputs (transitive closure along the declared DAG), not only the
   direct ones; the decomposer prompt states this contract. Transport, lodging
   and budget inputs stay direct. Independent bundles still never see each other.
2. Day bundles receive, computed deterministically from the public tables, the
   exact copyable strings of the candidate restaurants and attractions of their
   cities, minus names already chosen in visible bundles, names repeated in a
   table (ambiguous grounding) and names with non-Latin characters (mojibake);
   plus the names already used and the requested cuisines not yet covered.
3. Lodging receives the eligible public rooms of its city: minimum nights <=
   contiguous nights, house rules and room type compatible with the structured
   constraints; one room for the whole party when possible, otherwise
   rooms = ceil(party / maximum occupancy); with the stay cost. It must not
   answer '-' when the list is non-empty.

The official evaluator is never used; the lists come from the public references
and the interpreted specification only.
"""
from dataclasses import replace
from decimal import Decimal
import json
import math

from ... import rq0_v13 as v13
from ...operational_verifier_v2 import PublicReferences
from ...rq0_v7_dag import numeric
from . import decomposer_v40 as v40
from .cohort_profile_v23 import _text

CATALOGUE = 'tp-catalogue-v4.1-task-graph-v1'
VISIBILITY = (
    "VISIBILITY CONTRACT: a node sees ONLY the outputs listed in its inputs, except that a day_bundle also sees "
    "every day_bundle reachable through its inputs (transitively, e.g. if b3 <- $b2 and b2 <- $b1, b3 sees b1 and "
    "b2). Transport, lodging and budget_allocation inputs are not transitive. A day_bundle can avoid repeating a "
    "restaurant or attraction only if the bundle that chose it is visible to it.\n")
HOUSE_RULE = dict(parties='No parties', children_under_10='No children under 10', pets='No pets',
                  smoking='No smoking', visitors='No visitors')
ROOM_TYPE = dict(private='Private room', entire='Entire home/apt', shared='Shared room')


def _retag(node):
    return replace(node, implementation=CATALOGUE) if node.implementation == v40.CATALOGUE else node


def initial_nodes(spec, *, decomposer_execution):
    return tuple(_retag(n) for n in v40.initial_nodes(spec, decomposer_execution=decomposer_execution))


def visible_bundles(task_graph, spec, route):
    """{bundle identity: (declared bundle inputs, transitive bundle ancestors)} on a validated graph."""
    order = v40.validate_task_graph(task_graph, spec, route)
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
        out[v40.identity(n)] = (declared, sorted(v40.identity(by_id[i]) for i in seen
                                                 if by_id[i]['type'] == 'day_bundle'))
    return out


def expanded_nodes(prefix, spec, route, task_graph, *, generative_execution='qwen'):
    """v4.0 expansion; day bundles gain their transitive bundle ancestors as parents (visibility contract)."""
    visible = visible_bundles(task_graph, spec, route)
    nodes = []
    for n in v40.expanded_nodes(prefix, spec, route, task_graph, generative_execution=generative_execution):
        n = _retag(n)
        if n.kind == 'day_bundle':
            extra = tuple(b for b in visible[n.identity][1] if b not in n.parents)
            n = replace(n, parents=n.parents+extra)
        nodes.append(n)
    return tuple(nodes)


# Deterministic candidate lists ------------------------------------------------------------------
def _clean(name):
    return all(ord(ch) <= 0x24F for ch in name)


def _constraints(inputs):
    return inputs['constraints']['constraints']


def eligible_rooms(refs, city, nights, party, constraints):
    """Public rooms compatible with minimum nights and the structured house-rule / room-type constraints.

    Rooms hosting the whole party (one room, the v1.3 occupancy contract of verifier v2.0) when any exist;
    otherwise the multi-room options, priced as ceil(party / maximum occupancy) rooms (public cost convention).
    """
    section = refs.tables.get('Accommodations in '+city, [])
    names = [r['NAME'] for r in section]
    rules = [HOUSE_RULE[c['value']] for c in constraints if c['kind'] == 'house_permission' and c['value'] in HOUSE_RULE]
    rooms = [c['value'] for c in constraints if c['kind'] == 'room']
    rows = []
    for r in section:
        price, minimum, occupancy = numeric(r['price']), numeric(r['minimum nights']), numeric(r['maximum occupancy'])
        if names.count(r['NAME']) != 1 or not _clean(r['NAME']) or None in (price, minimum, occupancy) or not occupancy:
            continue
        if minimum > nights or any(rule in r['house_rules'] for rule in rules):
            continue
        if any((ROOM_TYPE.get(v) and r['room type'] != ROOM_TYPE[v]) or (v == 'not_shared' and r['room type'] == 'Shared room')
               for v in rooms):
            continue
        count = math.ceil((party or 1)/occupancy)
        rows.append(dict(name=f"{r['NAME']}, {city}", room_type=r['room type'], house_rules=r['house_rules'],
                         minimum_nights=_text(minimum), maximum_occupancy=_text(occupancy), rooms=count,
                         price_per_night=_text(price), stay_cost=_text(price*nights*count)))
    single = [r for r in rows if r['rooms'] == 1]
    return sorted(single or rows, key=lambda x: (Decimal(x['stay_cost']), x['name']))


def used_names(inputs):
    used = []
    for k, v in sorted(inputs.items()):
        if k.startswith('bundle:'):
            used += [m[f] for m in v['data']['meals'] for f in ('breakfast', 'lunch', 'dinner')]
            used += [a['value'] for a in v['data']['activities']]
    return list(dict.fromkeys(x for x in used if x != '-'))


def candidates(refs, cities, used):
    """Exact copyable 'Name, City' strings per city; ambiguous, non-Latin and used names removed."""
    out = {}
    for city in cities:
        rest = refs.tables.get('Restaurants in '+city); attr = refs.tables.get('Attractions in '+city)
        if rest is None and attr is None:
            continue
        rn = [r['Name'] for r in rest or ()]; an = [r['Name'] for r in attr or ()]
        out[city] = dict(
            restaurants=[dict(name=f"{r['Name']}, {city}", cuisines=r['Cuisines'], average_cost_per_person=r['Average Cost'])
                         for r in rest or () if rn.count(r['Name']) == 1 and _clean(r['Name'])
                         and f"{r['Name']}, {city}" not in used],
            attractions=[f"{r['Name']}, {city}" for r in attr or () if an.count(r['Name']) == 1 and _clean(r['Name'])
                         and f"{r['Name']}, {city}" not in used])
    return out


def requested_cuisines(inputs):
    return sorted({c for x in _constraints(inputs) if x['kind'] == 'cuisine' for c in x['value']})


def uncovered_cuisines(inputs, refs, used):
    wanted = requested_cuisines(inputs)
    covered = set()
    for name in used:
        rows, _, _ = refs.entity(name, 'Restaurants in ', 'Name')
        for r in rows[:1]:
            covered |= {c.strip() for c in r['Cuisines'].split(',')}
    return [c for c in wanted if c not in covered]


# Prompts -----------------------------------------------------------------------------------------
def task_graph_instructions(body):
    return v40.task_graph_instructions(body)+VISIBILITY


def node_instructions(node, body):
    inputs = {k: v['value'] for k, v in body['inputs'].items()}
    if node.kind == 'task_graph':
        return task_graph_instructions(body)
    if node.kind == 'lodging':
        windows = v40._windows(inputs)
        refs = PublicReferences(body['external']['reference_information'])
        rooms = eligible_rooms(refs, windows[0]['destination'], len(windows), inputs['specification']['party'],
                               _constraints(inputs))
        return (v40.node_instructions(node, body)
                + "ELIGIBLE ROOMS (computed from the public table: minimum nights <= your contiguous nights, house "
                  "rules and room type compatible with the user's constraints; one room for the whole party when "
                  "any exists, otherwise rooms = ceil(people / maximum occupancy); stay_cost = price per night x "
                  "nights x rooms, cheapest first): "
                + json.dumps(rooms, ensure_ascii=False) + ". "
                + ("Choose exactly one of these 'name' strings, copied exactly, for every night; never answer '-'"
                   + (" and respect the lodging budget ceiling." if 'budget' in inputs else ".") if rooms else
                   "The list is empty: answer '-' with the unknown reason as stated above.") + "\n")
    if node.kind == 'day_bundle':
        refs = PublicReferences(body['external']['reference_information'])
        used = used_names(inputs)
        cities = list(dict.fromkeys(c for w in v40._windows(inputs) for c in v13.allowed_entity_cities(w)))
        missing = uncovered_cuisines(inputs, refs, used)
        return (v40.node_instructions(node, body)
                + "ALREADY USED in visible bundles (forbidden): " + json.dumps(used, ensure_ascii=False) + ".\n"
                + "CANDIDATES (exact strings to copy, per city; already used and ambiguous names removed): "
                + json.dumps(candidates(refs, cities, used), ensure_ascii=False) + ". Choose every restaurant and "
                  "attraction from these lists, copying the string exactly; each at most once in your output.\n"
                + (f"REQUESTED CUISINES not yet covered by visible bundles: {missing}; whole-trip public rule: each "
                   "requested cuisine must appear at least once, so prefer restaurants that cover them.\n"
                   if missing else ""))
    return v40.node_instructions(node, body)
