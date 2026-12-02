"""One authenticated GET /models. No generation, discovery loop, or raw output."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from autonomous_llm_planning.client import redact_value
from autonomous_llm_planning.config import BASE_URL, MODELS, ModelConfig
from autonomous_llm_planning.experiments import JsonlLogger, git_metadata, utc_now


MODELS_URL = f"{BASE_URL}/models"
MAX_RESPONSE_BYTES = 1024 * 1024
LIMIT_FIELDS = {
    "context_window_tokens": ("context_window", "context_window_tokens", "context_length",
                              "max_context_length", "max_context_tokens", "max_model_len"),
    "max_input_tokens": ("max_input_tokens",),
    "max_output_tokens": ("max_output_tokens", "max_completion_tokens"),
}
PARAMETERS = {"temperature", "seed", "max_tokens", "max_completion_tokens", "top_p",
              "reasoning_effort", "chat_template_kwargs", "enable_thinking", "stream"}
CAPABILITIES = ("supports_reasoning", "supports_seed", "supports_temperature",
                "supports_system_messages", "supports_function_calling", "supports_vision")
TOKENIZATION_FIELDS = ("tokenizer", "tokenizer_name", "tokenizer_id", "tokenizer_model",
                       "tokenizer_revision", "chat_template", "token_counter",
                       "tokenize_endpoint", "token_count_endpoint")


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def _limit_evidence(scopes: list[tuple[str, dict]], fields: tuple[str, ...]) -> dict:
    evidence = []
    for prefix, scope in scopes:
        for name in fields:
            if name in scope:
                value = scope[name]
                valid = type(value) is int and value > 0
                evidence.append({"field": f"{prefix}.{name}", "valid_integer": valid,
                                 "value": value if valid else None})
    values = {item["value"] for item in evidence if item["valid_integer"]}
    status = "not_verified"
    if evidence:
        status = ("invalid_declaration" if not all(item["valid_integer"] for item in evidence)
                  else "conflicting_declarations" if len(values) != 1 else "declared_by_server")
    return {"status": status, "value": next(iter(values)) if status == "declared_by_server" else None,
            "evidence": evidence}


def _extract_metadata(entry: dict, index: int) -> dict:
    scopes = [(f"data[{index}]", entry)]
    for name in ("model_info", "metadata", "limits", "capabilities"):
        if isinstance(entry.get(name), dict):
            scopes.append((f"data[{index}].{name}", entry[name]))
    parameters, capabilities, tokenization = [], [], []
    for prefix, scope in scopes:
        if "supported_parameters" in scope:
            names = scope["supported_parameters"]
            valid = isinstance(names, list) and all(isinstance(name, str) for name in names)
            parameters.append({"field": f"{prefix}.supported_parameters", "valid_list": valid,
                               "recognized": sorted(set(names) & PARAMETERS) if valid else [],
                               "unrecognized_count": len([name for name in names if name not in PARAMETERS]) if valid else None})
        for name in CAPABILITIES:
            if name in scope:
                value = scope[name]
                capabilities.append({"field": f"{prefix}.{name}",
                                     "value": value if type(value) is bool else None})
        for name in TOKENIZATION_FIELDS:
            if name in scope and scope[name] is not None:
                # Values may contain private URLs, chat templates or credentials.
                tokenization.append(f"{prefix}.{name}")
    return {
        "limits": {name: _limit_evidence(scopes, fields) for name, fields in LIMIT_FIELDS.items()},
        # max_tokens alone can denote a context cap or a default, not an output maximum.
        "ambiguous_max_tokens": _limit_evidence(scopes, ("max_tokens",)),
        "parameter_declarations": parameters, "capability_declarations": capabilities,
        "tokenization": {"metadata_fields_present": tokenization,
                         "exact_counter_verified": False, "counter_endpoint_called": False},
    }


def _invalid_constant(value):
    raise ValueError("Non-standard JSON constant")


def probe_models(config: ModelConfig, api_key: str | None, *, timeout_seconds: float = 20,
                 transport=None) -> dict:
    """Return only selected non-secret declarations, never an inferred capability."""
    if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
        raise ValueError("timeout_seconds must be finite and positive")
    report = {
        "schema_version": 1, "probe_id": str(uuid.uuid4()), "recorded_at": utc_now(),
        "execution_kind": "offline_simulation" if transport is not None else "metadata_http",
        "source": {"method": "GET", "url": MODELS_URL}, "requested_model": config.model_id,
        "returned_model": None, "status": "missing_credential", "http_attempts": 0,
        "http_status": None, "latency_seconds": None, "response_sha256": None,
        "inference_calls": 0, "parameter_acceptance_tested": False,
        "authorized_concurrency": {"value": config.max_concurrency, "source": "project_user_constraint"},
        **_extract_metadata({}, 0),
    }
    key = api_key.strip() if isinstance(api_key, str) else ""
    if not key:
        return report
    started = time.perf_counter()
    report["http_attempts"] = 1
    try:
        request = urllib.request.Request(MODELS_URL, method="GET", headers={
            "Authorization": f"Bearer {key}", "Accept": "application/json",
        })
        sender = transport if transport is not None else urllib.request.build_opener(NoRedirects()).open
        with sender(request, timeout=timeout_seconds) as response:
            status = getattr(response, "status", 200)
            report["http_status"] = status if type(status) is int else None
            headers = getattr(response, "headers", {})
            content_length = headers.get("Content-Length") if headers is not None else None
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        report.update(status="http_error", http_status=exc.code)
        exc.close()  # Do not read proxy error bodies, which can echo partial credentials.
        report["latency_seconds"] = time.perf_counter() - started
        return report
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        report["status"] = "timeout" if isinstance(reason, TimeoutError) else "transport_error"
        report["latency_seconds"] = time.perf_counter() - started
        return report
    except ValueError:
        report["status"] = "invalid_request"
        report["latency_seconds"] = time.perf_counter() - started
        return report
    report["latency_seconds"] = time.perf_counter() - started
    if len(raw) > MAX_RESPONSE_BYTES:
        report["status"] = "response_too_large"
        return report
    report["response_sha256"] = hashlib.sha256(raw).hexdigest()
    if content_length is not None:
        try:
            if int(content_length) != len(raw):
                report["status"] = "incomplete_response"
                return report
        except (TypeError, ValueError):
            report["status"] = "malformed_response"
            return report
    try:
        payload = json.loads(raw.decode("utf-8"), parse_constant=_invalid_constant)
        if (not isinstance(payload, dict) or not isinstance(payload.get("data"), list)
                or not all(isinstance(entry, dict) and isinstance(entry.get("id"), str) for entry in payload["data"])):
            raise ValueError
        matches = [(index, entry) for index, entry in enumerate(payload["data"]) if entry["id"] == config.model_id]
        if len(matches) != 1:
            report["status"] = "model_not_found" if not matches else "ambiguous_model"
            return report
        index, entry = matches[0]
        report.update(_extract_metadata(entry, index))
    except (ValueError, UnicodeError):
        report["status"] = "malformed_response"
        return report
    report.update(status="ok", returned_model=config.model_id)
    return redact_value(report, key)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, choices=MODELS)
    parser.add_argument("--timeout-seconds", type=float, default=20)
    parser.add_argument("--output", type=Path, default=Path("results/metadata/probes.jsonl"))
    args = parser.parse_args(argv)
    config = MODELS[args.model]
    key = os.environ.get(config.api_key_env, "").strip()
    try:
        report = probe_models(config, key, timeout_seconds=args.timeout_seconds)
        report["git"] = git_metadata(Path(__file__).resolve().parents[1])
        JsonlLogger(args.output).append(report, api_key=key)
    except (ValueError, OSError):
        print("Metadata probe configuration or report persistence failed.")
        return 1
    print(json.dumps(redact_value(report, key), ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if report["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
