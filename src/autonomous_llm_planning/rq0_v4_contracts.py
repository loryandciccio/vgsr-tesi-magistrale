"""Real public-input contracts. No benchmark labels, B0 plans or evaluator imports."""
from dataclasses import asdict, dataclass
from datetime import date, timedelta
import json
import re

from .direct_plan import FIELDS, parse_direct_v2
from .instrumented_planning import canonical, checksum
from .operational_verifier import query_facts
from .operational_verifier_v2 import Event, interpret_query
from .task_dag import Artifact, ArtifactRef, Provenance, Registry

VERSION = 'rq0-real-contracts-v0.4'
STRING = {'type': 'string'}
INTEGER = {'type': 'integer'}


def obj(**properties):
    return dict(type='object', properties=properties, required=list(properties), additionalProperties=False)


def array(items):
    return dict(type='array', items=items)


DAY = obj(day=INTEGER, date=STRING, origin=STRING, destination=STRING)
SEGMENT = obj(id=STRING, days=array(DAY))
VALUE = obj(day=INTEGER, value=STRING)
MEALS = obj(day=INTEGER, breakfast=STRING, lunch=STRING, dinner=STRING)
EVENT = obj(day=INTEGER, date=STRING, field=STRING, item=INTEGER, city=STRING, start=INTEGER, end=INTEGER)
DATA = {
    'segments': obj(segments=array(SEGMENT)),
    'transport': obj(days=array(VALUE)),
    'choice': obj(name=STRING),
    'stay': obj(days=array(VALUE)),
    'meals': obj(days=array(MEALS)),
    'activities': obj(days=array(VALUE)),
    'calendar': obj(events=array(EVENT)),
}


def output_schema(kind):
    return obj(artifact_id=STRING, artifact_version=INTEGER,
               status=dict(type='string', enum=['complete', 'unknown']),
               unknowns=array(STRING), data=DATA[kind])


def validate_json(value, schema):
    """Strict documented JSON Schema subset; no coercion, defaults or extra keys."""
    types = {'object': dict, 'array': list, 'string': str, 'integer': int}
    if type(value) is not types[schema['type']]:
        raise ValueError('schema_type')
    if 'enum' in schema and value not in schema['enum']:
        raise ValueError('schema_enum')
    if schema['type'] == 'object':
        if set(value) != set(schema['properties']):
            raise ValueError('schema_keys')
        for k, child in schema['properties'].items():
            validate_json(value[k], child)
    elif schema['type'] == 'array':
        for child in value:
            validate_json(child, schema['items'])


def strict_json(text):
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError('duplicate_json_key')
            result[k] = v
        return result
    def reject(value):
        raise ValueError('non_finite_json')
    return json.loads(text, object_pairs_hook=pairs, parse_constant=reject)


@dataclass(frozen=True)
class Node:
    identity: str
    kind: str
    parents: tuple[str, ...]
    external: tuple[str, ...]
    execution: str = 'mock_llm'
    implementation: str = VERSION

    def contract(self):
        return asdict(self)


def task_spec(query):
    interpreted = interpret_query(query)
    facts = query_facts(query)
    if not interpreted.complete or interpreted.grammar != 'single-destination-v1' or interpreted.days < 2:
        raise ValueError('unsupported_query_requires_review')
    return dict(query=query, origin=interpreted.origin, destination=interpreted.destination,
                dates=[(date.fromisoformat(interpreted.start) + timedelta(days=n)).isoformat()
                       for n in range(interpreted.days)], days=interpreted.days,
                party=facts.party, budget_usd=str(facts.budget), round_trip=True,
                assumptions=['round_trip is the explicit common operational contract, not inferred from destination'])


