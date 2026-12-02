"""Entirely synthetic public inputs and trusted deterministic producers."""
import json
from dataclasses import replace

from autonomous_llm_planning.direct_plan import TABLES, parse_direct_v2
from autonomous_llm_planning.instrumented_planning import Producer, construct
from autonomous_llm_planning.operational_verifier_v2 import Event
def table(columns, rows):
    widths = [max(len(col), *(len(row[i]) for row in rows)) for i, col in enumerate(columns)]
    return '\n'.join(' '.join(value.rjust(width) for value, width in zip(row, widths)) for row in [columns, *rows])

QUERY = 'Can you provide a travel plan for 1 person departing from Alpha to Beta for 3 days, from March 27th to March 29th, 2022, with a budget of $900?'


def public_references():
    return repr([
        {'Description': 'Restaurants in Beta', 'Content': table(TABLES['Restaurants in '],
            [[f'Meal {i}', '10', 'Tea', '4', 'Beta'] for i in range(1, 10)])},
        {'Description': 'Attractions in Beta', 'Content': table(TABLES['Attractions in '],
            [[f'Site {i}', '1', '2', 'Address', 'Unknown', 'Unknown', 'Beta'] for i in range(1, 4)])},
        {'Description': 'Accommodations in Beta', 'Content': table(TABLES['Accommodations in '],
            [['Long Stay', '100', 'Private room', 'Pets allowed & Children under 10 allowed', '3', '2', '4', 'Beta'],
             ['Short Stay', '100', 'Private room', 'Pets allowed & Children under 10 allowed', '2', '2', '4', 'Beta']])},
        {'Description': 'Self-driving from Alpha to Beta', 'Content': 'self-driving, from Alpha to Beta, duration: 1 hour, distance: 10 km, cost: 10'},
        {'Description': 'Self-driving from Beta to Alpha', 'Content': 'self-driving, from Beta to Alpha, duration: 1 hour, distance: 10 km, cost: 10'},
    ])


def plan_text(accommodation='Long Stay'):
    lines = []
    for n in range(1, 4):
        city = 'from Alpha to Beta' if n == 1 else 'from Beta to Alpha' if n == 3 else 'Beta'
        transport = ('Self-driving, from Alpha to Beta, Duration: 1 hour, Cost: $10' if n == 1 else
                     'Self-driving, from Beta to Alpha, Duration: 1 hour, Cost: $10' if n == 3 else '-')
        lines.append(f'Day {n}:\nCurrent City: {city}\nTransportation: {transport}\nBreakfast: Meal {n*3-2}, Beta\nAttraction: Site {n}, Beta\nLunch: Meal {n*3-1}, Beta\nDinner: Meal {n*3}, Beta\nAccommodation: ' +
                     (f'{accommodation}, Beta' if n != 3 else '-'))
    return '\n\n'.join(lines)


def schedule():
    events = []
    for day in range(1, 4):
        for field, start, end in (('breakfast', 555, 585), ('lunch', 720, 780), ('attraction', 840, 900), ('dinner', 1080, 1140)):
            events.append(Event(day, field, 0, 'Beta', start, end))
    events.extend((Event(1, 'transportation', 0, '', 480, 540), Event(3, 'transportation', 0, '', 1200, 1260)))
    return tuple(events)


def synthetic_producers():
    def choice(inputs, ext):
        return json.loads(ext['options'])[0]
    def valid_choice(inputs, ext):
        return json.loads(ext['options'])[1]
    def stay(inputs, ext):
        segment = json.loads(inputs['segment:A'])
        choice = json.loads(inputs['choice:A'])
        return dict(nights=segment['nights'], minimum=choice['minimum'], lodging=choice['name'])
    def projection(identity):
        return lambda inputs, ext: json.loads(inputs[identity])
    def external_projection(identity):
        return lambda inputs, ext: json.loads(ext[identity])
    producers = []
    for segment in ('A', 'B'):
        root = f'segment:{segment}'
        producers.append(Producer(root, 'segment', 'fixed-window-v1', (), (), ('query', root), external_projection(root)))
        producers.append(Producer(f'transfer:{segment}', 'transport', 'transfer-v1', (root,), (root,), (), projection(root)))
        producers.append(Producer(f'choice:{segment}', 'lodging_choice', 'choose-option-v1', (root,), (root,), ('options',), choice if segment == 'A' else valid_choice))
        if segment == 'A':
            run = stay
        else:
            run = lambda inputs, ext: dict(nights=json.loads(inputs['segment:B'])['nights'], minimum=json.loads(inputs['choice:B'])['minimum'])
        producers.append(Producer(f'stay:{segment}', 'stay', 'assign-stay-v1', (root, f'choice:{segment}'), (root, f'choice:{segment}'), (), run))
        producers.append(Producer(f'meals:{segment}', 'meals', 'meals-v1', (root,), (root,), (), projection(root)))
    identities = tuple(p.identity for p in producers)
    producers.append(Producer('global', 'global', 'aggregate-contract-v1', identities, identities, (),
                              lambda inputs, ext: {k: json.loads(v) for k, v in inputs.items()}))
    external = {'query': 'Synthetic two independent subplans; global checks read both branches',
                'segment:A': {'city': 'A', 'nights': 2}, 'segment:B': {'city': 'B', 'nights': 2},
                'options': [{'name': 'Long', 'minimum': 3}, {'name': 'Short', 'minimum': 2}]}
    return tuple(producers), external


def fixed_choice(producers):
    # Candidate-specific replacement is a NEW trusted implementation, not new provenance for B0.
    return tuple(replace(p, implementation='choose-option-v2',
                         run=lambda inputs, ext: json.loads(ext['options'])[1]) if p.identity == 'choice:A' else p for p in producers)
