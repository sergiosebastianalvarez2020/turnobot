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
from services.ai_timeouts import provider_timeouts


@contextmanager
def transaction() -> Iterator[Any]:
    db = get_connection()
    try:
        from services.ai_request_budget import remaining

        lock_ms = max(1, min(200, int(remaining() * 1000)))
        if get_backend() != "postgresql":
            db.execute(f"PRAGMA busy_timeout = {lock_ms}")
        db.execute("BEGIN IMMEDIATE")
        if get_backend() == "postgresql":
            # Short transaction only: never hold a database lock during HTTP/SMTP.
            db.execute(f"SET LOCAL lock_timeout = '{lock_ms}ms'")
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
    document = json.loads(row[0]) if row else {}
    return {**DEFAULTS, **document, "provider_timeouts": provider_timeouts(document)}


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
    cursor = db.execute(
        "INSERT INTO ai_router_state(scope,document) VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET document=excluded.document RETURNING scope",
        (scope, json.dumps(value)),
    )
    cursor.fetchall()


def scope_for(provider: str, model: str, credential: str, group: str = "") -> str:
    """An explicit project group can join quotas shared by multiple API keys."""
    digest = hashlib.sha256((group or credential).encode()).hexdigest()
    return hashlib.sha256((provider + ":" + model + ":" + digest).encode()).hexdigest()


def _active_incident(db: Any, scope: str):
    return db.execute(
        "SELECT id,severity FROM ai_router_incidents WHERE scope=? AND resolved IS NULL", (scope,)
    ).fetchone()


def _update_active_incident(db: Any, row: Any, severity: str, reason: str) -> tuple[str, str]:
    identifier, current_severity = row[0], row[1]
    if current_severity == "CRITICO":
        severity = "CRITICO"
    elif severity == "CRITICO":
        db.execute(
            "UPDATE ai_router_incidents SET severity=?,reason=? WHERE id=?",
            (severity, reason, identifier),
        )
    return identifier, severity


def _reopen_or_create_incident(
    db: Any, scope: str, severity: str, reason: str, now: float
) -> tuple[str, str]:
    recent = db.execute(
        "SELECT id,severity FROM ai_router_incidents WHERE scope=? AND resolved>=? ORDER BY started DESC LIMIT 1",
        (scope, now - configuration(db)["cooldown_seconds"]),
    ).fetchone()
    if recent is None:
        identifier = uuid.uuid4().hex
        db.execute(
            "INSERT INTO ai_router_incidents(id,scope,started,severity,reason) VALUES (?,?,?,?,?)",
            (identifier, scope, now, severity, reason),
        )
        return identifier, severity
    identifier = recent[0]
    if recent[1] == "CRITICO":
        severity = "CRITICO"
    db.execute(
        "UPDATE ai_router_incidents SET resolved=NULL,severity=?,reason=? WHERE id=?",
        (severity, reason, identifier),
    )
    db.execute(
        "UPDATE ai_router_alerts SET status='cancelled' WHERE incident_id=? AND severity='RECUPERACION' AND status='queued'",
        (identifier,),
    )
    return identifier, severity


def _queue_incident_alert(db: Any, scope: str, identifier: str, severity: str, now: float) -> None:
    if severity not in configuration(db)["alerts"]:
        return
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
        (uuid.uuid4().hex, identifier, severity, now),
    )
    db.execute(
        "UPDATE ai_router_alerts SET status='queued',available=? WHERE incident_id=? AND severity=? AND status='cancelled'",
        (now, identifier, severity),
    )


