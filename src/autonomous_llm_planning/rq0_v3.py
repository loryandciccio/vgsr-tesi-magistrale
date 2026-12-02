"""One offline, integrated deterministic episode; no model or official evaluator.

Trusted pure producers are instrumented by v0.2. The common repair action is
available at both choice and assignment boundaries; strategy only selects targets.
"""
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
import json
from time import perf_counter

from .direct_plan import FIELDS, parse_direct_v2
from .instrumented_planning import (
    Producer, ProducerFailure, canonical, checksum, construct, cost_summary,
    reexecute, reusable,
)
from .operational_verifier import State, number, query_facts
from .operational_verifier_v2 import (
    Event, PublicReferences, aggregate, compare, interpret_query, verify,
)
from .rq0_v2 import candidates

PROTOCOL = 'rq0-pilot-v0.3-deterministic'


def decoded(mapping):
    return {k: json.loads(v) for k, v in mapping.items()}


def specification(inputs, ext):
    source = decoded(ext)
    contract = interpret_query(source['query'])
    if not contract.complete:
        raise ValueError('Synthetic task specification requires full query coverage')
    facts = query_facts(source['query'])
    return dict(**asdict(contract), party=facts.party,
                budget_usd=str(facts.budget) if facts.budget is not None else None)


def segment(inputs, ext):
    spec = decoded(inputs)['specification']
    window = next(iter(decoded(ext).values()))
    expected = [(date.fromisoformat(spec['start']) + timedelta(days=n - 1)).isoformat()
                for n in window['days']]
    if window['dates'] != expected or len(window['routes']) != len(expected):
        raise ValueError('Segment dates/routes incompatible with task specification')
    return dict(**window, origin=spec['origin'], destination=spec['destination'])


def choose_lodging(window, references, repair):
    """Same finite action at either boundary. No lookahead or verifier probing."""
    nights = len(window['overnight_days'])
    cities = {pair[1] for n, pair in zip(window['days'], window['routes'])
              if n in window['overnight_days']}
    if not nights:
        return '-'
    if len(cities) != 1:
        raise ValueError('One stay per segment required')
    city = next(iter(cities))
    refs = PublicReferences(references)
    section = 'Accommodations in ' + city
    if section in refs.ambiguous or section not in refs.tables:
        raise ValueError('Lodging alternatives unavailable/ambiguous')
    for row in refs.tables[section]:
        minimum = number(row['minimum nights'])
        if not repair or (minimum is not None and minimum == int(minimum) and minimum <= nights):
            return row['NAME'] + ', ' + city
    raise ValueError('No admissible deterministic lodging action')


def choice(inputs, ext):
    window = next(iter(decoded(inputs).values()))
    sources = decoded(ext)
    return choose_lodging(window, sources['reference_information'], 'repair_feedback' in sources)


def stay(inputs, ext):
    values, sources = decoded(inputs), decoded(ext)
    window = next(v for k, v in values.items() if k.startswith('segment:'))
    selected = next((v for k, v in values.items() if k.startswith('choice:')), '-')
    if 'repair_feedback' in sources and window['overnight_days']:
        selected = choose_lodging(window, sources['reference_information'], True)
    return {str(n): selected if n in window['overnight_days'] else '-' for n in window['days']}


def transfers(inputs, ext):
    window = next(iter(decoded(inputs).values()))
    refs = PublicReferences(decoded(ext)['reference_information'])
    result = {}
    for n, (origin, destination) in zip(window['days'], window['routes']):
        if origin == destination:
            result[str(n)] = '-'
        else:
            records = refs.sections.get(f'Self-driving from {origin} to {destination}', [])
            if len(records) != 1:
                raise ValueError('Unique road source required')
            # Preserve the source literally; parser/operational verifier accept case.
            result[str(n)] = records[0]
    return result


def meals(inputs, ext):
    window = next(iter(decoded(inputs).values()))
    refs = PublicReferences(decoded(ext)['reference_information'])
    city = window['destination']
    rows = refs.tables['Restaurants in ' + city]
    return {str(n): {field: rows[(n - 1) * 3 + offset]['Name'] + ', ' + city
                     for offset, field in enumerate(('breakfast', 'lunch', 'dinner'))}
            for n in window['days']}


