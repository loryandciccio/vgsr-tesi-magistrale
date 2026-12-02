"""TravelPlanner-like round trip (origin -> destination -> origin), as a spec only.

Toy catalogs, not TravelPlanner data. The structure of the current thesis system
(segments, transport when the city changes, accommodation on non-final nights,
meals and attractions per day, budget, minimum stay, distinct restaurants) is
expressed declaratively; no rule is coded in Python.
"""

ROW_PRICE = lambda slot, field='price': ['default', ['get', ['row', ['cell', slot, ['var', 'd']]], field], 0]  # noqa: E731
IN_DAY_CITY = lambda slot: ['or', ['grounded', ['cell', slot, ['var', 'd']], ['city', ['cell', 'from', ['var', 'd']]]],  # noqa: E731
                            ['grounded', ['cell', slot, ['var', 'd']], ['city', ['cell', 'to', ['var', 'd']]]]]
D = [['d', 'day']]

SPEC = {
    'name': 'travel_round_trip',
    'description': 'Plan a round trip day by day using only the given transport, hotels, restaurants and attractions.',
    'requirements': {
        'origin': {'type': 'text', 'description': 'departure and return city'},
        'destination': {'type': 'text', 'description': 'visited city'},
        'days': {'type': 'number', 'description': 'trip length in days'},
        'budget': {'type': 'number', 'description': 'total budget'},
        'people': {'type': 'number', 'description': 'number of travellers', 'default': 1},
        'room_type': {'type': 'enum', 'values': ['entire room', 'private room', 'shared room'],
                      'description': 'required room type'},
    },
    'catalogs': {
        'transport': {'key': 'id', 'fields': ['id', 'mode', 'origin', 'dest', 'price']},
        'hotels': {'key': 'name', 'fields': ['name', 'city', 'price', 'room_type', 'min_nights']},
        'restaurants': {'key': 'name', 'fields': ['name', 'city', 'avg_cost']},
        'attractions': {'key': 'name', 'fields': ['name', 'city']},
    },
    'dims': {'day': ['req', 'days']},
    'slots': {
        'from': {'dim': 'day', 'kind': 'text',
                 'derive': ['if', ['is_first', 'i'], ['req', 'origin'], ['req', 'destination']]},
        'to': {'dim': 'day', 'kind': 'text',
               'derive': ['if', ['is_last', 'i', 'day'], ['req', 'origin'], ['req', 'destination']]},
        'current_city': {'dim': 'day', 'kind': 'text',
                         'derive': ['if', ['eq', ['cell', 'from', ['var', 'i']], ['cell', 'to', ['var', 'i']]],
                                    ['cell', 'to', ['var', 'i']],
                                    ['concat', ['const', 'from '], ['cell', 'from', ['var', 'i']],
                                     ['const', ' to '], ['cell', 'to', ['var', 'i']]]]},
        'transport': {'dim': 'day', 'catalog': 'transport', 'prefer': ['min', 'price']},
        'accommodation': {'dim': 'day', 'catalog': 'hotels', 'prefer': ['min', 'price']},
        'breakfast': {'dim': 'day', 'catalog': 'restaurants', 'prefer': ['min', 'avg_cost']},
        'lunch': {'dim': 'day', 'catalog': 'restaurants', 'prefer': ['min', 'avg_cost']},
        'dinner': {'dim': 'day', 'catalog': 'restaurants', 'prefer': ['min', 'avg_cost']},
        'attractions': {'dim': 'day', 'catalog': 'attractions', 'many': True},
    },
    'groups': {'day_activities': ['breakfast', 'lunch', 'dinner', 'attractions']},
    'constraints': [
        {'id': 'transport_needed', 'forall': D, 'label': 'day {d}: the city changes but no transport is set',
         'where': ['neq', ['cell', 'from', ['var', 'd']], ['cell', 'to', ['var', 'd']]],
         'check': ['filled', ['cell', 'transport', ['var', 'd']]]},
        {'id': 'transport_grounded', 'forall': D, 'label': 'day {d}: transport is not a listed connection',
         'check': ['grounded', ['cell', 'transport', ['var', 'd']],
                   ['origin', ['cell', 'from', ['var', 'd']]], ['dest', ['cell', 'to', ['var', 'd']]]]},
        {'id': 'accommodation_needed', 'forall': D, 'label': 'night {d}: no accommodation',
         'where': ['not', ['is_last', 'd', 'day']], 'check': ['filled', ['cell', 'accommodation', ['var', 'd']]]},
        {'id': 'no_accommodation_last_day', 'forall': D, 'label': 'day {d}: accommodation on the return day',
         'where': ['is_last', 'd', 'day'], 'check': ['not', ['filled', ['cell', 'accommodation', ['var', 'd']]]]},
        {'id': 'accommodation_grounded', 'forall': D, 'label': 'night {d}: hotel not listed in the city',
         'check': ['grounded', ['cell', 'accommodation', ['var', 'd']], ['city', ['cell', 'to', ['var', 'd']]]]},
        {'id': 'minimum_stay', 'forall': D, 'label': 'night {d}: stay shorter than the hotel minimum',
         'where': ['filled', ['cell', 'accommodation', ['var', 'd']]],
         'check': ['ge', ['run_length', 'accommodation', ['var', 'd']],
                   ['get', ['row', ['cell', 'accommodation', ['var', 'd']]], 'min_nights']]},
        {'id': 'room_type', 'forall': D, 'label': 'night {d}: room type differs from the request',
         'where': ['and', ['given', 'room_type'], ['filled', ['cell', 'accommodation', ['var', 'd']]]],
         'check': ['eq', ['get', ['row', ['cell', 'accommodation', ['var', 'd']]], 'room_type'],
                   ['req', 'room_type']]},
        *[{'id': f'{m}_grounded', 'forall': D, 'label': f'day {{d}}: {m} not listed in the day cities',
           'check': IN_DAY_CITY(m)} for m in ('breakfast', 'lunch', 'dinner', 'attractions')],
        {'id': 'attraction_on_stay_days', 'forall': D, 'label': 'day {d}: no attraction on a full day',
         'where': ['eq', ['cell', 'from', ['var', 'd']], ['cell', 'to', ['var', 'd']]],
         'check': ['ge', ['size_of', ['cell', 'attractions', ['var', 'd']]], 1]},
        {'id': 'distinct_restaurants', 'label': 'a restaurant is repeated',
         'check': ['distinct', 'd', 'day', ['cell', 'breakfast', ['var', 'd']], ['cell', 'lunch', ['var', 'd']],
                   ['cell', 'dinner', ['var', 'd']]]},
        {'id': 'distinct_attractions', 'label': 'an attraction is repeated',
         'check': ['distinct', 'd', 'day', ['cell', 'attractions', ['var', 'd']]]},
        {'id': 'budget', 'label': 'total cost exceeds the budget',
         'where': ['given', 'budget'],
         'check': ['le', ['sum', 'd', 'day', ['add',
                   ['mul', ROW_PRICE('transport'), ['req', 'people']],
                   ROW_PRICE('accommodation'),
                   ['mul', ['add', ROW_PRICE('breakfast', 'avg_cost'), ROW_PRICE('lunch', 'avg_cost'),
                            ROW_PRICE('dinner', 'avg_cost')], ['req', 'people']]]],
                   ['req', 'budget']]},
    ],
}


