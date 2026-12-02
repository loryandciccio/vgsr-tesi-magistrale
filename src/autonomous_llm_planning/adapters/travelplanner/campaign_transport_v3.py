"""Per-run model transport with durable physical attempts and one pre-send retry.

No credentials, sockets or directories are accessed during construction. A
retry is permitted only for an attested connect failure before any HTTP send.
Read/write timeouts remain uncertain and are never redispatched automatically.
"""
import json
import os
from pathlib import Path
import time

from ...client import APIRequestError, completion, request_payload
from ...config import GenerationConfig, MODELS
from ...core.engine import Engine
from ...instrumented_planning import checksum
from ...ledger import Ledger
from ...rq0_v4_runner import write_exclusive
from ...rq0_v6_https import HTTPSAttemptError, HTTPSSettings, _HTTPSExchange, _safe_id
from ...rq0_v9_live import _evidence

POLICY = dict(version='campaign-transport-v3', connect_seconds=120, read_seconds=480,
              attempt_seconds=600, max_attempts=2, retry_delay_seconds=5,
              retry_only='connect failure with http_request_attempted=false and no HTTP status',
              uncertain='preserve and stop; never automatically repeat a possibly sent POST')


def reasoning(model):
    return 'off' if model == 'qwen' else 'default'


def retarget(request, model):
    """Keep messages/body/caps unchanged; choose a documented model configuration."""
    return dict(request, payload=request_payload(MODELS[model], request['payload']['messages'],
                GenerationConfig(temperature=0, max_tokens=request['payload']['max_tokens'],
                                 reasoning_mode=reasoning(model))))


class RuntimeEngine(Engine):
    def build_protocol(self, *args, **kwargs):
        protocol = super().build_protocol(*args, **kwargs)
        if isinstance(self.transport, CampaignTransport):
            protocol.update(thinking_requested=reasoning(self.transport.model),
                            retry='one attested pre-send connection retry', max_attempts_per_node=2)
        return protocol