def activities(inputs, ext):
    window = next(iter(decoded(inputs).values()))
    sources = decoded(ext)
    city = window['destination']
    rows = PublicReferences(sources['reference_information']).tables['Attractions in ' + city]
    return {str(n): rows[n - 1]['Name'] + ', ' + city for n in window['days']}


def calendar(inputs, ext):
    values, sources = decoded(inputs), decoded(ext)
    window = next(v for k, v in values.items() if k.startswith('segment:'))
    transport = next(v for k, v in values.items() if k.startswith('transport:'))
    food = next(v for k, v in values.items() if k.startswith('meals:'))
    visits = next(v for k, v in values.items() if k.startswith('activities:'))
    template, result = sources['calendar_template'], []
    for n, day_date, (origin, destination) in zip(window['days'], window['dates'], window['routes']):
        fields = {**food[str(n)], 'attraction': visits[str(n)]}
        for field, value in fields.items():
            start, end = template[field]
            result.append(dict(date=day_date, day=n, field=field, item=0,
                               city=value.rsplit(', ', 1)[1], start=start, end=end))
        if transport[str(n)] != '-':
            start, end = template['outbound' if origin == window['origin'] else 'return']
            result.append(dict(date=day_date, day=n, field='transportation', item=0,
                               city='', start=start, end=end))
    return result


def route(inputs, ext):
    return {str(n): f'from {a} to {b}' if a != b else a
            for window in decoded(inputs).values()
            for n, (a, b) in zip(window['days'], window['routes'])}


def manifest(inputs, ext):
    return {k: checksum(json.loads(v)) for k, v in inputs.items()}


def producers_for(scenario):
    """No hidden scenario closures: every variable source is supplied and hashed."""
    external = json.loads(canonical(scenario))
    producers = [Producer('specification', 'specification', 'query-v3', (), (), ('query',), specification)]
    for label in ('A', 'B'):
        root = 'segment:' + label
        producers.append(Producer(root, 'segment', 'window-v3', ('specification',), ('specification',), (root,), segment))
        def add(name, kind, run, parents, sources):
            producers.append(Producer(name + ':' + label, kind, name + '-v3', tuple(parents), tuple(parents), tuple(sources), run))
        if label == 'A':
            add('choice', 'lodging_choice', choice, [root], ['reference_information'])
        add('stay', 'stay', stay, [root] + (['choice:A'] if label == 'A' else []),
            ['reference_information'] if label == 'A' else [])
        add('transport', 'transport', transfers, [root], ['reference_information'])
        add('meals', 'meals', meals, [root], ['reference_information'])
        add('activities', 'activities', activities, [root], ['reference_information'])
        add('calendar', 'calendar', calendar,
            [root, 'transport:' + label, 'meals:' + label, 'activities:' + label],
            ['calendar_template'])
    producers.append(Producer('route', 'route', 'route-v3', ('segment:A', 'segment:B'),
                              ('segment:A', 'segment:B'), (), route))
    identities = tuple(p.identity for p in producers)
    producers.append(Producer('global', 'global', 'manifest-v3', identities, identities, (), manifest))
    return tuple(producers), external


class AssemblyError(ValueError):
    pass


@dataclass(frozen=True)
class Assembly:
    direct: str
    schedule: tuple[Event, ...]
    dated_calendar: tuple[dict, ...]
    bindings: dict
    aliases: dict
    input_refs: tuple


def assemble(snapshot):
    """Strict projection, no defaults, inferred dates, renumbering or repair.

    Bindings give the exact artifact version and JSON pointer for every field,
    date and event. Complete but semantically invalid schedules go to v0.2.
    """
    try:
        return _assemble(snapshot)
    except (KeyError, TypeError, IndexError, ValueError) as error:
        raise AssemblyError('Incompatible or missing artifact: ' + str(error)) from None