def validate_segments(data, spec):
    segments = data['segments']
    ids = [s['id'] for s in segments]
    days = [d for s in segments for d in s['days']]
    if (not ids or len(ids) != len(set(ids)) or any(not re.fullmatch(r's[1-9][0-9]*', i) for i in ids)
            or any(not s['days'] for s in segments)
            or [d['day'] for d in days] != list(range(1, spec['days'] + 1))):
        raise ValueError('invalid_segment_partition')
    for d in days:
        if d['date'] != spec['dates'][d['day'] - 1] or not d['origin'] or not d['destination']:
            raise ValueError('invalid_segment_date_or_city')
    if (days[0]['origin'] != spec['origin'] or days[-1]['destination'] != spec['origin']
            or any(a['destination'] != b['origin'] for a, b in zip(days, days[1:]))
            or {c for d in days for c in (d['origin'], d['destination'])} != {spec['origin'], spec['destination']}):
        raise ValueError('segment_route_contract')


def initial_nodes():
    return (Node('specification', 'specification', (), ('query',), 'deterministic'),
            Node('segments', 'segments', ('specification',), ('reference_information',)))


def segment_nodes(data):
    result, previous = [], None
    for segment in data['segments']:
        suffix = ':' + segment['id']
        window = 'window' + suffix
        result.append(Node(window, 'window', ('specification', 'segments') +
                           (('boundary:' + previous,) if previous else ()), (), 'deterministic'))
        for kind, extras in (
            ('transport', ()), ('choice', ('transport' + suffix,)),
            ('stay', ('choice' + suffix, 'transport' + suffix)),
            ('meals', ('transport' + suffix, 'stay' + suffix)),
            ('activities', ('transport' + suffix, 'stay' + suffix, 'meals' + suffix)),
            ('calendar', tuple(k + suffix for k in ('transport', 'stay', 'meals', 'activities')))):
            result.append(Node(kind + suffix, kind, ('specification', window) + extras,
                               ('reference_information',)))
        result.append(Node('boundary' + suffix, 'boundary', (window, 'transport' + suffix,
                           'stay' + suffix, 'calendar' + suffix), (), 'deterministic'))
        previous = segment['id']
    return tuple(result)


def deterministic(node, inputs, external):
    if node.kind == 'specification':
        return task_spec(external['query'])
    if node.kind == 'window':
        selected = next(s for s in inputs['segments']['data']['segments'] if s['id'] == node.identity.split(':')[1])
        previous = next((v for k, v in inputs.items() if k.startswith('boundary:')), None)
        if previous and previous['destination'] != selected['days'][0]['origin']:
            raise ValueError('boundary_city_mismatch')
        return dict(**selected, previous_boundary=previous)
    if node.kind == 'boundary':
        window = next(v for k, v in inputs.items() if k.startswith('window:'))
        stay = next(v for k, v in inputs.items() if k.startswith('stay:'))
        calendar = next(v for k, v in inputs.items() if k.startswith('calendar:'))
        return dict(day=window['days'][-1]['day'], date=window['days'][-1]['date'],
                    destination=window['days'][-1]['destination'],
                    lodging=stay['data']['days'][-1]['value'],
                    calendar_status=calendar['status'],
                    timing_known=False,  # v0.2 does not certify cross-date/timezone arrival
                    unknowns=['Cross-segment timing requires independently verified temporal boundary'])
    raise ValueError('unknown_deterministic_kind')


def validate_output(node, envelope, version, inputs):
    validate_json(envelope, output_schema(node.kind))
    if envelope['artifact_id'] != node.identity or envelope['artifact_version'] != version:
        raise ValueError('artifact_identity_or_version_mismatch')
    if (envelope['status'] == 'unknown') != bool(envelope['unknowns']):
        raise ValueError('unknown_status_evidence_mismatch')
    data = envelope['data']
    if node.kind == 'segments':
        validate_segments(data, inputs['specification'])
        return
    window = next(v for k, v in inputs.items() if k.startswith('window:'))
    if 'days' in data and [d['day'] for d in data['days']] != [d['day'] for d in window['days']]:
        raise ValueError('output_day_partition_mismatch')
    if node.kind == 'meals' and any(v == '-' for d in data['days'] for k, v in d.items() if k != 'day'):
        if envelope['status'] != 'unknown':
            raise ValueError('unassigned_meals_require_unknown')
    if node.kind == 'calendar':
        dates = {d['day']: d['date'] for d in window['days']}
        keys = [(e['day'], e['field'], e['item']) for e in data['events']]
        if len(set(keys)) != len(keys):
            raise ValueError('duplicate_event')
        for e in data['events']:
            if (e['day'] not in dates or e['date'] != dates[e['day']] or e['item'] < 0
                    or e['field'] not in {'transportation', 'breakfast', 'lunch', 'dinner', 'attraction'}
                    or not 0 <= e['start'] < e['end'] <= 1440):
                raise ValueError('invalid_calendar_event')
        if not data['events'] and envelope['status'] != 'unknown':
            raise ValueError('empty_calendar_requires_unknown')


