"""Explicitly simulated completions from public inputs; never an LLM backend."""
from dataclasses import asdict, dataclass
import json
from typing import Protocol

from .instrumented_planning import canonical
from .operational_verifier_v2 import PublicReferences


@dataclass(frozen=True)
class Reply:
    content: str
    finish_reason: str | None = 'stop'
    model: str = 'lab-qwen38'
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    modeled_latency_seconds: float = 0.01
    usage_origin: str = 'simulated'


class CompletionTransport(Protocol):
    """Future adapter boundary; runner currently admits ONLY exact MockTransport.

    A future server adapter must separately supply server-reported model/usage,
    safe errors and transport timeout handling. This Protocol grants no live path.
    """
    def send(self, request: dict, timeout_seconds: float) -> Reply: ...


def simulate(request):
    body = request['body']
    node, version = body['node'], body['version']
    inputs = {k: v['value'] for k, v in body['inputs'].items()}
    spec = inputs['specification']
    refs = PublicReferences(body['external']['reference_information'])
    kind = node['kind']
    unknowns = []
    if kind == 'segments':
        # Mock decomposition is derived from this query, not B0 or a gold plan.
        days = [dict(day=n, date=day_date,
                     origin=spec['origin'] if n == 1 else spec['destination'],
                     destination=spec['origin'] if n == spec['days'] else spec['destination'])
                for n, day_date in enumerate(spec['dates'], 1)]
        data = {'segments': [dict(id='s1', days=days[:-1]), dict(id='s2', days=days[-1:])]}
    else:
        window = next(v for k, v in inputs.items() if k.startswith('window:'))
        days = window['days']
        if kind == 'transport':
            rows = []
            for d in days:
                value = '-'
                if d['origin'] != d['destination']:
                    key = f"Self-driving from {d['origin']} to {d['destination']}"
                    candidates = refs.sections.get(key, [])
                    if len(candidates) == 1:
                        value = candidates[0]
                    else:
                        unknowns.append('No unique public road alternative; transfer unassigned')
                rows.append(dict(day=d['day'], value=value))
            data = dict(days=rows)
        elif kind == 'choice':
            nights = [d for d in days if d['day'] < spec['days']]
            name = '-'
            if nights:
                city = nights[0]['destination']
                rows = refs.tables.get('Accommodations in ' + city, [])
                if rows:
                    name = rows[0]['NAME'] + ', ' + city
                else:
                    unknowns.append('No public lodging rows; choice unassigned')
            # First-listed, NOT an optimizer and never filtered for favorable outcomes.
            data = dict(name=name)
        elif kind == 'stay':
            choice = next(v for k, v in inputs.items() if k.startswith('choice:'))
            data = dict(days=[dict(day=d['day'], value=choice['data']['name']
                                   if d['day'] < spec['days'] else '-') for d in days])
            unknowns.extend(choice['unknowns'])
        elif kind in ('meals', 'activities'):
            data = dict(days=[])
            prefix = 'Restaurants in ' if kind == 'meals' else 'Attractions in '
            rows = refs.tables.get(prefix + spec['destination'], [])
            for d in days:
                travel_day = d['origin'] != d['destination']
                if kind == 'meals':
                    picks = rows[(d['day'] - 1) * 3:(d['day'] - 1) * 3 + 3]
                    values = [r['Name'] + ', ' + spec['destination'] for r in picks]
                    if travel_day or len(values) != 3:
                        values = ['-'] * 3
                        unknowns.append(f"Day {d['day']}: meals unassigned without a temporal witness or enough public rows")
                    data['days'].append(dict(day=d['day'], **dict(zip(('breakfast', 'lunch', 'dinner'), values))))
                else:
                    value = rows[d['day'] - 1]['Name'] + ', ' + spec['destination'] if len(rows) >= d['day'] and not travel_day else '-'
                    if value == '-':
                        unknowns.append(f"Day {d['day']}: activity unassigned without a temporal witness or public row")
                    data['days'].append(dict(day=d['day'], value=value))
        elif kind == 'calendar':
            data = dict(events=[])
            unknowns.append('No temporal witness supplied: public references lack opening hours, meal/activity durations and verified road departure times; no times invented')
        else:
            raise ValueError('unknown_mock_kind')
    envelope = dict(artifact_id=node['identity'], artifact_version=version,
                    status='unknown' if unknowns else 'complete', unknowns=unknowns, data=data)
    content = canonical(envelope)
    return Reply(content=content, prompt_tokens=max(1, len(canonical(request['payload']).encode()) // 4),
                 completion_tokens=max(1, len(content.encode()) // 4))


class MockTransport:
    __slots__ = ('_faults_json', 'requests')

    def __init__(self, faults=None):
        self._faults_json = canonical(faults or {})
        self.requests = []

    def descriptor(self):
        return dict(kind='mock_only_v0.4', faults=json.loads(self._faults_json), usage_origin='simulated')

    def send(self, request, timeout_seconds):
        self.requests.append(json.loads(canonical(request)))
        fault = json.loads(self._faults_json).get(request['body']['node']['identity'])
        if fault == 'timeout':
            raise TimeoutError('simulated_timeout')
        if fault == 'interrupt':
            raise KeyboardInterrupt
        if fault == 'crash':
            raise SystemExit
        reply = simulate(request)
        fields = asdict(reply)
        if fault == 'malformed':
            fields['content'] = '{'
        elif fault == 'incomplete':
            fields['finish_reason'] = 'length'
        elif fault == 'identity':
            content = json.loads(fields['content'])
            content['artifact_id'] = 'wrong'
            fields['content'] = canonical(content)
        elif fault == 'unknown_usage':
            fields.update(prompt_tokens=None, completion_tokens=None)
        elif fault == 'wrong_model':
            fields['model'] = 'unapproved-model'
        elif fault == 'overspend':
            fields['completion_tokens'] = request['payload']['max_tokens'] + 1
        return Reply(**fields)
