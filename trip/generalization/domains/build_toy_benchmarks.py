"""Write four synthetic toy benchmarks (data + manifest), each in a different input shape.

    cd generalization && python3 domains/build_toy_benchmarks.py

travel      Description/Content sections with Markdown tables (TravelPlanner-like)
meetings    an object of CSV strings
car         an object of JSON record lists
blocksworld no tables: objects/init/goal in the record, actions grounded from STRIPS schemas
natural_plan_trip  NATURAL PLAN-like {id: record} JSON, context only in the prompt text (format parser)

All data is invented. ``_oracle_extraction`` is read only by the offline stand-in model.
"""
import csv
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from domains import blocksworld, car, meetings, natural_plan_trip, travel  # noqa: E402

OUT = HERE/'benchmarks'


def markdown(rows):
    cols = list(rows[0])
    lines = ['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    lines += ['| ' + ' | '.join(str(r[c]) for c in cols) + ' |' for r in rows]
    return '\n'.join(lines)


def csv_text(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator='\n')
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def travel_sections():
    c = travel.CATALOGS
    sections = [dict(Description='Transport options', Content=markdown(c['transport']))]
    for kind, catalog in (('Hotels', 'hotels'), ('Restaurants', 'restaurants'), ('Attractions', 'attractions')):
        for city in sorted({r['city'] for r in c[catalog]}):
            rows = [{k: v for k, v in r.items() if k != 'city'} for r in c[catalog] if r['city'] == city]
            sections.append(dict(Description=f'{kind} in {city}', Content=markdown(rows)))
    return sections


BENCHMARKS = {
    'travel': dict(
        manifest={
            'name': 'toy_travel', 'spec': 'domains.travel:SPEC',
            'data': {'path': 'data.jsonl', 'id': 'id', 'query': 'query', 'context': 'context', 'gold': 'gold'},
            'catalogs': [
                {'match': 'Transport options', 'catalog': 'transport', 'key': '{id}', 'numbers': ['price']},
                {'match': 'Hotels in (?P<city>.+)', 'catalog': 'hotels', 'key': '{name}',
                 'numbers': ['price', 'min_nights']},
                {'match': 'Restaurants in (?P<city>.+)', 'catalog': 'restaurants', 'key': '{name}',
                 'numbers': ['avg_cost']},
                {'match': 'Attractions in (?P<city>.+)', 'catalog': 'attractions', 'key': '{name}'},
            ],
            'export': {'format': 'text', 'header': 'Travel Plan:\n', 'per': 'day', 'separator': '\n\n',
                       'block': ('Day {i}:\nCurrent City: {current_city}\nTransportation: {transport}\n'
                                 'Breakfast: {breakfast}\nAttraction: {attractions}\nLunch: {lunch}\n'
                                 'Dinner: {dinner}\nAccommodation: {accommodation}'),
                       'list_join': ';'},
        },
        records=[
            dict(id='t1', query=travel.QUERY, context=travel_sections(), gold=travel.GOLD,
                 _oracle_extraction=travel.EXTRACTION),
            dict(id='t2', query='We are 2 people planning a 3-day trip from Rome to Milan with a budget of $800.',
                 context=travel_sections(), gold=None,
                 _oracle_extraction={**{k: v for k, v in travel.EXTRACTION.items() if k != 'room_type'},
                                     'budget': {'value': 800, 'evidence': 'budget of $800'}}),
        ]),
    'meetings': dict(
        manifest={
            'name': 'toy_meetings', 'spec': 'domains.meetings:SPEC',
            'data': {'path': 'data.jsonl', 'id': 'id', 'query': 'query', 'context': 'context', 'gold': 'gold'},
            'catalogs': [
                {'match': 'times', 'catalog': 'times', 'key': '{label}', 'numbers': ['minute']},
                {'match': 'busy', 'catalog': 'busy', 'key': '{id}', 'numbers': ['start', 'end']},
                {'match': 'rooms', 'catalog': 'rooms', 'key': '{name}', 'numbers': ['capacity', 'cost']},
            ],
            'export': {'format': 'text', 'per': 'meeting', 'separator': '\n',
                       'block': 'Meeting {i}: {start} in room {room}'},
        },
        records=[dict(id='m1', query=meetings.QUERY, gold=meetings.GOLD, _oracle_extraction=meetings.EXTRACTION,
                      context={k: csv_text(v) for k, v in meetings.CATALOGS.items()})]),
    'car': dict(
        manifest={
            'name': 'toy_car', 'spec': 'domains.car:SPEC', 'catalogs': 'direct',
            'data': {'path': 'data.jsonl', 'id': 'id', 'query': 'query', 'context': 'context', 'gold': 'gold'},
            'export': {'format': 'json'},
        },
        records=[dict(id='c1', query=car.QUERY, context=car.CATALOGS, gold=car.GOLD,
                      _oracle_extraction=car.EXTRACTION)]),
    'blocksworld': dict(
        manifest={
            'name': 'toy_blocksworld', 'spec': 'domains.blocksworld:SPEC', 'catalogs': 'direct',
            'data': {'path': 'data.jsonl', 'id': 'id', 'query': 'query', 'context': 'context',
                     'constants': 'problem', 'gold': 'gold'},
            'ground': {'catalog': 'actions', 'objects': 'objects', 'schemas': blocksworld.SCHEMAS},
            'export': {'format': 'text', 'per': 'step', 'separator': '\n', 'block': '({action})', 'skip_empty': True,
                       'footer': '\n'},
        },
        records=[
            dict(id='b1', query='Put block a on block b.', context={},
                 problem=dict(objects=['a', 'b'], horizon=2, goal=['on a b'],
                              init=['clear a', 'clear b', 'handempty', 'ontable a', 'ontable b']),
                 gold={'action[1]': 'pick-up a', 'action[2]': 'stack a b'}, _oracle_extraction={}),
            dict(id='b2', query='Put block b on block a.', context={},
                 problem=dict(objects=['a', 'b'], horizon=2, goal=['on b a'],
                              init=['clear a', 'clear b', 'handempty', 'ontable a', 'ontable b']),
                 gold={'action[1]': 'pick-up b', 'action[2]': 'stack b a'}, _oracle_extraction={}),
        ]),
}


BENCHMARKS['natural_plan_trip'] = dict(
    manifest={
        'name': 'toy_natural_plan_trip', 'spec': 'domains.natural_plan_trip:SPEC',
        'parser': 'formats.natural_plan:record',
        'data': {'path': 'data.json', 'id': 'id', 'query': 'prompt_0shot', 'gold': 'golden_plan'},
        'export': {'format': 'text', 'per': 'stop', 'separator': '\n', 'empty': '',
                   'header': 'Here is the trip plan for visiting the {cities} European cities for {days} days:\n\n',
                   'block': '{flight}**Day {start}-{end}:** Visiting {city} for {stay} days.'},
    },
    data={'trip_toy_1': dict(prompt_0shot=natural_plan_trip.PROMPT, golden_plan=natural_plan_trip.GOLDEN)})


def main():
    for name, b in BENCHMARKS.items():
        folder = OUT/name
        folder.mkdir(parents=True, exist_ok=True)
        (folder/'benchmark.json').write_text(json.dumps(b['manifest'], indent=1) + '\n', encoding='utf-8')
        if 'data' in b:
            (folder/'data.json').write_text(json.dumps(b['data'], indent=1) + '\n', encoding='utf-8')
        else:
            (folder/'data.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in b['records']), encoding='utf-8')
        print(folder)


if __name__ == '__main__':
    main()
