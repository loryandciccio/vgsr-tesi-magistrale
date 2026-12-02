"""RQ0 v0.5 lab wire adapter, offline qualification ONLY.

There is no live sender, credential lookup, execute switch or fallback opener.
The required exact OfflineHTTP type is a finite in-memory HTTP fixture. B0's
client constructs/authenticates/parses the request with a synthetic credential.
Replacing this boundary with network I/O requires a separately reviewed change.
"""
from dataclasses import dataclass
import hashlib
import http.client
import io
import json
import time
import urllib.error

from .client import APIRequestError, completion, redact_text, redact_value, request_payload
from .config import BASE_URL, GenerationConfig, MODELS
from .instrumented_planning import canonical, checksum
from .rq0_v4_contracts import Node, output_schema, strict_json, validate_output
from .rq0_v4_mock import Reply

SYNTHETIC_CREDENTIAL = 'RQ0_OFFLINE_SYNTHETIC_CREDENTIAL_NOT_A_KEY'
ENDPOINT = BASE_URL + '/chat/completions'


class OfflineHTTP:
    """Single finite HTTP response/fault; never opens a socket or reads secrets.

    before_send timeout is tested at the persistent runner admission boundary.
    connect_timeout is already after dispatch: treated conservatively as uncertain.
    """
    def __init__(self, raw: bytes, *, status=200, fault=None, request_id=None):
        if type(raw) is not bytes or type(status) is not int:
            raise ValueError('invalid_http_fixture')
        if fault not in (None, 'connect_timeout', 'read_timeout', 'partial', 'interrupt', 'crash'):
            raise ValueError('invalid_http_fixture_fault')
        self.raw, self.status, self.fault, self.request_id = raw, status, fault, request_id
        self.requests = []
        self.observed = b''

    def __call__(self, request, *, timeout):
        # Only the payload/endpoint/timeout are retained; never HTTP auth headers.
        self.requests.append(dict(endpoint=request.full_url, payload=strict_json(request.data), timeout=timeout))
        if len(self.requests) != 1:
            raise RuntimeError('offline_http_attempt_consumed')
        if request.full_url != ENDPOINT or request.get_method() != 'POST':
            raise ValueError('unexpected_http_request')
        if self.fault == 'connect_timeout':
            raise TimeoutError
        if self.status != 200:
            raise urllib.error.HTTPError(ENDPOINT, self.status, 'fixture', {}, io.BytesIO(self.raw))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        self.observed = self.raw
        if self.fault == 'partial':
            raise http.client.IncompleteRead(self.raw)
        if self.fault == 'read_timeout':
            raise TimeoutError
        if self.fault == 'interrupt':
            raise KeyboardInterrupt
        if self.fault == 'crash':
            raise SystemExit
        return self.raw


def safe_evidence(raw):
    """Keep strict JSON after redaction; malformed wire bytes get hash/length only.

    Model content (including invalid/truncated JSON) is retained inside a valid
    HTTP JSON envelope. Unknown malformed wire bodies cannot be safely scrubbed.
    """
    try:
        value = strict_json(raw.decode('utf-8'))
        safe = redact_value(value, SYNTHETIC_CREDENTIAL)
        canonical(safe)  # Reject float overflow too; never persist non-finite JSON.
    except (ValueError, UnicodeError):
        safe = None
    return dict(wire_sha256=hashlib.sha256(raw).hexdigest(), wire_bytes=len(raw), safe_response=safe)


class QwenAttemptError(RuntimeError):
    def __init__(self, kind, *, uncertain=False, evidence=None, http_status=None, http_seconds=None):
        super().__init__(kind)
        self.kind, self.uncertain = kind, uncertain
        self.evidence = evidence
        self.http_status, self.http_seconds = http_status, http_seconds


@dataclass(frozen=True)
class QwenReply(Reply):
    modeled_latency_seconds: float | None = None
    usage_origin: str = 'http_fixture_not_server_measurement'
    requested_model: str = 'lab-qwen38'
    request_id: str | None = None
    response_id: str | None = None
    http_seconds: float = 0.0
    evidence: dict | None = None
    content_redacted: bool = False


def generation_options(timeout_seconds):
    return GenerationConfig(temperature=0.0, max_tokens=1024, reasoning_mode='off',
                            timeout_seconds=timeout_seconds)


def http_body(request):
    """Same UTF-8 serializer as B0 completion(), without authentication headers."""
    payload = request_payload(MODELS['qwen'], request['payload']['messages'], generation_options(180))
    return json.dumps(payload, ensure_ascii=False, allow_nan=False)


