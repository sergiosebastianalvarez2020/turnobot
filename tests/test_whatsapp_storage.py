"""Pruebas SQLite del almacenamiento base de WhatsApp (sin tráfico Meta)."""

import sqlite3

import pytest

from services.whatsapp.accounts import (
    WhatsAppConfigurationError,
    disconnect_business_whatsapp_account,
    get_business_whatsapp_access_token,
    get_business_whatsapp_settings,
    save_business_whatsapp_account,
    set_business_whatsapp_enabled,
)
from services.whatsapp.crypto import (
    WhatsAppEncryptionError,
    _encrypt_for_version,
    decrypt_secret,
    encrypt_secret,
)
from services.whatsapp.messaging import (
    WhatsAppMessagingError,
    get_whatsapp_message_payload,
    record_whatsapp_message,
    record_whatsapp_webhook_event,
    sha256_payload,
    update_whatsapp_webhook_event,
)

pytestmark = pytest.mark.no_pg


@pytest.fixture
def whatsapp_key(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "test-whatsapp-key-32-bytes-minimum")


def _account(business_id=1):
    return save_business_whatsapp_account(
        business_id,
        waba_id=f"waba-{business_id}",
        phone_number_id=f"phone-{business_id}",
        display_phone_number="+54 11 5555-0000",
        access_token="meta-token-do-not-log",
    )


def test_whatsapp_secrets_are_authenticated_versioned_and_purpose_scoped(whatsapp_key, monkeypatch):
    encrypted = encrypt_secret("secret-token", associated_data=b"tenant:1")
    assert encrypted != "secret-token"
    assert decrypt_secret(encrypted, associated_data=b"tenant:1") == "secret-token"
    with pytest.raises(WhatsAppEncryptionError):
        decrypt_secret(encrypted, associated_data=b"tenant:2")
    with pytest.raises(WhatsAppEncryptionError, match="versión"):
        decrypt_secret(encrypted, associated_data=b"tenant:1", expected_key_version=0)

    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY_PREVIOUS", "previous-whatsapp-key-32-bytes-min")
    previous_ciphertext = _encrypt_for_version(
        "rotating-token", 0, associated_data=b"previous-key-test"
    )
    monkeypatch.delenv("WHATSAPP_ENCRYPTION_KEY")
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY_PREVIOUS", "previous-whatsapp-key-32-bytes-min")
    assert decrypt_secret(previous_ciphertext, associated_data=b"previous-key-test") == (
        "rotating-token"
    )


def test_account_settings_default_disabled_and_credential_is_never_returned(
    sqlite_temp_db, whatsapp_key
):
    initial = get_business_whatsapp_settings(1)
    assert initial["enabled"] is False
    assert initial["account"] is None
    with pytest.raises(WhatsAppConfigurationError, match="Conectá"):
        set_business_whatsapp_enabled(1, True)

    account = _account()
    assert account["status"] == "connected"
    assert account["has_credentials"] is True
    assert "access_token" not in account
    assert get_business_whatsapp_access_token(1) == "meta-token-do-not-log"

    connection = sqlite3.connect(sqlite_temp_db)
    stored = connection.execute(
        "SELECT access_token_encrypted FROM business_whatsapp_accounts WHERE business_id = 1"
    ).fetchone()[0]
    connection.close()
    assert "meta-token-do-not-log" not in stored

    assert set_business_whatsapp_enabled(1, True) is True
    assert get_business_whatsapp_settings(1)["enabled"] is True
    assert set_business_whatsapp_enabled(1, False) is True
    assert get_business_whatsapp_settings(1)["enabled"] is False


def test_connection_is_tenant_scoped_and_phone_number_is_unique(sqlite_temp_db, whatsapp_key):
    connection = sqlite3.connect(sqlite_temp_db)
    connection.execute("INSERT INTO businesses (name, slug) VALUES ('Segundo', 'segundo')")
    connection.commit()
    connection.close()

    _account(1)
    with pytest.raises(WhatsAppConfigurationError, match="asociado"):
        save_business_whatsapp_account(
            2, waba_id="waba-2", phone_number_id="phone-1", access_token="token-2"
        )
    assert get_business_whatsapp_access_token(2) is None
    assert get_business_whatsapp_access_token(1) == "meta-token-do-not-log"

    connection = sqlite3.connect(sqlite_temp_db)
    connection.execute("PRAGMA foreign_keys = ON")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """INSERT INTO whatsapp_messages
               (business_id, account_id, direction, message_type, status)
               VALUES (2, 1, 'inbound', 'text', 'received')"""
        )
    connection.close()


