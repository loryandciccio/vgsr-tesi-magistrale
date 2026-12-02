"""Independent compact DAG v0.8. Public-input mock mechanics, never inference.

Topology expands only after validated segmentation. Observed dependencies mean
all supplied inputs, never causal attribution inside a multi-output invocation.
"""
from datetime import date, timedelta

from .instrumented_planning import checksum
from .operational_verifier_v2 import transport as grounded_transport
from .rq0_v4_contracts import DAY, MEALS, VALUE, Node, array, obj, validate_json
from . import rq0_v7_dag as fine

VERSION = 'rq0-compact-v0.8-v1'
GEN = frozenset(('destinations', 'city_order', 'segments', 'transfer', 'lodging', 'day_bundle'))
PROMPT = ('RQ0 compact producer v0.8. Use only supplied public inputs; preserve unknowns. '
          'Return exactly the supplied JSON schema. All co-outputs share one invocation; '
          'no independently observed causality is inferred within a bundle.\n')


def envelope(identity, version, data, unknowns=()):
    return dict(artifact_id=identity, artifact_version=version, status='unknown' if unknowns else 'complete',
                unknowns=list(unknowns), data=data)


def schema(kind):
    if kind in ('destinations', 'city_order', 'segments'):
        return fine.schema(kind)
    data = {'transfer': obj(days=array(VALUE)), 'lodging': obj(days=array(VALUE)),
            'day_bundle': obj(meals=array(MEALS), activities=array(VALUE))}[kind]
    return obj(artifact_id={'type': 'string'}, artifact_version={'type': 'integer'},
               status={'type': 'string', 'enum': ['complete', 'unknown']},
               unknowns=array({'type': 'string'}), data=data)


def validate_route(route, spec, cities):
    validate_json(route, array(DAY))
    if [d['day'] for d in route] != list(range(1, spec['days']+1)):
        raise ValueError('route_day_partition')
    dates = [(date.fromisoformat(spec['dates'][0])+timedelta(days=i)).isoformat() for i in range(spec['days'])]
    terminal = spec.get('terminal_destination')
    if (route[0]['origin'] != spec['origin'] or [d['date'] for d in route] != dates
            or any(a['destination'] != b['origin'] for a, b in zip(route, route[1:]))
            or terminal and route[-1]['destination'] != terminal):
        raise ValueError('route_dates_continuity_terminal')
    # A terminal return is a leg, not another requested destination. Re-visits
    # are allowed; first-visit order must respect the global city decision.
    visits = [d['destination'] for d in route]
    if spec['origin'] in visits[:-1] or (spec['origin'] in visits and terminal != spec['origin']):
        raise ValueError('unsupported_intermediate_origin_visit')
    visits = [c for c in visits if c != spec['origin']]
    if list(dict.fromkeys(visits)) != cities:
        raise ValueError('route_city_coverage_order')


def layout(route):
    """Count actual legs and contiguous overnight runs, including repeated cities."""
    legs = [d for d in route if d['origin'] != d['destination']]
    stays = []
    for d in route[:-1]:  # no required overnight after the final trip day
        if stays and stays[-1][-1]['destination'] == d['destination']:
            stays[-1].append(d)
        else:
            stays.append([d])
    return legs, stays


