"""Minimal authenticated Meta webhook handling for WhatsApp account_update."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from database.database import get_connection
from services.whatsapp.embedded_signup import meta_configuration


def valid_meta_signature(raw_body: bytes, signature: str | None) -> bool:
    secret = meta_configuration()["app_secret"]
    if not secret or not isinstance(signature, str) or not signature.startswith("sha256="):
        return False
    supplied = signature[7:]
    if len(supplied) != 64:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, supplied)


def process_account_update_webhook(payload: dict[str, Any], raw_body: bytes) -> int:
    """Persist deduplicated account_update envelopes; unknown tenants stay NULL."""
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
            account = connection.execute(
                "SELECT business_id FROM business_whatsapp_accounts WHERE messaging_account_id = ?",
                (messaging_account_id,),
            ).fetchone()
            business_id = int(account["business_id"]) if account else None
            changes = entry.get("changes", [])
            if not isinstance(changes, list):
                continue
            for change in changes:
                if not isinstance(change, dict) or change.get("field") != "account_update":
                    continue
                value = change.get("value")
                if not isinstance(value, dict) or not isinstance(value.get("event"), str):
                    continue
                event_type = value["event"][:100]
                event_material = json.dumps(
                    {"entry": messaging_account_id, "time": entry.get("time"), "value": value},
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
                inserted += max(0, cursor.rowcount)
                if not cursor.rowcount:
                    continue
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
        connection.commit()
        return inserted
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()
