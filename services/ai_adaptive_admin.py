"""Validated platform administration and bounded, prompt-free monitoring views."""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import asdict
from typing import Any
from zoneinfo import ZoneInfo

from database.database import get_connection
from services import ai_adaptive_policy as policy
from services import ai_adaptive_store as store
from services.ai_request_budget import remaining, within_budget
from services.ai_timeouts import TIMEOUT_LIMITS, attempt_timeout


@within_budget
def probe(identifier: int) -> bool:
    """Explicit synthetic probe; never bypass quota reservations or circuit leases."""
    from google.genai import types

    from services.ai_adaptive import usage, valid_response
    from services.ai_config import get_decrypted_api_key
    from services.ai_request_budget import request_budget, single_attempt
    from services.ai_router import AIProviderRouter

    db = get_connection()
    try:
        row = db.execute(
            "SELECT provider,model,credential_id,document FROM ai_router_models WHERE id=?",
            (identifier,),
        ).fetchone()
    finally:
        db.close()
    if not row or row[2] is None:
        raise ValueError("Elegí una credencial existente para probar el modelo")
    key = get_decrypted_api_key(row[2])
    if not key:
        raise ValueError("No se pudo resolver la credencial")
    provider = AIProviderRouter._PROVIDER_CLASSES[row[0]]()
    options = json.loads(row[3])
    scope = store.scope_for(
        row[0], policy.effective_model(row[1]), key, options.get("quota_group", "")
    )
    cfg = store.load_config()
    if attempt_timeout(row[0], cfg, remaining()) is None:
        return False
    sample = store.reserve(
        scope, row[0], row[1], None, False, options, "manual_probe", reserved_tokens=128
    )
    if sample is None:
        return False
    config = types.GenerateContentConfig(
        max_output_tokens=64,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    token = single_attempt.set(True)
    start = time.monotonic()
    try:
        with request_budget() as limit:
            timeout = attempt_timeout(row[0], cfg, limit - time.monotonic())
            if timeout is None:
                store.discard(sample)
                return False
            attempt_limit = min(limit, time.monotonic() + timeout)
            probe_contents = [
                types.Content(
                    role="user", parts=[types.Part.from_text(text="Responde solamente OK.")]
                )
            ]
            from services.ai_data_boundary import is_safe_provider_request

            if not is_safe_provider_request(probe_contents, config):
                store.discard(sample)
                return False
            response, attempts, error = provider.generate(
                probe_contents,
                config,
                api_key=key,
                model=row[1],
                timeout_s=timeout,
                deadline_s=limit,
            )
            if error and error.category in {"configuration", "budget"} and attempts == 0:
                store.discard(sample)
                return False
            if time.monotonic() > attempt_limit:
                from services.ai_providers.base import ProviderError

                error = ProviderError("timeout", "AttemptTimeout", fallback_next_provider=True)
            valid = error is None and response is not None and valid_response(response, config)
            incoming, outgoing = usage(response)
            category = (
                {"quota": "rate_limit", "policy_denied": "permission"}.get(
                    error.category, error.category
                )
                if error
                else "invalid_response"
            )
            store.finish(
                sample,
                valid,
                time.monotonic() - start,
                category if not valid else "",
                incoming,
                outgoing,
                retry_after=getattr(error, "retry_after", None),
                daily_quota=getattr(error, "daily_quota", False),
            )
            return valid
    except Exception:
        store.finish(sample, False, time.monotonic() - start, "internal")
        return False
    finally:
        single_attempt.reset(token)


def save_config(document: dict[str, Any]) -> None:
    validated = policy.validate_config(document)
    with store.transaction() as db:
        db.execute(
            "INSERT INTO ai_router_config(id,document) VALUES (1,?) ON CONFLICT(id) DO UPDATE SET document=excluded.document",
            (json.dumps(validated),),
        )


def _validate_model_identity(provider: str, model: str) -> None:
    if (
        provider not in policy.INITIAL_PRIORITY
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}", model)
        or "://" in model
    ):
        raise ValueError("Proveedor o identificador de modelo inválido")


def _validate_model_options(document: dict[str, Any]) -> None:
    allowed = {
        "enabled",
        "authorized",
        "approved",
        "tools",
        "priority",
        "rpm",
        "tpm",
        "rpd",
        "input_price",
        "output_price",
        "timezone",
        "quota_group",
    }
    if set(document) - allowed:
        raise ValueError("Opción de modelo desconocida")
    for field in ("enabled", "authorized", "approved", "tools"):
        if field in document and type(document[field]) is not bool:
            raise ValueError("Estado inválido")
    for field in ("priority", "rpm", "tpm", "rpd", "input_price", "output_price"):
        if field not in document:
            continue
        value = document[field]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
            or value > 1e12
        ):
            raise ValueError("Límite inválido")
    ZoneInfo(document.get("timezone", "UTC"))
    quota_group = document.get("quota_group", "")
    if not isinstance(quota_group, str) or len(quota_group) > 64:
        raise ValueError("Grupo de cuota inválido")