def topology(spec, route=None):
    # Validate the same core availability as the preserved baseline.
    fine.topology(spec)
    def node(identity, kind, parents=(), external=()):
        return Node(identity, kind, tuple(parents), tuple(external),
                    'mock_llm' if kind in GEN else 'deterministic', VERSION)
    nodes = [node('specification', 'specification', external=('query',)),
             node('constraints', 'constraints', ('specification',)),
             node('destinations', 'destinations', ('specification', 'constraints'), ('reference_information',)),
             node('city_order', 'city_order', ('specification', 'constraints', 'destinations'), ('reference_information',)),
             node('segments', 'segments', ('specification', 'constraints', 'city_order'), ('reference_information',))]
    if route is None:
        return tuple(nodes)
    # Full route validation against the actual global output occurs in validate.
    legs, stays = layout(route)
    base = ('specification', 'constraints', 'segments')
    for d in route:
        nodes.append(node(f"window:{d['day']:02}", 'window', base))
    for d in legs:
        nodes.append(node(f"transfer:{d['day']:02}", 'transfer', base+(f"window:{d['day']:02}",), ('reference_information',)))
    for d in route:
        n = d['day']
        nodes.append(node(f'transport:{n:02}', 'transport_projection', (f'window:{n:02}',)+
                          ((f'transfer:{n:02}',) if d in legs else ())))
    for run in stays:
        n = run[0]['day']
        nodes.append(node(f'lodging:{n:02}', 'lodging', base+tuple(f"window:{d['day']:02}" for d in run)+
                          (f'transport:{n:02}',), ('reference_information',)))
    for d in route:
        n = d['day']; run = next((s for s in stays if d in s), None)
        nodes.append(node(f'stay:{n:02}', 'stay_projection', (f'window:{n:02}',)+
                          ((f"lodging:{run[0]['day']:02}",) if run else ())))
        nodes.append(node(f'bundle:{n:02}', 'day_bundle', base+(f'window:{n:02}', f'transport:{n:02}', f'stay:{n:02}'),
                          ('reference_information',)))
        for kind in ('meals', 'activities'):
            nodes.append(node(f'{kind}:{n:02}', kind+'_projection', (f'bundle:{n:02}',)))
        nodes.append(node(f'calendar:{n:02}', 'calendar_projection',
                          (f'window:{n:02}', f'transport:{n:02}', f'stay:{n:02}', f'meals:{n:02}', f'activities:{n:02}'), ('reference_information',)))
        nodes.append(node(f'boundary:{n:02}', 'boundary', (f'window:{n:02}', f'stay:{n:02}', f'calendar:{n:02}')))
    nodes.append(node('manifest', 'manifest', tuple(n.identity for n in nodes)))
    return tuple(nodes)


def outputs(node):
    """Observable co-outputs of one dispatch, no artificial causal separation."""
    if node.kind == 'transfer':
        return (node.identity, 'transport:'+node.identity.split(':')[1])
    if node.kind == 'lodging':
        return (node.identity, *(p.replace('window:', 'stay:') for p in node.parents if p.startswith('window:')))
    if node.kind == 'day_bundle':
        suffix = node.identity.split(':')[1]
        return (node.identity, 'meals:'+suffix, 'activities:'+suffix)
    return (node.identity,)


def owner(identity, nodes):
    for n in nodes:
        if n.kind in GEN and identity in outputs(n):
            return n.identity
    by_id = {n.identity: n for n in nodes}
    # Transport/stay projections are deterministic consumers of their producer.
    frontier, seen = {identity}, set()
    while frontier:
        producers = sorted(i for i in frontier if by_id[i].kind in GEN)
        if producers:
            return producers[0]
        seen |= frontier
        frontier = {p for i in frontier for p in by_id[i].parents}-seen
    return None


def invalidation(registry, targets, nodes):
    """Expand invocation co-outputs before the immutable registry closure."""
    changed = set(targets)
    while True:
        expanded = set(registry.invalidate(changed).identities)
        for n in nodes:
            if n.kind in GEN and expanded.intersection(outputs(n)):
                expanded.update(outputs(n))
        if expanded == changed:
            return frozenset(expanded)
        changed = expanded


def validate(node, value, version, inputs):
    validate_json(value, schema(node.kind))
    if (value['artifact_id'] != node.identity or value['artifact_version'] != version
            or (value['status'] == 'unknown') != bool(value['unknowns'])):
        raise ValueError('output_identity_version_status')
    if node.kind in ('destinations', 'city_order'):
        return fine.validate(node, value, version, inputs)
    if node.kind == 'segments':
        return validate_route(value['data']['days'], inputs['specification'], inputs['city_order']['data']['cities'])
    windows = sorted((v['day'] for k, v in inputs.items() if k.startswith('window:')), key=lambda d: d['day'])
    days = [d['day'] for d in windows]
    arrays = value['data'].values()
    if any([d['day'] for d in rows] != days for rows in arrays):
        raise ValueError('bundle_day_partition')
    if node.kind == 'lodging':
        rows = value['data']['days']
        if len({r['value'] for r in rows}) != 1 or len({d['destination'] for d in windows}) != 1:
            raise ValueError('non_contiguous_lodging_contract')
    if node.kind == 'day_bundle' and not value['unknowns']:
        raise ValueError('missing_temporal_evidence')