def _t(i, mode, o, d, p):
    return dict(id=i, mode=mode, origin=o, dest=d, price=p)


CATALOGS = {
    'transport': [_t('F1', 'flight', 'Rome', 'Milan', 120), _t('T2', 'train', 'Rome', 'Milan', 60),
                  _t('F3', 'flight', 'Milan', 'Rome', 110), _t('T4', 'train', 'Milan', 'Rome', 55),
                  _t('T5', 'train', 'Rome', 'Naples', 30)],
    'hotels': [dict(name='Duomo Suites', city='Milan', price=300, room_type='entire room', min_nights=1),
               dict(name='Navigli Rooms', city='Milan', price=90, room_type='private room', min_nights=2),
               dict(name='Brera Loft', city='Milan', price=80, room_type='private room', min_nights=1),
               dict(name='Corso Hostel', city='Milan', price=40, room_type='shared room', min_nights=1),
               dict(name='Termini Inn', city='Rome', price=70, room_type='private room', min_nights=1)],
    'restaurants': [dict(name=n, city=c, avg_cost=p) for n, c, p in [
        ('Trattoria Milanese', 'Milan', 30), ('Risotteria', 'Milan', 25), ('Pizzeria Brera', 'Milan', 15),
        ('Caffe Duomo', 'Milan', 10), ('Osteria Navigli', 'Milan', 35), ('Roscioli', 'Rome', 40),
        ('Forno Campo', 'Rome', 8), ('Da Enzo', 'Rome', 30)]],
    'attractions': [dict(name=n, city=c) for n, c in [
        ('Duomo di Milano', 'Milan'), ('Castello Sforzesco', 'Milan'), ('Pinacoteca di Brera', 'Milan'),
        ('Colosseo', 'Rome')]],
}

QUERY = ('We are 2 people planning a 3-day trip from Rome to Milan with a budget of $900. '
         'We would like a private room.')

EXTRACTION = {
    'origin': {'value': 'Rome', 'evidence': 'from Rome to Milan'},
    'destination': {'value': 'Milan', 'evidence': 'from Rome to Milan'},
    'days': {'value': 3, 'evidence': '3-day trip'},
    'budget': {'value': 900, 'evidence': 'budget of $900'},
    'people': {'value': 2, 'evidence': 'We are 2 people'},
    'room_type': {'value': 'private room', 'evidence': 'a private room'},
}

REQS = dict(origin='Rome', destination='Milan', days=3, budget=900, people=2, room_type='private room')

GOLD = {  # annotated-plan style: list slots as "a; b" strings, derived cells omitted
    'transport[1]': 'T2', 'transport[2]': None, 'transport[3]': 'T4',
    'accommodation[1]': 'Navigli Rooms', 'accommodation[2]': 'Navigli Rooms', 'accommodation[3]': None,
    'breakfast[1]': 'Forno Campo', 'lunch[1]': 'Pizzeria Brera', 'dinner[1]': 'Trattoria Milanese',
    'breakfast[2]': 'Caffe Duomo', 'lunch[2]': 'Risotteria', 'dinner[2]': 'Osteria Navigli',
    'breakfast[3]': None, 'lunch[3]': 'Roscioli', 'dinner[3]': None,
    'attractions[1]': 'Duomo di Milano', 'attractions[2]': 'Castello Sforzesco; Pinacoteca di Brera',
    'attractions[3]': None,
}

EXAMPLE = dict(query=QUERY, catalogs=CATALOGS, reqs=REQS, plan=GOLD, extraction=EXTRACTION)
