"""One compact-v0.8 segments observation. PREPARE never looks up credentials.

EXECUTE needs a frozen protocol and owner authorization bound to its canonical
JSON hash. Strict admission requires lab attestations; the separate observational
v0.9.1 policy requires explicit acceptance of unverified limits instead.
Wire I/O, TLS, serialization, options, ledger and artifact contracts are reused.
"""
from dataclasses import asdict, replace
from datetime import datetime
import hashlib
import time
import uuid
from pathlib import Path

from .client import APIRequestError, completion
from .config import MODELS
from .instrumented_planning import canonical, checksum
from .ledger import Ledger, LedgerError
from .rq0_v4_contracts import restore_registry, strict_json
from .rq0_v4_runner import source_code_hashes, write_exclusive
from .rq0_v5_prepare import input_estimate
from .rq0_v5_qwen import ENDPOINT, generation_options, http_body
from .rq0_v6_https import (HTTPSAttemptError, HTTPSSettings, _HTTPSExchange,
                           _environment_credential, _safe_evidence, _safe_id)
from .rq0_v7_interpreter import interpret
from . import rq0_v8_dag as compact
from .task_dag import Artifact, Provenance, Registry
from .travelplanner import TRAIN_SHA256, load_instance

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT/'protocols/rq0_qwen_compact_v0_9_prepare.json'
POLICY_SHA256 = '095948e04072cf321678afc934ac288a6830c3924a12a93fa57d6992caa48235'
VERSION = 'rq0-qwen-compact-v0.9-single-v1'
INPUT_SHA256 = '1d18a1c4cd47e906489efad90da412751d393e981db6a43a2e57d7bd24005501'
LEDGER_PATH = 'results/rq0/v0_9/live/ledger'
LIVE_DIRECTORY = ROOT/Path(LEDGER_PATH).parent
ROW = 1  # Fixed across every execution manifest and preparation directory.
SETTINGS = HTTPSSettings()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def code_hashes():
    names = ('client.py', 'config.py', 'travelplanner.py', 'rq0_v5_prepare.py',
             'rq0_v5_qwen.py', 'rq0_v6_https.py', 'rq0_v7_interpreter.py',
             'rq0_v7_dag.py', 'rq0_v8_dag.py', 'rq0_v9_live.py', 'rq0_v9_pilot.py')
    directory = Path(__file__).parent
    return dict(source_code_hashes(), **{n: sha((directory/n).read_bytes()) for n in names},
                cli=sha((ROOT/'scripts/qwen_single_v9.py').read_bytes()))


def sources():
    return load_instance(ROOT/'data/travelplanner/train.csv', split='train', row_index=ROW,
                         expected_sha256=TRAIN_SHA256).planner_input()


def _artifact(node, value, registry, external, producer, extra=()):
    refs = tuple(registry.current()[p].ref for p in node.parents)
    hashes = (tuple((k, checksum(v)) for k, v in external.items())
              + tuple(('input:'+p, checksum(registry.current()[p].value())) for p in node.parents)
              + tuple(extra))
    return Artifact(node.identity, 1, node.kind, producer, canonical(value), refs, refs,
                    Provenance(hashes, True, True,
                               'All supplied inputs recorded; deterministic ancestors are not model generations'))


