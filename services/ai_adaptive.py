"""Deterministic adaptive selection, isolated from HTTP/provider implementations."""

from __future__ import annotations

import json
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
from services.ai_providers.base import ProviderError, classify_provider_error
from services.ai_request_budget import request_budget, single_attempt, within_budget

logger = logging.getLogger(__name__)
GEMINI_FLASH_MODEL = "gemini-3.5-flash"
GEMINI_FLASH_LITE_MODEL = "gemini-3.5-flash-lite"


def _tool_contract(config: Any) -> tuple[set[str], dict[str, dict[str, Any]]]:
    declared: set[str] = set()
    schemas: dict[str, dict[str, Any]] = {}
    for tool in getattr(config, "tools", []) or []:
        for declaration in getattr(tool, "function_declarations", []) or []:
            declared.add(declaration.name)
            schemas[declaration.name] = getattr(declaration, "parameters_json_schema", None) or {}
    return declared, schemas


def _valid_function_call(call: Any, declared: set[str], schemas: dict[str, dict[str, Any]]) -> bool:
    if call.name not in declared or not isinstance(call.args, dict):
        return False
    required = schemas[call.name].get("required", [])
    # The local executor rejects mutations without the management token. This is
    # a business rejection, not malformed provider output or a circuit failure.
    local_authorization = (
        {"management_token"} if call.name in {"cancelar_turno", "reprogramar_turno"} else set()
    )
    return not any(key not in call.args and key not in local_authorization for key in required)


def _valid_response_parts(
    parts: list[Any], declared: set[str], schemas: dict[str, dict[str, Any]]
) -> bool:
    found = False
    for part in parts:
        if getattr(part, "thought", False) is True:
            continue
        call = getattr(part, "function_call", None)
        if call is not None:
            if not _valid_function_call(call, declared, schemas):
                return False
            found = True
            continue
        if isinstance(getattr(part, "text", None), str) and part.text.strip():
            found = True
    return found


def valid_response(response: Any, config: Any) -> bool:
    """Validate transport-independent text/tool protocol, never business outcomes."""
    declared, schemas = _tool_contract(config)
    try:
        candidates = response.candidates or []
        if not candidates:
            return isinstance(getattr(response, "text", None), str) and bool(response.text.strip())
        parts = candidates[0].content.parts or []
        return _valid_response_parts(parts, declared, schemas)
    except (AttributeError, TypeError, ValueError):
        return False


def _requires_default_migration(items: list[dict[str, Any]]) -> bool:
    priorities = {item["provider"]: item["priority"] for item in items}
    models = {item["provider"]: item.get("model") for item in items}
    return (
        priorities.get("gemini") == 1
        and priorities.get("groq") == 2
        and models.get("gemini") in (None, "", GEMINI_FLASH_MODEL)
        and models.get("groq") == "openai/gpt-oss-120b"
    )


def _set_default_model(item: dict[str, Any]) -> None:
    provider = item["provider"]
    if not item.get("model") and provider != "gemini":
        defaults = {
            "groq": "openai/gpt-oss-120b",
            "openrouter": "openrouter/free",
            "cerebras": "llama3.1-8b",
        }
        item["model"] = os.getenv(provider.upper() + "_MODEL", defaults.get(provider, ""))
    if provider == "gemini" and not item.get("model"):
        item["model"] = os.getenv("AI_MODEL", GEMINI_FLASH_LITE_MODEL)
    if provider == "gemini" and item.get("model") == GEMINI_FLASH_MODEL:
        item["model"] = GEMINI_FLASH_LITE_MODEL


def _apply_entry_options(item: dict[str, Any], migrate: bool) -> None:
    provider = item["provider"]
    item["options"] = {
        "priority": INITIAL_PRIORITY.get(provider, 999)
        if migrate or item.get("legacy")
        else item["priority"],
        "tools": True,
        "authorized": True,
        "enabled": True,
    }
    if provider == "gemini" and item.get("model") == GEMINI_FLASH_LITE_MODEL:
        item["options"].update(rpm=15, tpm=250000, rpd=500)


def _configured_entry(item: dict[str, Any], migrate: bool) -> None:
    _set_default_model(item)
    _apply_entry_options(item, migrate)


def _saved_model_variant(row: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        **base,
        "model": row["model"],
        "options": {
            **{
                key: value
                for key, value in base["options"].items()
                if key not in {"rpm", "rpd", "tpm"}
            },
            **MODEL_LIMITS.get(effective_model(row["model"]), {}),
            **json.loads(row["document"]),
        },
    }


def _merge_saved_models(result: list[dict[str, Any]], models: list[dict[str, Any]]) -> None:
    for row in models:
        base = next(
            (
                item
                for item in result
                if item["provider"] == row["provider"]
                and (row["credential_id"] is None or item.get("id") == row["credential_id"])
            ),
            None,
        )
        if base is None:
            continue
        matching = next(
            (
                item
                for item in result
                if item["provider"] == row["provider"] and item["model"] == row["model"]
            ),
            None,
        )
        variant = _saved_model_variant(row, base)
        if matching:
            result.remove(matching)
        result.append(variant)


