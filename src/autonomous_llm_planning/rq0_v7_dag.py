"""Day-boundary multicity DAG and public-input mock producers; no live imports."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from .direct_plan import FIELDS, parse_direct_v2
from .instrumented_planning import checksum
from .operational_verifier_v2 import PublicReferences
from .rq0_v4_contracts import Node, STRING, array, obj, output_schema, validate_json
from .rq0_v7_interpreter import interpret

VERSION = 'rq0-multicity-v0.7-v1'
PROMPT = 'RQ0 producer v0.7. Use only supplied inputs and public references. Return the exact JSON envelope/schema; preserve unknowns. Do not invent evidence, times or geographic membership.\n'
GEN = frozenset(('destinations', 'city_order', 'segments', 'transport', 'choice', 'stay', 'meals', 'activities', 'calendar'))


def topology(spec):
    days = spec['days']
    if (type(days) is not int or days < 1 or not spec['dates'] or not spec['origin']
            or not spec['city_count'] or spec['city_count'] > days):
        raise ValueError('topology_unavailable')
    def node(identity, kind, parents=(), external=()):
        return Node(identity, kind, tuple(parents), tuple(external), 'mock_llm' if kind in GEN else 'deterministic', VERSION)
    nodes = [node('specification', 'specification', external=('query',)),
             node('constraints', 'constraints', ('specification',)),
             node('destinations', 'destinations', ('specification', 'constraints'), ('reference_information',)),
             node('city_order', 'city_order', ('specification', 'constraints', 'destinations'), ('reference_information',)),
             node('segments', 'segments', ('specification', 'constraints', 'city_order'), ('reference_information',))]
    for day in range(1, days+1):
        suffix = f':{day:02}'
        base = ('specification', 'constraints', 'window'+suffix)
        nodes.append(node('window'+suffix, 'window', ('specification', 'constraints', 'segments') +
                          ((f'boundary:{day-1:02}',) if day > 1 else ())))
        for kind, extra in (('transport', ()), ('choice', ('transport'+suffix,)),
                            ('stay', ('transport'+suffix, 'choice'+suffix)),
                            ('meals', ('transport'+suffix, 'stay'+suffix)),
                            ('activities', ('transport'+suffix, 'stay'+suffix, 'meals'+suffix)),
                            ('calendar', tuple(k+suffix for k in ('transport', 'stay', 'meals', 'activities')))):
            nodes.append(node(kind+suffix, kind, base+extra, ('reference_information',)))
        nodes.append(node('boundary'+suffix, 'boundary', ('window'+suffix, 'transport'+suffix, 'stay'+suffix, 'calendar'+suffix)))
    nodes.append(node('manifest', 'manifest', tuple(n.identity for n in nodes)))
    return tuple(nodes)


def schema(kind):
    if kind in ('destinations', 'city_order'):
        data = obj(cities=array(STRING))
    elif kind == 'segments':
        from .rq0_v4_contracts import DAY
        data = obj(days=array(DAY))
    else:
        return output_schema(kind)
    return obj(artifact_id=STRING, artifact_version={'type': 'integer'},
               status={'type': 'string', 'enum': ['complete', 'unknown']}, unknowns=array(STRING), data=data)


def validate(node, value, version, inputs):
    validate_json(value, schema(node.kind))
    if (value['artifact_id'] != node.identity or value['artifact_version'] != version
            or (value['status'] == 'unknown') != bool(value['unknowns'])):
        raise ValueError('output_identity_version_or_status')
    spec = inputs['specification']
    data = value['data']
    if node.kind == 'destinations':
        cities = data['cities']
        if len(cities) != spec['city_count'] or len(set(cities)) != len(cities) or spec['origin'] in cities:
            raise ValueError('destination_cardinality')
        if spec['destinations'] and set(cities) != set(spec['destinations']):
            raise ValueError('requested_destination_mismatch')
    elif node.kind == 'city_order':
        cities = data['cities']
        if len(cities) != len(set(cities)) or set(cities) != set(inputs['destinations']['data']['cities']):
            raise ValueError('city_order_mismatch')
    elif node.kind == 'segments':
        days = data['days']
        if [d['day'] for d in days] != list(range(1, spec['days']+1)) or days[0]['origin'] != spec['origin']:
            raise ValueError('day_partition_or_departure')
        expected = [(date.fromisoformat(spec['dates'][0])+timedelta(days=i)).isoformat() for i in range(spec['days'])]
        if ([d['date'] for d in days] != expected or any(a['destination'] != b['origin'] for a, b in zip(days, days[1:]))
                or set(d['destination'] for d in days) != set(inputs['city_order']['data']['cities'])):
            raise ValueError('dates_route_or_coverage')
        visits = [d['destination'] for i,d in enumerate(days) if i == 0 or days[i-1]['destination'] != d['destination']]
        if visits != inputs['city_order']['data']['cities']:
            raise ValueError('city_order_not_respected')
        if spec.get('terminal_destination') and days[-1]['destination'] != spec['terminal_destination']:
            raise ValueError('explicit_terminal_not_respected')
    else:
        window = next(v for k, v in inputs.items() if k.startswith('window:'))
        n = window['day']['day']
        if 'days' in data and [d['day'] for d in data['days']] != [n]:
            raise ValueError('detail_day_mismatch')
        if node.kind == 'calendar':
            if not data['events'] and value['status'] != 'unknown':
                raise ValueError('missing_temporal_witness')
            keys = set()
            for event in data['events']:
                key = (event['field'], event['item'])
                if (key in keys or event['day'] != n or event['date'] != window['day']['date']
                        or not 0 <= event['start'] < event['end'] <= 1440):
                    raise ValueError('invalid_calendar')
                keys.add(key)


def numeric(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result >= 0 else None
    except (InvalidOperation, TypeError):
        return None


def choose_lodging(spec, window, refs, reconsider):
    day, route = window['day'], window['all_days']
    if day['day'] == spec['days']:
        return '-'
    city = day['destination']
    rows = refs.tables.get('Accommodations in '+city, [])
    if reconsider:
        # Same fixed action at choice and stay boundaries in every strategy.
        nights = sum(d['destination'] == city and d['day'] < spec['days'] for d in route)
        rows = [r for r in rows if numeric(r['minimum nights']) is not None and numeric(r['minimum nights']) <= nights
                and spec['party'] is not None and numeric(r['maximum occupancy']) is not None
                and numeric(r['maximum occupancy']) >= spec['party']]
    return rows[0]['NAME']+', '+city if rows else '-'


def produce(node, version, inputs, external, feedback=None):
    if node.kind == 'specification':
        return interpret(external['query'])
    if node.kind == 'constraints':
        s = inputs['specification']
        return {k: s[k] for k in ('days', 'dates', 'party', 'budget_usd', 'budget_qualifier', 'constraints', 'unknowns', 'return_policy')}
    if node.kind == 'window':
        days = inputs['segments']['data']['days']
        n = int(node.identity.split(':')[1])
        previous = next((v for k, v in inputs.items() if k.startswith('boundary:')), None)
        if previous and previous['destination'] != days[n-1]['origin']:
            raise ValueError('boundary_discontinuity')
        return dict(day=days[n-1], all_days=days, previous_boundary=previous)
    if node.kind == 'boundary':
        window = next(v for k, v in inputs.items() if k.startswith('window:'))
        stay = next(v for k, v in inputs.items() if k.startswith('stay:'))
        return dict(destination=window['day']['destination'], date=window['day']['date'],
                    lodging=stay['data']['days'][0]['value'], timing='unknown')
    if node.kind == 'manifest':
        return {k: checksum(v) for k, v in inputs.items()}
    spec, refs = inputs['specification'], PublicReferences(external['reference_information'])
    unknowns = []
    if node.kind == 'destinations':
        cities = spec['destinations'] or [k.removeprefix('Accommodations in ') for k in refs.tables
                                         if k.startswith('Accommodations in ') and k.removeprefix('Accommodations in ') != spec['origin']][:spec['city_count']]
        data = dict(cities=cities)
        if spec['region']:
            unknowns.append('Reference city tables do not independently prove regional membership')
    elif node.kind == 'city_order':
        data = dict(cities=inputs['destinations']['data']['cities'])
    elif node.kind == 'segments':
        cities = inputs['city_order']['data']['cities']
        rows, previous = [], spec['origin']
        for n in range(1, spec['days']+1):
            city = cities[(n-1)*len(cities)//spec['days']]
            rows.append(dict(day=n, date=(date.fromisoformat(spec['dates'][0])+timedelta(days=n-1)).isoformat(),
                             origin=previous, destination=city))
            previous = city
        data = dict(days=rows)
        if spec['return_policy'] == 'unspecified':
            unknowns.append('Return convention unspecified; no implicit return transfer added')
    else:
        window = next(v for k, v in inputs.items() if k.startswith('window:'))
        day = window['day']; n, city = day['day'], day['destination']
        if node.kind == 'transport':
            value = '-'
            if day['origin'] != city:
                rows = refs.sections.get(f"Self-driving from {day['origin']} to {city}", [])
                value = rows[0] if len(rows) == 1 else '-'
                if value == '-':
                    unknowns.append('No unique public road transfer; no replacement invented')
                elif value.strip() == 'No valid information.':
                    unknowns.append('Selected public transfer has no valid information; not a feasible journey')
            data = dict(days=[dict(day=n, value=value)])
        elif node.kind == 'choice':
            name = choose_lodging(spec, window, refs, feedback is not None)
            data = dict(name=name)
            if name == '-' and n < spec['days']:
                unknowns.append('No lodging candidate under fixed action')
        elif node.kind == 'stay':
            value = choose_lodging(spec, window, refs, True) if feedback is not None else next(v for k, v in inputs.items() if k.startswith('choice:'))['data']['name']
            data = dict(days=[dict(day=n, value=value)])
            if value == '-' and n < spec['days']:
                unknowns.append('Required overnight unassigned')
        elif node.kind in ('meals', 'activities'):
            prefix = 'Restaurants in ' if node.kind == 'meals' else 'Attractions in '
            rows = refs.tables.get(prefix+city, [])
            values = [r['Name']+', '+city for r in rows]
            if node.kind == 'meals':
                picks = (values+['-']*3)[:3]
                data = dict(days=[dict(day=n, **dict(zip(('breakfast', 'lunch', 'dinner'), picks)))])
            else:
                data = dict(days=[dict(day=n, value=values[(n-1) % len(values)] if values else '-')])
            unknowns.append('Selections have no independently grounded temporal witness')
        elif node.kind == 'calendar':
            data = dict(events=[])
            unknowns.append('No opening hours, meal/activity durations or verified departure times; calendar unassigned')
        else:
            raise ValueError('unknown_producer_kind')
    result = dict(artifact_id=node.identity, artifact_version=version, status='unknown' if unknowns else 'complete', unknowns=unknowns, data=data)
    validate(node, result, version, inputs)
    return result


def assemble(registry):
    values = {k: a.value() for k, a in registry.current().items()}
    spec = values['specification']
    lines = []
    for day in range(1, spec['days']+1):
        suffix = f':{day:02}'
        d = values['window'+suffix]['day']
        fields = dict(current_city=f"from {d['origin']} to {d['destination']}" if d['origin'] != d['destination'] else d['destination'])
        for source, field in (('transport', 'transportation'), ('stay', 'accommodation'), ('activities', 'attraction')):
            fields[field] = values[source+suffix]['data']['days'][0]['value']
        fields.update({k: v for k, v in values['meals'+suffix]['data']['days'][0].items() if k != 'day'})
        lines.append('\n'.join([f'Day {day}:', *(f'{label}: {fields[field]}' for label, field in FIELDS.items())]))
    text = '\n\n'.join(lines)
    return dict(direct=text, structurally_valid=parse_direct_v2(text, expected_days=spec['days']).valid,
                bindings={f'{day}/{kind}': dict(identity=f'{kind}:{day:02}', version=registry.current()[f'{kind}:{day:02}'].version)
                          for day in range(1, spec['days']+1) for kind in ('transport', 'stay', 'meals', 'activities', 'calendar')})
