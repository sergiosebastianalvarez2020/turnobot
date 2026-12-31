"""Outbox durable y cliente Cloud API para mensajería saliente de WhatsApp."""

from __future__ import annotations

import json
from typing import Any

import requests

from database.database import get_connection
from services.whatsapp.crypto import decrypt_secret, encrypt_secret
from services.whatsapp.embedded_signup import meta_configuration

_STATUS_ORDER = {"queued": 0, "sending": 1, "sent": 2, "delivered": 3, "read": 4, "failed": 5}


def enqueue_outbox_message(
    *,
    business_id: int,
    account_id: int,
    recipient_bsuid: str | None,
    recipient_phone: str | None,
    message_type: str,
    idempotency_key: str,
    payload: dict[str, Any],
) -> tuple[int, bool]:
    """Inserta un mensaje saliente de forma idempotente; devuelve (id, creado)."""
    from services.demo_mode import outbound_allowed

    if not outbound_allowed():
        raise RuntimeError("external_delivery_disabled_in_demo")
    if not recipient_bsuid and not recipient_phone:
        raise ValueError("Se requiere recipient_bsuid o recipient_phone")
    encrypted = encrypt_secret(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            INSERT INTO whatsapp_outbox_messages
                (business_id, account_id, recipient_bsuid, recipient_phone,
                 message_type, idempotency_key, payload_encrypted, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'queued')
            ON CONFLICT (business_id, idempotency_key) DO NOTHING
            """,
            (
                business_id,
                account_id,
                recipient_bsuid,
                recipient_phone,
                message_type[:64],
                idempotency_key[:128],
                encrypted,
            ),
        )
        created = cursor.rowcount == 1
        connection.commit()
        row = connection.execute(
            """
            SELECT id FROM whatsapp_outbox_messages
            WHERE business_id = ? AND idempotency_key = ?
            """,
            (business_id, idempotency_key[:128]),
        ).fetchone()
        if row is None:
            raise RuntimeError("No se pudo recuperar el mensaje en outbox")
        return int(row["id"]), created
    finally:
        connection.close()


def send_outbox_message(outbox_id: int, *, http_post: Any = None) -> str:
    """Envía un mensaje en estado queued via Meta Graph API."""
    from services.demo_mode import outbound_allowed

    if not outbound_allowed():
        return "external_delivery_disabled_in_demo"
    post_fn = http_post or requests.post
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT o.id, o.business_id, o.account_id, o.payload_encrypted, o.status,
                   a.phone_number_id, a.access_token_encrypted, a.status AS account_status
            FROM whatsapp_outbox_messages o
            JOIN business_whatsapp_accounts a
              ON a.id = o.account_id AND a.business_id = o.business_id
            WHERE o.id = ?
            """,
            (outbox_id,),
        ).fetchone()
        if row is None or row["status"] != "queued":
            return row["status"] if row else "missing"
        if row["account_status"] != "connected" or not row["access_token_encrypted"]:
            connection.execute(
                """
                UPDATE whatsapp_outbox_messages
                SET status = 'failed', last_error = 'account_disconnected',
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (outbox_id,),
            )
            connection.commit()
            return "failed"

        cursor = connection.execute(
            """
            UPDATE whatsapp_outbox_messages
            SET status = 'sending', attempts = attempts + 1, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = 'queued'
            """,
            (outbox_id,),
        )
        connection.commit()
        if cursor.rowcount != 1:
            return "concurrent"

        token = decrypt_secret(row["access_token_encrypted"])
        payload = json.loads(decrypt_secret(row["payload_encrypted"]))
        graph_version = meta_configuration()["graph_version"]
        url = f"https://graph.facebook.com/{graph_version}/{row['phone_number_id']}/messages"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

        try:
            resp = post_fn(url, json=payload, headers=headers, timeout=15)
        except requests.RequestException as exc:
            connection.execute(
                """
                UPDATE whatsapp_outbox_messages
                SET status = 'ambiguous', last_error = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (f"network_error:{type(exc).__name__}"[:200], outbox_id),
            )
            connection.commit()
            return "ambiguous"

        return _record_send_result(connection, outbox_id, resp)
    finally:
        connection.close()


def _record_send_result(connection: Any, outbox_id: int, resp: Any) -> str:
    """Persiste el resultado del POST a Meta y devuelve el estado resultante."""
    if 200 <= resp.status_code < 300:
        data = resp.json() if resp.content else {}
        msgs = data.get("messages") if isinstance(data, dict) else None
        meta_id = msgs[0].get("id") if isinstance(msgs, list) and msgs else None
        connection.execute(
            """
            UPDATE whatsapp_outbox_messages
            SET status = 'sent', meta_message_id = ?, sent_at = CURRENT_TIMESTAMP,
                last_error = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (meta_id, outbox_id),
        )
        connection.commit()
        return "sent"

    if 400 <= resp.status_code < 500 and resp.status_code != 429:
        connection.execute(
            """
            UPDATE whatsapp_outbox_messages
            SET status = 'failed', last_error = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (f"http_{resp.status_code}"[:200], outbox_id),
        )
        connection.commit()
        return "failed"

    connection.execute(
        """
        UPDATE whatsapp_outbox_messages
        SET status = 'ambiguous', last_error = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (f"http_{resp.status_code}"[:200], outbox_id),
    )
    connection.commit()
    return "ambiguous"


def apply_status_webhook(account_id: int, meta_message_id: str, new_status: str) -> bool:
    """Actualiza el estado de un mensaje saliente según webhook de Meta."""
    if new_status not in {"sent", "delivered", "read", "failed"}:
        return False
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, status FROM whatsapp_outbox_messages
            WHERE account_id = ? AND meta_message_id = ?
            """,
            (account_id, meta_message_id),
        ).fetchone()
        if row is None:
            return False
        current = row["status"]
        if _STATUS_ORDER.get(new_status, -1) <= _STATUS_ORDER.get(current, -1):
            return False
        connection.execute(
            """
            UPDATE whatsapp_outbox_messages
            SET status = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (new_status, row["id"]),
        )
        connection.commit()
        return True
    finally:
        connection.close()


def build_recipient_fields(
    recipient_bsuid: str | None, recipient_phone: str | None
) -> dict[str, str]:
    """Construye los campos de destinatario priorizando teléfono si existe o BSUID."""
    if recipient_phone:
        return {"to": recipient_phone}
    if recipient_bsuid:
        return {"recipient": recipient_bsuid}
    raise ValueError("Se requiere recipient_bsuid o recipient_phone")


def build_flow_message_payload(
    *,
    recipient_bsuid: str | None,
    recipient_phone: str | None,
    flow_id: str,
    flow_token: str,
    body_text: str = "Elegí servicio, fecha y horario para tu turno.",
    cta_text: str = "Reservar turno",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        **build_recipient_fields(recipient_bsuid, recipient_phone),
        "type": "interactive",
        "interactive": {
            "type": "flow",
            "body": {"text": body_text},
            "action": {
                "name": "flow",
                "parameters": {
                    "flow_message_version": "3",
                    "flow_token": flow_token,
                    "flow_id": flow_id,
                    "flow_cta": cta_text,
                    "flow_action": "data_exchange",
                },
            },
        },
    }
    return payload


def build_text_confirmation_payload(
    *, recipient_bsuid: str | None, recipient_phone: str | None, body_text: str
) -> dict[str, Any]:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        **build_recipient_fields(recipient_bsuid, recipient_phone),
        "type": "text",
        "text": {"body": body_text},
    }
