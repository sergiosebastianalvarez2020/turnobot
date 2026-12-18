"""Persistencia idempotente de eventos y ledger de mensajes WhatsApp.

No recibe webhooks ni envía mensajes. Los payloads opcionales de mensajes se
cifran con la llave dedicada de WhatsApp antes de persistirse.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any

from database.database import get_connection
from services.whatsapp.accounts import _positive_business_id, _required_text
from services.whatsapp.crypto import decrypt_secret, encrypt_secret

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_EVENT_STATUSES = frozenset({"received", "processed", "failed", "ignored"})
_MESSAGE_DIRECTIONS = frozenset({"inbound", "outbound"})
_MESSAGE_STATUSES = frozenset(
    {"queued", "accepted", "sent", "delivered", "read", "failed", "received", "ignored"}
)


class WhatsAppMessagingError(ValueError):
    """Evento o mensaje WhatsApp inválido para persistencia."""


def sha256_payload(payload: bytes) -> str:
    """Devuelve el hash del body original, sin conservarlo ni registrarlo."""
    if not isinstance(payload, bytes):
        raise WhatsAppMessagingError("El payload debe ser bytes")
    return hashlib.sha256(payload).hexdigest()


def record_whatsapp_webhook_event(
    phone_number_id: str,
    external_event_id: str,
    event_type: str,
    payload_sha256: str,
    *,
    business_id: int | None = None,
) -> tuple[dict[str, Any], bool]:
    """Inserta el sobre mínimo del evento; devuelve (evento, recién_creado)."""
    phone_number_id = _required_text(phone_number_id, "phone_number_id")
    external_event_id = _required_text(external_event_id, "external_event_id")
    event_type = _required_text(event_type, "event_type", max_length=100)
    if not isinstance(payload_sha256, str) or not _SHA256_RE.fullmatch(payload_sha256):
        raise WhatsAppMessagingError("payload_sha256 debe ser SHA-256 hexadecimal")
    if business_id is not None:
        business_id = _positive_business_id(business_id)

    connection = get_connection()
    try:
        mapped = connection.execute(
            """
            SELECT business_id FROM business_whatsapp_accounts WHERE phone_number_id = ?
            """,
            (phone_number_id,),
        ).fetchone()
        if mapped is not None:
            mapped_business_id = int(mapped["business_id"])
            if business_id is not None and mapped_business_id != business_id:
                raise WhatsAppMessagingError(
                    "El número WhatsApp no corresponde al negocio indicado"
                )
            business_id = mapped_business_id
        elif business_id is not None:
            raise WhatsAppMessagingError("El número WhatsApp no corresponde al negocio indicado")
        cursor = connection.execute(
            """
            INSERT INTO whatsapp_webhook_events
                (business_id, phone_number_id, external_event_id, event_type, payload_sha256)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (phone_number_id, external_event_id) DO NOTHING
            """,
            (business_id, phone_number_id, external_event_id, event_type, payload_sha256),
        )
        created = cursor.rowcount == 1
        connection.commit()
        row = connection.execute(
            """
            SELECT id, business_id, phone_number_id, external_event_id, event_type,
                   payload_sha256, status, attempts, last_error_code, received_at, processed_at
            FROM whatsapp_webhook_events
            WHERE phone_number_id = ? AND external_event_id = ?
            """,
            (phone_number_id, external_event_id),
        ).fetchone()
        if row is None:
            raise WhatsAppMessagingError("No se pudo leer el evento persistido")
        if row["payload_sha256"] != payload_sha256 or row["event_type"] != event_type:
            raise WhatsAppMessagingError(
                "El identificador de evento ya existe con contenido diferente"
            )
        return dict(row), created
    finally:
        connection.close()


def update_whatsapp_webhook_event(
    event_id: int, status: str, *, business_id: int | None, error_code: str | None = None
) -> bool:
    """Update only an event owned by this tenant or explicitly unassigned."""
    try:
        event_id = int(event_id)
    except (TypeError, ValueError):
        raise WhatsAppMessagingError("event_id debe ser entero") from None
    if event_id <= 0 or not isinstance(status, str) or status not in _EVENT_STATUSES:
        raise WhatsAppMessagingError("event_id o estado de evento inválido")
    if business_id is not None:
        business_id = _positive_business_id(business_id)
    if error_code is not None:
        error_code = _required_text(error_code, "error_code", max_length=100)

    connection = get_connection()
    try:
        tenant_filter = "business_id IS NULL" if business_id is None else "business_id = ?"
        parameters: tuple[Any, ...] = (status, error_code, status, event_id)
        if business_id is not None:
            parameters = (*parameters, business_id)
        cursor = connection.execute(
            f"""
            UPDATE whatsapp_webhook_events
            SET status = ?, attempts = attempts + 1, last_error_code = ?,
                processed_at = CASE WHEN ? IN ('processed', 'failed', 'ignored')
                                    THEN CURRENT_TIMESTAMP ELSE NULL END
            WHERE id = ? AND {tenant_filter}
            """,
            parameters,
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def _message_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "business_id": row["business_id"],
        "account_id": row["account_id"],
        "external_message_id": row["external_message_id"],
        "idempotency_key": row["idempotency_key"],
        "direction": row["direction"],
        "recipient_wa_id": row["recipient_wa_id"],
        "message_type": row["message_type"],
        "status": row["status"],
        "error_code": row["error_code"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "has_payload": bool(row["payload_encrypted"]),
    }


_SELECT_MESSAGE_COLUMNS = """
    SELECT id, business_id, account_id, external_message_id, idempotency_key,
           direction, recipient_wa_id, message_type, status, error_code,
           payload_encrypted, created_at, updated_at
    FROM whatsapp_messages