class CampaignTransport:
    HTTPSAttemptError = HTTPSAttemptError
    REQUEST_SECONDS = 2 * POLICY['attempt_seconds'] + POLICY['retry_delay_seconds']

    def __init__(self, model, root, binding, *, attempt=None, sleep=time.sleep):
        if model not in MODELS:
            raise ValueError('unsupported_campaign_model')
        self.model, self.root, self.binding = model, Path(root), binding
        self.attempt = attempt or self._attempt
        self.sleep = sleep
        self.calls = 0

    def options(self, output, seconds=None):
        return GenerationConfig(temperature=0, max_tokens=output, reasoning_mode=reasoning(self.model),
                                timeout_seconds=self.REQUEST_SECONDS if seconds is None else seconds)

    def settings(self):
        return dict(POLICY, concurrency=1, model=MODELS[self.model].model_id,
                    request_seconds=self.REQUEST_SECONDS, redirect=False)

    def _attempt(self, request, seconds):
        wire = _HTTPSExchange(HTTPSSettings(connect_timeout_seconds=POLICY['connect_seconds'],
                                           read_timeout_seconds=POLICY['read_seconds']))
        credential = ''
        started = time.monotonic()
        try:
            credential = os.environ.get(MODELS[self.model].api_key_env, '').strip()
            if not credential or any(ord(c) < 33 or ord(c) > 126 for c in credential):
                credential = ''
                raise HTTPSAttemptError('credential_unavailable_or_invalid')
            result = completion(MODELS[self.model], credential, messages=request['payload']['messages'],
                                options=self.options(request['payload']['max_tokens'], seconds), transport=wire)
            evidence = _evidence(wire, credential)
            raw = evidence['safe_response']
            if (not isinstance(raw, dict) or raw.get('model') != MODELS[self.model].model_id
                    or evidence['redacted'] or len(raw['choices']) != 1
                    or raw['choices'][0]['message'].get('role') != 'assistant'):
                raise ValueError('response_metadata')
            usage = raw.get('usage')
            if usage is not None and type(usage) is not dict:
                raise ValueError('usage')
            details = (usage or {}).get('completion_tokens_details')
            if details is not None and type(details) is not dict:
                raise ValueError('reasoning_usage')
            tokens = (details or {}).get('reasoning_tokens')
            if tokens is not None and (type(tokens) is not int or tokens < 0):
                raise ValueError('reasoning_usage')
            return dict(content=result.content, model=result.model, finish_reason=result.finish_reason,
                        http_request_attempted=True, reported_usage=usage, input_tokens=result.prompt_tokens,
                        output_tokens=result.completion_tokens, reasoning_tokens=tokens,
                        has_reasoning_content=result.has_reasoning_content, http_seconds=wire.elapsed_seconds,
                        http_status=wire.status, request_id=_safe_id(wire.request_id, credential),
                        response_id=_safe_id(raw.get('id'), credential), evidence=evidence)
        except BaseException as error:
            if isinstance(error, HTTPSAttemptError):
                kind, uncertain = error.kind, error.uncertain
            elif isinstance(error, APIRequestError):
                kind = (wire.failure_kind if wire.failure_kind in
                        ('tls', 'tls_configuration', 'redirect', 'response_too_large') else error.kind)
                uncertain = error.kind in ('transport', 'timeout')
            elif isinstance(error, (KeyboardInterrupt, SystemExit)):
                kind, uncertain = 'interrupted', True
            else:
                kind, uncertain = 'invalid_response', wire.status != 200
            evidence = _evidence(wire, credential)
            evidence.update(transport_phase=wire.failure_kind, http_request_attempted=(
                True if wire.status is not None or wire.failure_kind in ('write', 'read_headers', 'read_body',
                    'http', 'redirect', 'response_too_large') else
                False if not wire.consumed or wire.failure_kind == 'connect' else None))
            if wire.deadline_expired.is_set():
                kind, uncertain = 'deadline', True
            raise HTTPSAttemptError(kind, uncertain=uncertain, evidence=evidence,
                                    http_status=wire.status,
                                    http_seconds=wire.elapsed_seconds or time.monotonic()-started) from None

    def exchange(self, request, seconds):
        if request['payload'] != retarget(request, self.model)['payload']:
            raise ValueError('campaign_payload_model_or_reasoning_drift')
        self.calls += 1
        directory = self.root/f'{self.calls:06}'
        directory.mkdir(parents=True, exist_ok=False)
        write_exclusive(directory/'request-binding.json', dict(request_sha256=checksum(request),
                                                             campaign_sha256=self.binding))
        started = time.monotonic()
        attempts = []
        for number in (1, 2):
            remaining = min(POLICY['attempt_seconds'], seconds-(time.monotonic()-started))
            if remaining <= 0:
                raise HTTPSAttemptError('deadline_before_io')
            with Ledger(directory/f'attempt-{number}-ledger').claim(number, f'attempt-{number}',
                    manifest_sha256=self.binding) as claim:
                claim.transition('sending', attempts=1, request_sha256=checksum(request), retry=number > 1,
                                 output_reserved=request['payload']['max_tokens'])
                try:
                    response = self.attempt(request, remaining)
                except HTTPSAttemptError as error:
                    evidence = error.evidence or {}
                    safe = (evidence.get('transport_phase') == 'connect'
                            and evidence.get('http_request_attempted') is False and error.http_status is None
                            and error.kind not in ('tls', 'tls_configuration', 'interrupted'))
                    failure = dict(kind=error.kind, uncertain=error.uncertain, evidence=evidence,
                                   http_seconds=error.http_seconds, http_status=error.http_status,
                                   attested_not_sent=safe, retry_scheduled=safe and number == 1)
                    write_exclusive(directory/f'attempt-{number}-failure.json', failure)
                    claim.transition('completed' if safe or not error.uncertain else 'uncertain',
                                     status='error', failure_sha256=checksum(failure))
                    attempts.append(failure)
                    if safe and number == 1:
                        self.sleep(POLICY['retry_delay_seconds'])
                        continue
                    raise
                write_exclusive(directory/f'attempt-{number}-response.json', response)
                claim.transition('completed', status='success', response_sha256=checksum(response))
                # Keep generation usage unchanged; explicitly include connection attempts in HTTP time.
                times = [response.get('http_seconds')]+[a.get('http_seconds') for a in attempts]
                return dict(response, http_seconds=sum(times) if all(t is not None for t in times) else None,
                    transport_attempts=number, transport_retry_count=number-1,
                    transport_audit=str(directory), transport_failures=attempts)
        raise AssertionError('unreachable')

    def audit_summary(self):
        """Read durable physical attempts; never equate connection attempts to generations."""
        started = 0
        for path in self.root.glob('*/attempt-*-ledger/events.jsonl'):
            started += sum(json.loads(line)['state'] == 'sending' for line in path.read_text().splitlines())
        responses = [json.loads(p.read_text()) for p in self.root.glob('*/attempt-*-response.json')]
        failures = [json.loads(p.read_text()) for p in self.root.glob('*/attempt-*-failure.json')]
        times = [entry.get('http_seconds') for entry in responses+failures]
        return dict(logical_dispatches=self.calls, physical_attempts=started,
                    retry_attempts=sum(p.name.startswith('attempt-2-') for p in
                                       self.root.glob('*/attempt-*-ledger')),
                    successful_responses=len(responses), failed_attempts=len(failures),
                    attested_not_sent=sum(f['attested_not_sent'] for f in failures),
                    uncertain_failures=sum(f['uncertain'] and not f['attested_not_sent'] for f in failures),
                    attempts_without_terminal_artifact=started-len(responses)-len(failures),
                    http_seconds_known_subtotal=sum(t for t in times if t is not None),
                    http_seconds_unknown_attempts=started-sum(t is not None for t in times),
                    scope='physical HTTPS connection attempts; pre-send retries consume no extra generation wallet')


