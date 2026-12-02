"""Immutable single-node preparation and durable OFFLINE adapter qualification.

prepare() never instantiates a transport. exercise_offline() is a test harness,
not EXECUTE: it only admits the exact in-memory HTTP fixture. No live path.
"""
from dataclasses import asdict
import hashlib
from pathlib import Path
import time

from .client import request_payload
from .config import MODELS
from .instrumented_planning import canonical, checksum
from .ledger import Ledger, LedgerError
from .rq0_v4_contracts import initial_nodes, output_schema, restore_registry, strict_json, task_spec
from .rq0_v4_runner import PROMPT_METADATA_PATH, PROMPT_PATH, source_code_hashes, write_exclusive
from .rq0_v5_qwen import (ENDPOINT, OfflineHTTP, QwenAttemptError, QwenReply, QwenTransport,
                          generation_options, http_body, validate_reply, validate_request)
from .task_dag import Artifact, Provenance, Registry

PROPOSAL_SHA256 = '305bfcd54caa03b728853868b6ab714272b715ee609e133c65adfea37632867d'
REQUEST_SHA256 = 'a10a2f91ea01dd179cfb6ed5ac1db548b9b230e0228a02969b7404e4602be7e5'


def input_estimate(messages):
    """UTF-8 heuristic; neither an exact tokenizer nor a guaranteed upper bound."""
    return len(canonical(messages).encode('utf-8')) + 256 * len(messages) + 64


def context_admission(messages, output_reserved, *, limits, input_cap=65000, margin=512):
    for name, value in dict(output=output_reserved, cap=input_cap, margin=margin).items():
        if type(value) is not int or value <= 0:
            raise ValueError('invalid_admission_' + name)
    estimate = input_estimate(messages)
    reasons = []
    if estimate > input_cap:
        reasons.append('local_input_cap_exceeded')
    for name in ('input', 'output', 'total'):
        value = limits.get(name)
        if type(value) is not int or value <= 0:
            reasons.append('unverified_' + name + '_limit')
    if not limits.get('evidence'):
        reasons.append('missing_limit_evidence')
    if not limits.get('counting_policy'):
        reasons.append('unverified_counting_policy')
    if type(limits.get('input')) is int and estimate + margin > limits['input']:
        reasons.append('input_limit_exceeded')
    if type(limits.get('output')) is int and output_reserved > limits['output']:
        reasons.append('output_limit_exceeded')
    if type(limits.get('total')) is int and estimate + output_reserved + margin > limits['total']:
        reasons.append('total_limit_exceeded')
    return dict(admissible=not reasons, reasons=reasons, input_estimate=estimate,
                estimator='utf8_json_bytes_plus_256_per_message_plus_64_v1',
                is_estimate=True, guaranteed_upper_bound=False, output_reserved=output_reserved,
                safety_margin=margin, verified_limits=limits)


def code_hashes():
    names = ('client.py', 'config.py', 'rq0_v5_qwen.py', 'rq0_v5_prepare.py')
    directory = Path(__file__).parent
    return dict(source_code_hashes(), **{name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
                                        for name in names})


