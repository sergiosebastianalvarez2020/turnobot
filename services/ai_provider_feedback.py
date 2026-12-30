"""Extract only bounded quota hints; never retain upstream messages or payloads."""

from __future__ import annotations

import time
from email.utils import parsedate_to_datetime
from typing import Any

from services.ai_providers.base import ProviderError


def _parse_retry_after(retry_after: str | None) -> float | None:
    if not retry_after:
        return None
    try:
        return max(0.0, float(retry_after))
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(retry_after).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            return None


def _payload_error(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    envelope = payload.get("error", payload)
    return envelope if isinstance(envelope, dict) else None


def _is_daily_quota(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    return any(
        isinstance(violation, dict) and "perday" in str(violation.get("quotaId", "")).lower()
        for violation in item.get("violations", []) or []
    )


def _payload_feedback(payload: Any, delay: float | None) -> tuple[bool, float | None]:
    envelope = _payload_error(payload)
    if envelope is None:
        return False, delay
    daily = any(_is_daily_quota(item) for item in envelope.get("details", []) or [])
    for item in envelope.get("details", []) or []:
        if not isinstance(item, dict) or not isinstance(item.get("retryDelay"), str):
            continue
        try:
            candidate = max(0.0, float(item["retryDelay"].removesuffix("s")))
        except ValueError:
            continue
        delay = max(delay or 0, candidate)
    return daily, delay


def feedback(
    error: ProviderError, payload: Any = None, retry_after: str | None = None
) -> ProviderError:
    delay = _parse_retry_after(retry_after)
    daily, delay = _payload_feedback(payload, delay)
    error.retry_after = min(delay, 604800.0) if delay is not None else None
    error.daily_quota = daily
    return error