def prepare(public):
    if set(public) != {'query', 'reference_information'} or checksum(public) != INPUT_SHA256:
        raise ValueError('pinned_train1_public_inputs_required')
    policy_bytes = POLICY.read_bytes()
    if sha(policy_bytes) != POLICY_SHA256:
        raise ValueError('frozen_prepare_policy_drift')
    policy = strict_json(policy_bytes)
    if (policy['mode'] != 'PREPARE' or policy['execution_enabled'] is not False
            or policy['server_confirmation'] is not None or policy['authorization'] is not None):
        raise ValueError('prepare_policy_cannot_authorize')
    spec = interpret(public['query'])
    # Only explicit single-city extraction: no reference-row selection or mock LLM.
    if (spec['status'] != 'complete' or spec['destinations'] != ['Pensacola']
            or spec['city_count'] != 1 or spec['terminal_destination'] is not None):
        raise ValueError('deterministic_single_city_prerequisites_unavailable')
    nodes = compact.topology(spec)
    registry = Registry(())
    for node in nodes[:-1]:
        inputs = {p: registry.current()[p].value() for p in node.parents}
        external = {k: public[k] for k in node.external}
        if node.kind == 'specification':
            value = spec
        elif node.kind == 'constraints':
            value = compact.produce(node, 1, inputs, external)
        else:
            # Forced by the one explicit requested city, with no planning choice.
            value = compact.envelope(node.identity, 1, dict(cities=list(spec['destinations'])))
            compact.validate(node, value, 1, inputs)
        registry = Registry(registry.history + (_artifact(node, value, registry, external,
                            VERSION+':deterministic-public-extraction'),))
    node = replace(nodes[-1], execution='llm_single_authorization_required')
    current = registry.current()
    inputs = {p: dict(ref=asdict(current[p].ref), value=current[p].value(),
                      sha256=checksum(current[p].value())) for p in node.parents}
    body = dict(node=node.contract(), version=1, inputs=inputs,
                external={'reference_information': public['reference_information']},
                feedback=None, schema=compact.schema('segments'))
    from .client import request_payload
    payload = request_payload(MODELS['qwen'], [dict(role='user', content=compact.PROMPT+canonical(body))],
                              generation_options(180))
    request = strict_json(canonical(dict(body=body, payload=payload)))
    config = dict(version=VERSION, policy=policy, policy_sha256=sha(policy_bytes),
                  dataset_sha256=TRAIN_SHA256, public_input_sha256=checksum(public),
                  endpoint=ENDPOINT, model='lab-qwen38', ledger=LEDGER_PATH,
                  max_calls=1, max_attempts=1, retry=False, concurrency=1, downstream=False,
                  output_tokens=1024, request_seconds=180, episode_seconds=240, margin_tokens=512,
                  https_settings=asdict(SETTINGS), source_sha256=code_hashes(),
                  request_sha256=checksum(request), payload_sha256=checksum(payload),
                  http_body_sha256=sha(http_body(request).encode()),
                  prompt_sha256=checksum(payload['messages']), prompt_prefix_sha256=sha(compact.PROMPT.encode()),
                  schema_sha256=checksum(body['schema']), input_sha256=checksum(inputs),
                  external_sha256=checksum(body['external']), ancestors_sha256=checksum([asdict(a) for a in registry.history]))
    estimate = input_estimate(payload['messages'])
    if estimate > 65000:
        raise ValueError('local_heuristic_cap_exceeded')
    return dict(mode='PREPARE', execution_enabled=False, api_calls=0, actual_server_usage=None,
                public_inputs=public, request=request, ancestors=[asdict(a) for a in registry.history],
                config=config, config_sha256=checksum(config),
                input_estimate=dict(units=estimate, exact_tokenizer=False, guaranteed_upper_bound=False),
                blockers=['current_lab_limits_and_counting_evidence_missing',
                          'separate_frozen_execution_protocol_required', 'explicit_owner_authorization_missing'])


def check_prepared(prepared):
    if canonical(prepared) != canonical(prepare(prepared['public_inputs'])):
        raise ValueError('prepared_input_configuration_or_code_drift')


def execution_template(prepared):
    check_prepared(prepared)
    return dict(version=VERSION, protocol_id='rq0-qwen-compact-v0.9-execute-v1', mode='EXECUTE',
                status='BLOCKED', prepared_sha256=checksum(prepared), config_sha256=prepared['config_sha256'],
                config=prepared['config'],
                request_sha256=checksum(prepared['request']), confirmation=None,
                max_calls=1, max_attempts=1, concurrency=1, retry=False, downstream=False,
                ledger=LEDGER_PATH, authorization_required=True)


