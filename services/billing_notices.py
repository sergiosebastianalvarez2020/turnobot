"""Lectura y planificación de avisos sobre el libro financiero de A-15.7."""

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from database import database as db
from email_validation import is_valid_email
from services import billing
from services.billing_notice_policy import (
    ARGENTINA,
    Decision,
    ExceptionRule,
    NoticePolicy,
    Obligation,
    evaluate,
)

EVENT_LOOKUP_SQL = (
    "SELECT id, request_json FROM billing_notice_events WHERE business_id = ? AND operation_key = ?"
)
OPERATION_KEY_CONFLICT = "La clave ya identifica otra operación"
HOLD_LOOKUP_SQL = "SELECT active FROM billing_financial_holds WHERE business_id = ?"
LOCAL_DATE_FORMAT = "%d/%m/%Y"


def get_connection() -> Any:
    return db.get_connection()


def _stamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Se requiere zona horaria")
    return value.astimezone(UTC).isoformat(timespec="seconds")


def _parse(value: Any) -> datetime:
    parsed = billing._to_datetime(value)
    if parsed is None:
        raise ValueError("Fecha requerida")
    return parsed


def _policy(conn: Any) -> NoticePolicy:
    row = conn.execute(
        "SELECT policy_json FROM billing_notice_policies ORDER BY version DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return NoticePolicy()
    data = json.loads(row["policy_json"])
    data["offsets"] = tuple(data["offsets"])
    return NoticePolicy(**data)


def update_policy(policy: NoticePolicy, actor: dict[str, Any], reason: str) -> None:
    if len(reason.strip()) < 3 or actor.get("id") is None:
        raise ValueError("Se requieren actor y motivo")
    with billing._write_tx(None) as conn:
        current = _policy(conn)
        if policy.version != current.version + 1:
            raise ValueError("La versión de política cambió")
        conn.execute(
            "INSERT INTO billing_notice_policies "
            "(version, policy_json, reason, actor_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                policy.version,
                json.dumps(asdict(policy)),
                reason.strip(),
                actor["id"],
                _stamp(datetime.now(UTC)),
            ),
        )
        billing._audit(conn, actor, "billing_notice_policy_updated", reason, business_id=None)


def _rules(conn: Any, business_id: int) -> tuple[ExceptionRule, ...]:
    rows = conn.execute(
        "SELECT * FROM billing_notice_rules WHERE business_id = ?", (business_id,)
    ).fetchall()
    return tuple(_rule_from_row(row) for row in rows)


def _rule_from_row(row: Any) -> ExceptionRule:
    return ExceptionRule(
        starts_at=_parse(row["starts_at"]),
        ends_at=_parse(row["ends_at"]) if row["ends_at"] else None,
        charge_id=row["charge_id"],
        protect_suspension=bool(row["protect_suspension"]),
        suppress_notices=bool(row["suppress_notices"]),
        extended_due_at=_parse(row["extended_due_at"]) if row["extended_due_at"] else None,
    )


def _validate_rule_charge(
    conn: Any, business_id: int, charge_id: int | None, extension: str | None
) -> None:
    if charge_id is None:
        return
    charge = conn.execute(
        "SELECT due_at FROM billing_charges WHERE id = ? AND business_id = ?",
        (charge_id, business_id),
    ).fetchone()
    if charge is None:
        raise ValueError("Cargo inexistente para el comercio")
    if extension and _parse(extension) < _parse(charge["due_at"]):
        raise ValueError("La prórroga no puede adelantar el vencimiento")


