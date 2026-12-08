"""Durable inbox para eventos entrantes de WhatsApp (messages, statuses, flows)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from database.database import get_connection
from services.whatsapp.crypto import decrypt_secret, encrypt_secret

MAX_INBOX_ATTEMPTS = 5


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _retry_iso(attempts: int) -> str:
    delay_seconds = min(300, 5 * (2 ** max(0, attempts - 1)))
    return (datetime.now(UTC) + timedelta(seconds=delay_seconds)).strftime("%Y-%m-%d %H:%M:%S")


def resolve_whatsapp_tenant(
    connection: Any, messaging_account_id: str, phone_number_id: str
) -> tuple[int | None, int | None, bool]:
    """Resuelve (business_id, account_id, is_active) exigiendo coincidencia exacta."""
    row = connection.execute(
        """
        SELECT a.id AS account_id, a.business_id, a.status, s.enabled
        FROM business_whatsapp_accounts a
        LEFT JOIN business_whatsapp_settings s ON s.business_id = a.business_id
        WHERE a.messaging_account_id = ? AND a.phone_number_id = ?
        """,
        (messaging_account_id, phone_number_id),
    ).fetchone()
    if row is None:
        return None, None, False
    is_active = row["status"] == "connected" and bool(row["enabled"])
    return int(row["business_id"]), int(row["account_id"]), is_active


def enqueue_inbox_event(
    connection: Any,
    *,
    messaging_account_id: str,
    phone_number_id: str,
    external_event_id: str,
    event_type: str,
    message_type: str | None,
    sender_bsuid: str | None,
    sender_phone: str | None,
    payload_obj: dict[str, Any],
    payload_sha256: str,
) -> tuple[int | None, bool]:
    """Persiste un evento en whatsapp_inbox_events de forma idempotente."""
    business_id, account_id, is_active = resolve_whatsapp_tenant(
        connection, messaging_account_id, phone_number_id
    )
    status = "queued" if (business_id is not None and is_active) else "ignored"
    serialized = json.dumps(payload_obj, sort_keys=True, separators=(",", ":"))
    encrypted = encrypt_secret(serialized)
    cursor = connection.execute(
        """
        INSERT INTO whatsapp_inbox_events
            (business_id, account_id, messaging_account_id, phone_number_id,
             external_event_id, event_type, message_type, sender_bsuid,
             sender_phone, payload_encrypted, payload_sha256, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (phone_number_id, external_event_id) DO NOTHING
        """,
        (
            business_id,
            account_id,
            messaging_account_id,
            phone_number_id,
            external_event_id,
            event_type[:100],
            message_type[:100] if message_type else None,
            sender_bsuid[:128] if sender_bsuid else None,
            sender_phone[:64] if sender_phone else None,
            encrypted,
            payload_sha256,
            status,
        ),
    )
    created = cursor.rowcount == 1
    if not created:
        return None, False
    row = connection.execute(
        """
        SELECT id FROM whatsapp_inbox_events
        WHERE phone_number_id = ? AND external_event_id = ?
        """,
        (phone_number_id, external_event_id),
    ).fetchone()
    return (int(row["id"]) if row else None), True


def claim_next_inbox_event() -> dict[str, Any] | None:
    """Toma de forma segura el próximo evento pendiente para procesar."""
    connection = get_connection()
    now = _now_iso()
    try:
        row = connection.execute(
            """
            SELECT id, business_id, account_id, messaging_account_id, phone_number_id,
                   external_event_id, event_type, message_type, sender_bsuid,
                   sender_phone, payload_encrypted, attempts
            FROM whatsapp_inbox_events
            WHERE status IN ('queued', 'retry')
              AND (next_retry_at IS NULL OR next_retry_at <= ?)
            ORDER BY received_at ASC, id ASC
            LIMIT 1
            """,
            (now,),
        ).fetchone()
        if row is None:
            return None
        cursor = connection.execute(
            """
            UPDATE whatsapp_inbox_events
            SET status = 'processing', attempts = attempts + 1
            WHERE id = ? AND status IN ('queued', 'retry')
            """,
            (row["id"],),
        )
        connection.commit()
        if cursor.rowcount != 1:
            return None
        data = dict(row)
        data["attempts"] = int(row["attempts"]) + 1
        data["payload"] = json.loads(decrypt_secret(row["payload_encrypted"]))
        return data
    finally:
        connection.close()


def mark_inbox_processed(event_id: int) -> None:
    connection = get_connection()
    try:
        connection.execute(
            """
            UPDATE whatsapp_inbox_events
            SET status = 'processed', processed_at = CURRENT_TIMESTAMP, last_error = NULL
            WHERE id = ?
            """,
            (event_id,),
        )
        connection.commit()
    finally:
        connection.close()


def mark_inbox_retry_or_failed(event_id: int, attempts: int, error_code: str) -> str:
    new_status = "failed" if attempts >= MAX_INBOX_ATTEMPTS else "retry"
    next_retry = None if new_status == "failed" else _retry_iso(attempts)
    connection = get_connection()
    try:
        connection.execute(
            """
            UPDATE whatsapp_inbox_events
            SET status = ?, next_retry_at = ?, last_error = ?
            WHERE id = ?
            """,
            (new_status, next_retry, error_code[:200], event_id),
        )
        connection.commit()
        return new_status
    finally:
        connection.close()


def stable_event_id(prefix: str, material: dict[str, Any]) -> str:
    raw = json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
    return f"{prefix}:{hashlib.sha256(raw).hexdigest()}"