def test_events_are_deduplicated_and_reject_cross_tenant_mapping(sqlite_temp_db, whatsapp_key):
    _account()
    digest = sha256_payload(b"webhook-body")
    event, created = record_whatsapp_webhook_event(
        "phone-1", "wamid.event.1", "message", digest, business_id=1
    )
    assert created is True
    assert event["status"] == "received"
    duplicate, created = record_whatsapp_webhook_event(
        "phone-1", "wamid.event.1", "message", digest, business_id=1
    )
    assert created is False
    assert duplicate["id"] == event["id"]
    with pytest.raises(WhatsAppMessagingError, match="contenido diferente"):
        record_whatsapp_webhook_event(
            "phone-1", "wamid.event.1", "message", sha256_payload(b"changed"), business_id=1
        )
    with pytest.raises(WhatsAppMessagingError, match="no corresponde"):
        record_whatsapp_webhook_event(
            "phone-1", "wamid.event.other", "message", digest, business_id=2
        )
    assert update_whatsapp_webhook_event(event["id"], "processed", business_id=2) is False
    assert update_whatsapp_webhook_event(event["id"], "processed", business_id=1) is True
    unassigned, _ = record_whatsapp_webhook_event(
        "unknown-phone", "unassigned-1", "account_update", digest
    )
    assert update_whatsapp_webhook_event(unassigned["id"], "ignored", business_id=1) is False
    assert update_whatsapp_webhook_event(unassigned["id"], "ignored", business_id=None) is True


def test_message_payload_is_encrypted_and_replay_is_idempotent(sqlite_temp_db, whatsapp_key):
    account = _account()
    payload = {"text": "contenido privado"}
    message, created = record_whatsapp_message(
        1,
        account_id=account["id"],
        direction="outbound",
        message_type="text",
        status="queued",
        idempotency_key="send-1",
        recipient_wa_id="5491112345678",
        payload=payload,
    )
    assert created is True
    assert message["has_payload"] is True
    assert "payload_encrypted" not in message
    assert get_whatsapp_message_payload(1, message["id"]) == payload

    with pytest.raises(WhatsAppMessagingError, match="otro payload"):
        record_whatsapp_message(
            1,
            account_id=account["id"],
            direction="outbound",
            message_type="text",
            status="queued",
            idempotency_key="send-1",
            recipient_wa_id="5491112345678",
            payload={"text": "otro valor que no debe reemplazar el primero"},
        )
    with pytest.raises(WhatsAppMessagingError, match="datos diferentes"):
        record_whatsapp_message(
            1,
            account_id=account["id"],
            direction="inbound",
            message_type="text",
            status="queued",
            idempotency_key="send-1",
            recipient_wa_id="5491112345678",
            payload=payload,
        )
    with pytest.raises(WhatsAppMessagingError, match="datos diferentes"):
        record_whatsapp_message(
            1,
            account_id=account["id"],
            direction="outbound",
            message_type="template",
            status="queued",
            idempotency_key="send-1",
            recipient_wa_id="5491112345678",
            payload=payload,
        )
    with pytest.raises(WhatsAppMessagingError, match="datos diferentes"):
        record_whatsapp_message(
            1,
            account_id=account["id"],
            direction="outbound",
            message_type="text",
            status="queued",
            idempotency_key="send-1",
            recipient_wa_id="5491198765432",
            payload=payload,
        )
    replay, created = record_whatsapp_message(
        1,
        account_id=account["id"],
        direction="outbound",
        message_type="text",
        status="queued",
        idempotency_key="send-1",
        recipient_wa_id="5491112345678",
        payload=payload,
    )
    assert created is False
    assert replay["id"] == message["id"]
    assert get_whatsapp_message_payload(1, replay["id"]) == payload

    with pytest.raises(WhatsAppMessagingError, match="no pertenece"):
        record_whatsapp_message(
            2, account_id=account["id"], direction="inbound", message_type="text", status="received"
        )


def test_disconnect_clears_token_and_disables_channel(sqlite_temp_db, whatsapp_key):
    _account()
    set_business_whatsapp_enabled(1, True)
    assert disconnect_business_whatsapp_account(1) is True
    assert get_business_whatsapp_access_token(1) is None
    settings = get_business_whatsapp_settings(1)
    assert settings["enabled"] is False
    assert settings["account"]["status"] == "disconnected"
    assert settings["account"]["has_credentials"] is False
