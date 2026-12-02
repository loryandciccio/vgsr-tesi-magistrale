"""NATURAL PLAN, Trip Planning sub-task, as a spec only.

The decisions are only the visit order (one city per stop); the stay length of a
city comes from the request, and the flight day counts for both cities, as in the
benchmark convention (sum of stays = days + cities - 1). Flights are undirected
pairs; a derived ``leg`` cell names each consecutive pair so it can be grounded.

Event windows: the stay must contain the whole window. An overlap-only rule
accepted 24 Gemini answers that the official exact match rejects; containment
holds on all 1600 gold plans (checked offline on 19/11/2026). The official
evaluator (evaluate_trip_planning.py, read 19/11/2026) scores exact match of the
(city, stay) sequence rebuilt from the "Fly from A to B" lines, so the export must
contain them and the sentence "European cities for N days".
"""


def C(slot, var='k'):
    return ['cell', slot, ['var', var]]


def PREV(slot, var='k'):
    return ['cell', slot, ['sub', ['var', var], 1]]


CITY = lambda field, var='k': ['get', ['row', C('city', var)], field]  # noqa: E731
LAST = ['size', 'stop']

SPEC = {
    'name': 'natural_plan_trip',
    'description': ('Order the cities of a multi-city trip so that each stay has its requested length, '
                    'consecutive cities have a direct flight and events fall inside the stay.'),
    'requirements': {
        'cities': {'type': 'number', 'description': 'number of cities to visit'},
        'days': {'type': 'number', 'description': 'total trip length in days'},
    },
    'catalogs': {
        # a city without an event has no window: an empty window field means "no event" (NULL),
        # not an unknown value (the trusted kernel reads an undeclared empty field as UNKNOWN)
        'cities': {'key': 'name', 'fields': ['name', 'days', 'window_start', 'window_end'],
                   'null_means': {'window_start': 'null', 'window_end': 'null'}},
        'flights': {'key': 'pair', 'fields': ['pair', 'a', 'b']},
    },
    'dims': {'stop': ['req', 'cities']},
    'slots': {
        'city': {'dim': 'stop', 'catalog': 'cities', 'description': 'city of this stop'},
        'stay': {'dim': 'stop', 'kind': 'number', 'derive': ['get', ['row', ['cell', 'city', ['var', 'i']]], 'days']},
        'start': {'dim': 'stop', 'kind': 'number',
                  'derive': ['if', ['is_first', 'i'], 1, ['cell', 'end', ['sub', ['var', 'i'], 1]]]},
        'end': {'dim': 'stop', 'kind': 'number',
                'derive': ['sub', ['add', ['cell', 'start', ['var', 'i']], ['cell', 'stay', ['var', 'i']]], 1]},
        # Output line read by the official evaluator (it rebuilds the plan from flight lines).
        'flight': {'dim': 'stop', 'kind': 'text',
                   'derive': ['if', ['is_first', 'i'], None,
                              ['concat', ['const', '**Day '], ['cell', 'start', ['var', 'i']], ['const', ':** Fly from '],
                               ['cell', 'city', ['sub', ['var', 'i'], 1]], ['const', ' to '],
                               ['cell', 'city', ['var', 'i']], ['const', '.\n']]]},
        'leg': {'dim': 'stop', 'catalog': 'flights',
                'derive': ['if', ['is_first', 'i'], None,
                           ['concat', ['cell', 'city', ['sub', ['var', 'i'], 1]], ['const', '|'],
                            ['cell', 'city', ['var', 'i']]]]},
    },
    'constraints': [
        {'id': 'city_set', 'forall': [['k', 'stop']], 'label': 'stop {k}: no listed city',
         'check': ['and', ['filled', C('city')], ['grounded', C('city')]]},
        {'id': 'distinct_cities', 'label': 'a city is visited twice',
         'check': ['distinct', 'k', 'stop', C('city')]},
        {'id': 'direct_flight', 'forall': [['k', 'stop']], 'label': 'stop {k}: no direct flight from the previous city',
         'where': ['not', ['is_first', 'k']], 'uses': [PREV('city')],
         'check': ['grounded', ['cell', 'leg', ['var', 'k']]]},
        {'id': 'total_days', 'label': 'the stays do not add up to the trip length',
         'check': ['eq', ['cell', 'end', LAST], ['req', 'days']]},
        {'id': 'event_window', 'forall': [['k', 'stop']], 'label': 'stop {k}: the stay misses the event window',
         'where': ['filled', CITY('window_start')],
         # The stay must contain the whole window (consistent with all 1600 gold plans, 19/11/2026).
         'check': ['and', ['le', C('start'), CITY('window_start')], ['ge', C('end'), CITY('window_end')]]},
    ],
}

