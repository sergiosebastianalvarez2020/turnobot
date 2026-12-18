"""Pruebas PostgreSQL reales del almacenamiento WhatsApp multi-tenant."""

import psycopg
import pytest

import services.whatsapp.accounts as accounts
import services.whatsapp.embedded_signup as signup
import services.whatsapp.messaging as messaging
import services.whatsapp.webhooks as webhooks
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
    update_whatsapp_webhook_event,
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
    with psycopg.connect(pg_seed["url"]) as connection:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            connection.execute(
                """INSERT INTO whatsapp_messages
                   (business_id, account_id, direction, message_type, status)
                   VALUES (%s, %s, 'inbound', 'text', 'received')""",
                (business_b, account_a["id"]),
            )
        connection.rollback()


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
    assert (
        update_whatsapp_webhook_event(event["id"], "processed", business_id=business_id + 1)
        is False
    )
    assert update_whatsapp_webhook_event(event["id"], "processed", business_id=business_id) is True
    unassigned, _ = record_whatsapp_webhook_event(
        "pg-unknown-phone", "event-unassigned", "account_update", digest
    )
    assert (
        update_whatsapp_webhook_event(unassigned["id"], "ignored", business_id=business_id) is False
    )
    assert update_whatsapp_webhook_event(unassigned["id"], "ignored", business_id=None) is True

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
    with pytest.raises(WhatsAppMessagingError, match="datos diferentes"):
        record_whatsapp_message(
            business_id,
            account_id=account["id"],
            direction="inbound",
            message_type="text",
            status="queued",
            idempotency_key="pg-send-1",
            payload={"body": "contenido cifrado"},
        )
    with pytest.raises(WhatsAppMessagingError, match="datos diferentes"):
        record_whatsapp_message(
            business_id,
            account_id=account["id"],
            direction="outbound",
            message_type="template",
            status="queued",
            idempotency_key="pg-send-1",
            payload={"body": "contenido cifrado"},
        )


def test_pg_embedded_signup_attempt_is_tenant_bound_and_token_is_encrypted(
    whatsapp_storage, pg_seed, pg_pool, monkeypatch
):
    business_id = pg_seed["business_id"]
    with pg_pool.connection() as connection:
        user_id = connection.execute(
            "INSERT INTO users (email, password_hash) VALUES ('wa-pg@example.test', 'hash') RETURNING id"
        ).fetchone()[0]
    monkeypatch.setenv("META_APP_ID", "123456")
    monkeypatch.setenv("META_APP_SECRET", "test-app-secret")
    monkeypatch.setenv("META_EMBEDDED_SIGNUP_CONFIG_ID", "654321")
    monkeypatch.setattr(signup, "get_connection", lambda: make_pg_proxy(pg_pool))
    calls = []

    def fake_graph(path, **kwargs):
        calls.append(path)
        if path == "/oauth/access_token":
            return {"access_token": "pg-meta-secret"}
        if path == "/123456789":
            return {"id": "123456789"}
        if path == "/123456789/phone_numbers":
            return {"data": [{"id": "987654321", "display_phone_number": "+54 11 5555-0000"}]}
        return {"success": True}

    monkeypatch.setattr(signup, "_graph_request", fake_graph)
    state = signup.create_onboarding_attempt(business_id, user_id, "p" * 32)
    with pytest.raises(signup.EmbeddedSignupError, match="en curso"):
        signup.create_onboarding_attempt(business_id, user_id, "r" * 32)
    result = signup.complete_onboarding(
        state=state,
        business_id=business_id,
        user_id=user_id,
        session_binding="p" * 32,
        code="short-code",
        event="FINISH",
        phone_number_id="987654321",
        messaging_account_id="123456789",
        primary_waac_id=None,
        is_on_biz_app=False,
        registration_pin="123456",
    )
    assert result["account"]["messaging_account_id"] == "123456789"
    assert "pg-meta-secret" not in str(result)
    with pg_pool.connection() as connection:
        saved = connection.execute(
            "SELECT access_token_encrypted FROM business_whatsapp_accounts WHERE business_id = %s",
            (business_id,),
        ).fetchone()[0]
        attempt = connection.execute(
            "SELECT status FROM whatsapp_onboarding_attempts WHERE state_hash = %s",
            (__import__("hashlib").sha256(state.encode()).hexdigest(),),
        ).fetchone()[0]
    assert "pg-meta-secret" not in saved
    assert attempt == "completed"
    assert "/987654321/register" in calls
    cancelled_state = signup.create_onboarding_attempt(business_id, user_id, "q" * 32)
    assert signup.cancel_onboarding(cancelled_state, business_id, user_id, "wrong" * 5) is False
    assert signup.cancel_onboarding(cancelled_state, business_id, user_id, "q" * 32) is True
    failed_state = signup.create_onboarding_attempt(business_id, user_id, "s" * 32)
    assert signup.fail_onboarding(failed_state, business_id, user_id, "s" * 32) is True


def test_pg_account_update_event_deduplicates_and_unmapped_event_is_unassigned(
    whatsapp_storage, pg_seed, pg_pool, monkeypatch
):
    from services.whatsapp.accounts import save_business_whatsapp_account

    business_id = pg_seed["business_id"]
    save_business_whatsapp_account(
        business_id,
        waba_id="123456789",
        messaging_account_id="123456789",
        phone_number_id="987654321",
        access_token="meta-token",
    )
    monkeypatch.setattr(webhooks, "get_connection", lambda: make_pg_proxy(pg_pool))
    body = b'{"object":"whatsapp_business_account","entry":[{"id":"unknown-account","time":42,"changes":[{"field":"account_update","value":{"event":"PARTNER_ADDED"}}]}]}'
    payload = __import__("json").loads(body)
    assert webhooks.process_account_update_webhook(payload, body) == 1
    assert webhooks.process_account_update_webhook(payload, body) == 0
    with pg_pool.connection() as connection:
        row = connection.execute(
            "SELECT business_id, status FROM whatsapp_account_update_events WHERE messaging_account_id = 'unknown-account'"
        ).fetchone()
    assert row[0] is None
    assert row[1] == "processed"
