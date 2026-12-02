"""Calendar scheduling (NATURAL PLAN-like), as a spec only. Toy data.

Nothing about days, cities or hotels: meetings, busy intervals, rooms. Times are
discretised as a catalog so that candidates can be pruned like any other choice.
"""

START = lambda m: ['get', ['row', ['cell', 'start', ['var', m]]], 'minute']  # noqa: E731
END = lambda m: ['add', START(m), ['req', 'duration']]  # noqa: E731
M = [['m', 'meeting']]

SPEC = {
    'name': 'calendar_scheduling',
    'description': 'Schedule the requested meetings inside working hours, avoiding busy intervals, in suitable rooms.',
    'requirements': {
        'meetings': {'type': 'number', 'description': 'number of meetings', 'default': 1},
        'duration': {'type': 'number', 'description': 'meeting length in minutes'},
        'attendees': {'type': 'number', 'description': 'people per meeting'},
        'start_hour': {'type': 'number', 'description': 'earliest hour', 'default': 9},
        'end_hour': {'type': 'number', 'description': 'latest hour', 'default': 17},
    },
    'catalogs': {
        'times': {'key': 'label', 'fields': ['label', 'minute']},
        'busy': {'key': 'id', 'fields': ['id', 'person', 'start', 'end']},
        'rooms': {'key': 'name', 'fields': ['name', 'capacity', 'cost']},
    },
    'dims': {'meeting': ['req', 'meetings']},
    'slots': {
        'start': {'dim': 'meeting', 'catalog': 'times', 'description': 'start time'},
        'room': {'dim': 'meeting', 'catalog': 'rooms', 'prefer': ['min', 'cost']},
    },
    'constraints': [
        {'id': 'start_set', 'forall': M, 'label': 'meeting {m}: no start time',
         'check': ['filled', ['cell', 'start', ['var', 'm']]]},
        {'id': 'room_set', 'forall': M, 'label': 'meeting {m}: no room',
         'check': ['filled', ['cell', 'room', ['var', 'm']]]},
        {'id': 'start_grounded', 'forall': M, 'label': 'meeting {m}: unknown time',
         'check': ['grounded', ['cell', 'start', ['var', 'm']]]},
        {'id': 'room_grounded', 'forall': M, 'label': 'meeting {m}: unknown room',
         'check': ['grounded', ['cell', 'room', ['var', 'm']]]},
        {'id': 'working_hours', 'forall': M, 'label': 'meeting {m}: outside working hours',
         'check': ['and', ['ge', START('m'), ['mul', ['req', 'start_hour'], 60]],
                   ['le', END('m'), ['mul', ['req', 'end_hour'], 60]]]},
        {'id': 'not_busy', 'forall': M, 'label': 'meeting {m}: overlaps a busy interval',
         'check': ['forall_rows', 'b', 'busy', ['or', ['le', END('m'), ['get', ['var', 'b'], 'start']],
                                                ['ge', START('m'), ['get', ['var', 'b'], 'end']]]]},
        {'id': 'meetings_disjoint', 'forall': [['m', 'meeting'], ['k', 'meeting']],
         'label': 'meetings {m} and {k} overlap',
         'where': ['lt', ['var', 'm'], ['var', 'k']],
         'check': ['or', ['le', END('m'), START('k')], ['ge', START('m'), END('k')]]},
        {'id': 'capacity', 'forall': M, 'label': 'meeting {m}: room too small',
         'check': ['ge', ['get', ['row', ['cell', 'room', ['var', 'm']]], 'capacity'], ['req', 'attendees']]},
    ],
}

CATALOGS = {
    'times': [dict(label=f'{t // 60:02}:{t % 60:02}', minute=t) for t in range(480, 1080, 30)],
    'busy': [dict(id='b1', person='Anna', start=540, end=600), dict(id='b2', person='Ben', start=660, end=720),
             dict(id='b3', person='Anna', start=780, end=840)],
    'rooms': [dict(name='Small', capacity=2, cost=0), dict(name='Blue', capacity=6, cost=20),
              dict(name='Large', capacity=12, cost=50)],
}

QUERY = 'Please schedule 2 meetings of 60 minutes for 4 attendees between 9 and 17.'

EXTRACTION = {
    'meetings': {'value': 2, 'evidence': 'schedule 2 meetings'},
    'duration': {'value': 60, 'evidence': '60 minutes'},
    'attendees': {'value': 4, 'evidence': '4 attendees'},
    'start_hour': {'value': 9, 'evidence': 'between 9 and 17'},
    'end_hour': {'value': 17, 'evidence': 'between 9 and 17'},
}

REQS = dict(meetings=2, duration=60, attendees=4, start_hour=9, end_hour=17)

GOLD = {'start[1]': '10:00', 'room[1]': 'Blue', 'start[2]': '14:00', 'room[2]': 'Blue'}

EXAMPLE = dict(query=QUERY, catalogs=CATALOGS, reqs=REQS, plan=GOLD, extraction=EXTRACTION)