def incident(db: Any, scope: str, severity: str, reason: str, now: float) -> None:
    row = _active_incident(db, scope)
    if row:
        iid, severity = _update_active_incident(db, row, severity, reason)
    else:
        iid, severity = _reopen_or_create_incident(db, scope, severity, reason, now)
    _queue_incident_alert(db, scope, iid, severity, now)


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
            db.execute(
                "UPDATE ai_router_alerts SET status='queued',available=? WHERE incident_id=? AND severity='RECUPERACION' AND status='cancelled'",
                (now, iid),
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
        if not _prepare_circuit_probe(value, now):
            return None
        zone = options.get("timezone", "America/Los_Angeles" if provider == "gemini" else "UTC")
        value["timezone"] = zone
        if not _within_quota(db, scope, options, now, reserved_tokens, zone):
            return None
        sample = uuid.uuid4().hex
        value["lease"] = sample if value["status"] == "HALF_OPEN" else value.get("lease", "")
        save_state(db, scope, value)
        db.execute(
            "INSERT INTO ai_router_samples(id,scope,provider,model,business_id,started,tools,reserved_tokens,reason) VALUES (?,?,?,?,?,?,?,?,?)",
            (sample, scope, provider, model, business_id, now, int(tools), reserved_tokens, reason),
        )
        return sample


def _prepare_circuit_probe(value: dict[str, Any], now: float) -> bool:
    if value["status"] == "CLOSED":
        return True
    if now < value.get("lease_until", 0):
        return False
    value.update(status="HALF_OPEN", lease=uuid.uuid4().hex, lease_until=now + 31)
    return True


def _within_quota(
    db: Any, scope: str, options: dict[str, Any], now: float, reserved_tokens: int, zone: str
) -> bool:
    limits = (
        (options.get("rpd"), day_start(now, zone), False),
        (options.get("rpm"), now - 60, False),
        (options.get("tpm"), now - 60, True),
    )
    for limit, since, token_limit in limits:
        if limit is None:
            continue
        row = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(CASE WHEN finished IS NULL THEN reserved_tokens ELSE input_tokens+output_tokens END),0) FROM ai_router_samples WHERE scope=? AND started>=?",
            (scope, since),
        ).fetchone()
        consumed = row[1] if token_limit else row[0]
        requested = reserved_tokens if token_limit else 1
        if consumed + requested > limit:
            return False
    return True


def discard(sample: str) -> None:
    """Release an unsent reservation and its own recovery lease atomically."""
    with transaction() as db:
        row = db.execute(
            "SELECT scope FROM ai_router_samples WHERE id=? AND finished IS NULL", (sample,)
        ).fetchone()
        if row is None:
            return
        value = state(db, row[0])
        if value.get("lease") == sample:
            value.update(lease="", lease_until=0.0)
            save_state(db, row[0], value)
        db.execute("DELETE FROM ai_router_samples WHERE id=? AND finished IS NULL", (sample,))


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
    tool_used: bool | None = None,
) -> None:
    now = time.time() if now is None else now
    with transaction() as db:
        sample_row = _unfinished_sample(db, sample)
        if sample_row is None:
            return
        scope, tool_flag = _record_sample_and_rollup(
            db, sample_row, sample, success, latency, input_tokens, output_tokens, cost, tool_used
        )
        config = configuration(db)
        _write_sample_result(
            db, sample, success, latency, input_tokens, output_tokens, cost, error, now
        )
        value = state(db, scope)
        # A late HTTP completion may not close another process's recovery lease.
        owns = _owns_circuit_lease(value, sample)
        if success and owns:
            _close_circuit_after_success(db, scope, value, now)
        elif not success and owns:
            _open_circuit_after_failure(
                db, scope, value, config, error, daily_quota, retry_after, now
            )
        save_state(db, scope, value)


_TRANSIENT_ERRORS = {"timeout", "server", "rate_limit", "invalid_response", "tool_protocol"}


def _unfinished_sample(db: Any, sample: str):
    row = db.execute(
        "SELECT scope,finished,provider,model,business_id,started,tools,reason FROM ai_router_samples WHERE id=?",
        (sample,),
    ).fetchone()
    if row is None or row[1] is not None:
        return None
    return row


def _record_sample_and_rollup(
    db: Any,
    row: Any,
    sample: str,
    success: bool,
    latency: float,
    input_tokens: int,
    output_tokens: int,
    cost: float | None,
    tool_used: bool | None,
) -> tuple[str, int]:
    scope = row[0]
    tool_flag = int(tool_used) if tool_used is not None else row[6]
    db.execute("UPDATE ai_router_samples SET tools=? WHERE id=?", (tool_flag, sample))
    day = time.strftime("%Y-%m-%d", time.gmtime(row[5]))
    rollup_id = hashlib.sha256(f"{scope}:{row[4]}:{day}".encode()).hexdigest()
    _upsert_daily_rollup(
        db, rollup_id, row, day, success, latency, input_tokens, output_tokens, cost, tool_flag
    )
    return scope, tool_flag