def restore_registry(records):
    return Registry(tuple(Artifact(a['identity'], a['version'], a['kind'], a['producer'], a['value_json'],
                                   tuple(ArtifactRef(**r) for r in a['declared']),
                                   tuple(ArtifactRef(**r) for r in a['observed']), Provenance(**a['provenance']))
                          for a in records))


def assemble(registry):
    current = registry.current()
    if registry.invalidate(()).identities:
        raise ValueError('assembly_provenance_or_versions_uncertain')
    values = {i: a.value() for i, a in current.items()}
    spec = values['specification']
    segments = values['segments']['data']
    validate_segments(segments, spec)
    blocks, bindings, aliases, events, dated = {}, {}, {'global': ['specification']}, [], []
    aliases['route'] = ['segments'] + ['window:' + s['id'] for s in segments['segments']]
    for segment in segments['segments']:
        suffix = ':' + segment['id']
        for d in segment['days']:
            n = d['day']
            selections = {}
            def bind(field, identity, pointer, value):
                selections[field] = value
                bindings[f'{n}/{field}'] = dict(ref=asdict(current[identity].ref), pointer=pointer)
            offset = next(j for j, day in enumerate(values['window' + suffix]['days']) if day['day'] == n)
            bind('current_city', 'window' + suffix, f'/days/{offset}',
                 f"from {d['origin']} to {d['destination']}" if d['origin'] != d['destination'] else d['origin'])
            bindings[f'{n}/current_city']['transform'] = 'explicit-origin-destination-to-Direct-v1'
            bindings[f'{n}/date'] = dict(ref=asdict(current['window' + suffix].ref), pointer=f'/days/{offset}/date')
            for field, kind in (('transportation', 'transport'), ('accommodation', 'stay'), ('attraction', 'activities')):
                rows = values[kind + suffix]['data']['days']
                if [r['day'] for r in rows] != [day['day'] for day in segment['days']]:
                    raise ValueError('assembly_day_coverage')
                bind(field, kind + suffix, f'/data/days/{offset}/value', rows[offset]['value'])
            for field in ('breakfast', 'lunch', 'dinner'):
                bind(field, 'meals' + suffix, f'/data/days/{offset}/{field}',
                     values['meals' + suffix]['data']['days'][offset][field])
            for alias, kind in (('transport', 'transport'), ('lodging', 'stay'), ('meals', 'meals'), ('activities', 'activities')):
                aliases[f'{alias}:{n}'] = [kind + suffix]
            if any(not isinstance(v, str) or not v or '\n' in v or '\r' in v for v in selections.values()):
                raise ValueError('nonliteral_direct_field')
            blocks[n] = '\n'.join([f'Day {n}:', *(f'{label}: {selections[field]}' for label, field in FIELDS.items())])
        for index, event in enumerate(values['calendar' + suffix]['data']['events']):
            dated.append(dict(**event, ref=asdict(current['calendar' + suffix].ref), pointer=f'/data/events/{index}'))
            events.append(Event(**{k: v for k, v in event.items() if k != 'date'}))
    text = '\n\n'.join(blocks[n] for n in sorted(blocks))
    parsed = parse_direct_v2(text, expected_days=spec['days'])
    if not parsed.valid:
        raise ValueError('assembly_direct_structure')
    return dict(direct=text, bindings=bindings, aliases=aliases, dated_calendar=dated,
                schedule=[asdict(e) for e in events], plan_sha256=checksum(parsed.plan))