def validate_request(request, timeout_seconds):
    """One-node contract; no schema/seed options sent to the proxy."""
    options = generation_options(timeout_seconds)
    body, payload = request['body'], request['payload']
    if (set(request) != {'body', 'payload'} or body['node']['identity'] != 'segments'
            or body['node']['kind'] != 'segments' or type(body['version']) is not int or body['version'] != 1
            or body['schema'] != output_schema('segments')
            or canonical(payload) != canonical(request_payload(MODELS['qwen'], payload['messages'], options))):
        raise ValueError('unsupported_qwen_request')
    rendered = payload['messages']
    if len(rendered) != 1 or not rendered[0]['content'].endswith(canonical(body)):
        raise ValueError('structured_prompt_mismatch')


def validate_reply(request, reply):
    body = request['body']
    if reply.content_redacted:
        raise ValueError('credential_reflection_output_rejected')
    if reply.model != request['payload']['model']:
        raise ValueError('returned_model_mismatch')
    if reply.finish_reason != 'stop':
        raise ValueError('incomplete_response')
    if reply.usage_origin != 'http_fixture_not_server_measurement':
        raise ValueError('usage_origin_mismatch')
    for value in (reply.prompt_tokens, reply.completion_tokens, reply.reasoning_tokens):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError('invalid_usage')
    if reply.completion_tokens is not None and reply.completion_tokens > request['payload']['max_tokens']:
        raise ValueError('reported_output_exceeds_reservation')
    value = strict_json(reply.content)
    validate_output(Node(**body['node']), value, body['version'],
                    {k: v['value'] for k, v in body['inputs'].items()})
    return value


class QwenTransport:
    """CompletionTransport.send(request, timeout_seconds) -> QwenReply.

    Structurally compatible with the v0.4 Protocol, deliberately rejected by its
    mock-only runner. No default transport and no credential parameter exist.
    """
    def __init__(self, http):
        if type(http) is not OfflineHTTP:
            raise ValueError('live_transport_disabled')
        self.http = http
        self.consumed = False

    def send(self, request: dict, timeout_seconds: float) -> QwenReply:
        if type(self.http) is not OfflineHTTP:
            raise ValueError('live_transport_disabled')
        validate_request(request, timeout_seconds)
        if self.consumed:
            raise QwenAttemptError('attempt_consumed')
        self.consumed = True
        started = time.perf_counter()
        try:
            result = completion(MODELS['qwen'], SYNTHETIC_CREDENTIAL,
                                messages=request['payload']['messages'],
                                options=generation_options(timeout_seconds), transport=self.http)
        except (APIRequestError, KeyboardInterrupt, SystemExit) as error:
            kind = error.kind if isinstance(error, APIRequestError) else 'interrupted'
            # The B0 client suppresses transport exception text and HTTP bodies.
            raise QwenAttemptError(kind, uncertain=kind in ('timeout', 'transport', 'interrupted'),
                                   evidence=safe_evidence(self.http.observed),
                                   http_status=getattr(error, 'http_status', None),
                                   http_seconds=time.perf_counter() - started) from None
        evidence = safe_evidence(self.http.observed)
        try:
            wire = strict_json(self.http.observed.decode('utf-8'))
            # B0's legacy requested-model fallback must NOT certify a missing ID.
            if not isinstance(wire.get('model'), str) or not wire['model']:
                raise ValueError
            if len(wire['choices']) != 1:
                raise ValueError
            details = (wire.get('usage') or {}).get('completion_tokens_details')
            if details is not None and type(details) is not dict:
                raise ValueError
            reasoning = details.get('reasoning_tokens') if details is not None else None
            if reasoning is not None and (type(reasoning) is not int or reasoning < 0):
                raise ValueError
            response_id, request_id = wire.get('id'), self.http.request_id
            if any(v is not None and (type(v) is not str or not v) for v in (response_id, request_id)):
                raise ValueError
        except (ValueError, UnicodeError, AttributeError):
            raise QwenAttemptError('invalid_response_metadata', evidence=evidence,
                                   http_seconds=result.elapsed_seconds) from None
        return QwenReply(content=result.content, finish_reason=result.finish_reason, model=result.model,
                         prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens,
                         reasoning_tokens=reasoning, http_seconds=result.elapsed_seconds,
                         response_id=redact_text(response_id, SYNTHETIC_CREDENTIAL) if response_id else None,
                         request_id=redact_text(request_id, SYNTHETIC_CREDENTIAL) if request_id else None,
                         evidence=evidence,
                         content_redacted=result.content != wire['choices'][0]['message'].get('content', ''))
