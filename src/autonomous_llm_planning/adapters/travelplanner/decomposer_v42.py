"""TravelPlanner node catalogue v4.2: v4.1 plus a budget floor, one copy rule and the D-chain topology.

Train findings v4.1 (``docs/decomposer_v4_1_live_20261110.md``):

1. In 4/6 D-auto lodging abstentions the Qwen ``budget_allocation`` gave lodging less
   than the cheapest eligible stay; lodging then answered '-' to respect it.
   v4.2: the budget node receives deterministic lower bounds per category
   (cheapest admissible transport per leg, cheapest eligible stay, cheapest
   distinct restaurants), computed from the public tables, and must not go below
   them (meals: 3 per stay day, since the public rule makes travel-day meals
   optional); lodging is told that when its ceiling is below the cheapest eligible stay
   it still chooses the cheapest eligible room (an absent accommodation fails the
   trip; the budget is checked on the whole trip). No new rejection: the budget
   validator is unchanged, a ceiling below the floor is recorded offline.
2. The candidate strings already end with ', City' while the v1.3 text asks to add
   the suffix; Qwen wrote the city twice (D-fixed rows 1, 3). v4.2 adds one
   explicit copy rule to lodging and bundles.
3. ``chained_task_graph``: the v1.3 topology with each day bundle reading the
   previous one (D-chain, a stronger fixed baseline; with the v4.1 transitive
   visibility every day sees all earlier days).

Grounding, Structural Validator, verifier v2.0 and export v1.4 are unchanged.
"""
from dataclasses import replace
from decimal import Decimal
import json
import math

from ... import rq0_v13 as v13
from ...operational_verifier_v2 import PublicReferences, road
from ...rq0_v7_dag import numeric
from ...rq0_v8_dag import envelope
from . import decomposer_v40 as v40, decomposer_v41 as v41
from .cohort_profile_v23 import _text

CATALOGUE = 'tp-catalogue-v4.2-task-graph-v1'
COPY_RULE = ("COPY RULE: every listed name string ALREADY ends with ', City'. Copy it EXACTLY as listed, character for "
             "character, and do NOT append the city again (the ', City' suffix requirement is already satisfied by "
             "the listed string).\n")
TRAVEL_DAY_MEALS = ("PUBLIC RULE (benchmark is_not_absent): meals are mandatory on stay days; on a travel day "
                    "('from A to B') a meal may be '-' when needed to stay within the budget.\n")
LODGING_FLOOR = ("If your lodging budget ceiling is below the cheapest eligible stay_cost, still choose the cheapest "
                 "eligible room: an absent accommodation fails the whole trip, while the budget is checked on the "
                 "whole trip.\n")


def _retag(node):
    return replace(node, implementation=CATALOGUE) if node.implementation in (v40.CATALOGUE, v41.CATALOGUE) else node


def initial_nodes(spec, *, decomposer_execution):
    return tuple(_retag(n) for n in v41.initial_nodes(spec, decomposer_execution=decomposer_execution))


def expanded_nodes(prefix, spec, route, task_graph, *, generative_execution='qwen'):
    return tuple(_retag(n) for n in v41.expanded_nodes(prefix, spec, route, task_graph,
                                                        generative_execution=generative_execution))


def chained_task_graph(route):
    """D-chain: the v1.3 topology (v40.fixed_task_graph) with bundle d also reading bundle d-1."""
    value = v40.fixed_task_graph(route)
    nodes = [dict(n, inputs=n['inputs']+[f"$b{n['days'][0]-1}"]) if n['type'] == 'day_bundle' and n['days'][0] > 1
             else n for n in value['data']['nodes']]
    return envelope('task_graph', 1, dict(nodes=nodes))


# Deterministic lower bounds -----------------------------------------------------------------------
def _avoid(constraints):
    return {c['value'] for c in constraints if c['kind'] == 'transport'}


def leg_minimum(refs, day, party, constraints):
    """Cheapest admissible public option for one leg (whole party), or None."""
    avoid = _avoid(constraints); options = []
    if 'avoid_flying' not in avoid:
        rows = refs.tables.get(f"Flight from {day['origin']} to {day['destination']} on {day['date']}", [])
        options += [numeric(r['Price'])*party for r in rows if numeric(r.get('Price')) is not None]
    for mode, per in (('Self-driving', 5), ('Taxi', 4)):
        if mode == 'Self-driving' and 'avoid_self_driving' in avoid:
            continue
        for text in refs.sections.get(f"{mode} from {day['origin']} to {day['destination']}", []):
            parsed = road(text)
            if parsed is not None:
                options.append(parsed['cost']*math.ceil(party/per))
    return min(options) if options else None


def minimum_costs(refs, route, spec, constraints):
    """Lower bounds in USD per category for the whole party; None where no public option is known."""
    party = spec['party'] or 1
    legs = [leg_minimum(refs, d, party, constraints) for d in route if d['origin'] != d['destination']]
    stays = []
    for city, nights in v40.stays_of(route):
        rooms = v41.eligible_rooms(refs, city, len(nights), party, constraints)
        stays.append(Decimal(rooms[0]['stay_cost']) if rooms else None)
    cities = list(dict.fromkeys(c for d in route for c in v13.allowed_entity_cities(d)))
    costs = sorted(numeric(r['average_cost_per_person']) for c in v41.candidates(refs, cities, []).values()
                   for r in c['restaurants'] if numeric(r['average_cost_per_person']) is not None)
    need = 3*sum(d['origin'] == d['destination'] for d in route)  # public rule: meals mandatory off travel days
    meals = sum(costs[:need], Decimal(0))*party if len(costs) >= need else None
    total = lambda xs: None if any(x is None for x in xs) else sum(xs, Decimal(0))
    return dict(transport=_text(total(legs)), lodging=_text(total(stays)), meals=_text(meals))


def below_floor(budget, floors):
    """Categories whose Qwen ceiling is below the deterministic floor (offline finding, never a rejection)."""
    return sorted(k for k, v in floors.items() if v is not None and budget['data'][k] < Decimal(v))


# Prompts -----------------------------------------------------------------------------------------
def node_instructions(node, body):
    inputs = {k: v['value'] for k, v in body['inputs'].items()}
    if node.kind == 'budget_allocation':
        refs = PublicReferences(body['external']['reference_information'])
        floors = minimum_costs(refs, inputs['segments']['data']['days'], inputs['specification'],
                               inputs['constraints']['constraints'])
        return (v41.node_instructions(node, body)
                + "MINIMUM FEASIBLE COSTS (deterministic lower bounds from the public tables for the whole party, "
                  "respecting the user's constraints; null = unknown): " + json.dumps(floors) + ". Each ceiling MUST "
                  "be at least its minimum, otherwise that category has no feasible choice; distribute only the "
                  "remainder.\n" + TRAVEL_DAY_MEALS)
    text = v41.node_instructions(node, body)
    if node.kind == 'lodging':
        return text+COPY_RULE+(LODGING_FLOOR if 'budget' in inputs else '')
    if node.kind == 'day_bundle':
        travel = any(w['origin'] != w['destination'] for w in v40._windows(inputs))
        return text+COPY_RULE+(TRAVEL_DAY_MEALS if travel and 'budget' in inputs else '')
    return text