def _assemble(snapshot):
    current = snapshot.registry.current()
    if set(reusable(snapshot)) != set(current):
        raise ValueError('Stale or uncertain assembly inputs')
    latest_events = {e.identity: e for e in snapshot.executions}
    for producer in snapshot.producers:
        artifact = current[producer.identity]
        event = latest_events[producer.identity]
        if (artifact.kind != producer.kind or artifact.version != event.version
                or checksum(artifact.value()) != event.output_sha256
                or artifact.observed != event.supplied
                or artifact.provenance.sources != event.external):
            raise ValueError('Artifact/event/producer evidence mismatch')
    values = {i: a.value() for i, a in current.items()}
    if values['global'] != {i: checksum(v) for i, v in values.items() if i != 'global'}:
        raise ValueError('Global manifest does not match current artifacts')
    spec = values['specification']
    windows = {label: values['segment:' + label] for label in ('A', 'B')}
    days = [n for w in windows.values() for n in w['days']]
    if (any(type(n) is not int for n in days) or len(set(days)) != len(days)
            or sorted(days) != list(range(1, spec['days'] + 1))):
        raise ValueError('Segments must partition the task days')
    if set(values['route']) != {str(n) for n in days}:
        raise ValueError('Route day coverage mismatch')
    bindings, aliases = {}, {'global': ('specification', 'global'), 'route': ('route',)}
    def bind(key, identity, pointer):
        bindings[key] = dict(artifact=asdict(current[identity].ref), pointer=pointer)
    blocks, dates, dated = [], {}, []
    for label, window in windows.items():
        if len(window['days']) != len(window['dates']):
            raise ValueError('Missing explicit segment dates')
        expected_keys = {str(n) for n in window['days']}
        for kind in ('stay', 'transport', 'meals', 'activities'):
            if set(values[kind + ':' + label]) != expected_keys:
                raise ValueError('Artifact day coverage mismatch')
        for n, explicit_date in zip(window['days'], window['dates']):
            if explicit_date != (date.fromisoformat(spec['start']) + timedelta(days=n - 1)).isoformat():
                raise ValueError('Explicit calendar date disagrees with specification')
            dates[n] = explicit_date
            if set(values['meals:' + label][str(n)]) != {'breakfast', 'lunch', 'dinner'}:
                raise ValueError('Meal fields incompatible with Direct mapping')
            bind(f'{n}/date', 'segment:' + label, '/dates/' + str(window['days'].index(n)))
            for prefix, identity in (('lodging', 'stay:'), ('transport', 'transport:'),
                                     ('meals', 'meals:'), ('activities', 'activities:')):
                aliases[f'{prefix}:{n}'] = (identity + label,)
        for offset, event in enumerate(values['calendar:' + label]):
            if (set(event) != {'date', 'day', 'field', 'item', 'city', 'start', 'end'}
                    or type(event['day']) is not int or event['day'] not in window['days']
                    or event['date'] != dates[event['day']]
                    or event['field'] not in {'breakfast', 'lunch', 'dinner', 'attraction', 'transportation'}
                    or type(event['item']) is not int or event['item'] < 0
                    or not isinstance(event['city'], str)
                    or any(type(event[k]) is not int for k in ('start', 'end'))):
                raise ValueError('Invalid dated calendar event shape')
            bind('event/' + str(len(dated)), 'calendar:' + label, '/' + str(offset))
            dated.append(event)
    for n in sorted(days):
        label = next(label for label, window in windows.items() if n in window['days'])
        mapping = {'current_city': ('route', '/' + str(n)),
                   'transportation': ('transport:' + label, '/' + str(n)),
                   'accommodation': ('stay:' + label, '/' + str(n)),
                   'attraction': ('activities:' + label, '/' + str(n))}
        mapping.update({k: ('meals:' + label, f'/{n}/{k}') for k in ('breakfast', 'lunch', 'dinner')})
        block = [f'Day {n}:']
        for display, field in FIELDS.items():
            identity, pointer = mapping[field]
            value = values[identity]
            for part in pointer[1:].split('/'):
                value = value[part]
            if not isinstance(value, str) or not value or '\n' in value or '\r' in value:
                raise ValueError('Direct fields require single-line literal strings')
            bind(f'{n}/{field}', identity, pointer)
            block.append(f'{display}: {value}')
        blocks.append('\n'.join(block))
    direct = '\n\n'.join(blocks)
    parsed = parse_direct_v2(direct, expected_days=spec['days'])
    if not parsed.valid:
        raise ValueError('; '.join(parsed.errors))
    events = tuple(Event(**{k: v for k, v in e.items() if k != 'date'}) for e in dated)
    return Assembly(direct, events, tuple(dated), bindings, aliases,
                    tuple(current[i].ref for i in sorted(current)))


