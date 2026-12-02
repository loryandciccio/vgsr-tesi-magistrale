"""TravelPlanner (three-day, single destination) public-rule spec for the parity study.

Written to mirror the frozen campaign verifier's plan-level checks; family names
match the frozen finding ids. Not covered on purpose: query interpretation,
room/house/cuisine requirements, occupancy, timing, destination/route contracts
(they depend on the interpretation layer, not on the plan cells).

Conventions copied from the frozen verifier (not re-decided here): transport is
priced per person for flights and per vehicle (5 seats self-driving, 4 taxi);
lodging per night times ceil(party / maximum occupancy); meals per person; the
budget is FAIL when the listed lower bound exceeds it, PASS only if all priced.
"""
D = [['d', 'day']]


def C(slot, var='d'):
    return ['cell', slot, ['var', var]]


def ROW(slot, field, var='d'):
    return ['get', ['row', C(slot, var)], field]


NOT_LAST = ['not', ['is_last', 'd', 'day']]
TRANSIT = ['neq', C('from'), C('to')]
STAY = ['eq', C('from'), C('to')]
CONST = lambda v: ['const', v]  # noqa: E731


def IN_DAY_CITIES(slot):
    return ['or', ['grounded', C(slot), ['city', C('from')]], ['grounded', C(slot), ['city', C('to')]]]


def MODE(var):
    return ['default', ROW('transport', 'mode', var), CONST('-')]


TRANSPORT_COST = ['mul', ROW('transport', 'price'), ['ceil_div', ['req', 'party'], ROW('transport', 'unit')]]
LODGING_COST = ['mul', ROW('accommodation', 'price'), ['ceil_div', ['req', 'party'], ROW('accommodation', 'max_occupancy')]]
MEAL_COST = {m: ['mul', ROW(m, 'avg_cost'), ['req', 'party']] for m in ('breakfast', 'lunch', 'dinner')}
TERMS = [('transport', TRANSPORT_COST), ('accommodation', LODGING_COST), *MEAL_COST.items()]
LOWER = ['sum', 'd', 'day', ['add', *[['known_or', e, 0] for _, e in TERMS]]]
PRICED = ['forall', 'd', 'day', ['and', *[['or', ['not', ['filled', C(s)]], ['known', e]] for s, e in TERMS]]]

