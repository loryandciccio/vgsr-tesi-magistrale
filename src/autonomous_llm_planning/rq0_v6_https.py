"""Dormant Qwen HTTPS component: no CLI, protocol dispatcher or live entry point.

send() always refuses execution. The private _send_claimed integration primitive
is qualified with mocked HTTPS connections only. A future reviewed runner must
separately enforce authorization, verified context limits and a frozen protocol.
The historical B0 client and RQ0 v0.5 PREPARE remain unchanged.
"""
from dataclasses import asdict, dataclass, replace
import hashlib
import http.client
import io
import math
import os
from pathlib import Path
import socket
import ssl
import threading
import time
import urllib.error
from urllib.parse import urlsplit

from .client import APIRequestError, completion, redact_text, redact_value
from .config import MODELS
from .instrumented_planning import canonical, checksum
from .ledger import LedgerError, RowClaim
from .rq0_v4_contracts import Node, restore_registry, strict_json, validate_output
from .rq0_v5_prepare import (check_prepared, make_artifact, specification_artifact)
from .rq0_v5_qwen import (ENDPOINT, QwenReply, generation_options, http_body, validate_request)


@dataclass(frozen=True)
class HTTPSSettings:
    connect_timeout_seconds: float = 15.0
    read_timeout_seconds: float = 30.0
    max_response_bytes: int = 1048576

    def __post_init__(self):
        for value in (self.connect_timeout_seconds, self.read_timeout_seconds):
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError('invalid_https_timeout')
        if type(self.max_response_bytes) is not int or self.max_response_bytes <= 0:
            raise ValueError('invalid_response_size_limit')


class HTTPSAttemptError(RuntimeError):
    """Safe error taxonomy; exception/body/header text is never propagated."""
    def __init__(self, kind, *, uncertain=False, evidence=None, http_status=None,
                 http_seconds=None, request_id=None):
        super().__init__(kind)
        self.kind, self.uncertain, self.evidence = kind, uncertain, evidence
        self.http_status, self.http_seconds, self.request_id = http_status, http_seconds, request_id


def _safe_evidence(raw, credential):
    try:
        safe = redact_value(strict_json(raw.decode('utf-8')), credential)
        canonical(safe)
    except (ValueError, UnicodeError):
        safe = None
    return dict(wire_sha256=hashlib.sha256(raw).hexdigest(), wire_bytes=len(raw), safe_response=safe)


def _safe_id(value, credential):
    if value is None:
        return None
    if type(value) is not str or not value or len(value) > 256 or any(ord(c) < 32 or ord(c) > 126 for c in value):
        raise ValueError('invalid_request_identifier')
    return redact_text(value, credential)