def confirmation_template(prepared):
    return dict(endpoint=ENDPOINT, model='lab-qwen38', confirmed_at=None, expires_at=None,
                evidence_reference=None, evidence_sha256=None,
                input_limit=None, output_limit=None, context_limit=None,
                counting_policy=None, counting_method=None, input_token_bound=None,
                includes_chat_template_and_special_tokens=None,
                prompt_sha256=prepared['config']['prompt_sha256'],
                payload_sha256=prepared['config']['payload_sha256'],
                temperature_zero_accepted=None, enable_thinking_false_accepted=None,
                response_format=None, output_cap_semantics=None, semantics_reviewed=None)


def _time(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError('timezone_required')
    return result.timestamp()


def freeze(prepared, confirmation):
    """Offline freeze only; evidence is an owner-reviewed lab attestation, not proof.

    No inferred limits, legacy window, local heuristic or automatic metadata probe.
    The prompt count must include the actual proxy template and special tokens.
    """
    protocol = execution_template(prepared)
    if not isinstance(confirmation, dict) or set(confirmation) != set(confirmation_template(prepared)):
        raise ValueError('complete_lab_confirmation_required')
    c = confirmation
    if (c['endpoint'] != ENDPOINT or c['model'] != 'lab-qwen38'
            or c['prompt_sha256'] != prepared['config']['prompt_sha256']
            or c['payload_sha256'] != prepared['config']['payload_sha256']):
        raise ValueError('confirmation_request_mismatch')
    for name in ('input_limit', 'output_limit', 'context_limit', 'input_token_bound'):
        if type(c[name]) is not int or c[name] <= 0:
            raise ValueError('unverified_' + name)
    for name in ('counting_policy', 'evidence_reference', 'output_cap_semantics'):
        if type(c[name]) is not str or not c[name].strip():
            raise ValueError('missing_' + name)
    if (type(c['evidence_sha256']) is not str or len(c['evidence_sha256']) != 64
            or any(x not in '0123456789abcdef' for x in c['evidence_sha256'])):
        raise ValueError('lab_evidence_hash_required')
    if (c['counting_method'] not in ('exact_server_compatible_tokenizer', 'lab_confirmed_upper_bound')
            or any(c[k] is not True for k in ('includes_chat_template_and_special_tokens',
                   'temperature_zero_accepted', 'enable_thinking_false_accepted', 'semantics_reviewed'))
            or c['response_format'] != 'openai_chat_completions_nonstreaming'):
        raise ValueError('unverified_counting_or_capabilities')
    if c['input_token_bound']+512 > c['input_limit'] or c['input_token_bound']+1024+512 > c['context_limit'] or c['output_limit'] < 1024:
        raise ValueError('server_limits_insufficient')
    try:
        start, end = _time(c['confirmed_at']), _time(c['expires_at'])
    except (TypeError, ValueError):
        raise ValueError('current_dated_lab_confirmation_required') from None
    if not start <= time.time() < end or end-start > 7*86400:
        raise ValueError('expired_future_or_overlong_confirmation')
    protocol.update(status='frozen_ready_requires_owner_authorization', confirmation=c)
    return protocol


def _validate_protocol(prepared, protocol):
    if type(protocol) is not dict:
        raise ValueError('execution_protocol_object_required')
    from . import rq0_v9_pilot as pilot
    if pilot.is_pilot(protocol):
        return pilot.validate(prepared, protocol)
    if canonical(protocol) != canonical(freeze(prepared, protocol.get('confirmation'))):
        raise ValueError('unfrozen_or_modified_execution_protocol')
    if _time(protocol['confirmation']['expires_at']) < time.time()+240:
        raise ValueError('confirmation_must_cover_entire_episode')


def persist_prepare(directory, prepared):
    check_prepared(prepared)
    directory = Path(directory)
    directory.mkdir(parents=True, mode=0o700, exist_ok=False)
    for name, value in (('preparation.json', prepared), ('request.json', prepared['request']),
                        ('payload.json', prepared['request']['payload']),
                        ('execution-template.json', execution_template(prepared)),
                        ('confirmation-template.json', confirmation_template(prepared))):
        write_exclusive(directory/name, value)
    # Same bytes as B0 completion(); no headers. fsync via exclusive JSON writer
    # is insufficient here because the wire serializer is intentionally different.
    import os
    with (directory/'http-body.json').open('x', encoding='utf-8') as stream:
        stream.write(http_body(prepared['request']))
        stream.flush()
        os.fsync(stream.fileno())
    from .ledger import _fsync_directory
    _fsync_directory(directory)
    # PREPARE has a durable configuration record, but never a sending receipt.
    ledger = Ledger(directory/'preparation-ledger')
    with ledger.claim(ROW, 'prepare:'+prepared['config_sha256']) as claim:
        claim.transition('local_failure', reason='prepare_only_not_dispatched', attempts=0,
                         config=prepared['config'], config_sha256=prepared['config_sha256'],
                         request=prepared['request'], request_sha256=checksum(prepared['request']),
                         api_calls=0, authorization=None)


def _evidence(wire, credential):
    evidence = _safe_evidence(wire.observed, credential)
    # Preserve exact original UTF-8 JSON text iff no redaction is required.
    # Malformed/partial bytes are not safe to scrub: hash+length only, as in v0.6.
    safe = evidence['safe_response']
    if safe is not None:
        raw = strict_json(wire.observed.decode('utf-8'))
        evidence['original_response_utf8'] = wire.observed.decode('utf-8') if raw == safe else None
        evidence['redacted'] = raw != safe
    else:
        evidence.update(original_response_utf8=None, redacted=None)
    return evidence


def _exchange(request, timeout, credential_provider):
    """Compact schema adapter over B0 and v0.6; no copied HTTP/TLS machinery.

    v0.5's generation_options/http_body are reused. Its segments validator is
    v0.4-specific and deliberately NOT reused to certify a compact-v0.8 artifact.
    """
    wire = _HTTPSExchange(SETTINGS)
    credential = ''
    started = time.monotonic()
    try:
        credential = credential_provider()
        if type(credential) is not str or not credential.strip() or any(ord(c) < 33 or ord(c) > 126 for c in credential.strip()):
            credential = ''
            raise HTTPSAttemptError('credential_unavailable_or_invalid')
        credential = credential.strip()
        remaining = timeout-(time.monotonic()-started)
        if remaining <= 0:
            raise HTTPSAttemptError('deadline_before_io')
        result = completion(MODELS['qwen'], credential, messages=request['payload']['messages'],
                            options=generation_options(remaining), transport=wire)
        evidence = _evidence(wire, credential)
        raw = evidence['safe_response']
        if (not isinstance(raw, dict) or raw.get('model') != 'lab-qwen38'
                or len(raw['choices']) != 1 or raw['choices'][0]['message'].get('role') != 'assistant'
                or evidence['redacted']):
            raise ValueError('invalid_or_redacted_response_metadata')
        usage = raw.get('usage')
        if not isinstance(usage, dict) or any(type(usage.get(k)) is not int or usage[k] < 0 for k in ('prompt_tokens','completion_tokens')):
            raise ValueError('missing_or_invalid_server_usage')
        details = usage.get('completion_tokens_details')
        if details is not None and type(details) is not dict:
            raise ValueError('invalid_reasoning_usage')
        reasoning = details.get('reasoning_tokens') if details is not None else None
        if reasoning is not None and (type(reasoning) is not int or reasoning < 0):
            raise ValueError('invalid_reasoning_usage')
        return dict(content=result.content, model=raw['model'], finish_reason=result.finish_reason,
                    actual_server_usage=usage, reasoning_tokens=reasoning, usage_origin='http_response_reported',
                    request_id=_safe_id(wire.request_id, credential), response_id=_safe_id(raw.get('id'), credential),
                    http_seconds=wire.elapsed_seconds, evidence=evidence)
    except BaseException as error:
        if isinstance(error, HTTPSAttemptError):
            kind, uncertain = error.kind, error.uncertain
        elif isinstance(error, APIRequestError):
            kind = wire.failure_kind if wire.failure_kind in ('redirect','response_too_large','tls','tls_configuration') else error.kind
            uncertain = error.kind in ('transport','timeout')
        elif isinstance(error, (KeyboardInterrupt, SystemExit)):
            kind, uncertain = 'interrupted', True
        else:
            kind, uncertain = 'invalid_response', wire.status != 200
        if wire.deadline_expired.is_set():
            kind, uncertain = 'deadline', True
        raise HTTPSAttemptError(kind, uncertain=uncertain, evidence=_evidence(wire, credential),
                                http_status=wire.status, http_seconds=wire.elapsed_seconds) from None


def validate_response(prepared, response):
    if response['model'] != 'lab-qwen38' or response['finish_reason'] != 'stop':
        raise ValueError('model_mismatch_or_incomplete_response')
    if response['actual_server_usage']['completion_tokens'] > 1024:
        raise ValueError('output_reservation_exceeded')
    value = strict_json(response['content'])
    body = prepared['request']['body']
    node = compact.topology(body['inputs']['specification']['value'])[-1]
    compact.validate(node, value, 1, {k: v['value'] for k, v in body['inputs'].items()})
    return value


def _result_artifact(prepared, response):
    value = validate_response(prepared, response)
    body = prepared['request']['body']
    node = compact.topology(body['inputs']['specification']['value'])[-1]
    registry = restore_registry(prepared['ancestors'])
    return _artifact(node, value, registry, body['external'], VERSION+':qwen-observation',
                     (('request', checksum(prepared['request'])), ('configuration', prepared['config_sha256']),
                      ('response', checksum(response))))


def _ledger():
    return Ledger(LIVE_DIRECTORY/'ledger')


def replay(prepared, protocol):
    """Never dispatch; expired evidence still permits examination of past records."""
    check_prepared(prepared)
    from .rq0_v9_pilot import is_pilot
    event, _ = _ledger().inspect(ROW)
    if not event:
        raise LedgerError('no_attempt_to_replay')
    if (event.get('prepared_sha256') != checksum(prepared) or event.get('protocol') != protocol
            or event.get('protocol_sha256') != checksum(protocol)
            or event.get('request') != prepared['request'] or event.get('config') != prepared['config']
            or event.get('request_sha256') != checksum(prepared['request'])
            or event.get('config_sha256') != prepared['config_sha256']
            or canonical(event.get('ancestors')) != canonical(prepared['ancestors'])
            or event.get('authorization_sha256') != checksum(protocol)
            or event.get('accept_unverified_limits', False) is not is_pilot(protocol)
            or event.get('http_body_utf8') != http_body(prepared['request'])):
        raise LedgerError('replay_configuration_drift')
    response = event.get('response')
    if response is not None and event.get('response_sha256') != checksum(response):
        raise LedgerError('replay_response_drift')
    evidence = response['evidence'] if response else event.get('evidence')
    if evidence is not None:
        if checksum(strict_json((LIVE_DIRECTORY/'http-evidence.json').read_bytes())) != checksum(evidence):
            raise LedgerError('replay_wire_evidence_drift')
        if response is None and event.get('evidence_sha256') != checksum(evidence):
            raise LedgerError('replay_error_evidence_drift')
    if event.get('status') == 'success':
        expected = asdict(_result_artifact(prepared, response))
        if canonical(event.get('artifact')) != canonical(expected) or event.get('artifact_sha256') != checksum(expected):
            raise LedgerError('replay_artifact_drift')
        registry = restore_registry([*prepared['ancestors'], expected])
        compact.assert_fresh(registry)
    return event  # sending/uncertain/error are observations too, never retryable.


def execute(prepared, protocol, *, authorized_protocol_sha256=None, accept_unverified_limits=False):
    """Only entry to live I/O. No alternate ledger root, node, retry or cascade.

    An authorization hash is an explicit operator gate, not a signature or a
    substitute for the owner's actual instruction. This phase is NOT invoked
    by PREPARE, freeze or replay.
    """
    check_prepared(prepared)
    if authorized_protocol_sha256 != checksum(protocol):
        raise ValueError('explicit_owner_authorization_required')
    from . import rq0_v9_pilot as pilot
    observational = pilot.is_pilot(protocol)
    if observational and accept_unverified_limits is not True:
        raise ValueError('explicit_unverified_limits_acceptance_required')
    if not observational and accept_unverified_limits is not False:
        raise ValueError('risk_acceptance_flag_requires_separate_pilot_protocol')
    _validate_protocol(prepared, protocol)
    ledger = _ledger()
    existing, _ = ledger.inspect(ROW)
    if existing:
        raise LedgerError('attempt_already_recorded_use_replay')
    with ledger.claim(ROW, str(uuid.uuid4()), manifest_sha256=checksum(protocol)) as claim:
        # Revalidate after acquiring the exclusive single-attempt claim.
        try:
            _validate_protocol(prepared, protocol)
        except BaseException:
            claim.transition('local_failure', reason='preconditions_changed_before_send')
            raise
        started = time.monotonic()
        deadline = time.time()+240
        claim.transition('sending', attempts=1, mode='EXECUTE', identity='segments', version=1,
                         prepared_sha256=checksum(prepared), protocol=protocol, protocol_sha256=checksum(protocol),
                         authorization_sha256=authorized_protocol_sha256,
                         accept_unverified_limits=accept_unverified_limits,
                         request=prepared['request'], request_sha256=checksum(prepared['request']),
                         ancestors=prepared['ancestors'],
                         config=prepared['config'], config_sha256=prepared['config_sha256'],
                         http_body_utf8=http_body(prepared['request']), output_reserved=1024,
                         deadline_unix=deadline, request_timeout_seconds=180, actual_server_usage=None,
                         max_calls=1, retry=False, concurrency=1)
        response = None
        try:
            # WAL is durable before the credential provider is even invoked.
            request = strict_json(canonical(prepared['request']))
            if deadline-time.time() < 180 or time.monotonic()-started > 60:
                raise HTTPSAttemptError('deadline_before_io')
            response = _exchange(request, 180, _environment_credential)
            # Persist the original/safe HTTP response before artifact validation.
            write_exclusive(LIVE_DIRECTORY/'http-evidence.json', response['evidence'])
            check_prepared(prepared)
            artifact = _result_artifact(prepared, response)
            if time.time() > deadline or time.monotonic()-started > 240:
                raise HTTPSAttemptError('deadline', uncertain=True)
            claim.transition('completed', status='success', response=response, response_sha256=checksum(response),
                             artifact=asdict(artifact), artifact_sha256=checksum(asdict(artifact)),
                             actual_server_usage=response['actual_server_usage'],
                             measured_http_seconds=response['http_seconds'], measured_node_seconds=time.monotonic()-started,
                             official_success='NOT_EVALUATED')
        except BaseException as error:
            uncertain = error.uncertain if isinstance(error, HTTPSAttemptError) else not isinstance(error, ValueError)
            current, _ = ledger.inspect(ROW)
            if current['state'] == 'sending':
                evidence = response['evidence'] if response else getattr(error, 'evidence', None)
                evidence_path = LIVE_DIRECTORY/'http-evidence.json'
                if evidence is not None and not evidence_path.exists():
                    write_exclusive(evidence_path, evidence)
                reported_usage = (evidence.get('safe_response') or {}).get('usage') if evidence and isinstance(evidence.get('safe_response'), dict) else None
                claim.transition('uncertain' if uncertain else 'completed', status='error', response=response,
                                 response_sha256=checksum(response) if response else None,
                                 evidence=evidence, evidence_sha256=checksum(evidence) if evidence else None,
                                 actual_server_usage=response['actual_server_usage'] if response else reported_usage,
                                 error_kind=error.kind if isinstance(error, HTTPSAttemptError) else 'invalid_output',
                                 http_status=getattr(error, 'http_status', None),
                                 measured_http_seconds=response['http_seconds'] if response else getattr(error, 'http_seconds', None),
                                 measured_node_seconds=time.monotonic()-started)
            raise HTTPSAttemptError(error.kind if isinstance(error, HTTPSAttemptError) else 'invalid_output_or_persistence',
                                    uncertain=uncertain) from None
    return replay(prepared, protocol)
