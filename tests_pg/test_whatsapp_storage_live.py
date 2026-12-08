"""Pruebas PostgreSQL reales del almacenamiento WhatsApp multi-tenant."""

import psycopg
import pytest

import services.whatsapp.accounts as accounts
import services.whatsapp.messaging as messaging
from services.whatsapp.accounts import (
    WhatsAppConfigurationError,
    get_business_whatsapp_access_token,
    get_business_whatsapp_settings,
    save_business_whatsapp_account,
    set_business_whatsapp_enabled,
)
from services.whatsapp.messaging import (
    WhatsAppMessagingError,
    get_whatsapp_message_payload,
    record_whatsapp_message,
    record_whatsapp_webhook_event,
    sha256_payload,
)
from tests_pg._helpers import make_pg_proxy


@pytest.fixture
def whatsapp_storage(pg_pool, monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "test-whatsapp-key-32-bytes-minimum")
    monkeypatch.setattr(accounts, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setattr(messaging, "get_connection", lambda: make_pg_proxy(pg_pool))


def test_pg_account_configuration_defaults_off_and_keeps_token_encrypted(
    whatsapp_storage, pg_seed, pg_pool
):
    business_id = pg_seed["business_id"]
    assert get_business_whatsapp_settings(business_id)["enabled"] is False
    with pytest.raises(WhatsAppConfigurationError, match="Conectá"):
        set_business_whatsapp_enabled(business_id, True)

    account = save_business_whatsapp_account(
        business_id,
        waba_id="pg-waba",
        phone_number_id="pg-phone-1",
        display_phone_number="+54 11 5555-0000",
        access_token="postgres-secret-token",
    )
    assert account["has_credentials"] is True
    assert "access_token" not in account
    assert get_business_whatsapp_access_token(business_id) == "postgres-secret-token"

    with pg_pool.connection() as connection:
        stored = connection.execute(
            "SELECT access_token_encrypted FROM business_whatsapp_accounts WHERE business_id = %s",
            (business_id,),
        ).fetchone()[0]
    assert "postgres-secret-token" not in stored
    assert set_business_whatsapp_enabled(business_id, True) is True
    assert get_business_whatsapp_settings(business_id)["enabled"] is True


def test_pg_account_and_message_constraints_enforce_tenant_boundary(
    whatsapp_storage, pg_seed, pg_pool
):
    business_a = pg_seed["business_id"]
    with psycopg.connect(pg_seed["url"]) as connection:
        business_b = connection.execute(
            "INSERT INTO businesses (name, slug) VALUES ('Segundo', 'whatsapp-segundo') RETURNING id"
        ).fetchone()[0]

    account_a = save_business_whatsapp_account(
        business_a, waba_id="waba-a", phone_number_id="phone-a", access_token="token-a"
    )
    with pytest.raises(WhatsAppConfigurationError, match="asociado"):
        save_business_whatsapp_account(
            business_b, waba_id="waba-b", phone_number_id="phone-a", access_token="token-b"
        )
    with pytest.raises(WhatsAppMessagingError, match="no pertenece"):
        record_whatsapp_message(
            business_b,
            account_id=account_a["id"],
            direction="inbound",
            message_type="text",
            status="received",
        )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with psycopg.connect(pg_seed["url"]) as connection:
            connection.execute(
                """INSERT INTO whatsapp_messages
                   (business_id, account_id, direction, message_type, status)
                   VALUES (%s, %s, 'inbound', 'text', 'received')""",
                (business_b, account_a["id"]),
            )


def test_pg_event_and_message_records_are_idempotent_and_payload_scoped(whatsapp_storage, pg_seed):
    business_id = pg_seed["business_id"]
    account = save_business_whatsapp_account(
        business_id,
        waba_id="waba-events",
        phone_number_id="phone-events",
        access_token="event-token",
    )
    digest = sha256_payload(b"pg-body")
    event, created = record_whatsapp_webhook_event(
        "phone-events", "event-1", "message", digest, business_id=business_id
    )
    assert created is True
    replay, created = record_whatsapp_webhook_event(
        "phone-events", "event-1", "message", digest, business_id=business_id
    )
    assert created is False
    assert replay["id"] == event["id"]

    message, created = record_whatsapp_message(
        business_id,
        account_id=account["id"],
        direction="outbound",
        message_type="text",
        status="queued",
        idempotency_key="pg-send-1",
        payload={"body": "contenido cifrado"},
    )
    assert created is True
    assert get_whatsapp_message_payload(business_id, message["id"]) == {"body": "contenido cifrado"}
    assert get_whatsapp_message_payload(business_id + 1000, message["id"]) is None
