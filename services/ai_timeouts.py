"""Provider timeout contracts in seconds; the global monotonic budget stays fixed."""

from __future__ import annotations

import math
from typing import Any

GLOBAL_SECONDS = 30.0
DEFAULT_TIMEOUTS = {"groq": 7.0, "gemini": 10.0, "openrouter": 7.0, "cerebras": 7.0}
TIMEOUT_LIMITS = {
    name: (10.0 if name == "gemini" else 0.1, GLOBAL_SECONDS) for name in DEFAULT_TIMEOUTS
}


class TimeoutConfigurationError(ValueError):
    """An internal configuration fault, never evidence of provider degradation."""


def provider_timeouts(document: dict[str, Any]) -> dict[str, float]:
    """Read legacy custom caps without rewriting stored configuration."""
    legacy = document.get("individual_timeout", 7.0)
    if (
        type(legacy) not in (int, float)
        or not math.isfinite(legacy)
        or not 0.1 <= legacy <= GLOBAL_SECONDS
    ):
        raise TimeoutConfigurationError("Timeout anterior invalido")
    values = {name: max(low, legacy) for name, (low, _) in TIMEOUT_LIMITS.items()}
    overrides = document.get("provider_timeouts", {})
    if not isinstance(overrides, dict) or set(overrides) - set(DEFAULT_TIMEOUTS):
        raise TimeoutConfigurationError("Timeouts de proveedores invalidos")
    values.update(overrides)
    for name, value in values.items():
        low, high = TIMEOUT_LIMITS[name]
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise TimeoutConfigurationError("Timeout invalido: " + name)
    return values


def attempt_timeout(provider: str, document: dict[str, Any], remaining: float) -> float | None:
    cap = provider_timeouts(document)[provider]
    if remaining <= 0 or (provider == "gemini" and remaining < 10.0):
        return None
    return min(cap, remaining)