def _is_routable(item: dict[str, Any]) -> bool:
    options = item["options"]
    if not options.get("enabled") or not options.get("authorized"):
        return False
    active_model = effective_model(item["model"] or "")
    return active_model not in INACTIVE_MODELS or options.get("approved", False)


def entries(router: Any) -> list[dict[str, Any]]:
    # Provider enablement/rotation must propagate across workers, not only the UI process.
    router.clear_cache()
    result = router._build_provider_list()
    migrate = _requires_default_migration(result)
    for item in result:
        _configured_entry(item, migrate)
    db = get_connection()
    try:
        models = [dict(r) for r in db.execute("SELECT * FROM ai_router_models").fetchall()]
    finally:
        db.close()
    _merge_saved_models(result, models)
    return [item for item in result if _is_routable(item)]


def ranking(
    candidates: list[dict[str, Any]], cfg: dict[str, Any], now: float, incumbent: str | None
) -> list[dict[str, Any]]:
    for item in candidates:
        stats = metrics(store.samples(item["scope"], now - cfg["window_seconds"]), now, cfg)
        item["metrics"] = asdict(stats)
        quota = None
        if item["options"].get("rpd"):
            from services.ai_adaptive_policy import day_start

            used = len(
                store.samples(
                    item["scope"],
                    day_start(
                        now,
                        item["options"].get(
                            "timezone",
                            "America/Los_Angeles" if item["provider"] == "gemini" else "UTC",
                        ),
                    ),
                )
            )
            quota = max(0.0, 1.0 - used / item["options"]["rpd"])
        item["score"] = score(stats, cfg, quota=quota, cost=item["options"].get("output_price"))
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


def reevaluate(ordered: list[dict[str, Any]], cfg: dict[str, Any]) -> None:
    """A single shared, paced exploration slot uses normal traffic, never shadow calls."""
    if (
        cfg["mode"] != "auto"
        or len(ordered) < 2
        or ordered[0]["metrics"]["count"] < cfg["minimum_samples"]
        or any(e.get("recovery_probe") for e in ordered)
    ):
        return
    now = time.time()
    with store.transaction() as db:
        control = store.state(db, "exploration")
        if control.get("next", 0) > now:
            return
        alternatives = ordered[1:]

        def latest(entry: dict[str, Any]) -> float:
            row = db.execute(
                "SELECT MAX(started) FROM ai_router_samples WHERE scope=?", (entry["scope"],)
            ).fetchone()
            return float(row[0] or 0)

        candidate = min(
            alternatives, key=lambda entry: (latest(entry), entry["options"]["priority"])
        )
        store.save_state(db, "exploration", {"next": now + cfg["cooldown_seconds"]})
        ordered.remove(candidate)
        candidate["reevaluation"] = True
        ordered.insert(0, candidate)


def selection_reason(
    entry: dict[str, Any], cfg: dict[str, Any], incumbent: str | None, attempts: int
) -> str:
    if attempts:
        return "fallback"
    if entry.get("reevaluation"):
        reason = "reevaluation"
    elif entry["metrics"]["count"] < cfg["minimum_samples"]:
        reason = "cold_start"
    else:
        reason = cfg["mode"] + "_score"
    return "switch_" + reason if incumbent and entry["scope"] != incumbent else reason


def _ordered_candidates(
    router: Any, config: Any, cfg: dict[str, Any]
) -> tuple[list[dict[str, Any]], str | None]:
    eligible = []
    for item in entries(router):
        key = router._resolve_entry_api_key(item)
        if not key or (getattr(config, "tools", None) and not item["options"].get("tools", True)):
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
        finally:
            db.close()
        if runtime["status"] != "CLOSED" and (
            runtime["until"] > time.time() or runtime.get("lease_until", 0) > time.time()
        ):
            continue
        item["recovery_probe"] = runtime["status"] != "CLOSED"
        eligible.append(item)
    db = get_connection()
    try:
        incumbent = store.state(db, "selection").get("scope")
    finally:
        db.close()
    ordered = ranking(eligible, cfg, time.time(), incumbent)
    ordered.sort(key=lambda entry: not entry.get("recovery_probe", False))
    try:
        reevaluate(ordered, cfg)
    except Exception:
        logger.warning("adaptive_reevaluation_unavailable")
    return ordered, incumbent


def _category(error: ProviderError | None) -> str:
    if error is None:
        return ""
    category = {"quota": "rate_limit", "policy_denied": "permission"}.get(
        error.category, error.category
    )
    if category in {
        "timeout",
        "server",
        "rate_limit",
        "auth",
        "permission",
        "invalid_response",
        "tool_protocol",
    }:
        return category
    return "internal" if category == "unknown" else "invalid_request"


def _safe_finish(
    sample: str, success: bool, latency: float, category: str, **metadata: Any
) -> None:
    try:
        store.finish(sample, success, latency, category, **metadata)
    except Exception:
        logger.warning("adaptive_metrics_write_failed")


