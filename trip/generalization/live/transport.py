"""Qwen transport for the generalized pipeline: durable attempts, pre-send retries, stop on doubt.

Standalone clone of the policy of the thesis campaign transport v3, rewritten for
``generalization/`` (no import from ``src/`` or ``scripts/``):

* model ``lab-qwen38``, temperature 0, thinking off (``enable_thinking: false``);
* concurrency 1, enforced by an exclusive lock on the audit directory;
* every logical call gets its own directory; before any credential read or I/O an
  ``attempt-N-sending.json`` record is written and fsynced (write-ahead);
* a new attempt is allowed only after an attested connect failure before any
  HTTP send (no status, ``http_request_attempted`` false, not TLS) or an HTTP 429,
  502 or 503 (refused before generation), with growing pauses; when that patience
  runs out the run halts (``POLICY`` v2, 25/11/2026);
* any uncertain failure (the POST may have been sent) is preserved and **halts**
  the transport: no later call is dispatched, nothing is repeated automatically;
* a hard call cap is checked before the directory is created;
* the credential is read from the environment only inside an attempt, is never
  written, and a response that contains it is rejected.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import time

from gplan.model import RunStop

from .https import AttemptError, Exchange, redact

MODEL_ID = 'lab-qwen38'
CREDENTIAL_ENV = 'AILAB_QWEN_API_KEY'
# v2 (25/11/2026): more patience when the lab is unreachable or busy, same rule on doubt.
# A connect failure before any send is retried up to 9 times (5 s doubling, at most 300 s:
# about 20 minutes); 429 and 502/503 (the server or its gateway refused the request: nothing
# was generated) up to 10 times (20 s per attempt number, at most 120 s: about 15 minutes).
# When that patience runs out the transport halts the run instead of returning an empty
# answer, so an outage never turns into silent failed decisions. A possibly sent POST
# (timeout, dropped connection, any other doubt) still halts at once and is never repeated.
POLICY = dict(version='gplan-qwen-transport-v2', cloned_from='campaign-transport-v3 policy',
              connect_seconds=120, read_seconds=480, attempt_seconds=600, max_attempts=10,
              retry_delay_seconds=5, retry_delay_max_seconds=300, rate_limit_retries=10,
              rate_limit_delay_seconds=20, rate_limit_delay_max_seconds=120,
              unavailable_statuses=(429, 502, 503), concurrency=1, temperature=0, thinking='off',
              retry_only=('connect failure with http_request_attempted=false and no HTTP status; '
                          'HTTP 429, 502 or 503 (refused before generation)'),
              exhausted='halt the run (model unreachable), never an empty answer',
              uncertain='preserve and halt; never automatically repeat a possibly sent POST')


def retry_delay(number, unavailable):
    """Pause before attempt ``number + 1``, in seconds."""
    if unavailable:
        return min(POLICY['rate_limit_delay_seconds'] * number, POLICY['rate_limit_delay_max_seconds'])
    return min(POLICY['retry_delay_seconds'] * 2 ** (number - 1), POLICY['retry_delay_max_seconds'])


def reviewed_exchange():
    """The reviewed HTTPS exchange to the lab endpoint. ``gplan.experiment`` admits a live
    transport only if it uses exactly this factory (an injected one is a test stand-in)."""
    return Exchange(connect_seconds=POLICY['connect_seconds'], read_seconds=POLICY['read_seconds'])


class TransportHalted(RunStop):
    pass


class BudgetExceeded(RunStop):
    pass


def sha256(value):
    data = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(data).hexdigest()


def write_once(path, value):
    """Exclusive create + fsync: a record is never overwritten."""
    with open(path, 'x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())


def payload(messages, max_tokens):
    if type(max_tokens) is not int or max_tokens < 1:
        raise ValueError('max_tokens')
    for m in messages:
        if set(m) != {'role', 'content'} or m['role'] not in ('system', 'user', 'assistant') \
                or not isinstance(m['content'], str) or not m['content'].strip():
            raise ValueError('invalid_message')
    return dict(model=MODEL_ID, messages=list(messages), temperature=0, max_tokens=max_tokens,
                chat_template_kwargs=dict(enable_thinking=False))


def _parse(raw, credential):
    """Strict checks on the server reply; returns the redacted JSON and extracted fields."""
    text = raw.decode('utf-8')
    reply = json.loads(text, parse_constant=lambda c: (_ for _ in ()).throw(ValueError('non_finite')))
    if redact(text, credential) != text:
        raise ValueError('credential_reflected_in_response')
    if not isinstance(reply, dict) or reply.get('model') != MODEL_ID:
        raise ValueError('returned_model_mismatch')
    choices = reply.get('choices')
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError('choices')
    message = choices[0].get('message') or {}
    if message.get('role', 'assistant') != 'assistant' or not isinstance(message.get('content') or '', str):
        raise ValueError('message')
    usage = reply.get('usage') or {}
    if not isinstance(usage, dict):
        raise ValueError('usage')
    for k in ('prompt_tokens', 'completion_tokens'):
        if usage.get(k) is not None and (type(usage[k]) is not int or usage[k] < 0):
            raise ValueError('usage')
    details = usage.get('completion_tokens_details') or {}
    reasoning = details.get('reasoning_tokens') if isinstance(details, dict) else None
    return reply, dict(content=message.get('content') or '', finish_reason=choices[0].get('finish_reason'),
                       input_tokens=usage.get('prompt_tokens'), output_tokens=usage.get('completion_tokens'),
                       reasoning_tokens=reasoning, has_reasoning_content=bool(message.get('reasoning_content')),
                       response_id=reply.get('id') if isinstance(reply.get('id'), str) else None)


class QwenTransport:
    def __init__(self, root, *, binding, max_calls, exchange_factory=None, sleep=time.sleep,
                 environ=os.environ, clock=time.monotonic):
        self.root, self.binding, self.max_calls = Path(root), binding, max_calls
        self.exchange_factory = exchange_factory or reviewed_exchange
        self.sleep, self.environ, self.clock = sleep, environ, clock
        self.calls, self.halted, self._lock = 0, None, None

    # ---------------------------------------------------------------- lifecycle
    def open(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = open(self.root/'.lock', 'w')
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._lock.close()
            self._lock = None
            raise TransportHalted('another process uses this audit directory (concurrency 1)') from None
        self.calls = len([p for p in self.root.iterdir() if p.is_dir()])
        uncertain = list(self.root.glob('*/attempt-*-failure.json'))
        if any(json.loads(p.read_text())['uncertain'] for p in uncertain):
            self.halted = 'uncertain attempt in this audit directory'
        return self

    def close(self):
        if self._lock:
            self._lock.close()
            self._lock = None

    def settings(self):
        return dict(POLICY, model=MODEL_ID, max_calls=self.max_calls, binding=self.binding)

    # ---------------------------------------------------------------- one call
    def exchange(self, messages, max_tokens):
        if self._lock is None:
            raise TransportHalted('transport not opened')
        if self.halted:
            raise TransportHalted(self.halted)
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f'call cap {self.max_calls} reached')
        body = payload(messages, max_tokens)
        wire_body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.calls += 1
        directory = self.root/f'{self.calls:06}'
        directory.mkdir(exist_ok=False)
        write_once(directory/'request.json', dict(payload=body, payload_sha256=sha256(wire_body),
                                                  binding=self.binding, policy=POLICY['version']))
        failures = []
        for number in range(1, POLICY['max_attempts'] + POLICY['rate_limit_retries'] + 1):
            write_once(directory/f'attempt-{number}-sending.json',
                       dict(attempt=number, payload_sha256=sha256(wire_body), unix_time=time.time()))
            wire, credential, started = self.exchange_factory(), '', self.clock()
            try:
                credential = (self.environ.get(CREDENTIAL_ENV) or '').strip()
                if not credential or any(ord(c) < 33 or ord(c) > 126 for c in credential):
                    raise AttemptError('credential_unavailable_or_invalid', sent=False)
                raw = wire.post(wire_body, credential, POLICY['attempt_seconds'])
                try:
                    safe, fields = _parse(raw, credential)
                except (ValueError, UnicodeError, KeyError, TypeError, AttributeError) as exc:
                    raise AttemptError('invalid_response', http_status=200, sent=True,
                                       phase=str(exc)[:60] if isinstance(exc, ValueError) else 'parse') from None
                record = dict(fields, http_status=200, http_seconds=wire.seconds, wire_sha256=sha256(raw),
                              response=safe, attempt=number)
                write_once(directory/f'attempt-{number}-response.json', record)
                return dict(fields, attempts=number, failures=failures, audit=str(directory))
            except BaseException as error:
                if isinstance(error, AttemptError):
                    failure = error.record()
                else:  # interrupted or a local bug while a POST may be in flight
                    failure = dict(kind='interrupted' if isinstance(error, (KeyboardInterrupt, SystemExit))
                                   else 'local_error', uncertain=wire.sent() is not False, phase=wire.failure_kind,
                                   http_status=wire.status, http_request_attempted=wire.sent())
                failure['seconds'] = wire.seconds if wire.seconds is not None else self.clock() - started
                safe_retry = (failure['phase'] == 'connect' and failure['http_request_attempted'] is False
                              and failure['http_status'] is None and failure['kind'] not in ('tls', 'tls_configuration',
                                                                                             'interrupted'))
                rate_limited = failure['http_status'] == 429  # the server refused it: nothing was generated
                # the server or its gateway refused the request before any generation
                unavailable = failure['http_status'] in POLICY['unavailable_statuses']
                failure.update(attested_not_sent=safe_retry, rate_limited=rate_limited, unavailable=unavailable,
                               retry_scheduled=(safe_retry and number < POLICY['max_attempts']) or (
                                   unavailable and number <= POLICY['rate_limit_retries']))
                if failure['uncertain'] and not safe_retry:
                    self.halted = f'uncertain failure in {directory.name}: {failure["kind"]}'
                elif (safe_retry or unavailable) and not failure['retry_scheduled']:
                    # patience exhausted: stop the run rather than turn an outage into empty answers
                    self.halted = (f'model unreachable in {directory.name}: {failure["kind"]}'
                                   f'{"/" + str(failure["http_status"]) if failure["http_status"] else ""}'
                                   f' after {number} attempts')
                write_once(directory/f'attempt-{number}-failure.json', failure)
                failures.append(failure)
                if failure['retry_scheduled']:
                    self.sleep(retry_delay(number, unavailable))
                    continue
                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                    raise
                raise TransportHalted(self.halted) if self.halted else AttemptError(failure['kind']) from None
            finally:
                credential = ''
        raise AssertionError('unreachable')

    # ---------------------------------------------------------------- audit
    def audit_summary(self):
        sending = list(self.root.glob('*/attempt-*-sending.json'))
        responses = [json.loads(p.read_text()) for p in self.root.glob('*/attempt-*-response.json')]
        failures = [json.loads(p.read_text()) for p in self.root.glob('*/attempt-*-failure.json')]
        return dict(logical_calls=len([p for p in self.root.iterdir() if p.is_dir()]),
                    physical_attempts=len(sending), successful_responses=len(responses),
                    failed_attempts=len(failures), attested_not_sent=sum(f['attested_not_sent'] for f in failures),
                    uncertain=sum(f['uncertain'] and not f['attested_not_sent'] for f in failures),
                    attempts_without_outcome=len(sending) - len(responses) - len(failures),
                    input_tokens=sum(r['input_tokens'] or 0 for r in responses),
                    output_tokens=sum(r['output_tokens'] or 0 for r in responses),
                    halted=self.halted)