def produce(node, version, inputs, external, feedback=None):
    if node.kind in ('specification', 'constraints', 'destinations', 'city_order', 'boundary', 'manifest'):
        return fine.produce(node, version, inputs, external, feedback)
    if node.kind == 'segments':
        # Same initial public mock allocation. An explicit return uses its final
        # day; absent evidence never implies a return convention.
        value = fine.produce(node, version, inputs, external, feedback) if inputs['specification'].get('terminal_destination') != inputs['specification']['origin'] else None
        if value is None:
            spec = inputs['specification']; cities = inputs['city_order']['data']['cities']
            route = []
            previous = spec['origin']
            for i in range(spec['days']):
                city = spec['origin'] if i == spec['days']-1 else cities[i*len(cities)//(spec['days']-1)]
                route.append(dict(day=i+1, date=(date.fromisoformat(spec['dates'][0])+timedelta(days=i)).isoformat(), origin=previous, destination=city))
                previous = city
            value = envelope(node.identity, version, dict(days=route))
        validate(node, value, version, inputs)
        return value
    if node.kind == 'window':
        route = inputs['segments']['data']['days']; n = int(node.identity.split(':')[1])
        return dict(day=route[n-1], all_days=route, previous_boundary=None)
    if node.kind in ('transfer', 'lodging', 'day_bundle'):
        windows = sorted(((k, v) for k, v in inputs.items() if k.startswith('window:')))
        k, window = windows[0]; n = window['day']['day']
        if node.kind == 'lodging':
            window = dict(window, all_days=[v['day'] for _, v in windows])
        local = dict(specification=inputs['specification'], constraints=inputs['constraints'], **{k: window})
        def detail(kind):
            proxy = Node(f'{kind}:{n:02}', kind, (), ())
            if kind == 'stay':
                proxy_choice = Node(f'choice:{n:02}', 'choice', (), ())
                local[f'choice:{n:02}'] = fine.produce(proxy_choice, version, local, external, feedback)
            return fine.produce(proxy, version, local, external, feedback)
        if node.kind == 'transfer':
            result = detail('transport'); data = result['data']; unknowns = result['unknowns']
        elif node.kind == 'lodging':
            result = detail('stay'); name = result['data']['days'][0]['value']
            data = dict(days=[dict(day=v['day']['day'], value=name) for _, v in windows]); unknowns = result['unknowns']
        else:
            meals, activities = detail('meals'), detail('activities')
            data = dict(meals=meals['data']['days'], activities=activities['data']['days'])
            unknowns = sorted(set(meals['unknowns']+activities['unknowns']))
        value = envelope(node.identity, version, data, unknowns)
        validate(node, value, version, inputs)
        return value
    n = int(node.identity.split(':')[1])
    if node.kind in ('transport_projection', 'stay_projection'):
        source = next((v for k, v in inputs.items() if k.startswith(('transfer:', 'lodging:'))), None)
        row = next((r for r in source['data']['days'] if r['day'] == n), None) if source else None
        return envelope(node.identity, version, dict(days=[row or dict(day=n, value='-')]), source['unknowns'] if source else ())
    if node.kind in ('meals_projection', 'activities_projection'):
        source = next(iter(inputs.values())); field = node.kind.removesuffix('_projection')
        return envelope(node.identity, version, dict(days=source['data'][field]), source['unknowns'])
    if node.kind == 'calendar_projection':
        # Ground a partial flight witness only against the public row, with
        # consistent same-day clocks/duration. Road duration alone is insufficient.
        events = []
        if inputs and 'reference_information' in external:
            day = inputs[f'window:{n:02}']['day']
            value = inputs[f'transport:{n:02}']['data']['days'][0]['value']
            state, rows, duration, fixed = grounded_transport(value,day['origin'],day['destination'],day['date'],
                                                              fine.PublicReferences(external['reference_information']))
            if state.value == 'PASS' and rows and duration is not None and fixed:
                events.append(dict(day=n,date=day['date'],field='transportation',item=0,city=day['origin'],start=fixed[0],end=fixed[1]))
        return envelope(node.identity, version, dict(events=events),
                        ['No independently grounded full temporal witness for meals/activities; calendar UNKNOWN'])
    raise ValueError('unknown_compact_node')


def assert_fresh(registry):
    if registry.invalidate(()).identities:
        raise ValueError('stale_or_uncertain_artifacts')
    current = registry.current()
    for a in current.values():
        for ref in a.observed+a.declared:
            if ref != current[ref.identity].ref:
                raise ValueError('stale_artifact_version')


def assemble(registry):
    assert_fresh(registry)
    return fine.assemble(registry)