def verify_assembly(snapshot, assembly):
    source = json.loads(snapshot.external_json)
    report = verify(parse_direct_v2(assembly.direct, expected_days=snapshot.registry.current()['specification'].value()['days']),
                    query=source['query'], reference_text=source['reference_information'], schedule=assembly.schedule)
    mapped = []
    for finding in report.findings:
        if not set(finding.scope) <= assembly.aliases.keys():
            raise ValueError('Verifier scope has no explicit assembly binding')
        scope = {i for alias in finding.scope for i in assembly.aliases[alias]}
        if finding.check == 'timing':
            scope.update(('calendar:A', 'calendar:B'))
        mapped.append(replace(finding, scope=tuple(sorted(scope))))
    return report, tuple(mapped)


def verification_record(report, mapped):
    return dict(**asdict(report), state=report.state.value,
                mapped_findings=[asdict(f) for f in mapped])


def evidence(snapshot):
    history = {a.ref: a for a in snapshot.registry.history}
    sources = json.loads(snapshot.external_json)
    return dict(registry=asdict(snapshot.registry), external=sources,
                producers=[p.contract() for p in snapshot.producers],
                executions=[dict(**asdict(e),
                                 actual_inputs={r.identity: history[r].value() for r in e.supplied},
                                 actual_external={k: sources[k] for k, _ in e.external if not k.startswith('contract:')})
                            for e in snapshot.executions])


def check_states(report):
    return {name: aggregate([f.state for f in report.findings if f.check == name]) for name in report.required}