def prepare(sources, proposal_bytes, policy_bytes):
    if hashlib.sha256(proposal_bytes).hexdigest() != PROPOSAL_SHA256:
        raise ValueError('proposal_pin_mismatch')
    proposal, policy = strict_json(proposal_bytes), strict_json(policy_bytes)
    if (policy['protocol_id'] != 'rq0-qwen-single-node-v0.5-prepare-only'
            or policy['mode'] != 'PREPARE' or policy['execution_enabled'] is not False
            or policy['proposal_sha256'] != PROPOSAL_SHA256
            or policy['verified_limits'] != dict(input=None, output=None, total=None, evidence=None, counting_policy=None)):
        raise ValueError('prepare_policy_mismatch')
    if set(sources) != {'query', 'reference_information'} or checksum(sources) != proposal['planner_input_sha256']:
        raise ValueError('original_planner_input_mismatch')
    spec = task_spec(sources['query'])
    node = initial_nodes()[1].contract()
    node['execution'] = 'llm_proposed_not_executable'
    body = dict(node=node, version=1,
                inputs={'specification': dict(ref=proposal['specification_ref'], value=spec, sha256=checksum(spec))},
                external={'reference_information': sources['reference_information']}, schema=output_schema('segments'))
    payload = request_payload(MODELS['qwen'], [{'role': 'user', 'content': PROMPT_PATH.read_text() + canonical(body)}],
                              generation_options(proposal['budget']['timeout_seconds']))
    request = strict_json(canonical(dict(body=body, payload=payload)))
    for actual, expected in ((checksum(spec), proposal['specification_value_sha256']),
                             (checksum(request), proposal['structured_request_sha256']),
                             (checksum(payload), proposal['payload_sha256']),
                             (checksum(body['schema']), proposal['output_schema_sha256']),
                             (hashlib.sha256(PROMPT_PATH.read_bytes()).hexdigest(), proposal['prompt_prefix_sha256'])):
        if actual != expected:
            raise ValueError('request_contract_pin_mismatch')
    validate_request(request, proposal['budget']['timeout_seconds'])
    budget = proposal['budget']
    admission = context_admission(payload['messages'], 1024, limits=policy['verified_limits'],
                                  input_cap=budget['max_input_admission_units'], margin=budget['safety_margin_tokens'])
    if admission['input_estimate'] != budget['preview_input_admission_units']:
        raise ValueError('input_estimator_drift')
    config = dict(proposal_sha256=PROPOSAL_SHA256, policy_sha256=hashlib.sha256(policy_bytes).hexdigest(),
                  source_sha256=code_hashes(), budget=budget, instance=proposal['instance'],
                  generation=proposal['generation'], input_sha256=checksum(sources),
                  prompt_sha256=checksum(payload['messages']), schema_sha256=checksum(body['schema']),
                  prompt_metadata_sha256=hashlib.sha256(PROMPT_METADATA_PATH.read_bytes()).hexdigest(),
                  request_sha256=checksum(request), payload_sha256=checksum(payload),
                  http_body_sha256=hashlib.sha256(http_body(request).encode('utf-8')).hexdigest(),
                  external_sha256={k: checksum(v) for k, v in body['external'].items()})
    return dict(mode='PREPARE', execution_enabled=False, api_calls=0, actual_server_usage=None,
                request=request, config=config, config_sha256=checksum(config), admission=admission,
                live_blockers=['execute_not_implemented', 'separate_frozen_authorized_protocol_required',
                               *admission['reasons']])


def check_prepared(prepared):
    config, request = prepared['config'], prepared['request']
    if (checksum(config) != prepared['config_sha256'] or code_hashes() != config['source_sha256']
            or checksum(request) != config['request_sha256'] or prepared['execution_enabled'] is not False
            or config['request_sha256'] != REQUEST_SHA256 or config['proposal_sha256'] != PROPOSAL_SHA256
            or prepared['mode'] != 'PREPARE'
            or checksum(request['payload']) != config['payload_sha256']):
        raise ValueError('preparation_or_source_drift')


def specification_artifact(prepared):
    spec = prepared['request']['body']['inputs']['specification']['value']
    return Artifact('specification', 1, 'specification', 'rq0-v0.5:deterministic-specification',
                    canonical(spec), (), (), Provenance((('query', checksum(spec['query'])),), True, True,
                    'Original complete query; explicit round-trip convention'))


