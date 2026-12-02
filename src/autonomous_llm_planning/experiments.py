"""One logged request with explicit retry policy; no planning/evaluation loop."""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import platform
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .client import APIRequestError, CompletionResult, completion, redact_value, request_payload
from .config import BASE_URL, GenerationConfig, ModelConfig
from .prompting import ContextBudget, ContextBudgetError, RenderedPrompt, canonical_json, input_sha256
from .travelplanner import TravelPlannerInstance


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def git_metadata(root: Path) -> dict:
    """Capture HEAD and dirty-state fingerprints, without logging diff contents."""
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              capture_output=True, timeout=10).stdout

    try:
        commit = git("rev-parse", "HEAD").decode().strip()
        status = git("status", "--porcelain=v1", "--untracked-files=all")
        diff = git("diff", "--binary", "HEAD")
        untracked = git("ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")
        fingerprints = {}
        for name in filter(None, untracked):
            path = root / name
            if path.is_symlink():
                fingerprints[name] = hashlib.sha256(os.readlink(path).encode()).hexdigest()
            else:
                fingerprints[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        return {"commit": commit, "dirty": bool(status),
                "diff_sha256": hashlib.sha256(diff).hexdigest(), "untracked_sha256": fingerprints}
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None, "capture_error": "git_metadata_unavailable"}


