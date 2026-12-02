"""TravelPlanner cohort repair profile v2.3: v2.2 plus deterministic budget context and a two-round wallet.

Live v2.2 (manifest b285fcdf…631d, 11 paired rows) raised the pinned official
commonsense micro from 0.625 to 0.761 (R0) / 0.750 (R1), with no final pass: the
producers never see the query budget, so once lodging appears the plan exceeds
it (rows 3, 4, 15, 17), and lodging still abstains on 7/11 rows although public
rooms compatible with minimum nights and occupancy exist. A 7-call wallet also
allowed one round only.

v2.3 keeps S0 (live v2.1 construction), arms, selectors, sibling context, the
operational verifier v2.0 and the construction prompts unchanged, and adds:

1. ``feedback.budget_context`` for every regenerated transfer, lodging and day
   bundle, in every arm (independent of the sibling-context ablation): the query
   ceiling and party, the public cost convention of the pinned
   ``evaluation/hard_constraint.py:get_total_cost`` (re-implemented on the
   supplied public tables, never executed), the cost of the current selections
   by component, the cost of this artifact and ``available_for_this_artifact``.
   It is computed from the current state when the request is built, like the
   findings, and is advisory: no outcome rule changes.
2. For lodging only, ``eligible_accommodations``: the public rows of the
   overnight city with minimum nights <= contiguous nights, maximum occupancy >=
   party (the single-room convention of the operational verifier) and a unique
   public name, with their stay cost, cheapest first. It is a deterministic
   public pre-filter; the model still chooses and must honour room/house rules.
3. A wallet of ``max_rounds`` x generative producers (identical for all arms), so
   a second round fits (see ``cohort_v23``).

The repair suffix is v2.2's plus one BUDGET paragraph. v2.0-v2.2 files are not
modified; consumed phases stay replayable.
"""
import hashlib
import math
from collections import Counter
from decimal import Decimal
from pathlib import Path

from . import cohort_profile
from .cohort_profile_v22 import ENVELOPE_RULE, REPAIR_SUFFIX_V22, TravelPlannerCohortV22
from ...operational_verifier_v2 import PublicReferences, road
from ...rq0_v7_dag import numeric

REPAIR_VERSION = 'tp-dfixed-cohort-v2.3-repair-budget-context-v1'
REPAIR_ROOT_RELATIVE = 'results/rq0/v2_3/repair'
COST_RULE = ('Public cost convention of evaluation/hard_constraint.py:get_total_cost (pinned e52c87f4), '
             're-implemented on the supplied tables: flight Price x people; self-driving cost x ceil(people/5); '
             'taxi cost x ceil(people/4); accommodation price per night x ceil(people/maximum occupancy); '
             'restaurant Average Cost x people per meal; attractions free.')
BUDGET_RULE = (
    "BUDGET: feedback.budget_context gives the query budget ceiling, the public cost convention, the cost of the "
    "current plan by component, the current cost of this artifact and available_for_this_artifact (ceiling minus "
    "the cost of every other current selection). Keep the cost of this artifact within available_for_this_artifact "
    "whenever a public option allows it: prefer cheaper public options that satisfy every other rule, and never use "
    "'-' to save money. For lodging, feedback.budget_context.eligible_accommodations lists the public rooms already "
    "compatible with the minimum nights and with one room for the whole party, with their total stay cost, cheapest "
    "first: choose one of them that also satisfies the query's room type and house rules.\n")
REPAIR_SUFFIX_V23 = REPAIR_SUFFIX_V22.replace('REPAIR MODE (v2.2).', 'REPAIR MODE (v2.3).', 1)+BUDGET_RULE
CODE_FILES = ('adapters/travelplanner/cohort_profile_v23.py', 'adapters/travelplanner/cohort_v23.py')
BUDGET_KINDS = ('transfer', 'lodging', 'day_bundle')
assert REPAIR_SUFFIX_V23.startswith('REPAIR MODE (v2.3).') and ENVELOPE_RULE in REPAIR_SUFFIX_V23


def code_sha256():
    package = Path(__file__).resolve().parents[2]
    return {name: hashlib.sha256((package/name).read_bytes()).hexdigest() for name in CODE_FILES}


def _text(value):
    return None if value is None else format(value.normalize(), 'f') if value != value.to_integral() else str(int(value))


def _days(values, prefix):
    return sorted(k for k in values if k.startswith(prefix+':'))


def _first(refs, value, prefix, column):
    if not value or value == '-':
        return None
    rows, _, _ = refs.entity(value, prefix, column)
    return rows[0] if rows else None  # upstream takes the first matching row