def exercise_offline(directory, prepared, http):
    """One persistent HTTP-fixture attempt; replay never sends again.

    This validates the future write-ahead ordering, not server idempotency. HTTP
    cancellation cannot promise that a server has stopped processing a request.
    """
    if type(http) is not OfflineHTTP:
        raise ValueError('live_transport_disabled')
    check_prepared(prepared)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    pin = dict(config_sha256=prepared['config_sha256'], request_sha256=prepared['config']['request_sha256'])
    path = directory / 'episode.json'
    if not path.exists():
        write_exclusive(path, dict(pin=pin, started_unix=time.time(),
                                  initial_artifact=asdict(specification_artifact(prepared))))
    manifest = strict_json(path.read_text())
    initial = specification_artifact(prepared)
    if manifest['pin'] != pin or canonical(manifest['initial_artifact']) != canonical(asdict(initial)):
        raise ValueError('episode_configuration_drift')
    registry = Registry((initial,))
    ledger = Ledger(directory / 'ledger')
    row = int(checksum(['qualification', 'segments', 1]), 16)
    latest, _ = ledger.inspect(row)
    if latest:
        if latest['state'] != 'completed' or latest.get('status') != 'success':
            raise LedgerError('node_attempt_claimed_or_consumed')
        if (checksum(latest['response']) != latest['response_sha256']
                or latest['config_sha256'] != pin['config_sha256']
                or checksum(latest['config']) != pin['config_sha256']):
            raise ValueError('completed_attempt_integrity')
        response = QwenReply(**latest['response'])
        value = validate_reply(prepared['request'], response)
        artifact = restore_registry([asdict(initial), latest['artifact']]).history[-1]
        expected = make_artifact(prepared, initial, value, latest['response'])
        if (canonical(latest['request']) != canonical(prepared['request'])
                or latest['request_sha256'] != pin['request_sha256']
                or artifact != expected or checksum(asdict(artifact)) != latest['artifact_sha256']):
            raise ValueError('completed_attempt_integrity')
        return dict(status='replayed', registry=registry.append(artifact), response=response, api_calls=0)
    request, budget = prepared['request'], prepared['config']['budget']
    timeout = budget['timeout_seconds']
    started = time.perf_counter()
    remaining = min(manifest['started_unix'] + budget['episode_deadline_seconds'] - time.time(),
                    budget['episode_deadline_seconds'])
    response, sending = None, False
    with ledger.claim(row, 'offline-qualification:segments:v1', manifest_sha256=prepared['config_sha256']) as claim:
        try:
            if remaining < timeout:
                raise QwenAttemptError('deadline_before_send')
            check_prepared(prepared)
            claim.transition('sending', identity='segments', version=1, phase='offline_qualification',
                             request=request, request_sha256=pin['request_sha256'],
                             config=prepared['config'], config_sha256=prepared['config_sha256'],
                             endpoint=ENDPOINT, http_method='POST',
                             http_body_utf8=http_body(request),
                             input_admission=prepared['admission'], output_reserved=1024,
                             deadline_unix=manifest['started_unix'] + budget['episode_deadline_seconds'],
                             remaining_seconds=remaining, attempts=1, api_calls=0,
                             actual_server_usage=None, fixture_dispatches=1)
            sending = True
            reply = QwenTransport(http).send(request, timeout)
            response = asdict(reply)
            value = validate_reply(request, reply)
            if (time.perf_counter() - started > timeout
                    or time.time() > manifest['started_unix'] + budget['episode_deadline_seconds']):
                raise QwenAttemptError('deadline_after_dispatch', uncertain=True)
            artifact = make_artifact(prepared, initial, value, response)
            candidate = registry.append(artifact)
            claim.transition('completed', status='success', response=response,
                             response_sha256=checksum(response), artifact=asdict(artifact),
                             artifact_sha256=checksum(asdict(artifact)), fixture_usage=fixture_usage(response),
                             measured_http_seconds=reply.http_seconds, measured_node_seconds=time.perf_counter() - started)
            return dict(status='complete', registry=candidate, response=reply, api_calls=0)
        except BaseException as error:
            uncertain = sending and (not isinstance(error, (ValueError, QwenAttemptError))
                                     or isinstance(error, QwenAttemptError) and error.uncertain)
            claim.transition('uncertain' if uncertain else 'completed' if sending else 'local_failure',
                             status='error', response=response, fixture_usage=fixture_usage(response),
                             error_kind=error.kind if isinstance(error, QwenAttemptError) else type(error).__name__,
                             evidence=error.evidence if isinstance(error, QwenAttemptError) else None,
                             http_status=getattr(error, 'http_status', None),
                             measured_http_seconds=response['http_seconds'] if response else getattr(error, 'http_seconds', None),
                             measured_node_seconds=time.perf_counter() - started)
            raise


def fixture_usage(response):
    return {k: response[k] for k in ('prompt_tokens', 'completion_tokens', 'reasoning_tokens')} if response else None


def make_artifact(prepared, specification, value, response):
    hashes = dict(configuration=prepared['config_sha256'], request=checksum(prepared['request']),
                  response=checksum(response), schema=prepared['config']['schema_sha256'], output=checksum(value))
    hashes.update(prepared['config']['external_sha256'])
    return Artifact('segments', 1, 'segments', 'rq0-v0.5:offline-http-qualification', canonical(value),
                    (specification.ref,), (specification.ref,), Provenance(tuple(hashes.items()), True, True,
                    'Supplied-input provenance; HTTP fixture, no server inference or causal claim'))
