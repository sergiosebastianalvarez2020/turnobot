"""Transaction-bound email outbox for appointment changes, shared by all callers."""

from __future__ import annotations

import json
import logging
import secrets
from datetime import UTC, datetime
from typing import Any

from services.whatsapp.crypto import decrypt_secret, encrypt_secret, is_configured

logger = logging.getLogger(__name__)


def enqueue_change(
    conn: Any,
    business_id: int,
    appointment_id: int,
    kind: str,
    previous: tuple[str, str] | None = None,
) -> None:
    """Never commit here: rollback must also discard the notification."""
    if kind in {"appointment_cancelled", "appointment_rescheduled"}:
        from services.domicilio_visit_confirmations import invalidate_confirmation

        current = conn.execute(
            "SELECT appointment_date,appointment_time FROM appointments WHERE id=? AND business_id=?",
            (appointment_id, business_id),
        ).fetchone()
        if current and (
            kind == "appointment_cancelled" or previous != (str(current[0]), str(current[1])[:5])
        ):
            invalidate_confirmation(conn, business_id, appointment_id)
    settings = conn.execute(
        "SELECT notifications_enabled FROM business_settings WHERE business_id=?", (business_id,)
    ).fetchone()
    if not settings or not settings[0]:
        return
    row = conn.execute(
        "SELECT customer_email,service,appointment_date,appointment_time,status,modality "
        "FROM appointments WHERE id=? AND business_id=?",
        (appointment_id, business_id),
    ).fetchone()
    if not row or not row[0]:
        return
    if kind == "appointment_rescheduled" and previous == (str(row[2]), str(row[3])[:5]):
        return
    if not is_configured():
        logger.warning("Appointment change email skipped: queue encryption is not configured")
        return
    payload = json.dumps(
        {
            "appointment_id": appointment_id,
            "service": row[1],
            "date": str(row[2]),
            "time": str(row[3])[:5],
            "status": row[4],
            "previous": previous,
            "modality": row[5],
        },
        ensure_ascii=False,
    )
    key = "appointment-change:" + secrets.token_hex(16)
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT INTO notification_queue (business_id,channel,notification_type,destination,"
        "payload_encrypted,idempotency_key,status,scheduled_at,created_at,updated_at) "
        "VALUES (?,'email',?,?,?,?,'queued',?,?,?)",
        (business_id, kind, row[0], encrypt_secret(payload), key, now, now, now),
    )


def dispatch_change(task: dict[str, Any]) -> tuple[bool, str | None]:
    from services.notifications import _esc, _send_and_log_notification, notifications_enabled

    if not notifications_enabled(task["business_id"]):
        return True, "disabled"
    data = json.loads(decrypt_secret(task["payload_encrypted"]))

    def slot(day: str, hour: str) -> str:
        return f"{day[8:10]}/{day[5:7]}/{day[:4]} a las {hour[:5]}"

    when = slot(data["date"], data["time"])
    if task["notification_type"] == "appointment_cancelled":
        subject = "Turno cancelado"
        text = f"Tu turno de {data['service']} del {when} fue cancelado."
    else:
        previous = data["previous"]
        subject = "Turno reprogramado"
        text = (
            f"Tu turno de {data['service']} fue reprogramado. "
            f"Horario anterior: {slot(*previous)}. Nuevo horario: {when}."
        )
    if data.get("modality") == "domicilio":
        from database.database import get_connection
        from services.domicilio_preparation import included_in_notices

        conn = get_connection()
        try:
            instructions = included_in_notices(conn, task["business_id"], data["service"])
        finally:
            conn.close()
        if instructions:
            text += "\nPreparación para la visita:\n" + "\n".join(instructions)
    ok, reason = _send_and_log_notification(
        data["appointment_id"],
        task["business_id"],
        "change:" + str(task["id"]),
        "email",
        task["destination"],
        subject,
        "<p>" + _esc(text) + "</p>",
        text,
    )
    return (True, None) if ok or reason == "already_sent" else (False, reason)