# Synthetic example in the benchmark's style (not taken from the dataset).
PROMPT = ('You plan to visit 3 European cities for 14 days in total. You only take direct flights to commute '
          'between cities. You want to spend 5 days in Dublin. You would like to meet your friends at Dublin '
          'between day 7 and day 11 to tour together. You plan to stay in Madrid for 7 days. You are going to '
          'attend a wedding in Madrid between day 1 and day 7. You would like to visit Oslo for 4 days.\n\n'
          'Here are the cities that have direct flights:\nDublin and Madrid, Dublin and Oslo.\n\n'
          'Find a trip plan of visiting the cities for 14 days by taking direct flights to commute between them.')
GOLDEN = ('Here is the trip plan for visiting the 3 European cities for 14 days:\n\n'
          '**Day 1-7:** Visiting Madrid for 7 days.\n**Day 7:** Fly from Madrid to Dublin.\n'
          '**Day 7-11:** Visiting Dublin for 5 days.\n**Day 11:** Fly from Dublin to Oslo.\n'
          '**Day 11-14:** Visiting Oslo for 4 days.')


# Declarative format layer: the same information as formats/natural_plan.py, as data (regex rules)
# that a model can propose and the onboarding checks accept. No Python per benchmark.
NAME = r'[A-Z][a-z]+(?: [A-Z][a-z]+)*'
EXTRACT = [
    {'catalog': None, 'pattern': r'visit \d+ European cities for \d+ days|for \d+ days by taking direct flights'},
    *[{'catalog': 'cities', 'pattern': p, 'rows': [{'key': '{name}', 'fields': {'name': '{name}', 'days': '{days}'}}],
       'numbers': ['days']} for p in (
        rf'(?:visit|stay in) (?P<name>{NAME}) for (?P<days>\d+) days',
        rf'spend (?P<days>\d+) days in (?P<name>{NAME})')],
    *[{'catalog': 'cities', 'pattern': p,
       'rows': [{'key': '{name}', 'fields': {'window_start': '{ws}', 'window_end': '{we}'}}],
       'numbers': ['window_start', 'window_end']} for p in (
        rf'(?:in|at) (?P<name>{NAME}) between day (?P<ws>\d+) and day (?P<we>\d+)',
        rf'From day (?P<ws>\d+) to day (?P<we>\d+), [^.]*? in (?P<name>{NAME})\.',
        rf'During day (?P<ws>\d+) and day (?P<we>\d+), [^.]*? in (?P<name>{NAME})\.')],
    {'catalog': 'flights', 'within': r'direct flights:(.*?)(?:\n\n|$)',
     'pattern': rf'(?<!from )(?P<a>{NAME}) and (?P<b>{NAME})',
     'rows': [{'key': '{a}|{b}', 'fields': {'a': '{a}', 'b': '{b}'}},
              {'key': '{b}|{a}', 'fields': {'a': '{b}', 'b': '{a}'}}]},
    {'catalog': 'flights', 'within': r'direct flights:(.*?)(?:\n\n|$)',
     'pattern': rf'from (?P<a>{NAME}) to (?P<b>{NAME})',
     'rows': [{'key': '{a}|{b}', 'fields': {'a': '{a}', 'b': '{b}'}}]},
]
READ_GOLD = [
    {'pattern': rf'Fly from (?P<a>{NAME}) to (?P<b>{NAME})', 'cells': {'city': '{a}'}, 'first_only': True},
    {'pattern': rf'Fly from (?P<a>{NAME}) to (?P<b>{NAME})', 'cells': {'city': '{b}'}},
    # stated stay ranges are read too, so an answer whose days contradict the derivation is rejected
    {'pattern': r'Day (?P<a>\d+)-(?P<b>\d+)', 'cells': {'start': '{a}', 'end': '{b}'}, 'numbers': ['start', 'end']},
]


def evaluator_expectation(spec, catalogs, reqs, plan):
    """What the official evaluator should rebuild from the answer for this plan: the
    (city, stay) sequence, stays from the request (A5-C-06). Compared with
    ``formats.natural_plan.evaluator_view`` of the exported text."""
    days = {row['name']: row['days'] for row in catalogs['cities']}
    out, k = [], 1
    while f'city[{k}]' in plan:
        city = plan[f'city[{k}]']
        if city not in days or type(days[city]) is not int:
            return []
        out.append((city, days[city]))
        k += 1
    return out
