"""Deterministic adaptive selection, isolated from HTTP/provider implementations."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import asdict
from typing import Any

from database.database import get_connection
from services import ai_adaptive_store as store
from services.ai_adaptive_policy import (
    INACTIVE_MODELS,
    INITIAL_PRIORITY,
    MODEL_LIMITS,
    effective_model,
    metrics,
    score,
)
from services.ai_providers.base import ProviderError
from services.ai_request_budget import request_budget, single_attempt, within_budget

logger = logging.getLogger(__name__)


def valid_response(response: Any, config: Any) -> bool:
    """Validate transport-independent text/tool protocol, never business outcomes."""
    declared = {
        d.name
        for t in getattr(config, "tools", []) or []
        for d in getattr(t, "function_declarations", []) or []
    }
    schemas = {
        d.name: getattr(d, "parameters_json_schema", None) or {}
        for t in getattr(config, "tools", []) or []
        for d in getattr(t, "function_declarations", []) or []
    }
    try:
        candidates = response.candidates or []
        if not candidates:
            return False
        parts = candidates[0].content.parts or []
        found = False
        for part in parts:
            call = getattr(part, "function_call", None)
            if call is not None:
                if call.name not in declared or not isinstance(call.args, dict):
                    return False
                required = schemas[call.name].get("required", [])
                if any(key not in call.args for key in required):
                    return False
                found = True
            elif isinstance(getattr(part, "text", None), str) and part.text.strip():
                found = True
        return found
    except (AttributeError, TypeError, ValueError):
        return False


def entries(router: Any) -> list[dict[str, Any]]:
    result = router._build_provider_list()
    priorities = {p["provider"]: p["priority"] for p in result}
    migrate = priorities.get("gemini") == 1 and priorities.get("groq") == 2
    for item in result:
        # Only the obsolete shipped default is transitioned; custom model IDs survive.
        if item["provider"] == "gemini" and not item.get("model"):
            item["model"] = os.getenv("AI_MODEL", "gemini-3.5-flash-lite")
        if item["provider"] == "gemini" and item.get("model") == "gemini-3.5-flash":
            item["model"] = "gemini-3.5-flash-lite"
        item["options"] = {
            "priority": INITIAL_PRIORITY.get(item["provider"], 999)
            if migrate or item.get("legacy")
            else item["priority"],
            "tools": True,
            "authorized": True,
            "enabled": True,
        }
        if item["provider"] == "gemini":
            item["options"].update(rpm=15, tpm=250000, rpd=500) if item[
                "model"
            ] == "gemini-3.5-flash-lite" else None
    db = get_connection()
    try:
        models = [dict(r) for r in db.execute("SELECT * FROM ai_router_models").fetchall()]
    finally:
        db.close()
    import json

    for row in models:
        base = next(
            (
                p
                for p in result
                if p["provider"] == row["provider"]
                and (row["credential_id"] is None or p.get("id") == row["credential_id"])
            ),
            None,
        )
        if base:
            matching = next(
                (
                    p
                    for p in result
                    if p["provider"] == row["provider"] and p["model"] == row["model"]
                ),
                None,
            )
            variant = {
                **base,
                "model": row["model"],
                "options": {
                    **{k: v for k, v in base["options"].items() if k not in {"rpm", "rpd", "tpm"}},
                    **MODEL_LIMITS.get(row["model"], {}),
                    **json.loads(row["document"]),
                },
            }
            if matching:
                result.remove(matching)
            result.append(variant)
    return [
        p
        for p in result
        if p["options"].get("enabled")
        and p["options"].get("authorized")
        and (
            effective_model(p["model"] or "") not in INACTIVE_MODELS
            or p["options"].get("approved", False)
        )
    ]


def ranking(
    candidates: list[dict[str, Any]], cfg: dict[str, Any], now: float, incumbent: str | None
) -> list[dict[str, Any]]:
    for item in candidates:
        stats = metrics(store.samples(item["scope"], now - cfg["window_seconds"]), now, cfg)
        item["metrics"] = asdict(stats)
        item["score"] = score(stats, cfg, cost=item["options"].get("output_price"))
    if cfg["mode"] == "manual" or all(
        p["metrics"]["count"] < cfg["minimum_samples"] for p in candidates
    ):
        return sorted(
            candidates, key=lambda p: (p["options"]["priority"], p["provider"], p["model"])
        )
    candidates.sort(key=lambda p: (-p["score"], p["options"]["priority"], p["model"]))
    previous = next((p for p in candidates if p["scope"] == incumbent), None)
    if previous and candidates[0]["score"] - previous["score"] < cfg["hysteresis"]:
        candidates.remove(previous)
        candidates.insert(0, previous)
    return candidates


def usage(response: Any) -> tuple[int, int]:
    raw = getattr(response, "usage_metadata", None)
    if isinstance(raw, dict):
        return int(raw.get("prompt_tokens", 0)), int(raw.get("completion_tokens", 0))
    return int(getattr(raw, "prompt_token_count", 0) or 0), int(
        getattr(raw, "candidates_token_count", 0) or 0
    ) + int(getattr(raw, "thoughts_token_count", 0) or 0)


@within_budget
def generate(
    router: Any,
    contents: Any,
    config: Any,
    business_id: int | None,
    request_id: str | None,
    idempotency_key: str | None,
    model: str | None,
) -> tuple[Any | None, int, ProviderError | None]:
    cfg = store.load_config()
    candidates = entries(router)
    eligible = []
    for item in candidates:
        key = router._resolve_entry_api_key(item)
        if not key:
            continue
        if getattr(config, "tools", None) and not item["options"].get("tools", True):
            continue
        item["key"] = key
        item["scope"] = store.scope_for(
            item["provider"],
            effective_model(item["model"]),
            key,
            item["options"].get("quota_group", ""),
        )
        db = get_connection()
        try:
            runtime = store.state(db, item["scope"])
            if runtime["status"] != "CLOSED" and (
                runtime["until"] > time.time() or runtime.get("lease_until", 0) > time.time()
            ):
                continue
            item["recovery_probe"] = runtime["status"] != "CLOSED"
        finally:
            db.close()
        eligible.append(item)
    db = get_connection()
    try:
        incumbent = store.state(db, "selection").get("scope")
    finally:
        db.close()
    ordered = ranking(eligible, cfg, time.time(), incumbent)
    ordered.sort(key=lambda entry: not entry.get("recovery_probe", False))
    attempts = 0
    last = ProviderError("unknown", "NoProvidersAvailable")
    with request_budget() as limit:
        queue = list(ordered)
        for entry in queue:
            remaining = limit - time.monotonic()
            if remaining <= 0:
                break
            token = single_attempt.set(True)
            sample = None
            try:
                started = time.monotonic()
                sample = store.reserve(
                    entry["scope"],
                    entry["provider"],
                    entry["model"],
                    business_id,
                    bool(getattr(config, "tools", None)),
                    entry["options"],
                    "cold_start"
                    if entry["metrics"]["count"] < cfg["minimum_samples"]
                    else cfg["mode"] + "_score",
                    reserved_tokens=max(1, len(str(contents)) // 2)
                    + int(getattr(config, "max_output_tokens", 1024) or 1024),
                )
                if sample is None:
                    continue
                provider = router._instantiate_provider(entry["provider"])
                if provider is None:
                    store.finish(sample, False, 0, "internal")
                    continue
                remaining = limit - time.monotonic()
                if remaining <= 0:
                    store.finish(sample, False, time.monotonic() - started, "internal")
                    break
                response, used, error = provider.generate(
                    contents,
                    config,
                    business_id=business_id,
                    request_id=request_id,
                    api_key=entry["key"],
                    timeout_s=min(cfg["individual_timeout"], remaining),
                    deadline_s=limit,
                    idempotency_key=idempotency_key,
                    model=entry["model"],
                )
                attempts += router._safe_attempts(used)
                valid = response is not None and valid_response(response, config)
                if response is not None and not valid:
                    error = ProviderError(
                        "tool_protocol" if getattr(config, "tools", None) else "invalid_response",
                        "InvalidResponse",
                        fallback_next_provider=True,
                    )
                incoming, outgoing = usage(response)
                options = entry["options"]
                cost = (
                    (incoming * options["input_price"] + outgoing * options["output_price"]) / 1e6
                    if "input_price" in options and "output_price" in options
                    else None
                )
                category = error.category if error else ""
                category = {"quota": "rate_limit", "policy_denied": "permission"}.get(
                    category, category
                )
                category = (
                    category
                    if category
                    in {
                        "timeout",
                        "server",
                        "rate_limit",
                        "auth",
                        "permission",
                        "invalid_response",
                        "tool_protocol",
                    }
                    else "internal"
                    if category == "unknown"
                    else "invalid_request"
                )
                try:
                    store.finish(
                        sample,
                        valid,
                        time.monotonic() - started,
                        category if not valid else "",
                        incoming,
                        outgoing,
                        cost,
                        retry_after=getattr(error, "retry_after", None),
                        daily_quota=getattr(error, "daily_quota", False),
                    )
                except Exception:
                    logger.warning("adaptive_metrics_write_failed")
                if valid:
                    try:
                        with store.transaction() as db:
                            store.save_state(
                                db,
                                "selection",
                                {
                                    "scope": entry["scope"],
                                    "provider": entry["provider"],
                                    "model": entry["model"],
                                    "reason": "cold_start"
                                    if entry["metrics"]["count"] < cfg["minimum_samples"]
                                    else cfg["mode"] + "_score",
                                },
                            )
                    except Exception:
                        logger.warning("adaptive_selection_write_failed")
                    return response, attempts, None
                last = error or last
                if (
                    error
                    and error.retry_same_provider
                    and not entry.get("retried")
                    and category in {"server", "timeout"}
                ):
                    queue.append({**entry, "retried": True})
            except Exception as exc:
                if sample:
                    error = router._classify_unexpected_exception(exc)
                    category = (
                        error.category if error.category in {"timeout", "server"} else "internal"
                    )
                    store.finish(sample, False, time.monotonic() - started, category)
                    last = error
                logger.warning("adaptive_attempt_failed type=%s", type(exc).__name__)
            finally:
                single_attempt.reset(token)
        with store.transaction() as db:
            store.incident(db, "service", "CRITICO", "all_unavailable", time.time())
    return None, attempts, last