def run_arm(initial, assembly, before, mapped, strategy, *, producer_override=None):
    """One intervention, no retry/best-of; failures retain attempted work."""
    start = perf_counter()
    result = dict(strategy=strategy, initial_snapshot_sha256=checksum(asdict(initial.registry)),
                  initial_assembly_sha256=checksum(asdict(assembly)),
                  accepted=False, error=None, official_success='NOT_EVALUATED')
    candidate, changes, executions = None, None, ()
    attempts = []
    stage = 'selection'
    try:
        proposed = candidates(initial.registry, mapped)
        selected = next((c for c in proposed if c.strategy == strategy), None)
        if selected is None:
            raise ValueError('not_identifiable: no candidate for strategy')
        result.update(intervention=asdict(selected), selection_seconds=perf_counter() - start)
        external = json.loads(initial.external_json)
        # Feedback is identical across arms and never includes official scores.
        external['repair_feedback'] = [asdict(f) for f in mapped]
        revised = tuple(replace(p, implementation=p.implementation + '+common-repair-v3',
                                external=p.external + ('repair_feedback',))
                        if p.identity in selected.invalidated else p for p in initial.producers)
        if producer_override is not None:
            revised = producer_override(revised)
        # Retain actual inputs and successful partial outputs even if a later
        # producer fails: v0.2 intentionally accepts no partial candidate state.
        def tracked(producer):
            def run(inputs, sources):
                attempt = dict(identity=producer.identity, implementation=producer.implementation,
                               actual_inputs=decoded(inputs), actual_external=decoded(sources))
                attempts.append(attempt)
                try:
                    output = json.loads(canonical(producer.run(inputs, sources)))
                    attempt.update(status='success', output=output, output_sha256=checksum(output))
                    return output
                except Exception:
                    attempt.update(status='error', output=None, output_sha256=None)
                    raise
            return replace(producer, run=run)
        revised = tuple(tracked(p) if p.identity in selected.invalidated else p for p in revised)
        if len(selected.invalidated) > len(initial.producers):
            raise ValueError('execution_budget_exceeded')
        stage = 'production'
        candidate, changes = reexecute(initial, selected.targets, producers=revised, external=external)
        executions = candidate.executions[len(initial.executions):]
        stage = 'assembly'
        rebuilt = assemble(candidate)
        stage = 'verification'
        verification_start = perf_counter()
        after, final_mapped = verify_assembly(candidate, rebuilt)
        result['verification_seconds'] = perf_counter() - verification_start
        comparison = compare(before, after)
        old, new = check_states(before), check_states(after)
        result.update(accepted=True, final=evidence(candidate), assembly=asdict(rebuilt),
                      verification=verification_record(after, final_mapped), comparison=comparison,
                      initially_violated=sorted(k for k, v in old.items() if v == State.FAIL),
                      new_violations=sorted(k for k, v in new.items() if v == State.FAIL and old[k] != State.FAIL),
                      unknown=sorted(k for k, v in new.items() if v == State.UNKNOWN),
                      operational_recovery=comparison['operational_recovery'])
        result['outcome'] = ('operational_recovery' if comparison['operational_recovery'] else
                             'partial_improvement' if comparison['partial_improvement'] else
                             'no_demonstrated_improvement')
    except (ProducerFailure, ValueError) as error:
        if isinstance(error, ProducerFailure):
            executions = error.events
        result.update(error=dict(stage=stage, type=type(error).__name__, message=str(error)),
                      outcome='error', operational_recovery=False, attempted_executions=[asdict(e) for e in executions])
        if candidate is not None:
            result['rejected_candidate'] = evidence(candidate)
    result.update(changes=asdict(changes) if changes else None,
                  producer_attempts=attempts,
                  costs=cost_summary(initial.executions + tuple(executions)),
                  repair_wall_seconds=perf_counter() - start,
                  verification_runs=1 if result['accepted'] else 0,
                  retries=0, concurrency=1)
    result['accounting'] = dict(
        invalidated=result.get('intervention', {}).get('invalidated'),
        regenerated=[e.identity for e in executions if e.status == 'success'],
        reused=changes.reused if changes and result['accepted'] else None,
        executions=len(executions), attempts=len(executions),
        generative_regenerated=sum(e.status == 'success' and e.identity != 'global' for e in executions),
        generative_reused=sum(i != 'global' for i in changes.reused) if changes and result['accepted'] else None)
    return result


def run_episode(scenario):
    start = perf_counter()
    producers, external = producers_for(scenario)
    initial = construct(producers, external)
    built = assemble(initial)
    verification_start = perf_counter()
    before, mapped = verify_assembly(initial, built)
    verification_seconds = perf_counter() - verification_start
    construction_seconds = perf_counter() - start
    if before.state != State.FAIL:
        raise ValueError('Episode requires an initial operational FAIL')
    arms = [run_arm(initial, built, before, mapped, strategy) for strategy in ('R0', 'R1', 'R-upstream')]
    return dict(protocol=PROTOCOL, scenario_sha256=checksum(scenario), scenario=scenario,
                initial=evidence(initial), initial_snapshot_sha256=checksum(asdict(initial.registry)),
                assembly=asdict(built), verification=verification_record(before, mapped),
                construction_wall_seconds=construction_seconds, initial_verification_seconds=verification_seconds,
                construction_costs=cost_summary(initial.executions), arms=arms,
                api_calls=0, llm_tokens=None, official_success='NOT_EVALUATED',
                verification_runs=1 + sum(a['verification_runs'] for a in arms),
                duration_semantics='Measured perf_counter seconds; timing is not deterministic or LLM inference cost')


def json_ready(value):
    if isinstance(value, dict):
        return {k: json_ready(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_ready(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(json_ready(v) for v in value)
    return value
