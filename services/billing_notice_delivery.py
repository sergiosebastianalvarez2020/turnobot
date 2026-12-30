"""Entrega de avisos mediante las colas existentes."""

import hashlib
import json
import logging
from datetime import UTC, datetime
from html import escape
from typing import Any
from uuid import uuid4

from database import database as db
from services import billing, billing_notices, notifications_queue
from services.billing_notice_policy import ARGENTINA
from services.whatsapp.crypto import encrypt_secret

TYPE = "billing_notice"
logger = logging.getLogger(__name__)


def get_connection() -> Any:
    return db.get_connection()


def process_batch(after_id: int = 0) -> int:
    """Procesa hasta cien comercios por ciclo del worker."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT DISTINCT business_id FROM billing_charges WHERE business_id > ? "
            "ORDER BY business_id LIMIT 100",
            (after_id,),
        ).fetchall()
    finally:
        conn.close()
    now = datetime.now(UTC)
    for row in rows:
        business_id = int(row["business_id"])
        try:
            plan_deliveries(business_id, now)
            enqueue_pending(business_id)
            reconcile_whatsapp(business_id)
        except Exception:
            logger.exception("No se pudo procesar la cuenta financiera %s", business_id)
        try:
            _automatic_transition(business_id, now)
        except Exception:
            logger.exception("No se pudo evaluar el estado financiero de %s", business_id)
    return int(rows[-1]["business_id"]) if len(rows) == 100 else 0


def _automatic_transition(business_id: int, now: datetime) -> None:
    decision = billing_notices.simulate(business_id, now)
    if not decision.suspend and not decision.reactivate:
        return
    billing_notices.transition_hold(
        business_id,
        suspend=decision.suspend,
        automatic=True,
        actor={"email": "system"},
        reason="Política financiera automática",
        operation_key=f"automatic:{uuid4().hex}",
        now=now,
    )


def reconcile_whatsapp(business_id: int) -> None:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT n.id, o.status FROM billing_notice_items n JOIN whatsapp_outbox_messages o "
            "ON o.business_id = n.business_id AND o.idempotency_key = 'billing-notice:' || n.id "
            "WHERE n.business_id = ? AND n.channel = 'whatsapp' AND n.status = 'queued'",
            (business_id,),
        ).fetchall()
    finally:
        conn.close()
    for row in rows:
        if row["status"] in ("sent", "delivered", "read"):
            _status(business_id, row["id"], "sent", "whatsapp_" + row["status"])
        elif row["status"] in ("failed", "ambiguous"):
            _status(business_id, row["id"], "failed", "whatsapp_" + row["status"])


def _contact(conn: Any, business_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM billing_notice_contacts WHERE business_id = ?", (business_id,)
    ).fetchone()
    return dict(row) if row else {}


def _channel_id(panel_id: str, channel: str) -> str:
    return hashlib.sha256(f"{panel_id}:{channel}".encode()).hexdigest()


def plan_deliveries(business_id: int, now: datetime) -> int:
    """Persiste intenciones del día. Las anteriores solo quedan en el panel."""
    billing_notices.plan_panel_notices(business_id, now)
    with billing._write_tx(business_id) as conn:
        contact = _contact(conn, business_id)
        panels = conn.execute(
            "SELECT * FROM billing_notice_items WHERE business_id = ? AND channel = 'panel' "
            "AND status = 'visible'",
            (business_id,),
        ).fetchall()
        count = 0
        for panel in panels:
            scheduled = billing_notices._parse(panel["scheduled_at"])
            if scheduled.astimezone(ARGENTINA).date() != now.astimezone(ARGENTINA).date():
                continue
            for channel, field in (("email", "email"), ("whatsapp", "whatsapp_phone")):
                if not contact.get(field):
                    continue
                notice_id = _channel_id(panel["id"], channel)
                result = conn.execute(
                    "INSERT INTO billing_notice_items "
                    "(id, business_id, charge_id, due_at, scheduled_at, offset_days, "
                    "policy_version, channel, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?) ON CONFLICT (id) DO NOTHING",
                    (
                        notice_id,
                        business_id,
                        panel["charge_id"],
                        panel["due_at"],
                        panel["scheduled_at"],
                        panel["offset_days"],
                        panel["policy_version"],
                        channel,
                        billing_notices._stamp(now),
                    ),
                )
                count += int(result.rowcount == 1)
        return count


def enqueue_pending(business_id: int) -> int:
    conn = get_connection()
    try:
        contact = _contact(conn, business_id)
        rows = conn.execute(
            "SELECT id, channel FROM billing_notice_items WHERE business_id = ? "
            "AND status = 'pending' AND channel != 'panel'",
            (business_id,),
        ).fetchall()
    finally:
        conn.close()
    count = 0
    for row in rows:
        channel = row["channel"]
        destination = contact.get("email" if channel == "email" else "whatsapp_phone")
        if not destination:
            continue
        payload = encrypt_secret(json.dumps({"notice_id": row["id"]}))
        notifications_queue.enqueue_notification_task(
            business_id=business_id,
            channel=channel,
            notification_type=TYPE,
            destination=destination,
            subject="Aviso de suscripción",
            payload_encrypted=payload,
            idempotency_key=f"billing-notice:{row['id']}",
        )
        with billing._write_tx(business_id) as conn:
            conn.execute(
                "UPDATE billing_notice_items SET status = 'queued' "
                "WHERE id = ? AND business_id = ? AND status = 'pending'",
                (row["id"], business_id),
            )
        count += 1
    return count


def _current_notice(business_id: int, notice_id: str, channel: str, destination: str) -> str | None:
    now = datetime.now(UTC)
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM billing_notice_items WHERE business_id = ? AND id = ? AND channel = ?",
            (business_id, notice_id, channel),
        ).fetchone()
        contact = _contact(conn, business_id)
        field = "email" if channel == "email" else "whatsapp_phone"
        if (
            not row
            or row["status"] not in ("pending", "queued")
            or contact.get(field) != destination
        ):
            return None
        candidates = billing_notices._decision(conn, business_id, now).notices
        valid = any(
            n.charge_id == row["charge_id"]
            and n.offset == row["offset_days"]
            and billing_notices._stamp(n.due_at) == row["due_at"]
            and n.scheduled_at <= now
            for n in candidates
        )
        return str(row["due_at"]) if valid else None
    finally:
        conn.close()


def _status(business_id: int, notice_id: str, status: str, reason: str = "") -> None:
    with billing._write_tx(business_id) as conn:
        conn.execute(
            "UPDATE billing_notice_items SET status = ?, reason = ? WHERE business_id = ? AND id = ?",
            (status, reason, business_id, notice_id),
        )


def _claim_email(business_id: int, notice_id: str) -> bool:
    with billing._write_tx(business_id) as conn:
        result = conn.execute(
            "UPDATE billing_notice_items SET status = 'sending' WHERE business_id = ? "
            "AND id = ? AND status IN ('pending', 'queued')",
            (business_id, notice_id),
        )
        return result.rowcount == 1


def _skip(business_id: int, notice_id: str) -> None:
    with billing._write_tx(business_id) as conn:
        conn.execute(
            "UPDATE billing_notice_items SET status = 'skipped', reason = 'not_current' "
            "WHERE business_id = ? AND id = ? AND status IN ('pending', 'queued')",
            (business_id, notice_id),
        )


def _recover_or_skip(business_id: int, notice_id: str, channel: str, attempts: int) -> None:
    if channel == "email" and attempts > 1:
        with billing._write_tx(business_id) as conn:
            conn.execute(
                "UPDATE billing_notice_items SET status = 'failed', reason = 'delivery_unknown' "
                "WHERE business_id = ? AND id = ? AND status = 'sending'",
                (business_id, notice_id),
            )
    _skip(business_id, notice_id)


def _dispatch_email(
    task: dict[str, Any], business_id: int, notice_id: str, local: str
) -> tuple[bool, str | None]:
    from services.notifications import _send_email

    if not _claim_email(business_id, notice_id):
        return True, None
    message = f"Su suscripción tiene un cargo pendiente con vencimiento {local}. Consulte Mi suscripción en el panel."
    ok, error = _send_email(
        task["destination"],
        "Aviso de suscripción",
        f"<p>{escape(message)}</p>",
        message,
        sensitive=True,
    )
    if ok:
        _status(business_id, notice_id, "sent")
    elif error == "send_failed":
        _status(business_id, notice_id, "failed", "delivery_unknown")
    elif int(task.get("attempts") or 0) < notifications_queue.MAX_QUEUE_ATTEMPTS:
        _status(business_id, notice_id, "queued", "retry")
        return False, "email_delivery_failed"
    else:
        _status(business_id, notice_id, "failed", "email_delivery_failed")
    return True, None


def dispatch(task: dict[str, Any]) -> tuple[bool, str | None]:
    from services.whatsapp.crypto import decrypt_secret

    payload = json.loads(decrypt_secret(task["payload_encrypted"]))
    notice_id = str(payload["notice_id"])
    business_id = int(task["business_id"])
    channel = str(task["channel"])
    due = _current_notice(business_id, notice_id, channel, task["destination"])
    if not due:
        _recover_or_skip(business_id, notice_id, channel, int(task.get("attempts") or 0))
        return True, None
    local = billing_notices._parse(due).astimezone(ARGENTINA).strftime("%d/%m/%Y")
    if channel == "email":
        return _dispatch_email(task, business_id, notice_id, local)
    if channel == "whatsapp":
        return _dispatch_whatsapp(business_id, notice_id, task["destination"], local)
    return False, "unsupported_channel"


def _dispatch_whatsapp(
    business_id: int, notice_id: str, phone: str, local: str
) -> tuple[bool, str | None]:
    from services.whatsapp.accounts import get_business_whatsapp_settings
    from services.whatsapp.outbox import enqueue_outbox_message

    settings = get_business_whatsapp_settings(business_id)
    account = settings.get("account") or {}
    conn = get_connection()
    try:
        contact = _contact(conn, business_id)
    finally:
        conn.close()
    if (
        not settings["enabled"]
        or account.get("status") != "connected"
        or not contact.get("whatsapp_template")
    ):
        _status(business_id, notice_id, "failed", "whatsapp_unavailable")
        return True, None
    enqueue_outbox_message(
        business_id=business_id,
        account_id=int(account["id"]),
        recipient_bsuid=None,
        recipient_phone=phone,
        message_type="template",
        idempotency_key=f"billing-notice:{notice_id}",
        payload={
            "messaging_product": "whatsapp",
            "to": phone.lstrip("+"),
            "type": "template",
            "template": {
                "name": contact["whatsapp_template"],
                "language": {"code": contact["whatsapp_language"]},
                "components": [{"type": "body", "parameters": [{"type": "text", "text": local}]}],
            },
        },
    )
    _status(business_id, notice_id, "queued", "whatsapp_outbox")
    return True, None