class _HTTPSExchange:
    """One direct HTTPSConnection; no proxies, redirects, auth negotiation or retry.

    Socket timeout bounds connect/TLS and each I/O; the watchdog interrupts an
    established socket at the overall deadline. Platform DNS resolution is not
    cancellable here and may outlive the requested deadline (no POST follows).
    """
    def __init__(self, settings):
        self.settings = settings
        self.observed = b''
        self.status = self.request_id = self.failure_kind = None
        self.elapsed_seconds = None
        self.deadline_expired = threading.Event()
        self.consumed = False

    def __call__(self, request, *, timeout):
        if self.consumed:
            raise ValueError('https_attempt_consumed')
        self.consumed = True
        if (request.full_url != ENDPOINT or request.get_method() != 'POST'
                or type(request.data) is not bytes):
            raise ValueError('unsupported_https_request')
        endpoint = urlsplit(ENDPOINT)
        if endpoint.scheme != 'https' or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
            raise ValueError('invalid_fixed_endpoint')
        started = time.monotonic()
        deadline = started + timeout
        connection = response = watchdog = active_socket = None

        def remaining(cap):
            left = deadline - time.monotonic()
            if left <= 0 or self.deadline_expired.is_set():
                self.failure_kind = 'deadline'
                raise TimeoutError
            return min(left, cap)

        def cancel_socket():
            self.deadline_expired.set()
            try:
                active_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        try:
            # TLS client defaults + system trust, without create_default_context's
            # SSLKEYLOGFILE environment hook (TLS session secrets must not be logged).
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs(ssl.Purpose.SERVER_AUTH)
            if (context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname
                    or context.keylog_filename is not None):
                self.failure_kind = 'tls_configuration'
                raise ValueError('tls_validation_required')
            connection = http.client.HTTPSConnection(endpoint.hostname, endpoint.port or 443, context=context,
                                                    timeout=remaining(self.settings.connect_timeout_seconds))
            connection.set_debuglevel(0)
            self.failure_kind = 'connect'
            connection.connect()
            active_socket = connection.sock
            # Explicit connect, followed by exactly one request; no auto-reconnect.
            connection.auto_open = 0
            active_socket.settimeout(remaining(self.settings.read_timeout_seconds))
            watchdog = threading.Timer(remaining(timeout), cancel_socket)
            watchdog.daemon = True
            watchdog.start()
            self.failure_kind = 'write'
            connection.request('POST', endpoint.path, body=request.data,
                               headers=dict(request.header_items()))
            active_socket.settimeout(remaining(self.settings.read_timeout_seconds))
            self.failure_kind = 'read_headers'
            response = connection.getresponse()
            self.status = response.status
            # Only selected identifiers are observed; Location/other headers stay private.
            self.request_id = response.getheader('x-request-id') or response.getheader('request-id')
            if self.status != 200:
                self.failure_kind = 'redirect' if 300 <= self.status < 400 else 'http'
                raise urllib.error.HTTPError(ENDPOINT, self.status, 'HTTP response rejected', {}, None)
            expected = response.length
            self.failure_kind = 'read_body'
            while True:
                active_socket.settimeout(remaining(self.settings.read_timeout_seconds))
                try:
                    chunk = response.read1(min(65536, self.settings.max_response_bytes + 1 - len(self.observed)))
                except http.client.IncompleteRead as error:
                    self.observed += error.partial[:self.settings.max_response_bytes + 1 - len(self.observed)]
                    raise
                if not chunk:
                    break
                self.observed += chunk
                if len(self.observed) > self.settings.max_response_bytes:
                    self.failure_kind = 'response_too_large'
                    raise ValueError('response_too_large')
            if expected is not None and len(self.observed) != expected:
                raise http.client.IncompleteRead(b'')
            remaining(timeout)
            self.failure_kind = None
            return io.BytesIO(self.observed)
        except ssl.SSLError:
            self.failure_kind = 'tls'
            raise
        finally:
            self.elapsed_seconds = time.monotonic() - started
            if watchdog is not None:
                watchdog.cancel()
            if response is not None:
                response.close()
            if connection is not None:
                connection.close()


@dataclass(frozen=True)
class HTTPSReply(QwenReply):
    usage_origin: str = 'http_response_reported'
    http_status: int = 200
    response_complete: bool = True


def validate_https_reply(request, reply):
    if reply.usage_origin != 'http_response_reported' or reply.http_status != 200 or not reply.response_complete:
        raise ValueError('invalid_https_response_origin_or_status')
    if reply.content_redacted:
        raise ValueError('credential_reflection_output_rejected')
    if reply.model != request['payload']['model']:
        raise ValueError('returned_model_mismatch')
    if reply.finish_reason != 'stop':
        raise ValueError('incomplete_response')
    if reply.completion_tokens is not None and reply.completion_tokens > request['payload']['max_tokens']:
        raise ValueError('reported_output_exceeds_reservation')
    body = request['body']
    value = strict_json(reply.content)
    validate_output(Node(**body['node']), value, body['version'],
                    {k: v['value'] for k, v in body['inputs'].items()})
    return value


def _environment_credential():
    """Same noninteractive environment mechanism as B0, called only after WAL."""
    return os.environ.get(MODELS['qwen'].api_key_env, '').strip()


def transport_hash():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