"""


def _validate_account_and_direction(account_id: Any, direction: Any) -> int:
    try:
        account_id = int(account_id)
    except (TypeError, ValueError):
        raise WhatsAppMessagingError("account_id debe ser entero") from None
    if (
        account_id <= 0
        or isinstance(account_id, bool)
        or not isinstance(direction, str)
        or direction not in _MESSAGE_DIRECTIONS
    ):
        raise WhatsAppMessagingError("Cuenta o dirección de mensaje inválida")
    return account_id


def _normalize_message_fields(
    external_message_id: str | None,
    idempotency_key: str | None,
    recipient_wa_id: str | None,
    payload: dict[str, Any] | None,
) -> tuple[str | None, str | None, str | None]:
    if external_message_id is not None:
        external_message_id = _required_text(external_message_id, "external_message_id")
    if idempotency_key is not None:
        idempotency_key = _required_text(idempotency_key, "idempotency_key", max_length=255)
    if recipient_wa_id is not None:
        recipient_wa_id = _required_text(recipient_wa_id, "recipient_wa_id", max_length=255)
    if payload is not None and not isinstance(payload, dict):
        raise WhatsAppMessagingError("payload debe ser un objeto JSON")
    return external_message_id, idempotency_key, recipient_wa_id


def _encrypt_outgoing_payload(
    payload: dict[str, Any] | None, business_id: int, correlation_key: str | None
) -> tuple[str | None, str | None]:
    if payload is None:
        return None, None
    try:
        payload_json = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
    except (TypeError, ValueError):
        raise WhatsAppMessagingError("payload no se puede serializar como JSON") from None
    payload_encrypted = encrypt_secret(
        payload_json,
        associated_data=(f"whatsapp:business:{business_id}:message:{correlation_key}").encode(),
    )
    return payload_json, payload_encrypted


def _fetch_message_row(
    connection: Any,
    *,
    business_id: int,
    account_id: int,
    idempotency_key: str | None,
    external_message_id: str | None,
    lastrowid: Any,
) -> Any:
    if idempotency_key is not None:
        return connection.execute(
            _SELECT_MESSAGE_COLUMNS + " WHERE business_id = ? AND idempotency_key = ?",
            (business_id, idempotency_key),
        ).fetchone()
    if external_message_id is not None:
        return connection.execute(
            _SELECT_MESSAGE_COLUMNS + " WHERE account_id = ? AND external_message_id = ?",
            (account_id, external_message_id),
        ).fetchone()
    return connection.execute(_SELECT_MESSAGE_COLUMNS + " WHERE id = ?", (lastrowid,)).fetchone()


def _assert_idempotent_match(
    row: Any,
    *,
    business_id: int,
    account_id: int,
    external_message_id: str | None,
    direction: str,
    recipient_wa_id: str | None,
    message_type: str,
    payload: dict[str, Any] | None,
    payload_json: str | None,
    correlation_key: str | None,
) -> None:
    immutable_fields = (
        ("business_id", business_id),
        ("account_id", account_id),
        ("external_message_id", external_message_id),
        ("direction", direction),
        ("recipient_wa_id", recipient_wa_id),
        ("message_type", message_type),
    )
    if any(row[field] != expected for field, expected in immutable_fields):
        raise WhatsAppMessagingError("La clave de idempotencia ya se usó con datos diferentes")
    if row["payload_encrypted"] is None and payload_json is None:
        return
    if row["payload_encrypted"] is None or payload_json is None:
        raise WhatsAppMessagingError("La clave de idempotencia ya se usó con otro payload")
    stored_payload = decrypt_secret(
        row["payload_encrypted"],
        associated_data=(f"whatsapp:business:{business_id}:message:{correlation_key}").encode(),
    )
    if json.loads(stored_payload) != payload:
        raise WhatsAppMessagingError("La clave de idempotencia ya se usó con otro payload")


def record_whatsapp_message(
    business_id: int,
    *,
    account_id: int,
    direction: str,
    message_type: str,
    status: str,
    external_message_id: str | None = None,
    idempotency_key: str | None = None,
    recipient_wa_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool]:
    """Registra metadatos de mensaje; nunca devuelve el payload cifrado."""
    business_id = _positive_business_id(business_id)
    account_id = _validate_account_and_direction(account_id, direction)
    if not isinstance(status, str) or status not in _MESSAGE_STATUSES:
        raise WhatsAppMessagingError("Estado de mensaje inválido")
    message_type = _required_text(message_type, "message_type", max_length=50)
    external_message_id, idempotency_key, recipient_wa_id = _normalize_message_fields(
        external_message_id, idempotency_key, recipient_wa_id, payload
    )

    correlation_key = idempotency_key or external_message_id
    if payload is not None and correlation_key is None:
        raise WhatsAppMessagingError(
            "payload requiere external_message_id o idempotency_key estable"
        )
    payload_json, payload_encrypted = _encrypt_outgoing_payload(
        payload, business_id, correlation_key
    )

    connection = get_connection()
    try:
        account = connection.execute(
            """
            SELECT id FROM business_whatsapp_accounts
            WHERE id = ? AND business_id = ?
            """,
            (account_id, business_id),
        ).fetchone()
        if account is None:
            raise WhatsAppMessagingError("La cuenta WhatsApp no pertenece al negocio indicado")

        cursor = connection.execute(
            """
            INSERT INTO whatsapp_messages
                (business_id, account_id, external_message_id, idempotency_key,
                 direction, recipient_wa_id, message_type, status, payload_encrypted)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            (
                business_id,
                account_id,
                external_message_id,
                idempotency_key,
                direction,
                recipient_wa_id,
                message_type,
                status,
                payload_encrypted,
            ),
        )
        created = cursor.rowcount == 1
        connection.commit()

        row = _fetch_message_row(
            connection,
            business_id=business_id,
            account_id=account_id,
            idempotency_key=idempotency_key,
            external_message_id=external_message_id,
            lastrowid=cursor.lastrowid,
        )
        if row is None:
            raise WhatsAppMessagingError("No se pudo leer el mensaje persistido")
        if not created:
            _assert_idempotent_match(
                row,
                business_id=business_id,
                account_id=account_id,
                external_message_id=external_message_id,
                direction=direction,
                recipient_wa_id=recipient_wa_id,
                message_type=message_type,
                payload=payload,
                payload_json=payload_json,
                correlation_key=correlation_key,
            )
        return _message_dict(row), created
    except sqlite3.IntegrityError as exc:
        connection.rollback()
        raise WhatsAppMessagingError("No se pudo guardar el mensaje por una restricción") from exc
    finally:
        connection.close()


def get_whatsapp_message_payload(business_id: int, message_id: int) -> dict[str, Any] | None:
    """Descifra payload de un mensaje solo con tenant y registro coincidentes."""
    business_id = _positive_business_id(business_id)
    try:
        message_id = int(message_id)
    except (TypeError, ValueError):
        raise WhatsAppMessagingError("message_id debe ser entero") from None
    if message_id <= 0:
        raise WhatsAppMessagingError("message_id debe ser positivo")

    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT idempotency_key, external_message_id, payload_encrypted
            FROM whatsapp_messages WHERE id = ? AND business_id = ?
            """,
            (message_id, business_id),
        ).fetchone()
        if row is None or row["payload_encrypted"] is None:
            return None
        correlation_key = row["idempotency_key"] or row["external_message_id"]
        if correlation_key is None:
            return None
        serialized = decrypt_secret(
            row["payload_encrypted"],
            associated_data=(f"whatsapp:business:{business_id}:message:{correlation_key}").encode(),
        )
        parsed = json.loads(serialized)
        return parsed if isinstance(parsed, dict) else None
    finally:
        connection.close()
