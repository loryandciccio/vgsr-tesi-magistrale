"""Versioned text templates and explicit context admission; no query parsing."""

from __future__ import annotations

import hashlib
import json
import re
import string
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path

from .travelplanner import TravelPlannerInstance


def canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def messages_sha256(messages: list[dict[str, str]]) -> str:
    return hashlib.sha256(canonical_json(messages).encode("utf-8")).hexdigest()


def input_sha256(instance: TravelPlannerInstance) -> str:
    return hashlib.sha256(canonical_json(instance.planner_input()).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RenderedPrompt:
    text: str = field(repr=False)
    template_id: str
    version: str
    family: str
    template_sha256: str
    source_url: str | None
    upstream_commit: str | None
    instance_split: str
    instance_row_index: int
    dataset_sha256: str
    input_sha256: str

    @property
    def messages(self) -> list[dict[str, str]]:
        # Matches upstream HumanMessage; do not invent an additional system prompt.
        return [{"role": "user", "content": self.text}]

    @property
    def sha256(self) -> str:
        return messages_sha256(self.messages)


@dataclass(frozen=True)
class PromptTemplate:
    text: str = field(repr=False)
    metadata: dict[str, str]

    def render(self, instance: TravelPlannerInstance) -> RenderedPrompt:
        fields = []
        for _, name, spec, conversion in string.Formatter().parse(self.text):
            if name is not None:
                if spec or conversion:
                    raise ValueError("Template transformations are not allowed")
                fields.append(name)
        if sorted(fields) != ["query", "text"]:
            raise ValueError("Template must include query and text exactly once")
        digest = hashlib.sha256(self.text.encode("utf-8")).hexdigest()
        if digest != self.metadata["sha256"]:
            raise ValueError("Template checksum mismatch")
        return RenderedPrompt(
            text=self.text.format(text=instance.reference_information, query=instance.query),
            template_id=self.metadata["template_id"], version=self.metadata["version"],
            family=self.metadata["family"], template_sha256=digest,
            source_url=self.metadata.get("source_url"),
            upstream_commit=self.metadata.get("upstream_commit"),
            instance_split=instance.split, instance_row_index=instance.row_index,
            dataset_sha256=instance.source_sha256, input_sha256=input_sha256(instance),
        )


def load_template(*, family: str = "official", name: str = "direct_v1",
                  root: Path | None = None) -> PromptTemplate:
    """Official and experimental files live in separate namespaces."""
    if family not in ("official", "variants") or not re.fullmatch(r"[a-z0-9_]+", name):
        raise ValueError("Invalid template namespace or name")
    base = root if root is not None else files("autonomous_llm_planning").joinpath("prompts")
    directory = base.joinpath(family)
    metadata = json.loads(directory.joinpath(f"{name}.json").read_text(encoding="utf-8"))
    required = {"template_id", "version", "family", "sha256"}
    if (not isinstance(metadata, dict) or not required.issubset(metadata)
            or not all(isinstance(value, str) for value in metadata.values())
            or metadata["family"] != family):
        raise ValueError("Invalid template metadata")
    text = directory.joinpath(f"{name}.txt").read_text(encoding="utf-8")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != metadata["sha256"]:
        raise ValueError("Template checksum mismatch")
    return PromptTemplate(text, metadata)


class ContextBudgetError(ValueError):
    def __init__(self, reason: str, report: dict):
        super().__init__(reason)
        self.report = report


@dataclass(frozen=True)
class ContextBudget:
    """Caller-supplied limit and counter; no lab context size is assumed.

    The counter must include the model's chat template/special tokens. Estimates
    require an explicit opt-in and remain estimates in the persisted report.
    """

    context_window_tokens: int | None = None
    count_tokens: Callable[[list[dict[str, str]]], int] | None = field(default=None, repr=False)
    counter_id: str = "unconfigured"
    limit_source: str = "unverified"
    safety_margin_tokens: int = 0
    is_estimate: bool = False
    allow_estimate: bool = False
    input_limit_tokens: int | None = None
    input_limit_source: str = "unverified"

    def check(self, messages: list[dict[str, str]], max_tokens: int) -> dict:
        report = {
            "context_window_tokens": self.context_window_tokens,
            "counter_id": self.counter_id, "limit_source": self.limit_source,
            "safety_margin_tokens": self.safety_margin_tokens,
            "is_estimate": self.is_estimate, "allow_estimate": self.allow_estimate,
            "input_limit_tokens": self.input_limit_tokens, "input_limit_source": self.input_limit_source,
            "reserved_output_tokens": max_tokens, "input_tokens": None, "fits": False,
        }
        if (type(self.context_window_tokens) is not int or self.context_window_tokens <= 0
                or self.count_tokens is None
                or not isinstance(self.counter_id, str) or self.counter_id in ("", "unconfigured")
                or not isinstance(self.limit_source, str) or self.limit_source in ("", "unverified")
                or type(self.safety_margin_tokens) is not int or self.safety_margin_tokens < 0
                or type(max_tokens) is not int or max_tokens <= 0
                or (self.input_limit_tokens is not None and
                    (type(self.input_limit_tokens) is not int or self.input_limit_tokens <= 0
                     or not isinstance(self.input_limit_source, str)
                     or self.input_limit_source in ("", "unverified")))):
            raise ContextBudgetError("Context budget is not configured", report)
        if self.is_estimate and not self.allow_estimate:
            raise ContextBudgetError("Estimated context count requires explicit opt-in", report)
        counter_input = [dict(message) for message in messages]
        try:
            count = self.count_tokens(counter_input)
        except Exception:
            raise ContextBudgetError("Context token counter failed", report) from None
        if counter_input != messages:
            raise ContextBudgetError("Context token counter modified its input", report)
        if type(count) is not int or count < 0:
            raise ContextBudgetError("Invalid context token count", report)
        report["input_tokens"] = count
        if self.input_limit_tokens is not None and count > self.input_limit_tokens:
            raise ContextBudgetError("Input limit exceeded; input was not truncated", report)
        report["fits"] = count + max_tokens + self.safety_margin_tokens <= self.context_window_tokens
        if not report["fits"]:
            raise ContextBudgetError("Context budget exceeded; input was not truncated", report)
        return report