class DormantQwenHTTPS:
    """CompletionTransport facade; public send is permanently disabled in v0.6.

    No bool/flag/protocol/environment setting can turn send on. A future reviewed
    runner must explicitly integrate the private ledger-bound primitive below.
    """
    def __init__(self, *, settings=HTTPSSettings(), credential_provider=None):
        self.settings = settings
        self._credential_provider = _environment_credential if credential_provider is None else credential_provider
        self._consumed = False

    def send(self, request: dict, timeout_seconds: float) -> HTTPSReply:
        raise HTTPSAttemptError('live_execution_not_integrated')

    def _completion(self, request, timeout_seconds):
        """Private HTTPS wire integration; caller must hold a durable claim."""
        wire = _HTTPSExchange(self.settings)
        credential = None
        started = time.monotonic()
        try:
            credential = self._credential_provider()
            if type(credential) is not str or not credential.strip():
                raise HTTPSAttemptError('credential_unavailable')
            credential = credential.strip()
            if any(ord(c) < 33 or ord(c) > 126 for c in credential):
                raise HTTPSAttemptError('invalid_credential_format')
            remaining = timeout_seconds - (time.monotonic() - started)
            if remaining <= 0:
                raise HTTPSAttemptError('deadline_before_io')
            result = completion(MODELS['qwen'], credential, messages=request['payload']['messages'],
                                options=generation_options(remaining), transport=wire)
            # Enforce explicit returned model, one choice, strict JSON and nested usage.
            raw = strict_json(wire.observed.decode('utf-8'))
            if (type(raw) is not dict or type(raw.get('model')) is not str or not raw['model']
                    or len(raw['choices']) != 1 or raw['choices'][0]['message'].get('role') != 'assistant'):
                raise ValueError('invalid_response_metadata')
            details = (raw.get('usage') or {}).get('completion_tokens_details')
            if details is not None and type(details) is not dict:
                raise ValueError('invalid_reasoning_usage')
            reasoning = details.get('reasoning_tokens') if details is not None else None
            if reasoning is not None and (type(reasoning) is not int or reasoning < 0):
                raise ValueError('invalid_reasoning_usage')
            return HTTPSReply(content=result.content, model=result.model, finish_reason=result.finish_reason,
                              prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens,
                              reasoning_tokens=reasoning, requested_model=request['payload']['model'],
                              request_id=_safe_id(wire.request_id, credential), response_id=_safe_id(raw.get('id'), credential),
                              http_seconds=wire.elapsed_seconds, evidence=_safe_evidence(wire.observed, credential),
                              content_redacted=result.content != raw['choices'][0]['message'].get('content'))
        except BaseException as error:
            if isinstance(error, HTTPSAttemptError):
                kind, uncertain = error.kind, error.uncertain
            elif isinstance(error, APIRequestError):
                kind = wire.failure_kind if wire.failure_kind in ('redirect', 'response_too_large', 'tls_configuration', 'tls') else error.kind
                uncertain = error.kind in ('timeout', 'transport')
            elif isinstance(error, (KeyboardInterrupt, SystemExit)):
                kind, uncertain = 'interrupted', True
            else:
                kind, uncertain = 'invalid_response' if wire.status == 200 else 'credential_or_local_error', False
            if wire.deadline_expired.is_set():
                kind, uncertain = 'deadline', True
            # No original exception/body/header text or exception chaining escapes.
            raise HTTPSAttemptError(kind, uncertain=uncertain,
                                    evidence=_safe_evidence(wire.observed, credential or ''),
                                    http_status=wire.status or getattr(error, 'http_status', None),
                                    http_seconds=wire.elapsed_seconds,
                                    request_id=_safe_id(wire.request_id, credential or '') if wire.request_id is None or
                                    (type(wire.request_id) is str and 0 < len(wire.request_id) <= 256 and
                                     all(32 <= ord(c) <= 126 for c in wire.request_id)) else None) from None

    def _send_claimed(self, prepared, timeout_seconds, claim):
        """Low-level integration seam, NOT an authorization or execution API.

        Only a new future runner may use this after its separate authorization
        gate. Offline tests provide a real Ledger claim and mocked HTTPSConnection.
        Existing protocol runners never import this module or invoke this method.
        """
        if type(claim) is not RowClaim:
            raise LedgerError('durable_claim_required')
        check_prepared(prepared)
        validate_request(prepared['request'], timeout_seconds)
        latest, _ = claim.ledger.inspect(claim.row_index)
        if (not latest or latest['state'] != 'sending' or latest['experiment_id'] != claim.experiment_id
                or latest.get('phase') != 'rq0-v0.6-https-qualification'
                or latest.get('mode') != 'offline_qualification'
                or latest.get('request_sha256') != checksum(prepared['request'])
                or checksum(latest.get('request')) != checksum(prepared['request'])
                or latest.get('config_sha256') != prepared['config_sha256']
                or checksum(latest.get('config')) != prepared['config_sha256']
                or latest.get('http_body_utf8') != http_body(prepared['request'])
                or latest.get('transport_sha256') != transport_hash()
                or latest.get('transport_settings') != asdict(self.settings)
                or latest.get('identity') != 'segments' or type(latest.get('version')) is not int or latest['version'] != 1
                or type(latest.get('attempts')) is not int or latest['attempts'] != 1 or latest.get('output_reserved') != 1024
                or type(latest.get('deadline_unix')) not in (int, float) or not math.isfinite(latest['deadline_unix'])
                or timeout_seconds != prepared['config']['budget']['timeout_seconds']):
            raise LedgerError('sending_receipt_mismatch')
        if self._consumed:
            raise LedgerError('transport_attempt_consumed')
        self._consumed = True
        request = strict_json(canonical(prepared['request']))
        response = None
        started = time.monotonic()
        try:
            if latest['deadline_unix'] - time.time() < timeout_seconds:
                raise HTTPSAttemptError('deadline_before_io')
            reply = self._completion(request, timeout_seconds)
            response = asdict(reply)
            check_prepared(prepared)
            value = validate_https_reply(request, reply)
            if time.time() > latest['deadline_unix'] or time.monotonic() - started > timeout_seconds:
                raise HTTPSAttemptError('deadline', uncertain=True)
            initial = specification_artifact(prepared)
            artifact = _artifact(prepared, initial, value, response, self.settings)
            claim.transition('completed', status='success', response=response, response_sha256=checksum(response),
                             artifact=asdict(artifact), artifact_sha256=checksum(asdict(artifact)),
                             actual_server_usage=None, qualification_usage=_usage(response),
                             measured_http_seconds=reply.http_seconds, measured_node_seconds=time.monotonic()-started)
            return reply
        except BaseException as error:
            uncertain = error.uncertain if isinstance(error, HTTPSAttemptError) else not isinstance(error, ValueError)
            # If persistence itself fails, leave the authoritative WAL untouched.
            current, _ = claim.ledger.inspect(claim.row_index)
            if current['state'] == 'sending':
                claim.transition('uncertain' if uncertain else 'completed', status='error', response=response,
                                 error_kind=error.kind if isinstance(error, HTTPSAttemptError) else 'invalid_output',
                                 evidence=getattr(error, 'evidence', None), http_status=getattr(error, 'http_status', None),
                                 request_id=getattr(error, 'request_id', None), actual_server_usage=None,
                                 qualification_usage=_usage(response),
                                 measured_http_seconds=response['http_seconds'] if response else getattr(error, 'http_seconds', None),
                                 measured_node_seconds=time.monotonic()-started)
            if isinstance(error, HTTPSAttemptError):
                raise
            raise HTTPSAttemptError('invalid_output' if isinstance(error, ValueError) else 'interrupted_or_persistence_error',
                                    uncertain=uncertain) from None


