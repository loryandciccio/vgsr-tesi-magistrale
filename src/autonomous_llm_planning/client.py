"""Synchronous, non-streaming lab client. One call means one HTTP attempt.

Retries and experiment persistence are explicit in experiments.py. No headers
or server error bodies are returned, printed, or attached to exceptions.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import re
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .config import BASE_URL, GenerationConfig, ModelConfig


def redact_text(text: str, api_key: str) -> str:
    """Redact the known credential and bearer strings, including JSON escapes."""
    if api_key:
        for secret in (api_key, json.dumps(api_key, ensure_ascii=True)[1:-1]):
            text = text.replace(secret, "[REDACTED]")
    return re.sub(r"(?i)Bearer\s+[^\s\"']+", "Bearer [REDACTED]", text)


def redact_value(value: Any, api_key: str) -> Any:
    if isinstance(value, str):
        return redact_text(value, api_key)
    if isinstance(value, list):
        return [redact_value(item, api_key) for item in value]
    if isinstance(value, dict):
        return {
            redact_text(key, api_key): (
                "[REDACTED]" if key.lower() in {"authorization", "api_key", "api-key", "access_token"}
                else redact_value(item, api_key)
            )
            for key, item in value.items()
        }
    return value


class APIRequestError(RuntimeError):
    """Safe structured error; no HTTP body retained."""

    def __init__(self, message: str, *, kind: str = "request_error", http_status: int | None = None,
                 retryable: bool = False, elapsed_seconds: float = 0.0,
                 response_sha256: str | None = None):
        super().__init__(message)
        self.kind = kind
        self.http_status = http_status
        self.retryable = retryable
        self.elapsed_seconds = elapsed_seconds
        self.response_sha256 = response_sha256


@dataclass(frozen=True)
class CompletionResult:
    model: str
    content: str
    finish_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    elapsed_seconds: float
    has_reasoning_content: bool
    reasoning_content: str = ""
    raw_response: dict[str, Any] = field(default_factory=dict, repr=False)
    raw_response_text: str = field(default="", repr=False)
    response_sha256: str = ""

    @property
    def status(self) -> str:
        return "success" if self.finish_reason == "stop" and self.content.strip() else "incomplete"


def normalize_messages(prompt: str | None, messages: Sequence[Mapping[str, str]] | None) -> list[dict[str, str]]:
    if (prompt is None) == (messages is None):
        raise ValueError("Provide exactly one of prompt or messages")
    if prompt is not None:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Prompt vuoto o non testuale")
        return [{"role": "user", "content": prompt}]
    if not isinstance(messages, (list, tuple)) or not messages:
        raise ValueError("messages must be a non-empty list or tuple")
    normalized = []
    for message in messages:
        if not isinstance(message, Mapping) or set(message) != {"role", "content"}:
            raise ValueError("Each message must contain only role and content")
        if message["role"] not in ("system", "user", "assistant"):
            raise ValueError("Unsupported message role")
        if not isinstance(message["content"], str) or not message["content"].strip():
            raise ValueError("Message content must be non-empty text")
        normalized.append(dict(message))
    return normalized


def resolve_options(config: ModelConfig, options: GenerationConfig | None,
                    max_tokens: int | None = None, timeout_seconds: float | None = None) -> GenerationConfig:
    if options is not None:
        if max_tokens is not None or timeout_seconds is not None:
            raise ValueError("Do not combine options with legacy generation arguments")
    else:
        options = GenerationConfig(
            max_tokens=512 if max_tokens is None else max_tokens,
            timeout_seconds=120 if timeout_seconds is None else timeout_seconds,
            reasoning_mode="off" if config.thinking_off_for_smoke else "default",
        )
    if options.seed is not None and not config.supports_seed:
        raise ValueError("Seed support is not verified for this model profile")
    if options.reasoning_mode not in config.reasoning_modes:
        raise ValueError("Reasoning mode is not verified for this model profile")
    return options


def request_payload(config: ModelConfig, messages: Sequence[Mapping[str, str]],
                    options: GenerationConfig) -> dict[str, Any]:
    resolve_options(config, options)
    payload: dict[str, Any] = {
        "model": config.model_id,
        "messages": normalize_messages(None, messages),
        "temperature": options.temperature,
        "max_tokens": options.max_tokens,
    }
    if options.seed is not None:
        payload["seed"] = options.seed
    if options.reasoning_mode != "default":
        payload["chat_template_kwargs"] = {"enable_thinking": options.reasoning_mode == "on"}
    return payload


def _token_count(usage: dict[str, Any], key: str) -> int | None:
    value = usage.get(key)
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError("Invalid token count")
    return value


def _reject_json_constant(value: str) -> None:
    raise ValueError("Non-finite JSON number")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def completion(
    config: ModelConfig,
    api_key: str,
    prompt: str | None = None,
    *,
    messages: Sequence[Mapping[str, str]] | None = None,
    options: GenerationConfig | None = None,
    max_tokens: int | None = None,
    timeout_seconds: float | None = None,
    transport=None,
) -> CompletionResult:
    """Perform one attempt; preserve partial answers and classify them explicitly."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("API key mancante")
    api_key = api_key.strip()
    options = resolve_options(config, options, max_tokens, timeout_seconds)
    payload = request_payload(config, normalize_messages(prompt, messages), options)
    started = time.perf_counter()
    raw = b""
    try:
        request = urllib.request.Request(
            f"{BASE_URL}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        sender = urllib.request.urlopen if transport is None else transport
        with sender(request, timeout=options.timeout_seconds) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise APIRequestError(f"HTTP {code}", kind="http", http_status=code,
                              retryable=code in (429, 500, 502, 503, 504),
                              elapsed_seconds=time.perf_counter() - started) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        timeout = isinstance(reason, TimeoutError)
        raise APIRequestError("Request timed out" if timeout else "Transport failure",
                              kind="timeout" if timeout else "transport",
                              retryable=not isinstance(reason, ssl.SSLError),
                              elapsed_seconds=time.perf_counter() - started) from None
    except ValueError:
        raise APIRequestError("Invalid HTTP request", kind="request_error",
                              elapsed_seconds=time.perf_counter() - started) from None

    elapsed = time.perf_counter() - started
    digest = hashlib.sha256(raw).hexdigest()
    try:
        text = raw.decode("utf-8")
        result = json.loads(text, parse_constant=_reject_json_constant, parse_float=_finite_float)
        if not isinstance(result, dict) or not isinstance(result.get("choices"), list):
            raise ValueError
        choice = result["choices"][0]
        message = choice["message"]
        content = message.get("content")
        content = "" if content is None else content
        reasoning = message.get("reasoning_content")
        if reasoning is None:
            reasoning = message.get("reasoning")
        reasoning = "" if reasoning is None else reasoning
        finish = choice.get("finish_reason")
        model = result.get("model", config.model_id)
        usage = result.get("usage")
        usage = {} if usage is None else usage
        if (message.get("role", "assistant") != "assistant"
                or not isinstance(content, str) or not isinstance(reasoning, str)
                or not isinstance(model, str) or not model or not isinstance(usage, dict)
                or (finish is not None and not isinstance(finish, str))):
            raise ValueError
        prompt_tokens = _token_count(usage, "prompt_tokens")
        completion_tokens = _token_count(usage, "completion_tokens")
    except (ValueError, UnicodeError, KeyError, IndexError, TypeError, AttributeError):
        raise APIRequestError("Malformed server response", kind="malformed_response",
                              elapsed_seconds=elapsed, response_sha256=digest) from None
    safe_response = redact_value(result, api_key)
    safe_text = redact_text(text, api_key)
    if safe_response != result:
        # A credential field may contain another secret, not the supplied key.
        safe_text = json.dumps(safe_response, ensure_ascii=False, allow_nan=False)
    return CompletionResult(
        model=redact_text(model, api_key),
        content=redact_text(content, api_key),
        finish_reason=redact_text(finish, api_key) if finish is not None else None,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        elapsed_seconds=elapsed,
        has_reasoning_content=bool(reasoning),
        reasoning_content=redact_text(reasoning, api_key),
        raw_response=safe_response,
        raw_response_text=safe_text,
        response_sha256=digest,
    )
