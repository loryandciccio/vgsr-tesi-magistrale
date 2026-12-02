"""Qwen as the model of the generalized pipeline (onboarding, extraction, planning, repair).

``QwenModel.complete(task, payload)`` is the interface every ``gplan`` component
uses: the payload is rendered by ``gplan.model.render`` (the same messages for every
benchmark), sent once through ``QwenTransport``, and parsed as one JSON object.

It is bound to a protocol: construction fails unless the sha256 of the protocol file
equals the hash given at launch (the authorization is the person's, passed
explicitly; nothing is read from the protocol to enable itself). Failures:

* transport halted (uncertain POST) or call cap reached -> exception, the run stops;
* a certain failure (HTTP error, invalid response) or a truncated / unparsable
  answer -> ``{}`` (every cell empty) recorded in ``errors``, as for any bad answer.
"""
import hashlib
import json
import os
from pathlib import Path

from gplan.model import RunStop, parse_json_answer, render

from .https import AttemptError
from .transport import QwenTransport

# Output reservation per task (tokens). Onboarding writes whole specs and rule sets.
# Doubled on 25/11/2026 for headroom: on Trip v1.3 (4,947 calls) every reply ended with
# finish_reason 'stop' and the longest used 128 output tokens.
CAPS = dict(extract=4096, decide=2048, replan=8192, direct=8192, edges=2048, induce_spec=8192,
            onboard_fields=1024, onboard_spec=8192, onboard_spec_edit=4096, onboard_extract=8192, onboard_read=4096, onboard_export=2048)


class AuthorizationError(RunStop):
    pass


def protocol_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def protocol_hashes(path):
    """Hashes that name exactly this protocol file: its bytes, and for a frozen gplan
    protocol its canonical sha256 (``gplan.preregistration``), the hash a live
    authorization names. The canonical one counts only if the file carries it itself."""
    raw = Path(path).read_bytes()      # one reading: both hashes name the same bytes (A5-LD-03)
    hashes = {hashlib.sha256(raw).hexdigest()}
    try:
        from gplan.preregistration import canonical_sha256
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError):
        return hashes
    if isinstance(data, dict) and data.get('status') == 'frozen' and data.get('sha256') == canonical_sha256(data):
        hashes.add(data['sha256'])
    return hashes


class QwenModel:
    def __init__(self, transport, *, protocol_path, authorized_sha256, caps=None):
        if not authorized_sha256 or authorized_sha256 not in protocol_hashes(protocol_path):
            raise AuthorizationError('protocol hash does not match the authorized one: no call is made')
        self.transport, self.caps = transport, dict(CAPS, **(caps or {}))
        self.authorized_sha256 = authorized_sha256
        self.errors, self.usage = [], dict(calls=0, input_tokens=0, output_tokens=0, truncated=0)

    def attested_identity(self):
        """What this adapter really sends: model id, family, concurrency and the hash it was opened for.

        ``gplan.experiment.run_preregistered`` compares it with the live authorization
        before any call (A5 final audit F-04).
        """
        settings = self.transport.settings()
        return dict(model=settings['model'], model_family='qwen', max_concurrency=settings['concurrency'],
                    protocol_sha256=self.authorized_sha256, transport=settings['version'])

    def complete(self, task, payload):
        if task not in self.caps:
            raise ValueError(f'no output cap for task {task!r}')
        try:
            reply = self.transport.exchange(render(task, payload), self.caps[task])
        except AttemptError as error:          # certain failure: no answer for this call
            self.errors.append(dict(task=task, error=f'transport:{error.kind}'))
            return {}
        self.usage['calls'] += 1
        self.usage['input_tokens'] += reply['input_tokens'] or 0
        self.usage['output_tokens'] += reply['output_tokens'] or 0
        if reply['finish_reason'] != 'stop':
            self.usage['truncated'] += 1
            self.errors.append(dict(task=task, error=f'finish_reason:{reply["finish_reason"]}'))
            return {}
        try:
            return parse_json_answer(reply['content'])
        except (ValueError, json.JSONDecodeError) as exc:
            self.errors.append(dict(task=task, error=str(exc)[:200]))
            return {}


def from_environment():
    """Factory for ``lobo.test_once --model-factory live.backend:from_environment``.

    Reads GPLAN_PROTOCOL, GPLAN_AUTHORIZED_SHA256, GPLAN_AUDIT_DIR and GPLAN_MAX_CALLS;
    the credential comes from AILAB_QWEN_API_KEY, set by ``live/with_keychain.py``.
    """
    env = os.environ
    missing = [k for k in ('GPLAN_PROTOCOL', 'GPLAN_AUTHORIZED_SHA256', 'GPLAN_AUDIT_DIR', 'GPLAN_MAX_CALLS')
               if not env.get(k)]
    if missing:
        raise AuthorizationError(f'missing {missing}: no call is made')
    transport = QwenTransport(env['GPLAN_AUDIT_DIR'], binding=env['GPLAN_AUTHORIZED_SHA256'],
                              max_calls=int(env['GPLAN_MAX_CALLS'])).open()
    return QwenModel(transport, protocol_path=env['GPLAN_PROTOCOL'], authorized_sha256=env['GPLAN_AUTHORIZED_SHA256'])
