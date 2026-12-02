"""One HTTPS POST to the lab chat endpoint: verified TLS, no proxy, no redirect, no retry.

Standalone clone, rewritten for ``generalization/``: it reproduces the behaviour of
the thesis transport (``src/.../rq0_v6_https.py`` and ``client.py``) without
importing it. Nothing here retries, logs or returns the credential:

* TLS: ``PROTOCOL_TLS_CLIENT`` + system trust, hostname check required, no
  SSLKEYLOGFILE hook;
* one explicit connection, one request, ``auto_open = 0``; any non-200 status is an
  error (3xx is classified as ``redirect`` and never followed);
* per-I/O socket timeouts plus a watchdog for the overall deadline;
* response size cap; the body is returned only as bytes to the caller.

``failure_kind`` records the last phase reached (``connect``, ``write``,
``read_headers``, ``read_body``, ...), so the caller can tell an attested pre-send
connect failure (safe to retry) from a possibly sent POST (never repeated).
"""
import http.client
import json
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

ENDPOINT = 'https://<servizio-modelli>/v1/chat/completions'
SENT_PHASES = ('write', 'read_headers', 'read_body', 'http', 'redirect', 'response_too_large')


class AttemptError(RuntimeError):
    """Safe error: a kind and flags only; no exception, header or body text."""

    def __init__(self, kind, *, uncertain=False, phase=None, http_status=None, seconds=None, sent=None):
        super().__init__(kind)
        self.kind, self.uncertain, self.phase = kind, uncertain, phase
        self.http_status, self.seconds, self.sent = http_status, seconds, sent

    def record(self):
        return dict(kind=self.kind, uncertain=self.uncertain, phase=self.phase, http_status=self.http_status,
                    seconds=self.seconds, http_request_attempted=self.sent)


def redact(text, credential):
    if credential:
        for secret in (credential, json.dumps(credential)[1:-1]):
            text = text.replace(secret, '[REDACTED]')
    return re.sub(r'(?i)Bearer\s+[^\s"\']+', 'Bearer [REDACTED]', text)


class Exchange:
    """Single use: ``post(body, credential, timeout)`` -> response bytes."""

    def __init__(self, *, connect_seconds, read_seconds, max_bytes=1048576, endpoint=ENDPOINT,
                 connection_factory=http.client.HTTPSConnection):
        self.connect_seconds, self.read_seconds, self.max_bytes = connect_seconds, read_seconds, max_bytes
        self.endpoint, self.connection_factory = endpoint, connection_factory
        self.status = self.failure_kind = self.seconds = None
        self.expired = threading.Event()
        self.used = False

    def sent(self):
        """True: the POST may have left; False: attested not sent; None: unknown."""
        if self.status is not None or self.failure_kind in SENT_PHASES:
            return True
        if not self.used or self.failure_kind in ('connect', 'tls_configuration', 'deadline_before_io'):
            return False
        return None

    def post(self, body, credential, timeout):
        if self.used:
            raise ValueError('exchange_already_used')
        self.used = True
        url = urlsplit(self.endpoint)
        if url.scheme != 'https' or url.username or url.password or url.query or url.fragment:
            raise ValueError('invalid_endpoint')
        if type(body) is not bytes:
            raise ValueError('body_must_be_bytes')
        started = time.monotonic()
        deadline = started + timeout
        connection = response = watchdog = sock = None
        observed = b''

        def left(cap):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self.expired.is_set():
                raise TimeoutError
            return min(remaining, cap)

        def cancel():
            self.expired.set()
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except (OSError, AttributeError):
                pass

        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs(ssl.Purpose.SERVER_AUTH)
            if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname or context.keylog_filename:
                self.failure_kind = 'tls_configuration'
                raise ValueError('tls_validation_required')
            self.failure_kind = 'connect'
            connection = self.connection_factory(url.hostname, url.port or 443, context=context,
                                                 timeout=left(self.connect_seconds))
            connection.set_debuglevel(0)
            connection.connect()
            sock = connection.sock
            connection.auto_open = 0
            sock.settimeout(left(self.read_seconds))
            watchdog = threading.Timer(left(timeout), cancel)
            watchdog.daemon = True
            watchdog.start()
            self.failure_kind = 'write'
            connection.request('POST', url.path, body=body,
                               headers={'Authorization': f'Bearer {credential}', 'Content-Type': 'application/json'})
            sock.settimeout(left(self.read_seconds))
            self.failure_kind = 'read_headers'
            response = connection.getresponse()
            self.status = response.status
            if self.status != 200:
                self.failure_kind = 'redirect' if 300 <= self.status < 400 else 'http'
                raise AttemptError(self.failure_kind, phase=self.failure_kind, http_status=self.status, sent=True)
            expected = response.length
            self.failure_kind = 'read_body'
            while True:
                sock.settimeout(left(self.read_seconds))
                chunk = response.read1(min(65536, self.max_bytes + 1 - len(observed)))
                if not chunk:
                    break
                observed += chunk
                if len(observed) > self.max_bytes:
                    self.failure_kind = 'response_too_large'
                    raise AttemptError('response_too_large', phase='response_too_large', http_status=200, sent=True)
            if expected is not None and len(observed) != expected:
                raise http.client.IncompleteRead(b'')
            left(timeout)
            self.failure_kind = None
            return observed
        except AttemptError:
            raise
        except ssl.SSLError:
            self.failure_kind = 'tls'
            raise AttemptError('tls', phase='tls', sent=self.sent()) from None
        except TimeoutError:
            kind = 'deadline' if self.expired.is_set() or time.monotonic() >= deadline else 'timeout'
            raise AttemptError(kind, uncertain=self.sent() is not False, phase=self.failure_kind,
                               http_status=self.status, sent=self.sent()) from None
        except (OSError, http.client.HTTPException, ValueError):
            kind = 'tls_configuration' if self.failure_kind == 'tls_configuration' else 'transport'
            raise AttemptError(kind, uncertain=self.sent() is not False, phase=self.failure_kind,
                               http_status=self.status, sent=self.sent()) from None
        finally:
            self.seconds = time.monotonic() - started
            if watchdog is not None:
                watchdog.cancel()
            if response is not None:
                response.close()
            if connection is not None:
                connection.close()
