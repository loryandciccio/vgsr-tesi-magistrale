"""Operational verifier v2.1: complete public budget and travel-day absence rule (phase B prerequisite).

v2.1 is a post-processing of a v2.0 report and changes only two families of
findings. Both are defects of v2.0 measured on train v4.3 (see
``docs/phase_b_repair_design_20261111.md``).

* ``budget``: v2.0 computed only a lower bound (``listed_priced_complete=false``),
  so the state was UNKNOWN in 12 of 14 train rows. v2.1 computes the whole-trip
  cost with the public cost conventions of the benchmark, read statically from
  ``evaluation/hard_constraint.py:get_total_cost`` and never executed on outputs:
  - flight: price x people;
  - self-driving: cost x ceil(people/5);
  - taxi: cost x ceil(people/4);
  - each listed meal: average cost x people;
  - each listed nightly accommodation: price x ceil(people/maximum occupancy).
  The record of a restaurant or accommodation is the first row of the city's public
  section whose name contains the selected name, as in the public matching. The
  state is PASS iff total <= budget and FAIL otherwise. It stays UNKNOWN when an item
  cannot be priced, unless the priced part alone already exceeds the budget.
* ``meal:D:*`` and ``activity:DD`` on a travel day: the public
  ``commonsense_constraint.py:is_not_absent`` does not require meals or the
  attraction on a day whose current city reads "from A to B". A ``'-'`` there is
  PASS, where v2.0 gave UNKNOWN. An ungrounded name stays as v2.0 left it.
* new mandatory finding ``transport_modes``: the public
  ``commonsense_constraint.py:is_valid_transportation`` forbids self-driving together
  with a flight or a taxi anywhere in the trip and requires a day-1 transport. v2.0
  had no such check (train: one false RECOVERED, v4.2 D-auto row 4).

The cost conventions are implemented here independently of the producer catalogue
(``decomposer_v43``); a test checks that the two agree. Only public references and
the current plan are read. The official evaluator is never run or consulted.
"""
from decimal import Decimal
import math

from ...operational_verifier_v2 import PublicReferences, road
from ...rq0_v7_dag import numeric
from ...rq0_v7_metrics import coverage
from ...instrumented_planning import checksum

VERSION = 'tp-operational-v2.1-public-budget-travel-day-absence-v1'
COST_SOURCE = dict(
    repository='OSU-NLP-Group/TravelPlanner', upstream_commit='e52c87f4ac348a3410c46dc3553c519db5ec5e23',
    functions=['evaluation/hard_constraint.py:get_total_cost', 'evaluation/commonsense_constraint.py:is_not_absent'],
    usage='Static reading of public rules; the evaluator is never run on outputs or used as repair feedback.')
TRAVEL_DAY_RULE = 'evaluation/commonsense_constraint.py:is_not_absent (meals and attraction optional on a travel day)'


def _missing(text):
    return text in ('', '-', None)


def _first_containing(refs, text, prefix, name_column):
    """First public row of the selected city whose name contains the selected name (public matching)."""
    name, separator, city = text.strip().rpartition(', ')
    if not separator:
        return None
    if '(' in city:
        city = city.split('(')[0].strip()
    rows = refs.tables.get(prefix+city)
    if rows is None or prefix+city in refs.ambiguous:
        return None
    for row in rows:
        if name in str(row.get(name_column, '')):
            return row
    return None


def transport_cost(text, refs, party):
    if _missing(text):
        return Decimal(0)
    if 'flight number' in text.lower():
        number = text.split('Flight Number: ')[1].split(',')[0] if 'Flight Number: ' in text else None
        for section, rows in refs.tables.items():
            if section.startswith('Flight from '):
                for row in rows:
                    if row.get('Flight Number') == number and numeric(row.get('Price')) is not None:
                        return numeric(row['Price'])*party
        return None
    parsed = road(text)
    if parsed is None:
        return None
    return parsed['cost']*math.ceil(party/(5 if parsed['mode'] == 'self-driving' else 4))


def meal_cost(text, refs, party):
    if _missing(text):
        return Decimal(0)
    row = _first_containing(refs, text, 'Restaurants in ', 'Name')
    cost = numeric(row['Average Cost']) if row else None
    return cost*party if cost is not None else None


def night_cost(text, refs, party):
    if _missing(text):
        return Decimal(0)
    row = _first_containing(refs, text, 'Accommodations in ', 'NAME')
    if row is None:
        return None
    price, occupancy = numeric(row['price']), numeric(row['maximum occupancy'])
    if price is None or not occupancy:
        return None
    return price*math.ceil(party/occupancy)


