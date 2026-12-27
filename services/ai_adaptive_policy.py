"""Pure deterministic routing policy. No prompts, credentials or IO."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from services.ai_timeouts import DEFAULT_TIMEOUTS, provider_timeouts

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "mode": "auto",
    "individual_timeout": 7.0,
    "provider_timeouts": DEFAULT_TIMEOUTS.copy(),
    "minimum_samples": 5,
    "window_seconds": 3600,
    "half_life_seconds": 600,
    "hysteresis": 5.0,
    "failures_to_open": 3,
    "cooldown_seconds": 300,
    "max_cooldown_seconds": 3600,
    "retention_days": 90,
    "weights": {"success": 35, "latency": 25, "tools": 20, "quota": 15, "cost": 5},
    "alert_email": "turnobot.sistema@gmail.com",
    "alerts": ["IMPORTANTE", "CRITICO", "RECUPERACION"],
}
INITIAL_PRIORITY = {"groq": 1, "gemini": 2, "openrouter": 3, "cerebras": 4}
ALIASES = {"gemini-3.5-flash": "gemini-3.6-flash"}
INACTIVE_MODELS = {"gemini-3.6-flash", "gemini-3.8-flash", "gemini-helium"}
MODEL_LIMITS = {name: {"rpm": 5, "tpm": 250000, "rpd": 20} for name in INACTIVE_MODELS}
MODEL_LIMITS["gemini-3.5-flash-lite"] = {"rpm": 15, "tpm": 250000, "rpd": 500}


def effective_model(model: str) -> str:
    return ALIASES.get(model, model)


def next_daily_reset(now: float, timezone: str = "America/Los_Angeles") -> float:
    local = datetime.fromtimestamp(now, ZoneInfo(timezone))
    return datetime.combine(
        local.date() + timedelta(days=1), datetime.min.time(), local.tzinfo
    ).timestamp()


def day_start(now: float, timezone: str) -> float:
    local = datetime.fromtimestamp(now, ZoneInfo(timezone))
    return datetime.combine(local.date(), datetime.min.time(), local.tzinfo).timestamp()


@dataclass(frozen=True)
class Metrics:
    count: int = 0
    success: float = 0.5
    tool_success: float = 0.5
    average: float | None = None
    p50: float | None = None
    p95: float | None = None


def metrics(samples: list[dict[str, Any]], now: float, config: dict[str, Any]) -> Metrics:
    recent = [
        s
        for s in samples
        if s.get("finished") is not None
        and s.get("error") not in {"internal", "invalid_request"}
        and now - s["started"] <= config["window_seconds"]
    ]
    if not recent:
        return Metrics()
    weights = [
        math.exp(-math.log(2) * max(0, now - s["started"]) / config["half_life_seconds"])
        for s in recent
    ]
    total = sum(weights)
    success = sum(w * bool(s["success"]) for w, s in zip(weights, recent)) / total
    tools = [(w, s) for w, s in zip(weights, recent) if s["tools"]]
    tool_success = (
        sum(w * bool(s["success"]) for w, s in tools) / sum(w for w, _ in tools) if tools else 0.5
    )
    latencies = sorted(float(s["latency"]) for s in recent if s.get("latency") is not None)
    average = (
        sum(
            w * float(s["latency"]) for w, s in zip(weights, recent) if s.get("latency") is not None
        )
        / sum(w for w, s in zip(weights, recent) if s.get("latency") is not None)
        if latencies
        else None
    )

    def percentile(p: float) -> float | None:
        return latencies[max(0, math.ceil(len(latencies) * p) - 1)] if latencies else None

    return Metrics(len(recent), success, tool_success, average, percentile(0.5), percentile(0.95))


def score(
    stats: Metrics, config: dict[str, Any], quota: float | None = None, cost: float | None = None
) -> float:
    known = stats.count >= config["minimum_samples"]
    values = {
        "success": stats.success if known else 0.5,
        "latency": max(0.0, 1.0 - (stats.average or 0.0) / config["individual_timeout"])
        if known and stats.average is not None
        else 0.5,
        "tools": stats.tool_success if known else 0.5,
        "quota": max(0.0, min(1.0, quota)) if quota is not None else 0.5,
        "cost": 1.0 / (1.0 + cost) if cost is not None else 0.5,
    }
    weights = config["weights"]
    return round(100 * sum(values[k] * weights[k] for k in values) / sum(weights.values()), 2)


def validate_config(document: dict[str, Any]) -> dict[str, Any]:
    """Reject unknown settings rather than accepting executable/secret material."""
    if set(document) - set(DEFAULTS):
        raise ValueError("Configuración desconocida")
    result = {**DEFAULTS, **document}
    if result["mode"] not in {"auto", "manual"} or type(result["enabled"]) is not bool:
        raise ValueError("Modo inválido")
    bounds = {
        "individual_timeout": (0.1, 30),
        "minimum_samples": (1, 1000),
        "window_seconds": (60, 2592000),
        "half_life_seconds": (1, 2592000),
        "hysteresis": (0, 100),
        "failures_to_open": (1, 100),
        "cooldown_seconds": (1, 86400),
        "max_cooldown_seconds": (1, 604800),
        "retention_days": (30, 365),
    }
    for name, (low, high) in bounds.items():
        v = result[name]
        if (
            isinstance(v, bool)
            or not isinstance(v, (int, float))
            or not math.isfinite(v)
            or not low <= v <= high
        ):
            raise ValueError("Límite inválido: " + name)
    if result["cooldown_seconds"] > result["max_cooldown_seconds"]:
        raise ValueError("Recuperación inválida")
    weights = result["weights"]
    if (
        not isinstance(weights, dict)
        or set(weights) != set(DEFAULTS["weights"])
        or any(
            type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in weights.values()
        )
        or sum(weights.values()) <= 0
    ):
        raise ValueError("Ponderaciones inválidas")
    from email_validation import is_valid_email

    if not isinstance(result["alert_email"], str) or not is_valid_email(result["alert_email"]):
        raise ValueError("Destinatario inválido")
    if not isinstance(result["alerts"], list) or any(
        s not in DEFAULTS["alerts"] for s in result["alerts"]
    ):
        raise ValueError("Categoría de alerta inválida")
    result["provider_timeouts"] = provider_timeouts(document)
    return result


def utc_month_start(now: float) -> float:
    return (
        datetime.fromtimestamp(now, UTC)
        .replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )
