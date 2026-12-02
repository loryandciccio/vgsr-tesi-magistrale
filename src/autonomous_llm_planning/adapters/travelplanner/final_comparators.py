"""Comparators using the final campaign's shared source, checks and artifacts."""

from datetime import date, timedelta
import re

from ... import rq0_v11_dag, rq0_v10_transport
from ...client import request_payload
from ...config import MODELS
from ...core.engine import Engine
from ...core.repair import symptoms
from ...direct_plan import parse_direct_v2
from ...instrumented_planning import canonical
from ...prompting import load_template
from ...rq0_v4_contracts import restore_registry
from ...rq0_v8_dag import envelope
from . import decomposer_v43

DIRECT_CAP = 4096


def whole_plan_request(instance, initial=None, profile=None, previous_error=None, *, model='qwen'):
    """B0 or whole-plan regeneration with the current plan and operational findings."""
    messages = load_template().render(instance).messages
    if initial is not None:
        findings = symptoms(initial['verification'], profile.unknown_by_construction)
        evidence = [dict(id=f['id'], state=f['state'], evidence=f['evidence']) for f in findings]
        notes = '' if previous_error is None else ' The previous attempt was rejected: '+previous_error+'.'
        messages[0]['content'] += (
            '\n\nRegenerate the entire itinerary from scratch in the same Day format. '
            'Address the public operational findings. Previous itinerary and findings: '+
            canonical(dict(plan=initial['export']['plan'], findings=evidence))+notes)
    request = dict(payload=request_payload(MODELS['qwen'], messages, rq0_v10_transport.options(DIRECT_CAP)))
    if model != 'qwen':
        from .campaign_transport_v3 import retarget
        request = retarget(request, model)
    return request


def verify_whole_plan(profile, prepared, parsed):
    """Project a complete plan into the same verifier representation as DAG outputs."""
    engine = Engine(profile)
    registry = restore_registry([a for a in prepared['ancestors'] if a['identity'] != 'segments'])
    spec = profile.specification(registry)
    public = prepared['public']
    start = date.fromisoformat(spec['dates'][0])
    route = []
    for i, day in enumerate(parsed.plan):
        city = day['current_city']
        leg = re.fullmatch(r'from (.+) to (.+)', city)
        origin, destination = leg.groups() if leg else (city, city)
        route.append(dict(day=i+1, date=(start+timedelta(days=i)).isoformat(),
                          origin=origin, destination=destination))
    rq0_v11_dag.validate_route(route, spec, registry.current()['city_order'].value()['data']['cities'])
    graph = decomposer_v43.chained_task_graph(route)
    for node in profile.nodes(spec, dict(route=route, task_graph=graph)):
        if node.identity in registry.current():
            continue
        kind = node.kind
        if kind == 'segments':
            value = envelope(node.identity, 1, dict(days=route))
        elif kind == 'task_graph':
            value = graph
        elif kind in ('transfer', 'lodging', 'day_bundle'):
            windows = [registry.current()[p].value()['day'] for p in node.parents if p.startswith('window:')]
            days = [w['day'] for w in windows]
            if kind == 'day_bundle':
                meals = [dict(day=i, **{f: parsed.plan[i-1][f] for f in ('breakfast', 'lunch', 'dinner')}) for i in days]
                activities = [dict(day=i, value=parsed.plan[i-1]['attraction']) for i in days]
                value = envelope(node.identity, 1, dict(meals=meals, activities=activities))
            else:
                field = 'transportation' if kind == 'transfer' else 'accommodation'
                value = envelope(node.identity, 1, dict(days=[dict(day=i, value=parsed.plan[i-1][field]) for i in days]))
        else:
            value, _ = profile.deterministic(node, registry, public)
        registry = registry.append(engine.artifact(node, value, registry, {k: public[k] for k in node.external}))
    assembled, _ = profile.export(registry, public)
    if parse_direct_v2(assembled['direct'], expected_days=spec['days']).plan != parsed.plan:
        raise ValueError('whole_plan_cannot_be_projected_without_changing_decisions')
    return profile.verify(registry, public)


def parsed_reply(response, days, model='qwen'):
    if response.get('model') != MODELS[model].model_id or response.get('finish_reason') != 'stop':
        raise ValueError('incomplete_whole_plan_response')
    actual = response.get('output_tokens')
    if actual is not None and actual > DIRECT_CAP:
        raise ValueError('whole_plan_output_reservation_exceeded')
    parsed = parse_direct_v2(response['content'], expected_days=days)
    if not parsed.valid:
        raise ValueError('invalid_whole_plan_format')
    return parsed