def plan_cost(values, refs, party):
    """Cost of the current selections by artifact, with the public convention; unpriced items are listed."""
    by_artifact, unpriced = {}, []
    for key in _days(values, 'transport'):
        text = values[key]['data']['days'][0]['value']; cost = Decimal(0)
        if text.startswith('Flight Number: '):
            number = text.split('Flight Number: ')[1].split(',')[0]
            prices = [numeric(r.get('Price')) for s, rows in refs.tables.items() if s.startswith('Flight from ')
                      for r in rows if r.get('Flight Number') == number]
            if prices and prices[0] is not None:
                cost = prices[0]*party
            else:
                unpriced.append(key)
        elif text != '-':
            parsed = road(text)
            if parsed is None:
                unpriced.append(key)
            else:
                cost = parsed['cost']*math.ceil(party/(5 if parsed['mode'] == 'self-driving' else 4))
        by_artifact[key] = cost
    for key in _days(values, 'stay'):
        text = values[key]['data']['days'][0]['value']; cost = Decimal(0)
        row = _first(refs, text, 'Accommodations in ', 'NAME')
        if row is not None and numeric(row['price']) is not None and numeric(row['maximum occupancy']):
            cost = numeric(row['price'])*math.ceil(party/numeric(row['maximum occupancy']))
        elif text != '-':
            unpriced.append(key)
        by_artifact[key] = cost
    for key in _days(values, 'meals'):
        meals = values[key]['data']['days'][0]; cost = Decimal(0)
        for field in ('breakfast', 'lunch', 'dinner'):
            row = _first(refs, meals[field], 'Restaurants in ', 'Name')
            if row is not None and numeric(row['Average Cost']) is not None:
                cost += numeric(row['Average Cost'])*party
            elif meals[field] != '-':
                unpriced.append(f'{key}:{field}')
        by_artifact[key] = cost
    return by_artifact, unpriced


def eligible_accommodations(refs, city, nights, party):
    section = refs.tables.get('Accommodations in '+city, [])
    counts = Counter(r['NAME'] for r in section)
    rows = []
    for r in section:
        price, minimum, occupancy = numeric(r['price']), numeric(r['minimum nights']), numeric(r['maximum occupancy'])
        if counts[r['NAME']] != 1 or None in (price, minimum, occupancy) or minimum > nights or occupancy < party:
            continue
        rows.append(dict(name=f"{r['NAME']}, {city}", price_per_night=_text(price), stay_cost=_text(price*nights),
                         room_type=r['room type'], house_rules=r['house_rules'], minimum_nights=_text(minimum),
                         maximum_occupancy=_text(occupancy)))
    return sorted(rows, key=lambda x: (Decimal(x['stay_cost']), x['name']))


def own_artifacts(node, values):
    day = node.identity.split(':')[1]
    if node.kind == 'transfer':
        return [f'transport:{day}']
    if node.kind == 'day_bundle':
        return [f'meals:{day}']
    windows = sorted(p for p in node.parents if p.startswith('window:'))
    return [f'stay:{w.split(":")[1]}' for w in windows if f'stay:{w.split(":")[1]}' in values]


def budget_context(node, registry, public):
    if node.kind not in BUDGET_KINDS:
        return None
    values = {k: a.value() for k, a in registry.current().items()}
    spec = values['specification']; party = spec['party']; ceiling = numeric(spec['budget_usd'])
    if party is None or ceiling is None:
        return None
    refs = PublicReferences(public['reference_information'])
    by_artifact, unpriced = plan_cost(values, refs, party)
    total = sum(by_artifact.values(), Decimal(0))
    own = own_artifacts(node, values)
    mine = sum((by_artifact.get(k, Decimal(0)) for k in own), Decimal(0))
    component = lambda prefix: _text(sum((v for k, v in by_artifact.items() if k.startswith(prefix)), Decimal(0)))
    context = dict(ceiling=_text(ceiling), qualifier=spec['budget_qualifier'], people=party, cost_rule=COST_RULE,
                   current_cost=dict(transport=component('transport:'), accommodation=component('stay:'),
                                     meals=component('meals:'), total=_text(total)),
                   unpriced_selections=sorted(unpriced), this_artifact=own, this_artifact_cost=_text(mine),
                   available_for_this_artifact=_text(ceiling-(total-mine)),
                   note='Current selections of this state; artifacts still to be regenerated in this round are counted as they are now.')
    if node.kind == 'lodging':
        windows = [values[p]['day'] for p in sorted(node.parents) if p.startswith('window:')]
        context['eligible_accommodations'] = eligible_accommodations(refs, windows[0]['destination'], len(windows), party)
    return context


class TravelPlannerCohortV23(TravelPlannerCohortV22):
    repair_version = REPAIR_VERSION

    def __init__(self, row_index):
        super().__init__(row_index)  # construction roots, prefix and version stay v2.1
        self.repair_root_relative = f'{REPAIR_ROOT_RELATIVE}/train_{row_index:02}'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative
        self._public = None

    def prepare(self, public=None):
        prepared = super().prepare(public)
        self._public = prepared['public']
        return prepared

    feedback_rule = (TravelPlannerCohortV22.feedback_rule+' Transfers, lodging and day bundles also receive '
                     'budget_context (public cost convention; lodging adds eligible_accommodations), in every arm.')

    def feedback_for(self, node, report, registry, graph, round_):
        feedback = super().feedback_for(node, report, registry, graph, round_)
        if self._public is None:
            raise ValueError('prepare_before_repair')
        context = budget_context(node, registry, self._public)
        return feedback if context is None else dict(feedback, budget_context=context)

    def repair_suffix(self, node):
        return REPAIR_SUFFIX_V23
