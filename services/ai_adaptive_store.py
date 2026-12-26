"""Shared transactional state, reservations and incident outbox for the AI router."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from database.database import get_backend, get_connection
from services.ai_adaptive_policy import DEFAULTS, day_start, next_daily_reset


@contextmanager
def transaction() -> Iterator[Any]:
    db = get_connection()
    try:
        db.execute("BEGIN IMMEDIATE")
        if get_backend() == "postgresql":
            # Short transaction only: never hold a database lock during HTTP/SMTP.
            db.execute("SET LOCAL lock_timeout = '1000ms'")
            db.execute("SELECT pg_advisory_xact_lock(17290844)")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def configuration(db: Any) -> dict[str, Any]:
    row = db.execute("SELECT document FROM ai_router_config WHERE id=1").fetchone()
    return {**DEFAULTS, **(json.loads(row[0]) if row else {})}


def load_config() -> dict[str, Any]:
    db = get_connection()
    try:
        return configuration(db)
    finally:
        db.close()


def state(db: Any, scope: str) -> dict[str, Any]:
    row = db.execute("SELECT document FROM ai_router_state WHERE scope=?", (scope,)).fetchone()
    return (
        json.loads(row[0])
        if row
        else {
            "status": "CLOSED",
            "failures": 0,
            "opens": 0,
            "until": 0.0,
            "lease": "",
            "lease_until": 0.0,
        }
    )


def save_state(db: Any, scope: str, value: dict[str, Any]) -> None:
    db.execute(
        "INSERT INTO ai_router_state(scope,document) VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET document=excluded.document",
        (scope, json.dumps(value)),
    )


def scope_for(provider: str, model: str, credential: str, group: str = "") -> str:
    """An explicit project group can join quotas shared by multiple API keys."""
    digest = hashlib.sha256((group or credential).encode()).hexdigest()
    return hashlib.sha256((provider + ":" + model + ":" + digest).encode()).hexdigest()


def incident(db: Any, scope: str, severity: str, reason: str, now: float) -> None:
    row = db.execute(
        "SELECT id,severity FROM ai_router_incidents WHERE scope=? AND resolved IS NULL", (scope,)
    ).fetchone()
    if row:
        iid = row[0]
        if severity == "CRITICO" and row[1] != "CRITICO":
            db.execute("UPDATE ai_router_incidents SET severity=? WHERE id=?", (severity, iid))
    else:
        iid = uuid.uuid4().hex
        db.execute(
            "INSERT INTO ai_router_incidents(id,scope,started,severity,reason) VALUES (?,?,?,?,?)",
            (iid, scope, now, severity, reason),
        )
    if severity in configuration(db)["alerts"]:
        if (
            scope != "service"
            and db.execute(
                "SELECT 1 FROM ai_router_incidents WHERE scope='service' AND resolved IS NULL"
            ).fetchone()
        ):
            return
        if scope == "service":
            db.execute(
                "UPDATE ai_router_alerts SET status='cancelled' WHERE status='queued' AND incident_id IN (SELECT id FROM ai_router_incidents WHERE scope<>'service' AND resolved IS NULL)"
            )
        db.execute(
            "INSERT INTO ai_router_alerts(id,incident_id,severity,available) VALUES (?,?,?,?) ON CONFLICT(incident_id,severity) DO NOTHING",
            (uuid.uuid4().hex, iid, severity, now),
        )


def recover(db: Any, scope: str, now: float) -> None:
    for row in db.execute(
        "SELECT id FROM ai_router_incidents WHERE scope=? AND resolved IS NULL", (scope,)
    ).fetchall():
        iid = row[0]
        db.execute("UPDATE ai_router_incidents SET resolved=? WHERE id=?", (now, iid))
        sent = db.execute(
            "SELECT 1 FROM ai_router_alerts WHERE incident_id=? AND status='sent' AND severity<>'RECUPERACION'",
            (iid,),
        ).fetchone()
        # Unsent incidents must not later send stale alerts after recovery.
        db.execute(
            "UPDATE ai_router_alerts SET status='cancelled' WHERE incident_id=? AND status='queued'",
            (iid,),
        )
        if sent and "RECUPERACION" in configuration(db)["alerts"]:
            db.execute(
                "INSERT INTO ai_router_alerts(id,incident_id,severity,available) VALUES (?,?,?,?) ON CONFLICT(incident_id,severity) DO NOTHING",
                (uuid.uuid4().hex, iid, "RECUPERACION", now),
            )


def reserve(
    scope: str,
    provider: str,
    model: str,
    business_id: int | None,
    tools: bool,
    options: dict[str, Any],
    reason: str,
    now: float | None = None,
    reserved_tokens: int = 0,
) -> str | None:
    now = time.time() if now is None else now
    with transaction() as db:
        value = state(db, scope)
        if value["status"] in {"SUSPENDED", "OPEN"} and now < value["until"]:
            return None
        if value["status"] != "CLOSED":
            if now < value.get("lease_until", 0):
                return None
            value.update(status="HALF_OPEN", lease=uuid.uuid4().hex, lease_until=now + 31)
        zone = options.get("timezone", "America/Los_Angeles" if provider == "gemini" else "UTC")
        value["timezone"] = zone
        for limit, since, token_limit in [
            (options.get("rpd"), day_start(now, zone), False),
            (options.get("rpm"), now - 60, False),
            (options.get("tpm"), now - 60, True),
        ]:
            if limit is None:
                continue
            row = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(CASE WHEN finished IS NULL THEN reserved_tokens ELSE input_tokens+output_tokens END),0) FROM ai_router_samples WHERE scope=? AND started>=?",
                (scope, since),
            ).fetchone()
            consumed = row[1] if token_limit else row[0]
            if consumed + (reserved_tokens if token_limit else 1) > limit:
                return None
        sample = uuid.uuid4().hex
        value["lease"] = sample if value["status"] == "HALF_OPEN" else value.get("lease", "")
        save_state(db, scope, value)
        db.execute(
            "INSERT INTO ai_router_samples(id,scope,provider,model,business_id,started,tools,reserved_tokens,reason) VALUES (?,?,?,?,?,?,?,?,?)",
            (sample, scope, provider, model, business_id, now, int(tools), reserved_tokens, reason),
        )
        return sample


def finish(
    sample: str,
    success: bool,
    latency: float,
    error: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost: float | None = None,
    retry_after: float | None = None,
    daily_quota: bool = False,
    now: float | None = None,
) -> None:
    now = time.time() if now is None else now
    with transaction() as db:
        row = db.execute(
            "SELECT scope,finished FROM ai_router_samples WHERE id=?", (sample,)
        ).fetchone()
        if row is None or row[1] is not None:
            return
        scope = row[0]
        config = configuration(db)
        db.execute(
            "UPDATE ai_router_samples SET finished=?,success=?,latency=?,input_tokens=?,output_tokens=?,cost=?,error=? WHERE id=?",
            (
                now,
                int(success),
                latency,
                max(0, input_tokens),
                max(0, output_tokens),
                cost,
                error,
                sample,
            ),
        )
        value = state(db, scope)
        # A late HTTP completion may not close another process's recovery lease.
        owns = value.get("lease") in ("", sample)
        if success and owns:
            value.update(
                failures=0,
                opens=max(0, value["opens"] - 1),
                status="CLOSED",
                until=0,
                lease="",
                lease_until=0,
            )
            recover(db, scope, now)
            recover(db, "service", now)
        elif not success and owns:
            transient = error in {
                "timeout",
                "server",
                "rate_limit",
                "invalid_response",
                "tool_protocol",
            }
            if transient:
                value["failures"] += 1
            if error in {"auth", "permission"}:
                value.update(status="SUSPENDED", until=now + 86400)
                incident(db, scope, "CRITICO", error, now)
            elif (
                daily_quota
                or error == "rate_limit"
                or (
                    transient
                    and (
                        value["failures"] >= config["failures_to_open"]
                        or value["status"] == "HALF_OPEN"
                    )
                )
            ):
                value["opens"] += 1
                delay = min(
                    config["max_cooldown_seconds"],
                    config["cooldown_seconds"] * 2 ** min(value["opens"] - 1, 16),
                )
                until = (
                    next_daily_reset(now, value.get("timezone", "America/Los_Angeles"))
                    if daily_quota
                    else now + max(delay, retry_after or 0)
                )
                value.update(status="OPEN", until=until)
                incident(
                    db,
                    scope,
                    "CRITICO" if error == "tool_protocol" else "IMPORTANTE",
                    "daily_quota" if daily_quota else error,
                    now,
                )
            value.update(lease="", lease_until=0)
        save_state(db, scope, value)


def samples(scope: str | None = None, since: float = 0) -> list[dict[str, Any]]:
    db = get_connection()
    try:
        sql = "SELECT * FROM ai_router_samples WHERE started>=?"
        params: tuple[Any, ...] = (since,)
        if scope:
            sql += " AND scope=?"
            params += (scope,)
        return [
            dict(row)
            for row in db.execute(sql + " ORDER BY started DESC LIMIT 10000", params).fetchall()
        ]
    finally:
        db.close()
