"""One monotonic budget for a public request, including every tool iteration."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Any

deadline: ContextVar[float | None] = ContextVar("ai_deadline", default=None)
single_attempt: ContextVar[bool] = ContextVar("ai_single_attempt", default=False)


@contextmanager
def request_budget() -> Iterator[float]:
    inherited = deadline.get()
    limit = inherited if inherited is not None else time.monotonic() + 30
    token = deadline.set(limit)
    try:
        yield limit
    finally:
        deadline.reset(token)


def remaining() -> float:
    limit = deadline.get()
    return max(0.0, limit - time.monotonic()) if limit is not None else 30.0


def within_budget(function: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(function)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        with request_budget():
            try:
                return function(*args, **kwargs)
            except Exception:
                try:
                    from services import ai_adaptive_store as store

                    with store.transaction() as db:
                        store.incident(db, "service", "CRITICO", "internal", time.time())
                except Exception:
                    pass
                raise

    return wrapped
