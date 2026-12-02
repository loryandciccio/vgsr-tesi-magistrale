"""Car purchase (the supervisor's example), as a spec only. Toy data.

No dimension at all: three coupled choices. The decomposition car -> insurance
and car -> dealer is not written anywhere; it follows from the grounding filters.
"""

ROW = lambda slot, field: ['get', ['row', ['cell', slot]], field]  # noqa: E731

SPEC = {
    'name': 'car_purchase',
    'description': 'Choose a car, an insurance plan for its class and a dealer of its brand within the budget.',
    'requirements': {
        'budget': {'type': 'number', 'description': 'total budget including insurance'},
        'min_seats': {'type': 'number', 'description': 'minimum number of seats', 'default': 1},
        'fuel': {'type': 'enum', 'values': ['petrol', 'diesel', 'electric', 'hybrid'], 'description': 'fuel type'},
        'months': {'type': 'number', 'description': 'insurance months to include', 'default': 12},
    },
    'catalogs': {
        'cars': {'key': 'model', 'fields': ['model', 'brand', 'price', 'seats', 'fuel', 'class']},
        'insurance': {'key': 'plan', 'fields': ['plan', 'class', 'monthly']},
        'dealers': {'key': 'dealer', 'fields': ['dealer', 'brand', 'fee']},
    },
    'dims': {},
    'slots': {
        'car': {'catalog': 'cars', 'prefer': ['min', 'price']},
        'insurance': {'catalog': 'insurance', 'prefer': ['min', 'monthly']},
        'dealer': {'catalog': 'dealers', 'prefer': ['min', 'fee']},
    },
    'constraints': [
        *[{'id': f'{s}_set', 'label': f'no {s} chosen', 'check': ['filled', ['cell', s]]}
          for s in ('car', 'insurance', 'dealer')],
        {'id': 'car_grounded', 'label': 'car not in the catalog', 'check': ['grounded', ['cell', 'car']]},
        {'id': 'seats', 'label': 'too few seats', 'check': ['ge', ROW('car', 'seats'), ['req', 'min_seats']]},
        {'id': 'fuel', 'label': 'wrong fuel type', 'where': ['given', 'fuel'],
         'check': ['eq', ROW('car', 'fuel'), ['req', 'fuel']]},
        {'id': 'insurance_class', 'label': 'insurance plan does not cover the car class',
         'check': ['grounded', ['cell', 'insurance'], ['class', ROW('car', 'class')]]},
        {'id': 'dealer_brand', 'label': 'dealer does not sell the car brand',
         'check': ['grounded', ['cell', 'dealer'], ['brand', ROW('car', 'brand')]]},
        {'id': 'budget', 'label': 'total cost exceeds the budget',
         'check': ['le', ['add', ROW('car', 'price'), ['mul', ROW('insurance', 'monthly'), ['req', 'months']],
                          ROW('dealer', 'fee')], ['req', 'budget']]},
    ],
}

CATALOGS = {
    'cars': [dict(model='Zeta Compact', brand='Zeta', price=18000, seats=5, fuel='petrol', **{'class': 'B'}),
             dict(model='Volt City', brand='Ampere', price=24000, seats=5, fuel='electric', **{'class': 'B'}),
             dict(model='Volt Family', brand='Ampere', price=32000, seats=7, fuel='electric', **{'class': 'C'}),
             dict(model='Torq Van', brand='Torq', price=27000, seats=8, fuel='diesel', **{'class': 'C'})],
    'insurance': [dict(plan='Basic B', monthly=60, **{'class': 'B'}), dict(plan='Plus B', monthly=90, **{'class': 'B'}),
                  dict(plan='Basic C', monthly=80, **{'class': 'C'}), dict(plan='Plus C', monthly=120, **{'class': 'C'})],
    'dealers': [dict(dealer='Ampere Roma', brand='Ampere', fee=500), dict(dealer='Ampere Milano', brand='Ampere', fee=300),
                dict(dealer='Zeta Roma', brand='Zeta', fee=400), dict(dealer='Torq Napoli', brand='Torq', fee=200)],
}

QUERY = 'I need an electric car with at least 7 seats; total budget 35000 euros including 12 months of insurance.'

EXTRACTION = {
    'budget': {'value': 35000, 'evidence': 'total budget 35000 euros'},
    'min_seats': {'value': 7, 'evidence': 'at least 7 seats'},
    'fuel': {'value': 'electric', 'evidence': 'an electric car'},
    'months': {'value': 12, 'evidence': '12 months of insurance'},
}

REQS = dict(budget=35000, min_seats=7, fuel='electric', months=12)

GOLD = {'car': 'Volt Family', 'insurance': 'Basic C', 'dealer': 'Ampere Milano'}

EXAMPLE = dict(query=QUERY, catalogs=CATALOGS, reqs=REQS, plan=GOLD, extraction=EXTRACTION)