def total_cost(current, spec, refs):
    """(priced total, list of unpriced items, itemized list) over the whole plan."""
    party = spec['party'] or 1
    items, unpriced = [], []
    for d in range(1, spec['days']+1):
        day = [('transport', current[f'transport:{d:02}'].value()['data']['days'][0]['value'], transport_cost),
               ('stay', current[f'stay:{d:02}'].value()['data']['days'][0]['value'], night_cost)]
        meals = current[f'meals:{d:02}'].value()['data']['days'][0]
        day += [(f, meals[f], meal_cost) for f in ('breakfast', 'lunch', 'dinner')]
        for kind, text, function in day:
            cost = function(text, refs, party)
            if cost is None:
                unpriced.append(dict(day=d, kind=kind, value=text))
            elif cost:
                items.append(dict(day=d, kind=kind, value=text, cost=str(cost)))
    return sum((Decimal(i['cost']) for i in items), Decimal(0)), unpriced, items


def mode_of(text):
    """The public ``transportation_match`` order: taxi, then self-driving, then flight."""
    low = text.lower()
    return 'Taxi' if 'taxi' in low else 'Self-driving' if 'self-driving' in low else 'Flight' if 'flight' in low else None


def transport_modes(current, spec):
    values = [current[f'transport:{d:02}'].value()['data']['days'][0]['value'] for d in range(1, spec['days']+1)]
    modes = [mode_of(v) for v in values if not _missing(v)]
    conflict = 'Self-driving' in modes and ('Flight' in modes or 'Taxi' in modes)
    state = 'FAIL' if _missing(values[0]) or conflict else 'PASS'
    return state, dict(rule='evaluation/commonsense_constraint.py:is_valid_transportation', modes=modes,
                       day_one_missing=_missing(values[0]), conflict=conflict)


def apply(report, current, spec, references, owner=None):
    """Re-evaluate budget and travel-day absence findings of a v2.0 report and add ``transport_modes``, in place.

    ``owner`` maps an artifact identity to its producer (or None); it attributes the new finding.
    """
    refs = PublicReferences(references)
    if not any(f['id'] == 'transport_modes' for f in report['findings']):
        state, evidence = transport_modes(current, spec)
        scope = [f'transport:{d:02}' for d in range(1, spec['days']+1)]
        report['findings'].append(dict(id='transport_modes', state=state, scope=scope, evidence=evidence, mandatory=True,
                                       unit='transport_modes', applicable=True,
                                       symptom_producers=sorted({o for i in scope for o in [owner(i) if owner else None] if o}),
                                       missing_information=[]))
        report['required_check_ids'].append('transport_modes')
    for finding in report['findings']:
        kind = finding['id'].split(':')[0]
        if kind in ('meal', 'activity') and finding['state'] == 'UNKNOWN':
            evidence = finding['evidence'] if isinstance(finding['evidence'], dict) else {}
            if len(evidence.get('allowed_cities', ())) == 2 and _missing(evidence.get('selected')):
                finding.update(state='PASS', evidence=dict(evidence, absence_rule=TRAVEL_DAY_RULE),
                               missing_information=[])
    budget = next((f for f in report['findings'] if f['id'] == 'budget'), None)
    ceiling = numeric(spec['budget_usd']) if spec.get('budget_usd') is not None else None
    if budget is not None and ceiling is not None and spec.get('budget_qualifier') == 'requested_ceiling':
        total, unpriced, items = total_cost(current, spec, refs)
        state = 'FAIL' if total > ceiling else 'UNKNOWN' if unpriced else 'PASS'
        budget.update(state=state, evidence=dict(rule='public cost conventions (get_total_cost), total <= budget',
                                                 total=str(total), ceiling=str(ceiling), complete=not unpriced,
                                                 unpriced=unpriced, items=items, margin=str(ceiling-total)),
                      missing_information=unpriced if state == 'UNKNOWN' else [])
    states = [f['state'] for f in report['findings'] if f['mandatory']]
    report['state'] = 'FAIL' if 'FAIL' in states else 'UNKNOWN' if 'UNKNOWN' in states else 'PASS'
    report.update(version=VERSION, public_cost_source=COST_SOURCE,
                  contract_sha256=checksum([report['contract_sha256'], 'public-budget-travel-day-absence-v1']))
    report['coverage'] = coverage(report)
    return report


__all__ = ('VERSION', 'apply', 'total_cost', 'transport_cost', 'meal_cost', 'night_cost')