def add_rule(
    business_id: int, rule: ExceptionRule, actor: dict[str, Any], reason: str, operation_key: str
) -> str:
    if business_id <= 0 or actor.get("id") is None or len(reason.strip()) < 3 or not operation_key:
        raise ValueError("Comercio, actor, motivo y clave son obligatorios")
    start = _stamp(rule.starts_at)
    end = _stamp(rule.ends_at) if rule.ends_at else None
    extension = _stamp(rule.extended_due_at) if rule.extended_due_at else None
    if end and end <= start:
        raise ValueError("La vigencia final debe ser posterior al inicio")
    if extension and rule.charge_id is None:
        raise ValueError("Una prórroga requiere un cargo")
    request_data = json.dumps(
        [
            start,
            end,
            extension,
            rule.charge_id,
            rule.protect_suspension,
            rule.suppress_notices,
            actor["id"],
            reason.strip(),
        ],
        ensure_ascii=False,
    )
    with billing._write_tx(business_id) as conn:
        prior = conn.execute(EVENT_LOOKUP_SQL, (business_id, operation_key)).fetchone()
        if prior:
            if prior["request_json"] != request_data:
                raise ValueError(OPERATION_KEY_CONFLICT)
            return str(prior["id"])
        _validate_rule_charge(conn, business_id, rule.charge_id, extension)
        rule_id = uuid4().hex
        created = _stamp(datetime.now(UTC))
        conn.execute(
            "INSERT INTO billing_notice_rules "
            "(id, business_id, charge_id, starts_at, ends_at, extended_due_at, "
            "protect_suspension, suppress_notices, reason, actor_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rule_id,
                business_id,
                rule.charge_id,
                start,
                end,
                extension,
                int(rule.protect_suspension),
                int(rule.suppress_notices),
                reason.strip(),
                actor["id"],
                created,
            ),
        )
        conn.execute(
            "INSERT INTO billing_notice_events "
            "(id, business_id, operation_key, request_json, event_type, actor_id, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rule_id,
                business_id,
                operation_key,
                request_data,
                "rule_added",
                actor["id"],
                reason.strip(),
                created,
            ),
        )
        billing._audit(conn, actor, "billing_notice_rule_added", reason, business_id=business_id)
        return rule_id


def _decision(conn: Any, business_id: int, now: datetime, *, preview: bool = False) -> Decision:
    summary = billing._current_summary(conn, business_id, now, now)
    charges = billing._charge_list_query(conn, {"business_id": business_id}, as_of=now)
    obligations = tuple(
        Obligation(int(c["id"]), _parse(c["due_at"]), int(c["outstanding_cents"]))
        for c in charges
        if c["outstanding_cents"] > 0
    )
    hold = conn.execute(
        "SELECT active, origin FROM billing_financial_holds WHERE business_id = ?", (business_id,)
    ).fetchone()
    sub = conn.execute(
        "SELECT operational_status FROM business_subscriptions WHERE business_id = ? "
        "AND commercial_status != 'canceled' ORDER BY id DESC LIMIT 1",
        (business_id,),
    ).fetchone()
    policy = _policy(conn)
    if preview:
        policy = NoticePolicy(policy.offsets, policy.grace_days, True, True, policy.version)
    decision = evaluate(
        obligations,
        _rules(conn, business_id),
        policy,
        now,
        financial_data_complete=bool(summary["ledger_complete"]),
        pending_payment=bool(summary["counts"]["payments_pending"]),
        financial_suspension=bool(hold and hold["active"]),
        administrative_restriction=bool(
            sub and sub["operational_status"] in ("restricted", "suspended")
        ),
    )
    if decision.reactivate and hold and hold["origin"] == "manual":
        return Decision(decision.notices, decision.suspend, False, "manual_hold")
    return decision


def simulate(business_id: int, now: datetime) -> Decision:
    """Vista previa de elegibilidad sin modificar el libro ni la cola."""
    conn = get_connection()
    try:
        return _decision(conn, business_id, now)
    finally:
        conn.close()


def simulate_suspension(business_id: int, now: datetime) -> Decision:
    """Evalúa elegibilidad hipotética aunque los automatismos estén apagados."""
    conn = get_connection()
    try:
        return _decision(conn, business_id, now, preview=True)
    finally:
        conn.close()