def validate_entity_output(node, response, registry, public, model_id):
    """v1.3 entity grounding with an explicit backbone; raw model identity is retained."""
    from ... import rq0_v13 as v13
    if response['model'] != model_id or response['finish_reason'] != 'stop':
        raise ValueError('model_or_incomplete_response')
    count = response['output_tokens']
    if count is not None and count > v13.CAPS[node.kind]:
        raise ValueError('reported_output_reservation_exceeded')
    value = v13.strict_json(response['content'])
    inputs = {p:registry.current()[p].value() for p in node.parents}
    v13.dag.validate(node,value,1,inputs)
    if node.kind == 'segments':
        if value['status'] != 'complete' or value['unknowns']:
            raise ValueError('segments_not_usable')
        return value
    # Ground identities before downstream consumption. Semantic constraints such
    # as minimum stay and budget remain operational findings, not schema fixes.
    refs = v13.PublicReferences(public['reference_information'])
    windows = {v['day']['day']:v['day'] for k,v in inputs.items() if k.startswith('window:')}
    missing = False
    if node.kind == 'transfer':
        for row in value['data']['days']:
            d = windows[row['day']]
            if row['value'] in ('-', 'No valid information.'):
                missing = True
                continue
            state, _, _, _ = v13.ground_transport(row['value'],d['origin'],d['destination'],d['date'],refs)
            if state.value != 'PASS':
                raise ValueError('ungrounded_transfer')
    else:
        fields = [('days','value','Accommodations in ','NAME')] if node.kind == 'lodging' else [
            ('meals',f,'Restaurants in ','Name') for f in ('breakfast','lunch','dinner')]+[
            ('activities','value','Attractions in ','Name')]
        for collection,field,prefix,column in fields:
            for row in value['data'][collection]:
                text = row[field]
                if text == '-':
                    missing = True
                    continue
                matches, city, _ = refs.entity(text,prefix,column)
                day = windows[row['day']]
                # Lodging is bound to the overnight city; meals/attractions on a
                # transit day follow the pinned public rule (either endpoint).
                allowed = [day['destination']] if node.kind == 'lodging' else v13.allowed_entity_cities(day)
                if len(matches) != 1 or city not in allowed:
                    raise ValueError('ungrounded_entity')
    if missing and (value['status'] != 'unknown' or not value['unknowns']):
        raise ValueError('missing_selection_requires_unknown')
    return value