class JsonlLogger:
    """Append durable records with a process lock (macOS/Linux).

    Files are created with mode 0600. Existing permissions are not changed.
    Credentials are used for redaction only, never included in record fields.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def append(self, record: dict, *, api_key: str) -> None:
        safe = redact_value(record, api_key.strip())
        line = json.dumps(safe, ensure_ascii=False, allow_nan=False) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(descriptor, "a", encoding="utf-8") as output:
            fcntl.flock(output, fcntl.LOCK_EX)
            try:
                output.write(line)
                output.flush()
                os.fsync(output.fileno())
            finally:
                fcntl.flock(output, fcntl.LOCK_UN)


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 1
    backoff_seconds: float = 1.0

    def __post_init__(self):
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        if (isinstance(self.backoff_seconds, bool) or not isinstance(self.backoff_seconds, (int, float))
                or not math.isfinite(self.backoff_seconds) or self.backoff_seconds < 0):
            raise ValueError("backoff_seconds must be finite and non-negative")


@dataclass(frozen=True)
class ExecutionResult:
    run_id: str
    status: str
    attempts: int
    completion: CompletionResult | None
    error_kind: str | None


def run_request(
    config: ModelConfig,
    api_key: str,
    *,
    instance: TravelPlannerInstance,
    prompt: RenderedPrompt,
    options: GenerationConfig,
    context_budget: ContextBudget,
    log_path: str | Path = "runs/requests.jsonl",
    retry_policy: RetryPolicy = RetryPolicy(),
    dataset_revision: str | None = None,
    repository_root: Path | None = None,
    transport=None,
    before_send: Callable[[int], None] | None = None,
) -> ExecutionResult:
    """Log preflight, every HTTP attempt, and a final run summary.

    An injected transport marks the run as offline_simulation and is passed
    directly to the client instead of urlopen. No retry for incomplete output,
    malformed responses, or ordinary 4xx. Default: one attempt, no retry.
    """
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("API key mancante")
    root = repository_root or Path(__file__).resolve().parents[2]
    logger = JsonlLogger(log_path)
    run_id = str(uuid.uuid4())
    started = time.perf_counter()
    messages = prompt.messages
    base = {
        "schema_version": 1, "run_id": run_id, "started_at": utc_now(),
        "execution_kind": "offline_simulation" if transport is not None else "live",
        "endpoint": f"{BASE_URL}/chat/completions",
        "model": asdict(config), "generation": asdict(options),
        "retry_policy": asdict(retry_policy), "runner_concurrency": 1,
        "instance": {"dataset_id": "osunlp/TravelPlanner", "dataset_revision": dataset_revision,
                     "instance_id": f"{instance.split}:{instance.row_index}",
                     "split": instance.split, "row_index": instance.row_index,
                     "upstream_idx": instance.row_index + 1, "dataset_sha256": instance.source_sha256,
                     "days": instance.days, "level": instance.level},
        "prompt": {"template_id": prompt.template_id, "version": prompt.version,
                   "family": prompt.family, "template_sha256": prompt.template_sha256,
                   "messages_sha256": prompt.sha256, "source_url": prompt.source_url,
                   "upstream_commit": prompt.upstream_commit},
        "messages": messages, "git": git_metadata(root),
        "runtime": {"python": platform.python_version(), "platform": platform.platform(),
                    "package_version": __version__, "transport": "injected" if transport else "urllib.request"},
    }

    def log(event: str, **fields):
        logger.append({**base, "event": event, "recorded_at": utc_now(), **fields}, api_key=api_key)

    # A failed initial write prevents an unlogged model call.
    log("run_started", status="preflight")
    try:
        if (prompt.instance_split != instance.split or prompt.instance_row_index != instance.row_index
                or prompt.dataset_sha256 != instance.source_sha256
                or prompt.input_sha256 != input_sha256(instance)):
            raise ValueError("Prompt and instance provenance do not match")
        base["context_budget"] = context_budget.check(messages, options.max_tokens)
        payload = request_payload(config, messages, options)
        base["request_payload"] = payload
        base["request_sha256"] = hashlib.sha256(canonical_json(payload).encode()).hexdigest()
    except ValueError as exc:
        if isinstance(exc, ContextBudgetError):
            base["context_budget"] = exc.report
        log("run_finished", status="rejected", attempts=0, error={"kind": "preflight", "message": str(exc)},
            elapsed_seconds=time.perf_counter() - started)
        return ExecutionResult(run_id, "rejected", 0, None, "preflight")

    final = None
    error_kind = None
    status = "error"
    known_input = known_output = 0
    usage_complete = True
    for number in range(1, retry_policy.max_attempts + 1):
        request_id = str(uuid.uuid4())
        attempt_started = utc_now()
        attempt_clock = time.perf_counter()
        log("attempt_started", request_id=request_id, attempt=number, status="running")
        retry_delay = 0.0
        if before_send is not None:
            try:
                before_send(number)
            except Exception:
                log("run_finished", status="rejected", attempts=number - 1,
                    error_kind="before_send", elapsed_seconds=time.perf_counter() - started)
                return ExecutionResult(run_id, "rejected", number - 1, None, "before_send")
        try:
            final = completion(config, api_key, messages=messages, options=options, transport=transport)
        except APIRequestError as exc:
            error_kind = exc.kind
            retry = exc.retryable and number < retry_policy.max_attempts
            if retry:
                retry_delay = retry_policy.backoff_seconds * (2 ** (number - 1))
            usage_complete = False
            log("attempt_finished", request_id=request_id, attempt=number, status="error",
                attempt_started_at=attempt_started, latency_seconds=exc.elapsed_seconds,
                wall_seconds=time.perf_counter() - attempt_clock,
                finish_reason=None, prompt_tokens=None, completion_tokens=None, raw_response=None,
                error={"kind": exc.kind, "http_status": exc.http_status, "retryable": exc.retryable,
                       "message": str(exc), "response_sha256": exc.response_sha256},
                will_retry=retry, retry_delay_seconds=retry_delay)
            if retry:
                time.sleep(retry_delay)
                continue
            break
        status = final.status
        error_kind = None
        known_input += final.prompt_tokens or 0
        known_output += final.completion_tokens or 0
        usage_complete = usage_complete and final.prompt_tokens is not None and final.completion_tokens is not None
        log("attempt_finished", request_id=request_id, attempt=number, status=status,
            attempt_started_at=attempt_started, latency_seconds=final.elapsed_seconds,
            wall_seconds=time.perf_counter() - attempt_clock, finish_reason=final.finish_reason,
            prompt_tokens=final.prompt_tokens, completion_tokens=final.completion_tokens,
            response_model=final.model, content=final.content, reasoning_content=final.reasoning_content,
            raw_response=final.raw_response, raw_response_text=final.raw_response_text,
            response_sha256=final.response_sha256, error=None, will_retry=False, retry_delay_seconds=0)
        break

    log("run_finished", status=status, attempts=number, retries=number - 1,
        error_kind=error_kind, elapsed_seconds=time.perf_counter() - started,
        known_prompt_tokens=known_input, known_completion_tokens=known_output,
        usage_complete=usage_complete)
    return ExecutionResult(run_id, status, number, final, error_kind)
