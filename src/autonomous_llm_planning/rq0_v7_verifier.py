"""Independent partial public-evidence catalogue, never the official evaluator."""
from datetime import date, timedelta
from decimal import Decimal

from .instrumented_planning import checksum
from .operational_verifier_v2 import PublicReferences, transport
from .rq0_v7_dag import assemble, numeric
from .rq0_v7_interpreter import semantic_requirements, validate_specification
from .rq0_v7_metrics import coverage

VERSION = 'rq0-operational-v0.7-public-partial-v2'


def verify(registry, references):
    values = {k: a.value() for k, a in registry.current().items()}
    spec = values['specification']
    validate_specification(spec)
    refs = PublicReferences(references)
    findings = []
    def emit(identity, state, scope, evidence, mandatory=True, *, unit=None, applicable=True):
        findings.append(dict(id=identity, state=state, scope=list(scope), evidence=evidence,
                             mandatory=mandatory, unit=unit or identity, applicable=applicable))
    assembly = assemble(registry)
    emit('structure', 'PASS' if assembly['structurally_valid'] else 'FAIL', ('manifest',), 'Independent local Direct parser')
    emit('query_coverage', 'PASS' if spec['status'] == 'complete' else 'UNKNOWN', ('specification',), spec['unknowns'])
    selected = values['destinations']['data']['cities']
    emit('destination_count', 'PASS' if len(set(selected)) == spec['city_count'] else 'FAIL', ('destinations',), selected)
    emit('destination_identity', 'PASS' if not spec['destinations'] or set(selected) == set(spec['destinations']) else 'FAIL',
         ('destinations',), dict(requested=spec['destinations'], selected=selected), applicable=bool(spec['destinations']))
    emit('destination_region', 'UNKNOWN' if spec['region'] else 'PASS', ('destinations',),
         'Public city tables alone do not establish membership in requested region' if spec['region'] else 'No regional selection requested',
         applicable=bool(spec['region']))
    route = [values[f'window:{d:02}']['day'] for d in range(1, spec['days']+1)]
    expected_dates = [(date.fromisoformat(spec['dates'][0])+timedelta(days=i)).isoformat() for i in range(spec['days'])]
    visits = [d['destination'] for i, d in enumerate(route) if i == 0 or route[i-1]['destination'] != d['destination']]
    coherent = (route == values['segments']['data']['days'] and route[0]['origin'] == spec['origin']
                and [d['day'] for d in route] == list(range(1, spec['days']+1))
                and [d['date'] for d in route] == expected_dates
                and all(a['destination'] == b['origin'] for a, b in zip(route, route[1:]))
                and visits == values['city_order']['data']['cities'] and set(visits) == set(selected))
    emit('itinerary_contract', 'PASS' if coherent else 'FAIL', ('segments', 'city_order', 'destinations'),
         'Independent departure/date/continuity/selected-city coverage and visit-order checks')
    terminal = spec.get('terminal_destination')
    emit('return_convention', 'PASS' if terminal and route[-1]['destination'] == terminal else 'FAIL' if terminal else 'UNKNOWN',
         ('segments',), dict(policy=spec['return_policy'], explicit_terminal=terminal, actual_terminal=route[-1]['destination']))
    lower, prices_complete = Decimal(0), True
    groups, transport_states = [], []
    for day in range(1, spec['days']+1):
        suffix = f':{day:02}'
        d = values['window'+suffix]['day']
        travel = values['transport'+suffix]['data']['days'][0]['value']
        state, rows, _, _ = transport(travel, d['origin'], d['destination'], d['date'], refs)
        # A sentinel is an observed invalid selection, not proof that no mode can serve the route.
        transport_state = 'FAIL' if travel.strip() == 'No valid information.' and d['origin'] != d['destination'] else state.value
        transport_states.append(transport_state)
        emit('transport'+suffix, transport_state, ('transport'+suffix,),
             dict(selected=travel, reason='Selected transfer lacks valid information' if transport_state == 'FAIL' and travel.strip() == 'No valid information.'
                  else 'Public transport identity/route/date and duration check'))
        if rows:
            costs = [numeric(r.get('Price')) for r in rows]
            if all(p is not None for p in costs):
                lower += min(costs)
            else:
                prices_complete = False
        elif d['origin'] != d['destination']:
            prices_complete = False
        stay = values['stay'+suffix]['data']['days'][0]['value']
        if day < spec['days']:
            if groups and groups[-1]['name'] == stay and groups[-1]['city'] == d['destination']:
                groups[-1]['days'].append(day)
            else:
                groups.append(dict(name=stay, city=d['destination'], days=[day]))
        meals = values['meals'+suffix]['data']['days'][0]
        for field in ('breakfast', 'lunch', 'dinner'):
            matched, meal_city, known = refs.entity(meals[field], 'Restaurants in ', 'Name')
            if meal_city != d['destination']:
                matched = []
            emit(f'meal:{day}:{field}', 'PASS' if len(matched) == 1 else 'UNKNOWN' if not known or meals[field] == '-' else 'FAIL',
                 ('meals'+suffix,), 'Exact public restaurant row, independent of producer')
            if len(matched) == 1 and spec['party'] is not None and numeric(matched[0]['Average Cost']) is not None:
                lower += numeric(matched[0]['Average Cost'])*spec['party']
            else:
                prices_complete = False
        activity = values['activities'+suffix]['data']['days'][0]['value']
        matched, activity_city, known = refs.entity(activity, 'Attractions in ', 'Name')
        if activity_city != d['destination']:
            matched = []
        emit('activity'+suffix, 'PASS' if len(matched) == 1 else 'UNKNOWN' if not known or activity == '-' else 'FAIL',
             ('activities'+suffix,), 'Exact public attraction row')
        emit('timing'+suffix, 'UNKNOWN', ('calendar'+suffix,), 'No independently grounded hours/durations/full time witness')
    for index, group in enumerate(groups):
        scope = [f'stay:{d:02}' for d in group['days']]
        matched, stay_city, known = refs.entity(group['name'], 'Accommodations in ', 'NAME')
        if stay_city != group['city']:
            matched = []
        emit('lodging_identity:'+str(group['days'][0]), 'PASS' if len(matched) == 1 else 'FAIL' if known else 'UNKNOWN',
             scope, dict(selected=group['name'], expected_city=group['city']))
        row = matched[0] if len(matched) == 1 else None
        minimum = numeric(row['minimum nights']) if row else None
        occupancy = numeric(row['maximum occupancy']) if row else None
        for day in group['days']:
            emit('minimum_stay:'+str(day), 'UNKNOWN' if minimum is None else 'PASS' if len(group['days']) >= minimum else 'FAIL',
                 scope, dict(public_minimum=str(minimum), consecutive_nights=len(group['days'])),
                 unit='minimum_stay:group:'+str(group['days'][0]))
            emit('occupancy:'+str(day), 'UNKNOWN' if occupancy is None or spec['party'] is None else 'PASS' if occupancy >= spec['party'] else 'FAIL',
                 scope, 'One room per party is the explicit mock allocation; multi-room allocation not inferred',
                 unit='occupancy:group:'+str(group['days'][0]))
        price = numeric(row['price']) if row else None
        if price is not None:
            lower += price*len(group['days'])
        else:
            prices_complete = False
    for rule in semantic_requirements(spec['constraints']):
        kind, value = rule['kind'], rule['value']
        if kind == 'no_preference':
            continue
        # Preferences/intents are retained and reported, not silently promoted to hard bans.
        mandatory = rule['modality'] == 'required'
        if kind == 'transport':
            scopes = [f'transport:{d:02}' for d in range(1, spec['days']+1)]
            texts = [values[i]['data']['days'][0]['value'].lower() for i in scopes]
            bad = any('self-driving' in t for t in texts) if value == 'avoid_self_driving' else any('flight number' in t for t in texts)
            state = 'FAIL' if bad else 'PASS' if all(s == 'PASS' for s in transport_states) else 'UNKNOWN'
        else:
            scopes = [f'{"meals" if kind == "cuisine" else "stay"}:{d:02}' for d in range(1, spec['days']+1)]
            state = 'UNKNOWN'
            # Never infer permission from the absence of an explicit ban.
            if kind in ('house_permission', 'room'):
                states = []
                for group in groups:
                    matches, _, _ = refs.entity(group['name'], 'Accommodations in ', 'NAME')
                    if len(matches) != 1:
                        states.append('UNKNOWN'); continue
                    row = matches[0]
                    if kind == 'room':
                        states.append('PASS' if value in row['room type'].lower() else 'FAIL')
                    else:
                        prohibition = {'pets': 'no pets', 'parties': 'no parties', 'smoking': 'no smoking',
                                       'visitors': 'no visitors', 'children_under_10': 'no children under 10'}[value]
                        states.append('FAIL' if prohibition in row['house_rules'].lower() else 'UNKNOWN')
                state = 'FAIL' if 'FAIL' in states else 'PASS' if states and all(s == 'PASS' for s in states) else 'UNKNOWN'
            if rule.get('polarity') == 'forbid':
                state = 'UNKNOWN'  # negative house/room rules require separately reviewed semantics
        emit('requirement:'+rule['id'], state, scopes, rule, mandatory)
    budget = numeric(spec['budget_usd'])
    over = budget is not None and lower > budget and spec['budget_qualifier'] == 'requested_ceiling'
    emit('budget', 'FAIL' if over else 'UNKNOWN', tuple(k for k in values if k.startswith(('stay:', 'meals:', 'transport:'))),
         dict(listed_lower=str(lower), listed_priced_complete=prices_complete,
              scope='Public listed meal/person, room/night and transport lower-bound conventions only; no all-in upper bound'))
    emit('budget_cost_coverage', 'UNKNOWN', ('constraints',), 'No all-in bound: unlisted/taxes/attraction fees/room and road capacities not certified')
    mandatory_states = [f['state'] for f in findings if f['mandatory']]
    state = 'FAIL' if 'FAIL' in mandatory_states else 'UNKNOWN' if 'UNKNOWN' in mandatory_states else 'PASS'
    report = dict(version=VERSION, contract_sha256=checksum([VERSION, 'listed-lower-v1', 'one-room-mock-allocation', 'return-unspecified']),
                  state=state, findings=findings, assembly=assembly, official_success='NOT_EVALUATED',
                  catalogue_complete=False, required_check_ids=[f['id'] for f in findings if f['mandatory'] and f['applicable']])
    report['coverage'] = coverage(report)
    return report