def _persist_model(provider: str, model: str, document: dict[str, Any], credential_id: int | None):
    with store.transaction() as db:
        if (
            credential_id is not None
            and not db.execute(
                "SELECT 1 FROM platform_ai_providers WHERE id=? AND provider=?",
                (credential_id, provider),
            ).fetchone()
        ):
            raise ValueError("Credencial incompatible")
        found = db.execute(
            "SELECT id FROM ai_router_models WHERE provider=? AND model=?", (provider, model)
        ).fetchone()
        identifier = (
            found[0]
            if found
            else db.execute("SELECT COALESCE(MAX(id),0)+1 FROM ai_router_models").fetchone()[0]
        )
        db.execute(
            "INSERT INTO ai_router_models(id,provider,credential_id,model,document) VALUES (?,?,?,?,?) ON CONFLICT(provider,model) DO UPDATE SET credential_id=excluded.credential_id,document=excluded.document",
            (identifier, provider, credential_id, model, json.dumps(document)),
        )


def save_model(
    provider: str, model: str, document: dict[str, Any], credential_id: int | None = None
) -> None:
    document = {
        "enabled": False,
        "authorized": False,
        "approved": False,
        "tools": False,
        **document,
    }
    _validate_model_identity(provider, model)
    _validate_model_options(document)
    _persist_model(provider, model, document, credential_id)


def _recommendation(cfg: dict[str, Any], selection: dict[str, Any]) -> str:
    """Read the current routing policy without taking an exploration/probe lease."""
    from services import ai_adaptive as adaptive
    from services.ai_router import AIProviderRouter

    router = AIProviderRouter()
    candidates = []
    db = get_connection()
    try:
        for entry in adaptive.entries(router):
            key = router._resolve_entry_api_key(entry)
            if not key:
                continue
            entry["scope"] = store.scope_for(
                entry["provider"],
                policy.effective_model(entry["model"]),
                key,
                entry["options"].get("quota_group", ""),
            )
            runtime = store.state(db, entry["scope"])
            if (
                runtime["status"] != "CLOSED"
                and max(runtime["until"], runtime.get("lease_until", 0)) > time.time()
            ):
                continue
            candidates.append(entry)
    finally:
        db.close()
    ranked = adaptive.ranking(candidates, cfg, time.time(), selection.get("scope"))
    return (
        ranked[0]["provider"] + " / " + ranked[0]["model"]
        if ranked
        else "Sin proveedores disponibles"
    )


def _provider_snapshot(
    db: Any,
    scope: str,
    samples: list[dict[str, Any]],
    models: list[dict[str, Any]],
    cfg: dict[str, Any],
    now: float,
    start: float,
) -> dict[str, Any]:
    stats = policy.metrics(
        samples, now, {**cfg, "window_seconds": max(cfg["window_seconds"], now - start)}
    )
    runtime = store.state(db, scope)
    options: dict[str, Any] = next(
        (
            json.loads(m["document"])
            for m in models
            if m["provider"] == samples[0]["provider"] and m["model"] == samples[0]["model"]
        ),
        {},
    )
    limits = {**policy.MODEL_LIMITS.get(policy.effective_model(samples[0]["model"]), {}), **options}
    if options.get("enabled") is False or options.get("authorized") is False:
        runtime["status"] = "DISABLED"
    reset_zone = limits.get(
        "timezone", "America/Los_Angeles" if samples[0]["provider"] == "gemini" else "UTC"
    )
    used = db.execute(
        "SELECT COUNT(*) FROM ai_router_samples WHERE scope=? AND started>=?",
        (scope, policy.day_start(now, reset_zone)),
    ).fetchone()[0]
    return {
        "provider": samples[0]["provider"],
        "model": samples[0]["model"],
        "scope": scope,
        "score": policy.score(stats, cfg),
        "metrics": asdict(stats),
        "state": runtime,
        "requests": len(samples),
        "tokens": sum(s["input_tokens"] + s["output_tokens"] for s in samples),
        "cost": sum(s["cost"] or 0 for s in samples),
        "last_error": next((s["error"] for s in samples if s["error"]), ""),
        "quota_remaining": max(0, limits["rpd"] - used) if limits.get("rpd") is not None else None,
        "tone": "DEGRADED"
        if runtime["status"] == "CLOSED" and runtime["failures"]
        else runtime["status"],
    }


def _canonical_provider_model(provider: str, model: str) -> str:
    if provider == "gemini" and model == "gemini-3.5-flash":
        return "gemini-3.5-flash-lite"
    return model


def _disable_provider_rows(providers: list[dict[str, Any]], provider: str) -> None:
    for existing in providers:
        if existing["provider"] == provider:
            existing["state"]["status"] = "DISABLED"
            existing["tone"] = "DISABLED"


