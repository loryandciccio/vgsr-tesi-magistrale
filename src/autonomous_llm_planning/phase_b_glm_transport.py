"""One GLM Fast attempt using unchanged B0 serialization and v0.6 HTTPS/TLS.

No entry point, retries, redirects or credential lookup outside exchange().
Unknown server usage is admissible evidence, never replaced by an estimate.
"""
from dataclasses import asdict
import os
import time

from .client import APIRequestError, completion
from .config import GenerationConfig, MODELS
from .rq0_v6_https import HTTPSAttemptError, HTTPSSettings, _HTTPSExchange, _safe_id
from .rq0_v9_live import _evidence

SETTINGS = HTTPSSettings(connect_timeout_seconds=60, read_timeout_seconds=180)
REQUEST_SECONDS = 240


def options(output, seconds=REQUEST_SECONDS):
    return GenerationConfig(temperature=0, max_tokens=output, reasoning_mode='default', timeout_seconds=seconds)


def _glm_credential():
    return os.environ.get(MODELS['glm'].api_key_env, '')


def exchange(request, seconds, credential_provider=None):
    if request['payload']['model'] != MODELS['glm'].model_id:
        raise HTTPSAttemptError('unexpected_request_model')
    wire = _HTTPSExchange(SETTINGS)
    credential = ''
    started = time.monotonic()
    try:
        credential = (credential_provider or _glm_credential)()
        if (type(credential) is not str or not credential.strip()
                or any(ord(c) < 33 or ord(c) > 126 for c in credential.strip())):
            credential = ''
            raise HTTPSAttemptError('credential_unavailable_or_invalid')
        credential = credential.strip()
        remaining = seconds - (time.monotonic() - started)
        if remaining <= 0:
            raise HTTPSAttemptError('deadline_before_io')
        result = completion(MODELS['glm'], credential, messages=request['payload']['messages'],
                            options=options(request['payload']['max_tokens'], remaining), transport=wire)
        evidence = _evidence(wire, credential)
        raw = evidence['safe_response']
        if (not isinstance(raw, dict) or raw.get('model') != MODELS['glm'].model_id or evidence['redacted']
                or len(raw['choices']) != 1 or raw['choices'][0]['message'].get('role') != 'assistant'):
            raise ValueError('response_metadata')
        usage = raw.get('usage')
        if usage is not None and type(usage) is not dict:
            raise ValueError('usage')
        details = (usage or {}).get('completion_tokens_details')
        if details is not None and type(details) is not dict:
            raise ValueError('reasoning_usage')
        reasoning = (details or {}).get('reasoning_tokens')
        if reasoning is not None and (type(reasoning) is not int or reasoning < 0):
            raise ValueError('reasoning_usage')
        return dict(content=result.content, model=result.model, finish_reason=result.finish_reason,
                    http_request_attempted=True, reported_usage=usage, input_tokens=result.prompt_tokens, output_tokens=result.completion_tokens,
                    reasoning_tokens=reasoning, has_reasoning_content=result.has_reasoning_content,
                    http_seconds=wire.elapsed_seconds, http_status=wire.status,
                    request_id=_safe_id(wire.request_id, credential), response_id=_safe_id(raw.get('id'), credential),
                    evidence=evidence)
    except BaseException as error:
        if isinstance(error, HTTPSAttemptError):
            kind, uncertain = error.kind, error.uncertain
        elif isinstance(error, APIRequestError):
            kind = wire.failure_kind if wire.failure_kind in ('tls', 'tls_configuration', 'redirect', 'response_too_large') else error.kind
            uncertain = error.kind in ('transport', 'timeout')
        elif isinstance(error, (KeyboardInterrupt, SystemExit)):
            kind, uncertain = 'interrupted', True
        else:
            kind, uncertain = 'invalid_response', wire.status != 200
        if wire.deadline_expired.is_set():
            kind, uncertain = 'deadline', True
        evidence = _evidence(wire, credential)
        evidence['transport_phase'] = wire.failure_kind
        evidence['http_request_attempted'] = (True if wire.status is not None or wire.failure_kind in ('write','read_headers','read_body','http','redirect','response_too_large')
                                               else False if not wire.consumed or wire.failure_kind == 'connect' else None)
        raise HTTPSAttemptError(kind, uncertain=uncertain, evidence=evidence,
                                http_status=wire.status, http_seconds=wire.elapsed_seconds) from None


def settings():
    return dict(https=asdict(SETTINGS), request_seconds=REQUEST_SECONDS, retry=False,
                redirect=False, concurrency=1, continuation=False)
