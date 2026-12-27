"""Extract only bounded quota hints; never retain upstream messages or payloads."""

from __future__ import annotations

import time
from email.utils import parsedate_to_datetime
from typing import Any

from services.ai_providers.base import ProviderError


def feedback(
    error: ProviderError, payload: Any = None, retry_after: str | None = None
) -> ProviderError:
    delay: float | None = None
    if retry_after:
        try:
            delay = max(0.0, float(retry_after))
        except ValueError:
            try:
                delay = max(0.0, parsedate_to_datetime(retry_after).timestamp() - time.time())
            except (ValueError, TypeError, OverflowError):
                pass
    daily = False
    if isinstance(payload, dict):
        envelope = payload.get("error", payload)
        if isinstance(envelope, dict):
            for item in envelope.get("details", []) or []:
                if not isinstance(item, dict):
                    continue
                for violation in item.get("violations", []) or []:
                    if (
                        isinstance(violation, dict)
                        and "perday" in str(violation.get("quotaId", "")).lower()
                    ):
                        daily = True
                if isinstance(item.get("retryDelay"), str):
                    try:
                        delay = max(delay or 0, float(item["retryDelay"].removesuffix("s")))
                    except ValueError:
                        pass
    error.retry_after = min(delay, 604800.0) if delay is not None else None
    error.daily_quota = daily
    return error
