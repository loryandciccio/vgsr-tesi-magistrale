"""Non-secret model metadata and authorized concurrency limits."""

import math
from dataclasses import dataclass
from typing import Literal

BASE_URL = "https://<servizio-modelli>/v1"


@dataclass(frozen=True)
class ModelConfig:
    model_id: str
    api_key_env: str
    max_concurrency: int
    thinking_off_for_smoke: bool
    supports_seed: bool = False
    reasoning_modes: tuple[str, ...] = ("default",)


@dataclass(frozen=True)
class GenerationConfig:
    """Requested settings, not a guarantee of server-side determinism."""

    temperature: float = 0.0
    seed: int | None = None
    max_tokens: int = 512
    reasoning_mode: Literal["default", "off", "on"] = "default"
    timeout_seconds: float = 120.0

    def __post_init__(self):
        for name, value in (("temperature", self.temperature), ("timeout_seconds", self.timeout_seconds)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if not 0 <= self.temperature <= 2:
            raise ValueError("temperature must be between 0 and 2")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if type(self.max_tokens) is not int or self.max_tokens < 1:
            raise ValueError("max_tokens must be a positive integer")
        if self.seed is not None and type(self.seed) is not int:
            raise ValueError("seed must be an integer or None")
        if self.reasoning_mode not in ("default", "off", "on"):
            raise ValueError("Unsupported reasoning mode")


MODELS = {
    "qwen": ModelConfig("lab-qwen38", "AILAB_QWEN_API_KEY", 4, True, reasoning_modes=("default", "off")),
    "glm": ModelConfig("lab-glm53-fast", "AILAB_GLM_API_KEY", 1, False),
}