def plan_panel_notices(business_id: int, now: datetime) -> int:
    """Publica avisos de panel vencidos en la misma transacción de lectura."""
    with billing._write_tx(business_id) as conn:
        decision = _decision(conn, business_id, now)
        count = 0
        for notice in decision.notices:
            if notice.scheduled_at > now:
                continue
            due = _stamp(notice.due_at)
            identity = f"{business_id}:{notice.charge_id}:{due}:{notice.offset}"
            notice_id = hashlib.sha256(identity.encode()).hexdigest()
            result = conn.execute(
                "INSERT INTO billing_notice_items "
                "(id, business_id, charge_id, due_at, scheduled_at, offset_days, policy_version, "
                "channel, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'panel', 'visible', ?) "
                "ON CONFLICT (id) DO NOTHING",
                (
                    notice_id,
                    business_id,
                    notice.charge_id,
                    due,
                    _stamp(notice.scheduled_at),
                    notice.offset,
                    notice.policy_version,
                    _stamp(now),
                ),
            )
            count += int(result.rowcount == 1)
        return count


def _financial_label(
    active_hold: bool,
    policy: NoticePolicy,
    decision: Decision,
    summary: dict[str, Any],
    now: datetime,
) -> str:
    if active_hold:
        return "Suspendido"
    grace = timedelta(days=policy.grace_days)
    due_dates = {n.due_at for n in decision.notices if n.due_at <= now}
    if any(now >= due + grace for due in due_dates):
        return "Moroso"
    if due_dates:
        return "En gracia"
    if summary["overdue_cents"]:
        return "En gracia"
    return "Por vencer" if summary["outstanding_cents"] else "Sin cargos pendientes"