def _upsert_daily_rollup(
    db, rollup_id, row, day, success, latency, input_tokens, output_tokens, cost, tool_flag
):
    db.execute(
        """INSERT INTO ai_router_daily(id,scope,provider,model,business_id,day,requests,successes,input_tokens,output_tokens,cost,latency_sum,tool_requests,tool_successes,switches)
        VALUES (?,?,?,?,?,?,1,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
        requests=ai_router_daily.requests+1,successes=ai_router_daily.successes+excluded.successes,
        input_tokens=ai_router_daily.input_tokens+excluded.input_tokens,output_tokens=ai_router_daily.output_tokens+excluded.output_tokens,
        cost=ai_router_daily.cost+excluded.cost,latency_sum=ai_router_daily.latency_sum+excluded.latency_sum,
        tool_requests=ai_router_daily.tool_requests+excluded.tool_requests,tool_successes=ai_router_daily.tool_successes+excluded.tool_successes,
        switches=ai_router_daily.switches+excluded.switches""",
        (
            rollup_id,
            row[0],
            row[2],
            row[3],
            row[4],
            day,
            int(success),
            max(0, input_tokens),
            max(0, output_tokens),
            cost or 0,
            max(0, latency),
            tool_flag,
            int(success and tool_flag),
            int(row[7].startswith(("fallback", "switch_"))),
        ),
    )


def _write_sample_result(
    db, sample, success, latency, input_tokens, output_tokens, cost, error, now
):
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


def _owns_circuit_lease(value: dict[str, Any], sample: str) -> bool:
    return (value["status"] == "CLOSED" and value.get("lease", "") == "") or value.get(
        "lease"
    ) == sample


def _close_circuit_after_success(db, scope, value, now):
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


def _open_circuit_after_failure(db, scope, value, config, error, daily_quota, retry_after, now):
    if error in _TRANSIENT_ERRORS:
        value["failures"] += 1
    if error in {"auth", "permission"}:
        value.update(status="SUSPENDED", until=now + 86400)
        incident(db, scope, "CRITICO", error, now)
    elif _should_open_circuit(value, config, error, daily_quota):
        _set_open_circuit(db, scope, value, config, error, daily_quota, retry_after, now)
    value.update(lease="", lease_until=0)


def _should_open_circuit(value, config, error, daily_quota):
    transient = error in _TRANSIENT_ERRORS
    return (
        daily_quota
        or error == "rate_limit"
        or (
            transient
            and (value["failures"] >= config["failures_to_open"] or value["status"] == "HALF_OPEN")
        )
    )


def _set_open_circuit(db, scope, value, config, error, daily_quota, retry_after, now):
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


def record_tool_outcome(success: bool) -> None:
    """Track internal execution failures separately from provider/business outcomes."""
    with transaction() as db:
        value = state(db, "tools")
        if success:
            if not value["failures"]:
                return
            value["failures"] = 0
            recover(db, "tools", time.time())
        else:
            value["failures"] += 1
            if value["failures"] >= configuration(db)["failures_to_open"]:
                incident(db, "tools", "CRITICO", "tool_runtime", time.time())
        save_state(db, "tools", value)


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


def maintain(now: float | None = None) -> None:
    """Hourly bounded retention work using the existing worker, no extra daemon."""
    now = time.time() if now is None else now
    with transaction() as db:
        previous = state(db, "maintenance")
        if now < previous.get("next", 0):
            return
        cfg = configuration(db)
        db.execute(
            "DELETE FROM ai_router_samples WHERE id IN (SELECT id FROM ai_router_samples WHERE started<? ORDER BY started LIMIT 1000)",
            (now - cfg["retention_days"] * 86400,),
        )
        old = time.strftime("%Y-%m-%d", time.gmtime(max(0, now - 365 * 86400)))
        db.execute("DELETE FROM ai_router_daily WHERE day<?", (old,))
        db.execute(
            "DELETE FROM ai_router_alerts WHERE incident_id IN (SELECT id FROM ai_router_incidents WHERE resolved<?)",
            (now - 365 * 86400,),
        )
        db.execute("DELETE FROM ai_router_incidents WHERE resolved<?", (now - 365 * 86400,))
        save_state(db, "maintenance", {"next": now + 3600})