def _usage(response):
    return {k: response[k] for k in ('prompt_tokens', 'completion_tokens', 'reasoning_tokens')} if response else None


def _artifact(prepared, initial, value, response, settings):
    artifact = make_artifact(prepared, initial, value, response)
    provenance = replace(artifact.provenance,
                         sources=(*artifact.provenance.sources, ('transport_code', transport_hash()),
                                  ('transport_settings', checksum(asdict(settings)))),
                         note='Supplied-input provenance; offline HTTPS qualification, not a laboratory inference')
    return replace(artifact, producer='rq0-v0.6:offline-https-qualification', provenance=provenance)


def read_completed(ledger, row, prepared, *, settings=HTTPSSettings()):
    """Read-only verified replay; never falls back to dispatch or credentials."""
    check_prepared(prepared)
    latest, _ = ledger.inspect(row)
    if not latest or latest['state'] != 'completed' or latest.get('status') != 'success':
        raise LedgerError('attempt_not_replayable')
    if (latest['request'] != prepared['request'] or latest['request_sha256'] != checksum(prepared['request'])
            or latest['config_sha256'] != prepared['config_sha256'] or latest['transport_sha256'] != transport_hash()
            or latest['config'] != prepared['config'] or latest['transport_settings'] != asdict(settings)
            or latest['http_body_utf8'] != http_body(prepared['request'])
            or latest['response_sha256'] != checksum(latest['response'])
            or latest['artifact_sha256'] != checksum(latest['artifact'])):
        raise LedgerError('completed_attempt_integrity')
    reply = HTTPSReply(**latest['response'])
    value = validate_https_reply(prepared['request'], reply)
    initial = specification_artifact(prepared)
    expected = _artifact(prepared, initial, value, latest['response'], settings)
    registry = restore_registry([asdict(initial), latest['artifact']])
    if registry.current()['segments'] != expected:
        raise LedgerError('completed_artifact_integrity')
    return reply, registry
