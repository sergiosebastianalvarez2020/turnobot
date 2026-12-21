"""Minimal authenticated Meta webhook handling for WhatsApp account_update."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from database.database import get_connection
from services.whatsapp.embedded_signup import meta_configuration
from services.whatsapp.inbox import enqueue_inbox_event, stable_event_id


def valid_meta_signature(raw_body: bytes, signature: str | None) -> bool:
    secret = meta_configuration()["app_secret"]
    if not secret or not isinstance(signature, str) or not signature.startswith("sha256="):
        return False
    supplied = signature[7:]
    if len(supplied) != 64:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, supplied)


def _enqueue_flow_event(
    connection: Any, messaging_account_id: str, value: dict[str, Any], digest: str
) -> int:
    phone_id = str(value.get("phone_number_id") or messaging_account_id)
    ext_id = stable_event_id("flow", {"entry": messaging_account_id, "value": value})
    _, created = enqueue_inbox_event(
        connection,
        messaging_account_id=messaging_account_id,
        phone_number_id=phone_id,
        external_event_id=ext_id,
        event_type="flow_event",
        message_type=str(value.get("event") or "flow"),
        sender_bsuid=None,
        sender_phone=None,
        payload_obj=value,
        payload_sha256=digest,
    )
    return int(created)


def _process_change(
    connection: Any, messaging_account_id: str, entry_time: Any, change: Any, digest: str
) -> int:
    if not isinstance(change, dict):
        return 0
    field = change.get("field")
    value = change.get("value")
    if not isinstance(value, dict):
        return 0
    if field == "account_update":
        return _handle_account_update_change(
            connection, messaging_account_id, entry_time, value, digest
        )
    if field == "messages":
        return _handle_messages_change(connection, messaging_account_id, value, digest)
    if field == "flows":
        return _enqueue_flow_event(connection, messaging_account_id, value, digest)
    return 0


def process_whatsapp_webhook(payload: dict[str, Any], raw_body: bytes) -> int:
    """Persiste eventos account_update, messages, statuses y flows antes de responder 200."""
    entries = payload.get("entry")
    if not isinstance(entries, list):
        return 0
    digest = hashlib.sha256(raw_body).hexdigest()
    inserted = 0
    connection = get_connection()
    try:
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                continue
            messaging_account_id = entry["id"]
            changes = entry.get("changes", [])
            if not isinstance(changes, list):
                continue
            for change in changes:
                inserted += _process_change(
                    connection, messaging_account_id, entry.get("time"), change, digest
                )
        connection.commit()
        return inserted
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


process_account_update_webhook = process_whatsapp_webhook


def _enqueue_message(
    connection: Any,
    messaging_account_id: str,
    phone_number_id: str,
    msg: dict[str, Any],
    contacts: Any,
    digest: str,
) -> int:
    msg_type = str(msg.get("type") or "unknown")
    sender_bsuid = msg.get("from_user_id") if isinstance(msg.get("from_user_id"), str) else None
    sender_phone = msg.get("from") if isinstance(msg.get("from"), str) else None
    _, created = enqueue_inbox_event(
        connection,
        messaging_account_id=messaging_account_id,
        phone_number_id=phone_number_id,
        external_event_id=f"msg:{msg['id']}",
        event_type="message",
        message_type=msg_type,
        sender_bsuid=sender_bsuid,
        sender_phone=sender_phone,
        payload_obj={"message": msg, "contacts": contacts},
        payload_sha256=digest,
    )
    return int(created)


def _enqueue_status(
    connection: Any,
    messaging_account_id: str,
    phone_number_id: str,
    st: dict[str, Any],
    digest: str,
) -> int:
    status_val = str(st.get("status") or "unknown")
    ext_id = f"status:{st['id']}:{status_val}"
    _, created = enqueue_inbox_event(
        connection,
        messaging_account_id=messaging_account_id,
        phone_number_id=phone_number_id,
        external_event_id=ext_id,
        event_type="status",
        message_type=status_val,
        sender_bsuid=st.get("recipient_user_id")
        if isinstance(st.get("recipient_user_id"), str)
        else None,
        sender_phone=st.get("recipient_id") if isinstance(st.get("recipient_id"), str) else None,
        payload_obj=st,
        payload_sha256=digest,
    )
    return int(created)


def _handle_messages_change(
    connection: Any, messaging_account_id: str, value: dict[str, Any], digest: str
) -> int:
    metadata = value.get("metadata")
    if not isinstance(metadata, dict) or not isinstance(metadata.get("phone_number_id"), str):
        return 0
    phone_number_id = metadata["phone_number_id"]
    return _enqueue_message_changes(
        connection, messaging_account_id, phone_number_id, value, digest
    )


def _enqueue_message_changes(
    connection: Any,
    messaging_account_id: str,
    phone_number_id: str,
    value: dict[str, Any],
    digest: str,
) -> int:
    inserted = 0
    messages = value.get("messages")
    if isinstance(messages, list):
        for msg in messages:
            if not isinstance(msg, dict) or not isinstance(msg.get("id"), str):
                continue
            inserted += _enqueue_message(
                connection,
                messaging_account_id,
                phone_number_id,
                msg,
                value.get("contacts"),
                digest,
            )
    statuses = value.get("statuses")
    if isinstance(statuses, list):
        for st in statuses:
            if not isinstance(st, dict) or not isinstance(st.get("id"), str):
                continue
            inserted += _enqueue_status(
                connection, messaging_account_id, phone_number_id, st, digest
            )
    return inserted


def _handle_account_update_change(
    connection: Any, messaging_account_id: str, entry_time: Any, value: dict[str, Any], digest: str
) -> int:
    if not isinstance(value.get("event"), str):
        return 0
    account = connection.execute(
        "SELECT business_id FROM business_whatsapp_accounts WHERE messaging_account_id = ?",
        (messaging_account_id,),
    ).fetchone()
    business_id = int(account["business_id"]) if account else None
    event_type = value["event"][:100]
    event_material = json.dumps(
        {"entry": messaging_account_id, "time": entry_time, "value": value},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    external_event_id = hashlib.sha256(event_material).hexdigest()
    cursor = connection.execute(
        """INSERT INTO whatsapp_account_update_events
           (business_id, messaging_account_id, external_event_id, event_type, payload_sha256)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT (messaging_account_id, external_event_id) DO NOTHING""",
        (business_id, messaging_account_id, external_event_id, event_type, digest),
    )
    if not cursor.rowcount:
        return 0
    status = event_type.upper()
    if business_id is not None and status in {
        "PARTNER_APP_UNINSTALLED",
        "PARTNER_REMOVED",
        "ACCOUNT_DELETED",
    }:
        connection.execute(
            """UPDATE business_whatsapp_accounts SET status = 'disconnected',
               access_token_encrypted = NULL, disconnected_at = CURRENT_TIMESTAMP,
               updated_at = CURRENT_TIMESTAMP WHERE business_id = ?""",
            (business_id,),
        )
        connection.execute(
            """INSERT INTO business_whatsapp_settings (business_id, enabled)
               VALUES (?, FALSE) ON CONFLICT (business_id) DO UPDATE SET
               enabled = FALSE, updated_at = CURRENT_TIMESTAMP""",
            (business_id,),
        )
    connection.execute(
        """UPDATE whatsapp_account_update_events SET status = 'processed',
           attempts = attempts + 1, processed_at = CURRENT_TIMESTAMP
           WHERE messaging_account_id = ? AND external_event_id = ?""",
        (messaging_account_id, external_event_id),
    )
    return 1
