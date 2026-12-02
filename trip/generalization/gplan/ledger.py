"""Replay ledger: record every model call once, replay it offline, fail closed.

Phase 5. A new format (``gplan-replay-ledger/2``), unrelated to the consumed
RQ0 v0.9.1 ledger, which must never be reused.

* ``RecordingModel`` wraps any model with ``complete(task, payload)`` and
  appends one entry per call: phase label, task, SHA-256 of the canonical
  rendered request, the parsed response (or the error type), and a hash
  chain (``prev_sha256`` -> ``entry_sha256``) that makes edits detectable.
* ``ReplayModel`` serves the recorded responses for the same phase, task and
  request hash, in order. A request that was not recorded (changed prompt,
  changed code path, extra call) raises ``ReplayMiss``; the Meter counts it
  as a failed/uncertain call, and nothing is invented.
* ``recording_factories`` / ``replay_factories`` give ``run_campaign`` one
  independent model per extraction, construction condition and repair arm,
  labelled by phase, so a campaign can be re-run offline call for call and
  every arm of a replay sees exactly the recorded S0 and its own repair calls.

No network code: a live recording wraps the reviewed transport under a frozen,
authorized protocol (see gplan/preregistration.py).
"""
import hashlib
import json
from collections import defaultdict, deque
from pathlib import Path

from .model import RunStop, canonical, render

FORMAT = 'gplan-replay-ledger/2'
GENESIS = '0' * 64  # kept for reference; the chain starts at the header hash


class LedgerError(ValueError):
    pass


class ReplayMiss(RunStop):
    """The replayed run asked for a call the ledger does not contain."""


class ReplayedError(RuntimeError):
    """The recorded call failed; replay reproduces the failure."""


def _sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def request_sha256(task, payload):
    return _sha(canonical(render(task, payload)))


def _header_sha(header):
    """The chain starts at the header: editing the header (protocol hash, mode) breaks it."""
    return _sha(json.dumps(header, sort_keys=True, ensure_ascii=False))


def _entry_sha(entry):
    body = {k: v for k, v in entry.items() if k != 'entry_sha256'}
    return _sha(json.dumps(body, sort_keys=True, ensure_ascii=False))


class Ledger:
    def __init__(self, header=None, entries=None):
        self.header = {'format': FORMAT, **(header or {})}
        if self.header['format'] != FORMAT:
            raise LedgerError('unsupported ledger format: ' + str(self.header['format']))
        self.entries = list(entries or [])

    # writing --------------------------------------------------------------
    def append(self, *, phase, task, request, response=None, error_type=None):
        prev = self.entries[-1]['entry_sha256'] if self.entries else _header_sha(self.header)
        entry = dict(seq=len(self.entries), phase=phase, task=task, request_sha256=request,
                     status='error' if error_type else 'completed',
                     response=None if error_type else json.loads(canonical(response)),
                     error_type=error_type, prev_sha256=prev)
        entry['entry_sha256'] = _entry_sha(entry)
        self.entries.append(entry)
        return entry

    @property
    def head(self):
        return self.entries[-1]['entry_sha256'] if self.entries else _header_sha(self.header)

    def verify(self):
        prev = _header_sha(self.header)
        for i, e in enumerate(self.entries):
            if e.get('seq') != i or e.get('prev_sha256') != prev or _entry_sha(e) != e.get('entry_sha256'):
                raise LedgerError(f'ledger chain broken at entry {i}')
            prev = e['entry_sha256']
        return True

    def save(self, path):
        self.verify()
        path = Path(path)
        with path.open('x', encoding='utf-8') as fh:  # never overwrite an existing ledger
            fh.write(json.dumps(dict(self.header, head=self.head, entries=len(self.entries)),
                                sort_keys=True, ensure_ascii=False) + '\n')
            for e in self.entries:
                fh.write(json.dumps(e, sort_keys=True, ensure_ascii=False) + '\n')
        return path

    @classmethod
    def load(cls, path):
        lines = Path(path).read_text(encoding='utf-8').splitlines()
        if not lines:
            raise LedgerError('empty ledger file')
        header = json.loads(lines[0])
        head, count = header.pop('head', None), header.pop('entries', None)
        ledger = cls(header, [json.loads(line) for line in lines[1:]])
        ledger.verify()
        if count != len(ledger.entries) or head != ledger.head:
            raise LedgerError('ledger header does not match its entries')
        return ledger


class RecordingModel:
    def __init__(self, model, ledger, phase):
        self.model, self.ledger, self.phase = model, ledger, phase

    def complete(self, task, payload):
        req = request_sha256(task, payload)
        try:
            answer = self.model.complete(task, payload)
        except Exception as exc:
            self.ledger.append(phase=self.phase, task=task, request=req, error_type=type(exc).__name__)
            raise
        self.ledger.append(phase=self.phase, task=task, request=req, response=answer)
        return json.loads(canonical(answer))


class ReplayModel:
    """``consumed``: optional shared set; every served entry adds its ``seq`` (exhaustive replay)."""

    def __init__(self, ledger, phase, consumed=None):
        ledger.verify()
        self.phase, self.consumed = phase, consumed
        self.queues = defaultdict(deque)
        for e in ledger.entries:
            if e['phase'] == phase:
                self.queues[(e['task'], e['request_sha256'])].append(e)

    def complete(self, task, payload):
        queue = self.queues.get((task, request_sha256(task, payload)))
        if not queue:
            raise ReplayMiss(f'{self.phase}: no recorded {task} call for this request')
        e = queue.popleft()
        if self.consumed is not None:
            if e['seq'] in self.consumed:
                raise ReplayMiss(f'{self.phase}: entry {e["seq"]} served twice')
            self.consumed.add(e['seq'])
        if e['status'] == 'error':
            raise ReplayedError(f'{self.phase}: recorded {task} call failed ({e["error_type"]})')
        return json.loads(canonical(e['response']))

    def unused(self):
        return sum(len(q) for q in self.queues.values())


def _phases(instance, condition=None, arm=None):
    base = f'instance:{instance.id}'
    if condition is None:
        return base + ':extraction'
    return base + f':construction:{condition}' if arm is None else base + f':repair:{condition}:{arm}'


def recording_factories(ledger, base_factory):
    """kwargs for run_episode/run_campaign that record each phase separately.

    ``base_factory(instance, phase)`` returns a fresh model for one phase.
    """
    return dict(
        model=lambda inst: RecordingModel(base_factory(inst, _phases(inst)), ledger, _phases(inst)),
        condition_model_factory=lambda c, inst: RecordingModel(
            base_factory(inst, _phases(inst, c)), ledger, _phases(inst, c)),
        arm_model_factory=lambda a, c, inst: RecordingModel(
            base_factory(inst, _phases(inst, c, a)), ledger, _phases(inst, c, a)))


def replay_factories(ledger):
    return dict(
        model=lambda inst: ReplayModel(ledger, _phases(inst)),
        condition_model_factory=lambda c, inst: ReplayModel(ledger, _phases(inst, c)),
        arm_model_factory=lambda a, c, inst: ReplayModel(ledger, _phases(inst, c, a)))