def _panel_grouped_rows(conn: Any, sql: str, ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    placeholders = ", ".join("?" for _ in ids)
    rows = conn.execute(sql.format(ids=placeholders), tuple(ids)).fetchall()
    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[int(row["business_id"])].append(dict(row))
    return grouped


def _panel_financial_rows(conn: Any, ids: list[int]) -> dict[str, Any]:
    charges = _panel_grouped_rows(
        conn,
        "SELECT business_id, id, amount_cents, status, due_at FROM billing_charges "
        "WHERE business_id IN ({ids}) ORDER BY id ASC",
        ids,
    )
    allocations = _panel_grouped_rows(
        conn,
        "SELECT a.business_id, a.charge_id, SUM(a.amount_cents) AS applied_cents "
        "FROM billing_payment_allocations a JOIN billing_payments p ON p.id = a.payment_id "
        "AND p.business_id = a.business_id WHERE a.business_id IN ({ids}) "
        "AND p.status = 'confirmed' GROUP BY a.business_id, a.charge_id",
        ids,
    )
    adjustments = _panel_grouped_rows(
        conn,
        "SELECT business_id, charge_id, SUM(amount_cents) AS written_cents "
        "FROM billing_charge_adjustments WHERE business_id IN ({ids}) "
        "GROUP BY business_id, charge_id",
        ids,
    )
    payments = _panel_grouped_rows(
        conn,
        "SELECT p.business_id, p.id, p.amount_cents, p.status, p.confirmed_at, "
        "COALESCE(SUM(a.amount_cents), 0) AS allocated_cents "
        "FROM billing_payments p LEFT JOIN billing_payment_allocations a "
        "ON a.business_id = p.business_id AND a.payment_id = p.id "
        "WHERE p.business_id IN ({ids}) "
        "GROUP BY p.business_id, p.id, p.amount_cents, p.status, p.confirmed_at "
        "ORDER BY p.id ASC",
        ids,
    )
    subscriptions = _panel_grouped_rows(
        conn,
        "SELECT business_id, id, plan_code_snapshot, plan_name_snapshot, plan_version_id, "
        "commercial_status, operational_status FROM ("
        "SELECT business_id, id, plan_code_snapshot, plan_name_snapshot, plan_version_id, "
        "commercial_status, operational_status, "
        "ROW_NUMBER() OVER (PARTITION BY business_id ORDER BY id DESC) AS ordinal "
        "FROM business_subscriptions WHERE business_id IN ({ids}) "
        "AND commercial_status != 'canceled') latest WHERE ordinal = 1",
        ids,
    )
    holds = _panel_grouped_rows(
        conn,
        "SELECT business_id, active, origin FROM billing_financial_holds "
        "WHERE business_id IN ({ids})",
        ids,
    )
    rules = _panel_grouped_rows(
        conn, "SELECT * FROM billing_notice_rules WHERE business_id IN ({ids})", ids
    )
    return {
        "charges": charges,
        "allocations": allocations,
        "adjustments": adjustments,
        "payments": payments,
        "subscriptions": subscriptions,
        "holds": holds,
        "rules": rules,
    }


def _panel_business_row(
    business: Any, data: dict[str, Any], policy: NoticePolicy, now: datetime
) -> dict[str, Any]:
    business_id = int(business["id"])
    charges = data["charges"].get(business_id, [])
    payments = data["payments"].get(business_id, [])
    applied = {
        int(row["charge_id"]): int(row["applied_cents"] or 0)
        for row in data["allocations"].get(business_id, [])
    }
    written = {
        int(row["charge_id"]): int(row["written_cents"] or 0)
        for row in data["adjustments"].get(business_id, [])
    }
    totals = billing._aggregate_current_charges(charges, applied, written, now)
    sub_rows = data["subscriptions"].get(business_id, [])
    sub = sub_rows[0] if sub_rows else None
    snapshot = {
        "subscription_id": int(sub["id"]) if sub else None,
        "plan_code": sub["plan_code_snapshot"] if sub else None,
        "plan_name": sub["plan_name_snapshot"] if sub else None,
        "plan_version_id": sub["plan_version_id"] if sub else None,
        "commercial_status": sub["commercial_status"] if sub else None,
    }
    summary = billing._summary_from_current_rows(
        business_id,
        now,
        now,
        snapshot,
        (totals, charges),
        (billing._aggregate_current_payments(payments), payments),
    )
    obligations = tuple(
        Obligation(
            int(charge["id"]),
            _parse(charge["due_at"]),
            max(
                0,
                int(charge["amount_cents"])
                - applied.get(int(charge["id"]), 0)
                - written.get(int(charge["id"]), 0),
            ),
        )
        for charge in charges
        if charge["status"] != "void"
        and int(charge["amount_cents"])
        > applied.get(int(charge["id"]), 0) + written.get(int(charge["id"]), 0)
    )
    hold_rows = data["holds"].get(business_id, [])
    hold = hold_rows[0] if hold_rows else None
    decision = evaluate(
        obligations,
        tuple(_rule_from_row(rule) for rule in data["rules"].get(business_id, [])),
        policy,
        now,
        financial_data_complete=bool(summary["ledger_complete"]),
        pending_payment=bool(summary["counts"]["payments_pending"]),
        financial_suspension=bool(hold and hold["active"]),
        administrative_restriction=bool(
            sub and sub["operational_status"] in ("restricted", "suspended")
        ),
    )
    if decision.reactivate and hold and hold["origin"] == "manual":
        decision = Decision(decision.notices, decision.suspend, False, "manual_hold")
    return {
        "id": business_id,
        "name": business["name"],
        "summary": summary,
        "operational_status": sub["operational_status"] if sub else None,
        "decision": decision,
        "financial_label": _financial_label(
            bool(hold and hold["active"]), policy, decision, summary, now
        ),
    }


def panel_data(now: datetime, page: int = 1) -> dict[str, Any]:
    """Resumen paginado para la consola de plataforma."""
    conn = get_connection()
    try:
        businesses = conn.execute(
            "SELECT b.id, b.name FROM businesses b WHERE "
            "EXISTS (SELECT 1 FROM billing_charges c WHERE c.business_id = b.id) OR "
            "EXISTS (SELECT 1 FROM business_subscriptions s WHERE s.business_id = b.id) "
            "ORDER BY b.id LIMIT ? OFFSET ?",
            (51, (max(1, page) - 1) * 50),
        ).fetchall()
        policy = _policy(conn)
        page_businesses = businesses[:50]
        ids = [int(business["id"]) for business in page_businesses]
        data = _panel_financial_rows(conn, ids) if ids else {}
        rows = [_panel_business_row(business, data, policy, now) for business in page_businesses]
        return {"rows": rows, "has_next": len(businesses) > 50, "policy": policy}
    finally:
        conn.close()


def business_history(business_id: int) -> dict[str, Any]:
    conn = get_connection()
    try:
        rules = conn.execute(
            "SELECT * FROM billing_notice_rules WHERE business_id = ? ORDER BY created_at DESC",
            (business_id,),
        ).fetchall()
        events = conn.execute(
            "SELECT * FROM billing_notice_events WHERE business_id = ? ORDER BY created_at DESC",
            (business_id,),
        ).fetchall()
        notices = conn.execute(
            "SELECT * FROM billing_notice_items WHERE business_id = ? ORDER BY scheduled_at DESC",
            (business_id,),
        ).fetchall()
        contact = conn.execute(
            "SELECT * FROM billing_notice_contacts WHERE business_id = ?", (business_id,)
        ).fetchone()
        hold = conn.execute(
            "SELECT active, origin, updated_at FROM billing_financial_holds WHERE business_id = ?",
            (business_id,),
        ).fetchone()
        return {
            "hold": dict(hold) if hold else {},
            "contact": dict(contact) if contact else {},
            "rules": [dict(r) for r in rules],
            "events": [dict(r) for r in events],
            "notices": [dict(r) for r in notices],
        }
    finally:
        conn.close()


def portal_notices(business_id: int, now: datetime) -> dict[str, Any]:
    """Proyección pública del comercio sin motivos ni actores internos."""
    conn = get_connection()
    try:
        decision = _decision(conn, business_id, now)
        policy = _policy(conn)
        hold = conn.execute(HOLD_LOOKUP_SQL, (business_id,)).fetchone()
        valid = {
            (n.charge_id, _stamp(n.due_at), n.offset)
            for n in decision.notices
            if n.scheduled_at <= now
        }
        rows = conn.execute(
            "SELECT charge_id, due_at, offset_days, policy_version, scheduled_at "
            "FROM billing_notice_items WHERE business_id = ? AND channel = 'panel' "
            "AND status = 'visible' ORDER BY scheduled_at DESC LIMIT 100",
            (business_id,),
        ).fetchall()
        notices = [
            {
                "due_at": _parse(r["due_at"]).astimezone(ARGENTINA).strftime(LOCAL_DATE_FORMAT),
                "scheduled_at": _parse(r["scheduled_at"])
                .astimezone(ARGENTINA)
                .strftime(LOCAL_DATE_FORMAT),
                "offset_days": r["offset_days"],
            }
            for r in rows
            if (r["charge_id"], r["due_at"], r["offset_days"]) in valid
        ]
        deadlines = sorted(
            {
                _parse(_stamp(n.due_at)).astimezone(ARGENTINA).strftime(LOCAL_DATE_FORMAT)
                for n in decision.notices
            }
        )
        return {
            "notices": notices,
            "deadlines": deadlines,
            "grace_days": policy.grace_days,
            "financial_suspension": bool(hold and hold["active"]),
        }
    finally:
        conn.close()


def save_contact(
    business_id: int,
    email: str,
    phone: str,
    template: str,
    language: str,
    actor: dict[str, Any],
    reason: str,
    operation_key: str,
) -> str:
    """Guarda destinos de facturación verificados por plataforma."""
    email, phone, template, language = (s.strip() for s in (email, phone, template, language))
    if email and not is_valid_email(email):
        raise ValueError("Correo inválido")
    if phone and (not re.fullmatch(r"\+[1-9]\d{7,14}", phone, flags=re.ASCII) or not template):
        raise ValueError("WhatsApp requiere teléfono internacional y plantilla aprobada")
    if template and not re.fullmatch(r"[a-z0-9_]{1,512}", template):
        raise ValueError("Plantilla inválida")
    if not re.fullmatch(r"[a-z]{2}(?:_[A-Z]{2})?", language):
        raise ValueError("Idioma inválido")
    if actor.get("id") is None or len(reason.strip()) < 3 or not operation_key:
        raise ValueError("Se requieren actor, motivo y clave")
    data = hashlib.sha256(
        json.dumps(
            ["contact", email, phone, template, language, actor["id"], reason.strip()]
        ).encode()
    ).hexdigest()
    with billing._write_tx(business_id) as conn:
        prior = conn.execute(EVENT_LOOKUP_SQL, (business_id, operation_key)).fetchone()
        if prior:
            if prior["request_json"] != data:
                raise ValueError(OPERATION_KEY_CONFLICT)
            return str(prior["id"])
        stamp = _stamp(datetime.now(UTC))
        conn.execute(
            "INSERT INTO billing_notice_contacts "
            "(business_id, email, whatsapp_phone, whatsapp_template, whatsapp_language, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (business_id) DO UPDATE SET "
            "email=excluded.email, whatsapp_phone=excluded.whatsapp_phone, "
            "whatsapp_template=excluded.whatsapp_template, whatsapp_language=excluded.whatsapp_language, "
            "updated_at=excluded.updated_at",
            (business_id, email, phone, template, language, stamp),
        )
        event_id = uuid4().hex
        conn.execute(
            "INSERT INTO billing_notice_events "
            "(id, business_id, operation_key, request_json, event_type, actor_id, reason, created_at) "
            "VALUES (?, ?, ?, ?, 'contact_updated', ?, ?, ?)",
            (event_id, business_id, operation_key, data, actor["id"], reason.strip(), stamp),
        )
        billing._audit(
            conn, actor, "billing_notice_contact_updated", reason, business_id=business_id
        )
        return event_id


def transition_hold(
    business_id: int,
    *,
    suspend: bool,
    automatic: bool,
    actor: dict[str, Any],
    reason: str,
    operation_key: str,
    now: datetime,
) -> str:
    """Registra una decisión financiera bajo el bloqueo compartido de cobros."""
    if not operation_key or len(reason.strip()) < 3 or (not automatic and actor.get("id") is None):
        raise ValueError("Se requieren clave, motivo y actor para la operación manual")
    request_data = json.dumps(["hold", suspend, automatic, actor.get("id"), reason.strip()])
    with billing._write_tx(business_id) as conn:
        if db.get_backend() == "postgresql":
            conn.execute(
                "SELECT pg_advisory_xact_lock_shared(?::bigint)", (billing._PLATFORM_LOCK_KEY,)
            )
        prior = conn.execute(EVENT_LOOKUP_SQL, (business_id, operation_key)).fetchone()
        if prior:
            if prior["request_json"] != request_data:
                raise ValueError(OPERATION_KEY_CONFLICT)
            return str(prior["id"])
        decision = _decision(conn, business_id, now)
        hold = conn.execute(HOLD_LOOKUP_SQL, (business_id,)).fetchone()
        if bool(hold and hold["active"]) == suspend:
            raise ValueError("El estado financiero ya coincide")
        _validate_transition(conn, decision, business_id, suspend, automatic, now)
        origin = "automatic" if automatic else "manual"
        conn.execute(
            "INSERT INTO billing_financial_holds (business_id, active, origin, updated_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (business_id) DO UPDATE SET "
            "active = excluded.active, origin = excluded.origin, updated_at = excluded.updated_at",
            (business_id, int(suspend), origin, _stamp(now)),
        )
        event_id = uuid4().hex
        event_type = "financial_suspended" if suspend else "financial_reactivated"
        conn.execute(
            "INSERT INTO billing_notice_events "
            "(id, business_id, operation_key, request_json, event_type, actor_id, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id,
                business_id,
                operation_key,
                request_data,
                event_type,
                actor.get("id"),
                reason.strip(),
                _stamp(now),
            ),
        )
        billing._audit(conn, actor, event_type, reason, business_id=business_id)
        return event_id


def _validate_transition(
    conn: Any, decision: Decision, business_id: int, suspend: bool, automatic: bool, now: datetime
) -> None:
    if automatic:
        if not (decision.suspend if suspend else decision.reactivate):
            raise ValueError("La política no autoriza la transición automática")
        return
    if suspend:
        preview = _decision(conn, business_id, now, preview=True)
        if not preview.suspend:
            raise ValueError("La deuda o las protecciones vigentes impiden suspender")
