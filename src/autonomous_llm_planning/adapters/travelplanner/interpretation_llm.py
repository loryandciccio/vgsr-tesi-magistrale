"""LLM query interpretation v3.0: Qwen extracts evidenced fields, deterministic code builds and checks the spec.

Why: the rule interpreter v0.7 (``rq0_v7_interpreter``) was written on train
phrasing. On the 60 three-day validation queries it completes only 3 (unknown
words, date and party forms), so no held-out cohort can be built with it.

Contract. One Qwen call per query (temperature 0, thinking off) returns a
compact JSON object in which every value carries ``evidence``, a substring
copied from the query. :func:`build_spec` then, without any model call:

* locates every evidence span exactly in the query (no fuzzy matching);
* checks each value against its own evidence (city names inside the span,
  numbers equal to the number written, dates whose day numbers and month names
  are written, constraint cues such as ``pet`` for pets);
* rebuilds the specification in the v0.7 format (same fields, evidence, span
  checks and semantic requirements), so the v1.3 catalogue, verifier v2.0 and
  repair v2.5 consume it unchanged.

Anything that fails a check becomes an UNKNOWN of the specification (status
``unknown``), never a silent guess; the cohort then counts the row as not
delivered. Labels and annotated plans are never read here; the official
evaluator is never consulted.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
from pathlib import Path
import re
import time

from ... import rq0_v10_transport as transport
from ... import rq0_v11_dag as dag
from ...client import request_payload
from ...config import MODELS
from ...core.engine import read_events
from ...instrumented_planning import canonical, checksum
from ...ledger import Ledger, LedgerError
from ...rq0_v4_contracts import strict_json
from ...rq0_v4_runner import write_exclusive
from ...rq0_v7_campaign import admission_units
from ...rq0_v7_interpreter import WORDS, semantic_requirements, validate_specification
from ...rq0_v9_live import ROOT
from ...travelplanner import TRAIN_SHA256, load_instance
from ...travelplanner_validation import VALIDATION_SHA256

VERSION = 'tp-query-llm-v3.0-evidenced-v1'
OUTPUT_CAP = 2048
ROOT_RELATIVE = 'results/rq0/v3_0/interpretation'
DATASETS = dict(train=('data/travelplanner/train.csv', TRAIN_SHA256),
                validation=('data/travelplanner/validation.csv', VALIDATION_SHA256))
MONTH_NAMES = ('january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october',
               'november', 'december')
CUISINES = ('Chinese', 'American', 'Italian', 'Mexican', 'Indian', 'Mediterranean', 'French')
VOCABULARY = dict(room=('entire', 'private', 'shared'),
                  house_permission=('pets', 'smoking', 'parties', 'visitors', 'children_under_10'),
                  transport=('avoid_self_driving', 'avoid_flying'))
CUES = dict(entire=('entire',), private=('private',), shared=('shar',), pets=('pet',), smoking=('smok',),
            parties=('part',), visitors=('visit', 'guest'), children_under_10=('child', 'kid'),
            avoid_self_driving=('driv',), avoid_flying=('fl',))
SINGLE = ('me', 'i', 'my', 'myself', 'solo', 'alone', 'one', '1', 'single', 'individual', 'traveler', 'traveller',
          'person', 'solitary')
MODALITIES = ('required', 'preference', 'intent', 'unspecified')
CODE_FILES = ('adapters/travelplanner/interpretation_llm.py', 'rq0_v7_interpreter.py', 'rq0_v11_dag.py',
              'travelplanner_validation.py')

PROMPT = """You extract the explicit requirements of ONE travel-planning query. Output ONLY one JSON object: no prose, no markdown.
Every "evidence" is a substring copied EXACTLY (same characters, case and punctuation) from the query, as short as possible but containing the value; use null when the query does not state the item.
{"origin": {"value": <departure city as written>, "evidence": <text>},
 "destination": {"value": <the single destination city as written, or null when the query names a state/region or several cities>, "evidence": <text or null>},
 "region": {"value": <state or region whose cities must be visited, else null>, "evidence": <text or null>},
 "city_count": {"value": <number of destination cities to visit; 1 when one city is named>, "evidence": <text or null>},
 "days": {"value": <trip length in days>, "evidence": <text stating the length, or null>},
 "dates": {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD", "evidence": <text stating the dates>},
 "party": {"value": <number of travelers>, "evidence": <text stating it, e.g. "for 2 people", "solo", "for me">},
 "budget": {"value": <number without $ or commas>, "evidence": <text containing the amount>},
 "terminal": {"value": <city where the trip must end, only if the query says it ends somewhere other than the origin, else null>, "evidence": <text or null>},
 "constraints": [{"kind": <kind>, "value": <value>, "polarity": "requested" or "forbid", "modality": "required", "preference", "intent" or "unspecified", "evidence": <text>}]}
If the query gives no number of travelers, use value 1 with the words showing a single requester (for example "for me") as evidence.
Constraint vocabulary (use ONLY these; omit anything else; a statement that there are no preferences is not a constraint):
- kind "room": value "entire", "private" or "shared"; "not shared" or "non-shared" means value "shared" with polarity "forbid".
- kind "house_permission" (the accommodation must ALLOW it): value "pets", "smoking", "parties", "visitors" or "children_under_10"; polarity "requested".
- kind "transport": value "avoid_self_driving" or "avoid_flying"; polarity "requested".
- kind "cuisine": value a list of cuisines among Chinese, American, Italian, Mexican, Indian, Mediterranean, French; polarity "requested".
"""


def code_sha256():
    package = Path(__file__).resolve().parents[2]
    return {name: hashlib.sha256((package/name).read_bytes()).hexdigest() for name in CODE_FILES}


def public_query(split, row):
    path, sha = DATASETS[split]
    return load_instance(ROOT/path, split=split, row_index=row, expected_sha256=sha).planner_input()['query']


def request_for(query, model='qwen'):
    from .campaign_transport_v3 import retarget
    messages = [dict(role='system', content=PROMPT), dict(role='user', content=query)]
    request = strict_json(canonical(dict(body=dict(version=VERSION, query=query),
                                      payload=request_payload(MODELS['qwen'], messages, transport.options(OUTPUT_CAP)))))
    return request if model == 'qwen' else retarget(request, model)


# Deterministic specification builder -------------------------------------------------------------
def _numbers(text):
    out = {int(m) for m in re.findall(r'\d+', text or '')}
    return out | {v for k, v in WORDS.items() if re.search(r'\b'+k+r'\b', text or '', re.I)}


def _amounts(text):
    found = set()
    for m in re.findall(r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?', text or ''):
        found.add(_decimal(m.replace(',', '')))
    return found


def _decimal(value):
    d = Decimal(str(value))
    return str(d.quantize(Decimal(1)) if d == d.to_integral_value() else d)


def _month_written(month, text):
    name = MONTH_NAMES[month-1]
    return bool(re.search(r'\b(?:'+name+'|'+name[:3]+r')\b', text, re.I))


def _day_written(day, text):
    return bool(re.search(r'(?<!\d)'+str(day)+r'(?!\d)', text))


def build_spec(query, content):
    """Deterministic v0.7-format specification from one model output; failures become UNKNOWNs."""
    issues, evidence, covered = [], {}, []

    def span(field, text, value):
        if not isinstance(text, str) or not text.strip():
            issues.append(dict(kind='missing_evidence', field=field)); return None
        start = query.find(text)
        if start < 0:
            issues.append(dict(kind='evidence_not_in_query', field=field, text=text[:120])); return None
        item = dict(start=start, end=start+len(text), text=text, value=value)
        evidence.setdefault(field, []).append(item); covered.append(item)
        return item

    try:
        raw = strict_json(content or 'null')
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        raw = {}; issues.append(dict(kind='malformed_interpretation'))

    def field(name):
        item = raw.get(name)
        return item if isinstance(item, dict) else {}

    def city(name, required):
        item = field(name); value = item.get('value')
        if value is None:
            if required:
                issues.append(dict(kind='missing_or_ambiguous_'+name))
            return None
        if not isinstance(value, str) or not value.strip() or value.strip() != value:
            issues.append(dict(kind='invalid_'+name)); return None
        found = span(name, item.get('evidence'), value)
        if found and value not in found['text']:
            issues.append(dict(kind='value_not_in_evidence', field=name)); return None
        return value if found else None

    origin = city('origin', True)
    destination = city('destination', False)
    region = city('region', False)
    count_item = field('city_count'); count = count_item.get('value')
    if destination is not None:
        if region is not None or (count not in (None, 1)):
            issues.append(dict(kind='inconsistent_destination'))
        destinations, count, region = [destination], 1, None
    else:
        destinations = []
        if type(count) is not int or count < 1 or region is None:
            issues.append(dict(kind='missing_or_ambiguous_region_or_count')); count = count if type(count) is int else None
        elif span('city_count', count_item.get('evidence'), count) and count not in _numbers(count_item.get('evidence')):
            issues.append(dict(kind='value_not_in_evidence', field='city_count'))
    if origin is not None and origin in destinations:
        issues.append(dict(kind='destination_equals_origin'))

    dates_item = field('dates'); interval = None
    try:
        start, end = date.fromisoformat(dates_item.get('start')), date.fromisoformat(dates_item.get('end'))
        interval = [start.isoformat(), end.isoformat()]
    except (TypeError, ValueError):
        issues.append(dict(kind='missing_or_ambiguous_dates'))
    if interval:
        text = dates_item.get('evidence')
        if span('dates', text, interval):
            years = {int(y) for y in re.findall(r'\b(\d{4})\b', text)}
            if not (_day_written(start.day, text) and _day_written(end.day, text) and _month_written(start.month, text)
                    and _month_written(end.month, text)) or (years and years != {start.year}) or end < start:
                issues.append(dict(kind='dates_not_in_evidence')); interval = None
        else:
            interval = None
    days_item = field('days'); days = days_item.get('value')
    if type(days) is not int or not 1 <= days <= 30:
        issues.append(dict(kind='missing_or_ambiguous_days')); days = None
    elif days_item.get('evidence') is not None:
        found = span('days', days_item['evidence'], days)
        text = (found or {}).get('text', '')
        # A duration stated by the date interval itself (train row 33) counts when it writes both ends.
        stated_by_dates = bool(interval) and _day_written(start.day, text) and _day_written(end.day, text) \
            and _month_written(start.month, text) and _month_written(end.month, text)
        if found and days not in _numbers(text) and not (days == 7 and 'week' in text.lower()) and not stated_by_dates:
            issues.append(dict(kind='value_not_in_evidence', field='days'))
    elif interval:
        evidence['days'] = [{**evidence['dates'][0], 'derivation': 'inclusive_date_interval', 'value': days}]
    else:
        issues.append(dict(kind='missing_evidence', field='days'))
    if interval and days is not None and (date.fromisoformat(interval[1])-date.fromisoformat(interval[0])).days+1 != days:
        issues.append(dict(kind='inconsistent_dates_and_duration'))

    party_item = field('party'); party = party_item.get('value')
    if type(party) is not int or not 1 <= party <= 20:
        issues.append(dict(kind='missing_or_ambiguous_party')); party = None
    else:
        found = span('party', party_item.get('evidence'), party)
        words = set(re.findall(r"[a-z0-9]+", (found or {}).get('text', '').lower()))
        if found and party not in _numbers(found['text']) and not (party == 1 and words & set(SINGLE)) \
                and not (party == 2 and words & {'pair', 'couple', 'two'}):
            issues.append(dict(kind='value_not_in_evidence', field='party'))
        if not found:
            party = None

    budget_item = field('budget'); budget = None
    try:
        budget = _decimal(budget_item.get('value'))
    except (InvalidOperation, TypeError, ValueError):
        issues.append(dict(kind='missing_or_ambiguous_budget'))
    if budget is not None:
        found = span('budget', budget_item.get('evidence'), budget)
        if not found or budget not in _amounts(found['text']):
            if found:
                issues.append(dict(kind='value_not_in_evidence', field='budget'))
            budget = None

    terminal = city('terminal', False)
    if terminal is not None and terminal == origin:
        evidence.pop('terminal', None); terminal = None
    if terminal is not None:
        evidence['terminal_destination'] = evidence.pop('terminal')

    constraints = []
    items = raw.get('constraints', [])
    if not isinstance(items, list):
        issues.append(dict(kind='malformed_constraints')); items = []
    for item in items:
        if not isinstance(item, dict):
            issues.append(dict(kind='malformed_constraints')); continue
        kind, value, polarity = item.get('kind'), item.get('value'), item.get('polarity', 'requested')
        modality = item.get('modality') if item.get('modality') in MODALITIES else 'unspecified'
        if kind == 'cuisine':
            ok = (isinstance(value, list) and value and all(v in CUISINES for v in value) and polarity == 'requested')
        else:
            ok = kind in VOCABULARY and value in VOCABULARY[kind] and polarity in ('requested', 'forbid') \
                 and (polarity == 'requested' or kind == 'room')
        if not ok:
            issues.append(dict(kind='unsupported_constraint', value=canonical(item)[:200])); continue
        text = item.get('evidence')
        start = query.find(text) if isinstance(text, str) and text else -1
        if start < 0:
            issues.append(dict(kind='evidence_not_in_query', field='constraints', text=str(text)[:120])); continue
        lowered = text.lower()
        cues = [v.lower() for v in value] if kind == 'cuisine' else CUES[value]
        if not (all(c in lowered for c in cues) if kind == 'cuisine' else any(c in lowered for c in cues)):
            issues.append(dict(kind='constraint_not_in_evidence', value=canonical(item)[:200])); continue
        mention = dict(kind=kind, value=list(dict.fromkeys(value)) if kind == 'cuisine' else value, modality=modality,
                       polarity=polarity, start=start, end=start+len(text), text=text)
        evidence.setdefault('constraints', []).append(dict(start=start, end=start+len(text), text=text, value=mention['value']))
        constraints.append(mention)
    if not count or days is None or count > days:
        issues.append(dict(kind='invalid_or_missing_topology'))
    requirements = semantic_requirements(constraints)
    spec = dict(version=VERSION, query=query, query_sha256=checksum(query), days=days, dates=interval, origin=origin,
                destinations=destinations, region=region, city_count=count, party=party, budget_usd=budget,
                budget_qualifier='approximate' if 'approximately' in query.lower() else 'requested_ceiling',
                constraints=constraints, requirements=requirements, terminal_destination=terminal,
                return_policy='explicit_one_way' if terminal else 'unspecified', unknowns=issues, evidence=evidence,
                core_complete=all(v is not None for v in (days, interval, origin, count, party, budget)),
                complexity=dict(days=days, cities=count, constraints=len(requirements),
                                constraint_mentions=len(constraints), multi_city=bool(count and count > 1)))
    spec['status'] = 'complete' if not issues and spec['core_complete'] else 'unknown'
    validate_specification(spec)
    return spec


def benchmark_spec(query, content):
    """Spec with the public closed-loop rule, or (None, reason) when the rule cannot be applied."""
    spec = build_spec(query, content)
    try:
        return dag.with_benchmark_policy(spec), None
    except ValueError as error:
        return spec, str(error)


# Campaign: one frozen call per row, WAL claim before dispatch, no retry ---------------------------------
def directory_for(split, row, root=None):
    return Path(root or ROOT/ROOT_RELATIVE)/split/f'row_{row:03}'


def manifest(split, rows):
    rows = tuple(rows)
    if split not in DATASETS or len(set(rows)) != len(rows) or any(type(r) is not int or r < 0 for r in rows):
        raise ValueError('rows')
    entries = [dict(row=row, query_sha256=checksum(public_query(split, row)),
                    request_sha256=checksum(request_for(public_query(split, row)))) for row in rows]
    return dict(version=VERSION, kind='INTERPRETATION', split=split, dataset_sha256=DATASETS[split][1], rows=entries,
                max_calls=len(rows), output_reserved=OUTPUT_CAP*len(rows), model='lab-qwen38', temperature=0,
                thinking_requested='off', retry=False, order='rows as listed; concurrency 1',
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', prompt_sha256=checksum(PROMPT),
                labels='never read; official evaluator never consulted', code_sha256=code_sha256(),
                continue_policy='continue after an invalid output; stop at the first transport/credential error',
                root=f'{ROOT_RELATIVE}/{split}')


def run(frozen, *, authorized_manifest_sha256, exchange=None, root=None, log=print):
    """Live only with ``exchange=None`` (real transport); an injected exchange is offline qualification."""
    if authorized_manifest_sha256 != checksum(frozen):
        raise ValueError('separate_authorization_required')
    if frozen != manifest(frozen['split'], [e['row'] for e in frozen['rows']]):
        raise ValueError('frozen_manifest_drift')
    if (exchange is None) != (root is None):
        raise ValueError('qualification_requires_injected_exchange_and_separate_root')
    split = frozen['split']
    base = Path(root or ROOT/ROOT_RELATIVE)/split
    base.mkdir(parents=True, mode=0o700, exist_ok=True)
    ledger = Ledger(base/'ledger'); summary = []
    for entry in frozen['rows']:
        query = public_query(split, entry['row']); request = request_for(query)
        if checksum(request) != entry['request_sha256']:
            raise ValueError('frozen_row_drift')
        directory = directory_for(split, entry['row'], root)
        directory.mkdir(parents=True, mode=0o700, exist_ok=False)  # consumed rows are never redispatched
        write_exclusive(directory/'request.json', request)
        started = time.monotonic(); response = None; error = None
        with ledger.claim(entry['row'], f'interpretation:{split}:{entry["row"]}', manifest_sha256=checksum(frozen)) as claim:
            claim.transition('sending', attempts=1, request_sha256=checksum(request), authorization_sha256=authorized_manifest_sha256,
                             output_reserved=OUTPUT_CAP, input_units=admission_units(request['payload']['messages']),
                             retry=False, actual_server_usage=None)
            try:
                response = (exchange or transport.exchange)(request, transport.REQUEST_SECONDS)
                write_exclusive(directory/'response.json', response)
                claim.transition('completed', status='success', actual_server_usage=response.get('reported_usage'))
            except BaseException as failure:
                if read_events(base)[-1]['state'] != 'sending':
                    raise LedgerError('terminal_persistence_failure_replay_only') from None
                is_http = isinstance(failure, transport.HTTPSAttemptError)
                error = failure.kind if is_http else 'interrupted_or_persistence'
                write_exclusive(directory/'failure.json', dict(error=error, http_status=getattr(failure, 'http_status', None)))
                claim.transition('uncertain' if (not is_http or failure.uncertain) else 'completed', status='error',
                                 error_kind=error)
        row = dict(row=entry['row'], status='error' if error else 'completed', error=error,
                   seconds=round(time.monotonic()-started, 3))
        if response is not None:
            spec, reason = benchmark_spec(query, response['content'])
            row.update(spec_status=spec['status'], policy_error=reason, unknowns=sorted({u['kind'] for u in spec['unknowns']}))
        summary.append(row); log(row)
        if error:
            log(dict(stopped='systemic_error', row=entry['row'])); break
    write_exclusive(base/f'run-{checksum(frozen)[:16]}.json', dict(manifest_sha256=checksum(frozen), rows=summary))
    return summary


def load(split, row, root=None):
    """Read-only replay: the persisted response, re-validated against the current request, rebuilt into the spec."""
    directory = directory_for(split, row, root)
    query = public_query(split, row)
    request = strict_json((directory/'request.json').read_text())
    if request != request_for(query):
        raise ValueError('interpretation_request_drift')
    response = strict_json((directory/'response.json').read_text())
    spec, reason = benchmark_spec(query, response['content'])
    return dict(spec=spec, policy_error=reason, request_sha256=checksum(request), response_sha256=checksum(response))