def _record_outcome(
    sample: str,
    response: Any,
    error: ProviderError | None,
    entry: dict[str, Any],
    config: Any,
    started: float,
) -> tuple[bool, ProviderError | None]:
    valid = error is None and response is not None and valid_response(response, config)
    tool_used = bool(
        response is not None
        and any(
            getattr(p, "function_call", None) is not None
            for c in (getattr(response, "candidates", []) or [])
            for p in (getattr(c.content, "parts", []) or [])
        )
    )
    if response is not None and not valid and error is None:
        error = ProviderError(
            "tool_protocol" if tool_used else "invalid_response",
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
    _safe_finish(
        sample,
        valid,
        time.monotonic() - started,
        _category(error) if not valid else "",
        input_tokens=incoming,
        output_tokens=outgoing,
        cost=cost,
        retry_after=getattr(error, "retry_after", None),
        daily_quota=getattr(error, "daily_quota", False),
        tool_used=tool_used,
    )
    return valid, error


def _attempt(
    router: Any,
    entry: dict[str, Any],
    contents: Any,
    config: Any,
    business_id: int | None,
    request_id: str | None,
    idempotency_key: str | None,
    limit: float,
    cfg: dict[str, Any],
    reason: str,
) -> tuple[Any | None, int, ProviderError | None]:
    from services.ai_timeouts import attempt_timeout

    started = time.monotonic()
    sample = None
    used = 0
    token = single_attempt.set(True)
    try:
        if attempt_timeout(entry["provider"], cfg, limit - time.monotonic()) is None:
            return None, 0, None
        sample = store.reserve(
            entry["scope"],
            entry["provider"],
            entry["model"],
            business_id,
            bool(getattr(config, "tools", None)),
            entry["options"],
            reason,
            reserved_tokens=max(1, len(str(contents)) // 2)
            + int(getattr(config, "max_output_tokens", 1024) or 1024),
        )
        if sample is None:
            return None, 0, None
        provider = router._instantiate_provider(entry["provider"])
        timeout = attempt_timeout(entry["provider"], cfg, limit - time.monotonic())
        if provider is None or timeout is None:
            store.discard(sample)
            return None, 0, None
        attempt_limit = min(limit, time.monotonic() + timeout)
        used = 1
        response, attempts, error = provider.generate(
            contents,
            config,
            business_id=business_id,
            request_id=request_id,
            api_key=entry["key"],
            timeout_s=timeout,
            deadline_s=limit,
            idempotency_key=idempotency_key,
            model=entry["model"],
        )
        used = router._safe_attempts(attempts)
        error = classify_provider_error(error) if error is not None else None
        if error is not None and error.category in {"configuration", "budget"} and used == 0:
            store.discard(sample)
            return None, 0, error
        if time.monotonic() > attempt_limit:
            response = None
            error = ProviderError("timeout", "AttemptTimeout", fallback_next_provider=True)
        valid, error = _record_outcome(sample, response, error, entry, config, started)
        return response if valid else None, used, error
    except Exception as exc:
        error = (
            ProviderError(
                "timeout", "Timeout", retry_same_provider=True, fallback_next_provider=True
            )
            if isinstance(exc, TimeoutError)
            else router._classify_unexpected_exception(exc)
        )
        if sample:
            _safe_finish(sample, False, time.monotonic() - started, _category(error))
        logger.warning("adaptive_attempt_failed type=%s", type(exc).__name__)
        return None, used, error
    finally:
        single_attempt.reset(token)


def _remember_selection(entry: dict[str, Any], reason: str) -> None:
    try:
        with store.transaction() as db:
            store.save_state(
                db,
                "selection",
                {
                    "scope": entry["scope"],
                    "provider": entry["provider"],
                    "model": entry["model"],
                    "reason": reason,
                },
            )
    except Exception:
        logger.warning("adaptive_selection_write_failed")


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
    # Model choice comes from the reviewed per-provider entries, never a cross-provider override.
    cfg = store.load_config()
    ordered, incumbent = _ordered_candidates(router, config, cfg)
    attempts = 0
    last = ProviderError("unknown", "NoProvidersAvailable")
    with request_budget() as limit:
        queue = list(ordered)
        for entry in queue:
            if limit - time.monotonic() <= 0:
                break
            reason = selection_reason(entry, cfg, incumbent, attempts)
            response, used, error = _attempt(
                router,
                entry,
                contents,
                config,
                business_id,
                request_id,
                idempotency_key,
                limit,
                cfg,
                reason,
            )
            attempts += used
            if response is not None:
                _remember_selection(entry, reason)
                return response, attempts, None
            if error is not None:
                last = error
                if (
                    error.retry_same_provider
                    and not entry.get("retried")
                    and _category(error) in {"server", "timeout"}
                ):
                    queue.append({**entry, "retried": True})
        with store.transaction() as db:
            store.incident(db, "service", "CRITICO", "all_unavailable", time.time())
    return None, attempts, last
