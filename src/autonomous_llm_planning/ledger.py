"""Durable single-attempt row claims. No reset, deletion, scheduler or network.

The fsynced event log is the write-ahead authority. If replacing a current-state
snapshot fails/crashes, the next locked read recovers from its last event. This
prevents a durable sending transition from ever being lost to a stale snapshot.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

CONSUMED = frozenset(("sending", "completed", "uncertain"))
ATTEMPT_STATE = {"claimed": "not_attempted", "local_failure": "not_attempted",
                 "sending": "attempted", "completed": "attempted", "uncertain": "uncertain"}


class LedgerError(RuntimeError):
    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


def campaign_directory(results_root: Path, protocol_id: str, manifest_sha256: str, *, offline: bool) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", protocol_id) or not re.fullmatch(r"[a-f0-9]{64}", manifest_sha256):
        raise ValueError("Invalid ledger identity")
    namespace = "b0-offline/campaigns" if offline else "campaigns"
    return results_root / namespace / protocol_id / manifest_sha256[:16]


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _private_directory(path: Path) -> None:
    if not path.exists():
        _private_directory(path.parent)
        path.mkdir(mode=0o700, exist_ok=True)
        _fsync_directory(path.parent)


class Ledger:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        _private_directory(self.directory / "rows")

    @contextmanager
    def _file_lock(self, path: Path):
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(descriptor, "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _locked(self):
        return self._file_lock(self.directory / "ledger.lock")

    def _protocol_locked(self):
        return self._file_lock(self.directory.parent / "protocol.lock")

    def _row_path(self, row_index: int) -> Path:
        if type(row_index) is not int or row_index < 0:
            raise ValueError("Invalid row index")
        return self.directory / "rows" / f"row-{row_index}.json"

    def _events(self, directory: Path | None = None) -> list[dict]:
        path = (directory if directory is not None else self.directory) / "events.jsonl"
        if not path.exists():
            return []
        raw = path.read_bytes()
        if raw and not raw.endswith(b"\n"):
            raise LedgerError("ledger_incomplete_event")
        try:
            events = [json.loads(line) for line in raw.splitlines()]
            if any(not isinstance(e, dict) or e["state"] not in ATTEMPT_STATE or
                   type(e["row_index"]) is not int or e["row_index"] < 0 or
                   not isinstance(e["experiment_id"], str) or not e["experiment_id"] for e in events):
                raise ValueError
            return events
        except (ValueError, KeyError, TypeError):
            raise LedgerError("ledger_invalid_events") from None

    def _protocol_row_events(self, row_index: int) -> dict[Path, list[dict]]:
        # Read the WAL only: never reconcile or modify another manifest's ledger.
        return {directory: [e for e in self._events(directory) if e["row_index"] == row_index]
                for directory in sorted(self.directory.parent.iterdir())
                if directory.is_dir() and (directory / "events.jsonl").exists()}

    def inspect_protocol(self, row_index: int) -> tuple[dict | None, list[dict]]:
        """Current manifest's last event and row history across this namespace."""
        self._row_path(row_index)
        with self._protocol_locked(), self._locked():
            histories = self._protocol_row_events(row_index)
            current = histories.get(self.directory, [])
            return (current[-1] if current else None), [e for events in histories.values() for e in events]

    def _check_siblings(self, row_index: int) -> None:
        for directory, events in self._protocol_row_events(row_index).items():
            if directory == self.directory or not events:
                continue
            state = events[-1]["state"]
            if state in ("claimed", "sending"):
                active = directory / "rows" / f"row-{row_index}.active"
                # Missing active file means no cooperative process owns the row.
                if active.exists():
                    with active.open("rb") as lock:
                        try:
                            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            raise LedgerError("concurrency") from None
                        finally:
                            fcntl.flock(lock, fcntl.LOCK_UN)
                if state == "claimed":
                    raise LedgerError("protocol_attempt_consumed_other_manifest")
            if state in CONSUMED:
                raise LedgerError("protocol_attempt_consumed")

    def _write_current(self, record: dict) -> None:
        path = self._row_path(record["row_index"])
        descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        # mkstemp creates a private 0600 file; failed replacements are retained,
        # never treated as state and never used to reset a consumed attempt.
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(record, output, ensure_ascii=False, allow_nan=False)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        _fsync_directory(path.parent)

    def _read(self, row_index: int) -> dict | None:
        path = self._row_path(row_index)
        events = [event for event in self._events() if event["row_index"] == row_index]
        current = json.loads(path.read_text()) if path.exists() else None
        if events:
            latest = events[-1]
            if current != latest:
                self._write_current(latest)
            return latest
        if current is not None:
            raise LedgerError("ledger_snapshot_without_events")
        return None

    def _transition(self, row_index: int, state: str, **fields) -> dict:
        previous = self._read(row_index) or {}
        record = {**previous, **fields, "row_index": row_index, "state": state,
                  "attempt_state": ATTEMPT_STATE[state], "event_id": str(uuid.uuid4()),
                  "timestamp": datetime.now(timezone.utc).isoformat()}
        descriptor = os.open(self.directory / "events.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(descriptor, "a", encoding="utf-8") as output:
            output.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
            output.flush()
            os.fsync(output.fileno())
        _fsync_directory(self.directory)
        self._write_current(record)
        return record

    def inspect(self, row_index: int) -> tuple[dict | None, list[dict]]:
        with self._locked():
            return self._read(row_index), [e for e in self._events() if e["row_index"] == row_index]

    def claim(self, row_index: int, experiment_id: str, *, manifest_sha256: str | None = None) -> RowClaim:
        self._row_path(row_index)
        # All claimers use this order, across every manifest of the protocol.
        with self._protocol_locked(), self._locked():
            self._check_siblings(row_index)
            previous = self._read(row_index)
            active_path = self._row_path(row_index).with_suffix(".active")
            descriptor = os.open(active_path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    kind = "protocol_attempt_consumed" if previous and previous["state"] in CONSUMED else "concurrency"
                    raise LedgerError(kind) from None
                if previous and previous["state"] in ("claimed", "sending"):
                    state = "local_failure" if previous["state"] == "claimed" else "uncertain"
                    reason = "stale_claim_before_send" if state == "local_failure" else "stale_sending_without_completion"
                    previous = self._transition(row_index, state, reason=reason)
                if previous and previous["state"] in CONSUMED:
                    raise LedgerError("protocol_attempt_consumed")
                self._transition(row_index, "claimed", experiment_id=experiment_id,
                                 protocol_id=self.directory.parent.name, manifest_sha256=manifest_sha256,
                                 attempt_seq=(previous or {}).get("attempt_seq", 0) + 1,
                                 reason=None, status=None, run_id=None, request_id=None,
                                 finish_reason=None, error_kind=None, attempts=0, response_sha256=None)
                return RowClaim(self, row_index, experiment_id, descriptor)
            except BaseException:
                os.close(descriptor)
                raise


class RowClaim:
    def __init__(self, ledger: Ledger, row_index: int, experiment_id: str, descriptor: int):
        self.ledger, self.row_index, self.experiment_id = ledger, row_index, experiment_id
        self.descriptor = descriptor

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        os.close(self.descriptor)

    def transition(self, state: str, **fields) -> dict:
        with self.ledger._locked():
            current = self.ledger._read(self.row_index)
            if current is None or current["experiment_id"] != self.experiment_id:
                raise LedgerError("ledger_claim_mismatch")
            allowed = {"claimed": {"sending", "local_failure"},
                       "sending": {"completed", "uncertain"}}
            if state not in allowed.get(current["state"], set()):
                raise LedgerError("ledger_invalid_transition")
            return self.ledger._transition(self.row_index, state, **fields)

    def before_send(self, number: int) -> None:
        if number != 1:
            raise LedgerError("protocol_attempt_consumed")
        self.transition("sending", attempts=number)