def _append_configured_provider(
    providers: list[dict[str, Any]], provider: str, model: str, active: bool
) -> None:
    if any(item["provider"] == provider and item["model"] == model for item in providers):
        return
    status = "NO_DATA" if active else "DISABLED"
    providers.append(
        {
            "provider": provider,
            "model": model,
            "scope": "",
            "score": 50.0,
            "metrics": asdict(policy.Metrics()),
            "state": {"status": status, "until": 0},
            "requests": 0,
            "tokens": 0,
            "cost": 0.0,
            "last_error": "",
            "quota_remaining": None,
            "tone": status,
        }
    )


def _configured_provider_rows(db: Any, providers: list[dict[str, Any]]) -> None:
    configured = db.execute("SELECT provider,model,active FROM platform_ai_providers").fetchall()
    for source in configured:
        provider, raw_model, active = source[0], source[1], source[2]
        model = _canonical_provider_model(provider, raw_model)
        if not active:
            _disable_provider_rows(providers, provider)
        _append_configured_provider(providers, provider, model, active)


def _aggregate_rollups(rollups: list[dict[str, Any]]) -> dict[str, Any]:
    businesses: dict[str, dict[str, Any]] = {}
    daily: dict[str, dict[str, Any]] = {}
    distribution: dict[str, dict[str, Any]] = {}
    for row in rollups:
        b = businesses.setdefault(
            str(row["business_id"]), {"requests": 0, "tokens": 0, "cost": 0.0}
        )
        b["requests"] += row["requests"]
        b["tokens"] += row["input_tokens"] + row["output_tokens"]
        b["cost"] += row["cost"]
        d = daily.setdefault(
            row["day"],
            {
                "requests": 0,
                "tokens": 0,
                "success": 0,
                "errors": 0,
                "latency_sum": 0.0,
                "cost": 0.0,
                "switches": 0,
            },
        )
        d["requests"] += row["requests"]
        d["tokens"] += row["input_tokens"] + row["output_tokens"]
        d["success"] += row["successes"]
        d["errors"] += row["requests"] - row["successes"]
        for key in ["latency_sum", "cost", "switches"]:
            d[key] += row[key]
        provider = distribution.setdefault(
            row["provider"], {"requests": 0, "tokens": 0, "cost": 0.0}
        )
        provider["requests"] += row["requests"]
        provider["tokens"] += row["input_tokens"] + row["output_tokens"]
        provider["cost"] += row["cost"]
    totals = {
        key: sum(row[key] for row in rollups)
        for key in [
            "requests",
            "successes",
            "input_tokens",
            "output_tokens",
            "cost",
            "latency_sum",
            "switches",
        ]
    }
    return {
        "businesses": businesses,
        "daily": daily,
        "distribution": distribution,
        "average_latency": totals["latency_sum"] / totals["requests"]
        if totals["requests"]
        else None,
        "switches": totals["switches"],
        "requests": totals["requests"],
        "tokens": totals["input_tokens"] + totals["output_tokens"],
        "success_rate": totals["successes"] / totals["requests"] if totals["requests"] else None,
        "estimated_cost": totals["cost"],
    }


def snapshot(days: int = 1, start: float | None = None, end: float | None = None) -> dict[str, Any]:
    now = time.time()
    start = max(
        now - 365 * 86400,
        start if start is not None else policy.day_start(now, "UTC") - (days - 1) * 86400,
    )
    end = min(now, end if end is not None else now)
    if start > end:
        raise ValueError("Período inválido")
    cfg = store.load_config()
    rows = [s for s in store.samples(since=start) if s["started"] <= end]
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(row["scope"], []).append(row)
    db = get_connection()
    try:
        models = [
            dict(row)
            for row in db.execute(
                "SELECT * FROM ai_router_models ORDER BY provider,model"
            ).fetchall()
        ]
        incidents = [
            dict(row)
            for row in db.execute(
                "SELECT * FROM ai_router_incidents ORDER BY started DESC LIMIT 200"
            ).fetchall()
        ]
        alerts = [
            dict(row)
            for row in db.execute(
                "SELECT id,incident_id,severity,status,attempts,available FROM ai_router_alerts ORDER BY available DESC LIMIT 200"
            ).fetchall()
        ]
        selection = store.state(db, "selection")
        providers = [
            _provider_snapshot(db, scope, samples, models, cfg, now, start)
            for scope, samples in groups.items()
        ]
        _configured_provider_rows(db, providers)
        rollups = [
            dict(row)
            for row in db.execute(
                "SELECT * FROM ai_router_daily WHERE day>=? AND day<=?",
                (
                    time.strftime("%Y-%m-%d", time.gmtime(start)),
                    time.strftime("%Y-%m-%d", time.gmtime(end)),
                ),
            ).fetchall()
        ]
        return {
            "config": cfg,
            "timeout_limits": TIMEOUT_LIMITS,
            "providers": providers,
            "models": [{**m, "options": json.loads(m["document"])} for m in models],
            "selection": selection,
            "recommended": _recommendation(cfg, selection),
            "incidents": incidents,
            "alerts": alerts,
            **_aggregate_rollups(rollups),
            "active_incidents": sum(i["resolved"] is None for i in incidents),
        }
    finally:
        db.close()
