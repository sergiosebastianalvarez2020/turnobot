"""Pruebas de persistencia, firma y onboarding de Meta con Graph API simulada."""

import hashlib
import hmac
import json

import pytest
from flask import Flask

import routes.whatsapp as whatsapp_routes
import services.whatsapp.embedded_signup as signup
import services.whatsapp.webhooks as webhooks
from database.database import get_connection
from services.whatsapp.accounts import get_business_whatsapp_settings
from services.whatsapp.embedded_signup import (
    EmbeddedSignupError,
    cancel_onboarding,
    complete_onboarding,
    create_onboarding_attempt,
    fail_onboarding,
)

pytestmark = pytest.mark.no_pg


@pytest.fixture
def meta_db(sqlite_temp_db, monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "test-whatsapp-key-32-bytes-minimum")
    monkeypatch.setenv("META_APP_ID", "123456")
    monkeypatch.setenv("META_APP_SECRET", "test-app-secret")
    monkeypatch.setenv("META_EMBEDDED_SIGNUP_CONFIG_ID", "654321")
    monkeypatch.setenv("META_WEBHOOK_VERIFY_TOKEN", "verify-test")
    connection = get_connection()
    try:
        connection.execute(
            "INSERT INTO users (email, password_hash) VALUES (?, ?)",
            ("wa-test@example.test", "hash"),
        )
        connection.commit()
    finally:
        connection.close()
    return sqlite_temp_db


def test_meta_v5_onboarding_checks_ids_subscribes_registers_and_encrypts_token(
    meta_db, monkeypatch
):
    calls = []

    def fake_graph(path, **kwargs):
        calls.append((path, kwargs))
        if path == "/oauth/access_token":
            assert kwargs["params"]["code"] == "short-lived-code"
            return {"access_token": "long-lived-secret"}
        if path == "/123456789":
            return {"id": "123456789"}
        if path == "/123456789/phone_numbers":
            return {"data": [{"id": "987654321", "display_phone_number": "+54 11 5555-0000"}]}
        return {"success": True}

    monkeypatch.setattr(signup, "_graph_request", fake_graph)
    state = create_onboarding_attempt(1, 1, "x" * 32)
    result = complete_onboarding(
        state=state,
        business_id=1,
        user_id=1,
        session_binding="x" * 32,
        code="short-lived-code",
        event="FINISH",
        phone_number_id="987654321",
        messaging_account_id="123456789",
        primary_waac_id=None,
        is_on_biz_app=False,
        registration_pin="123456",
    )
    assert result["status"] == "connected"
    assert result["account"]["messaging_account_id"] == "123456789"
    assert result["account"]["primary_waac_id"] is None
    assert get_business_whatsapp_settings(1)["enabled"] is False
    assert get_business_whatsapp_settings(1)["account"]["has_credentials"] is True
    assert ("/123456789/subscribed_apps", "POST") in [
        (path, opts.get("method", "GET")) for path, opts in calls
    ]
    assert ("/987654321/register", "POST") in [
        (path, opts.get("method", "GET")) for path, opts in calls
    ]


def test_meta_coexistence_event_skips_number_registration(meta_db, monkeypatch):
    calls = []

    def fake_graph(path, **kwargs):
        calls.append(path)
        if path == "/oauth/access_token":
            return {"access_token": "coexistence-token"}
        if path == "/123456789":
            return {"id": "123456789"}
        if path == "/123456789/phone_numbers":
            return {"data": [{"id": "987654321"}]}
        return {"success": True}

    monkeypatch.setattr(signup, "_graph_request", fake_graph)
    state = create_onboarding_attempt(1, 1, "x" * 32)
    result = complete_onboarding(
        state=state,
        business_id=1,
        user_id=1,
        session_binding="x" * 32,
        code="short-lived-code",
        event="FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING",
        phone_number_id="987654321",
        messaging_account_id="123456789",
        primary_waac_id="222222222",
        is_on_biz_app=True,
    )
    assert result["account"]["is_on_biz_app"] is True
    assert result["account"]["primary_waac_id"] == "222222222"
    assert "/987654321/register" not in calls


def test_onboarding_rejects_bad_tenant_state_and_phone_membership(meta_db, monkeypatch):
    monkeypatch.setattr(signup, "_graph_request", lambda path, **kwargs: {"access_token": "token"})
    state = create_onboarding_attempt(1, 1, "x" * 32)
    with pytest.raises(EmbeddedSignupError, match="expiró"):
        complete_onboarding(
            state=state,
            business_id=1,
            user_id=999,
            session_binding="x" * 32,
            code="code",
            event="FINISH",
            phone_number_id="987654321",
            messaging_account_id="123456789",
            primary_waac_id=None,
            is_on_biz_app=False,
            registration_pin="123456",
        )
    assert cancel_onboarding(state, 1, 1, "x" * 32) is True
    state = create_onboarding_attempt(1, 1, "x" * 32)
    monkeypatch.setattr(
        signup,
        "_graph_request",
        lambda path, **kwargs: (
            {"access_token": "token"}
            if path == "/oauth/access_token"
            else ({"id": "123456789"} if path == "/123456789" else {"data": []})
        ),
    )
    with pytest.raises(EmbeddedSignupError, match="no pertenece"):
        complete_onboarding(
            state=state,
            business_id=1,
            user_id=1,
            session_binding="x" * 32,
            code="code",
            event="FINISH",
            phone_number_id="987654321",
            messaging_account_id="123456789",
            primary_waac_id=None,
            is_on_biz_app=False,
            registration_pin="123456",
        )