SPEC = {
    'name': 'travelplanner_public_rules',
    'description': 'TravelPlanner sole-planning, three-day round trip to one destination.',
    'requirements': {
        'days': {'type': 'number', 'description': 'trip length'},
        'party': {'type': 'number', 'description': 'travellers'},
        'budget': {'type': 'number', 'description': 'requested ceiling in USD'},
        'dates': {'type': 'list', 'description': 'ISO date of each day'},
    },
    'catalogs': {
        'transport': {'key': 'key', 'fields': ['key', 'mode', 'origin', 'dest', 'date', 'price', 'unit']},
        'hotels': {'key': 'key', 'partition': 'city', 'fields': ['key', 'city', 'price', 'room_type', 'min_nights', 'max_occupancy']},
        'restaurants': {'key': 'key', 'partition': 'city', 'fields': ['key', 'city', 'avg_cost']},
        'attractions': {'key': 'key', 'partition': 'city', 'fields': ['key', 'city']},
    },
    'dims': {'day': ['req', 'days']},
    'slots': {
        'from': {'dim': 'day', 'kind': 'text'}, 'to': {'dim': 'day', 'kind': 'text'},
        'transport': {'dim': 'day', 'catalog': 'transport'},
        'accommodation': {'dim': 'day', 'catalog': 'hotels'},
        'breakfast': {'dim': 'day', 'catalog': 'restaurants'},
        'lunch': {'dim': 'day', 'catalog': 'restaurants'},
        'dinner': {'dim': 'day', 'catalog': 'restaurants'},
        **{m+'_city': {'dim': 'day', 'kind': 'text', 'description': 'city written in the plan'}
           for m in ('breakfast', 'lunch', 'dinner')},
        'attractions': {'dim': 'day', 'catalog': 'attractions', 'many': True},
    },
    'constraints': [
        {'id': 'transport', 'forall': D, 'label': 'day {d}: transport missing or not a listed connection',
         'check': ['and', ['implies', TRANSIT, ['filled', C('transport')]],
                   ['implies', ['filled', C('transport')], ['or',
                    ['and', ['eq', ROW('transport', 'mode'), CONST('flight')],
                     ['grounded', C('transport'), ['origin', C('from')], ['dest', C('to')],
                      ['date', ['nth', ['req', 'dates'], ['var', 'd']]]]],
                    ['and', ['neq', ROW('transport', 'mode'), CONST('flight')],
                     ['grounded', C('transport'), ['origin', C('from')], ['dest', C('to')]]]]]]},
        # A meal names its own city ("Name, City"): that city must be a day city and the name must be
        # listed there; an uncovered city (no table) stays UNKNOWN through the catalog partition.
        *[{'id': f'meal_{m}', 'forall': D, 'label': f'day {{d}}: {m} not listed in the day cities',
           'check': ['implies', ['filled', C(m)],
                     ['and', ['in', C(m+'_city'), C('from'), C('to')],
                      ['grounded', C(m), ['city', C(m+'_city')]]]]} for m in ('breakfast', 'lunch', 'dinner')],
        {'id': 'activity', 'forall': D, 'label': 'day {d}: attraction not listed in the day cities',
         'check': ['implies', ['filled', C('attractions')], IN_DAY_CITIES('attractions')]},
        {'id': 'lodging', 'forall': D, 'label': 'night {d}: accommodation not listed in the city', 'where': NOT_LAST,
         'check': ['implies', ['filled', C('accommodation')],
                   ['grounded', C('accommodation'), ['city', C('to')]]]},
        {'id': 'minimum_stay', 'forall': D, 'label': 'night {d}: stay shorter than the minimum',
         'where': ['and', NOT_LAST, ['filled', C('accommodation')]],
         'check': ['ge', ['run_length', 'accommodation', ['var', 'd']], ROW('accommodation', 'min_nights')]},
        {'id': 'diverse_restaurants', 'label': 'a restaurant is repeated',
         'check': ['distinct', 'd', 'day', C('breakfast'), C('lunch'), C('dinner')]},
        {'id': 'diverse_attractions', 'label': 'an attraction is repeated',
         'check': ['distinct', 'd', 'day', C('attractions')]},
        {'id': 'present_transport', 'forall': D, 'label': 'day {d}: no transport on a travel day',
         'where': TRANSIT, 'check': ['filled', C('transport')]},
        {'id': 'present_attraction', 'forall': D, 'label': 'day {d}: no attraction on a full day',
         'where': STAY, 'check': ['ge', ['size_of', C('attractions')], 1]},
        {'id': 'present_meals', 'forall': D, 'label': 'day {d}: a meal is missing on a full day',
         'where': STAY, 'check': ['and', *[['filled', C(m)] for m in ('breakfast', 'lunch', 'dinner')]]},
        {'id': 'present_accommodation', 'forall': D, 'label': 'night {d}: no accommodation',
         'where': NOT_LAST, 'check': ['filled', C('accommodation')]},
        {'id': 'transport_modes', 'label': 'day 1 without transport, or self-driving mixed with flight/taxi',
         'check': ['and', ['filled', ['cell', 'transport', 1]],
                   ['forall', 'e', 'day', ['forall', 'f', 'day', ['not', ['and',
                    ['eq', MODE('e'), CONST('self-driving')], ['in', MODE('f'), CONST('flight'), CONST('taxi')]]]]]]},
        {'id': 'budget', 'label': 'listed costs exceed the budget', 'where': ['given', 'budget'],
         'check': ['if', ['gt', LOWER, ['req', 'budget']], False, ['if', PRICED, True, ['unknown']]]},
    ],
}