def test_onboarding_cancel_is_one_time_and_bound_to_session(meta_db):
    state = create_onboarding_attempt(1, 1, "session-binding-1234567890")
    with pytest.raises(EmbeddedSignupError, match="en curso"):
        create_onboarding_attempt(1, 1, "another-session-binding-123456")
    assert cancel_onboarding(state, 1, 1, "different-session-binding") is False
    assert cancel_onboarding(state, 1, 1, "session-binding-1234567890") is True
    assert cancel_onboarding(state, 1, 1, "session-binding-1234567890") is False


def test_onboarding_without_exchange_code_is_failed_not_cancelled(meta_db):
    state = create_onboarding_attempt(1, 1, "session-binding-1234567890")
    assert fail_onboarding(state, 1, 1, "session-binding-1234567890") is True
    assert create_onboarding_attempt(1, 1, "retry-session-binding-123456")


def test_admin_onboarding_start_uses_authenticated_tenant_and_csrf(meta_db, monkeypatch):
    app = Flask(__name__)
    app.secret_key = "test-only-secret"
    app.add_url_rule(
        "/admin/whatsapp/onboarding/start",
        view_func=whatsapp_routes.onboarding_start,
        methods=["POST"],
    )
    guard_calls = []
    monkeypatch.setattr(
        whatsapp_routes, "_require_admin_membership", lambda: guard_calls.append(True) or None
    )
    monkeypatch.setattr(whatsapp_routes, "get_current_business_id", lambda: 1)
    with app.test_client() as client:
        with client.session_transaction() as browser_session:
            browser_session["user_id"] = 1
            browser_session["csrf_token"] = "admin-session-csrf-token-123456"
        denied = client.post(
            "/admin/whatsapp/onboarding/start",
            json={"business_id": 999},
            headers={"X-CSRF-Token": "wrong"},
        )
        assert denied.status_code == 400
        response = client.post(
            "/admin/whatsapp/onboarding/start",
            json={"business_id": 999},
            headers={"X-CSRF-Token": "admin-session-csrf-token-123456"},
        )
    assert response.status_code == 200
    assert response.json["signup_version"] == "v5"
    assert len(guard_calls) == 2
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT business_id, user_id, session_hash FROM whatsapp_onboarding_attempts"
        ).fetchone()
    finally:
        connection.close()
    assert row["business_id"] == 1
    assert row["user_id"] == 1
    assert row["session_hash"] == hashlib.sha256(b"admin-session-csrf-token-123456").hexdigest()


@pytest.mark.parametrize(
    "view_name,path",
    [
        ("onboarding_complete", "/admin/whatsapp/onboarding/complete"),
        ("onboarding_cancel", "/admin/whatsapp/onboarding/cancel"),
        ("onboarding_fail", "/admin/whatsapp/onboarding/fail"),
        ("toggle_channel", "/admin/whatsapp/enabled"),
        ("disconnect_channel", "/admin/whatsapp/disconnect"),
    ],
)
def test_admin_whatsapp_routes_reject_bad_csrf(monkeypatch, view_name, path):
    app = Flask(__name__)
    app.secret_key = "test-only-secret"
    app.add_url_rule(path, view_func=getattr(whatsapp_routes, view_name), methods=["POST"])
    monkeypatch.setattr(whatsapp_routes, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(whatsapp_routes, "get_current_business_id", lambda: 1)
    with app.test_client() as client:
        with client.session_transaction() as browser_session:
            browser_session["user_id"] = 1
            browser_session["csrf_token"] = "admin-session-csrf-token-123456"
        response = client.post(path, json={}, headers={"X-CSRF-Token": "wrong"})
    assert response.status_code == 400


def test_webhook_hmac_and_account_update_deduplicate_and_keep_unknown_tenant_null(
    meta_db, monkeypatch
):
    monkeypatch.setattr(webhooks, "get_connection", get_connection)
    raw = json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "unknown-meta-id",
                    "time": 99,
                    "changes": [{"field": "account_update", "value": {"event": "PARTNER_ADDED"}}],
                }
            ],
        },
        separators=(",", ":"),
    ).encode()
    signature = "sha256=" + hmac.new(b"test-app-secret", raw, hashlib.sha256).hexdigest()
    assert webhooks.valid_meta_signature(raw, signature) is True
    assert webhooks.valid_meta_signature(raw + b"!", signature) is False
    payload = json.loads(raw)
    assert webhooks.process_account_update_webhook(payload, raw) == 1
    assert webhooks.process_account_update_webhook(payload, raw) == 0
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT business_id, status FROM whatsapp_account_update_events WHERE messaging_account_id = ?",
            ("unknown-meta-id",),
        ).fetchone()
    finally:
        connection.close()
    assert row["business_id"] is None
    assert row["status"] == "processed"
