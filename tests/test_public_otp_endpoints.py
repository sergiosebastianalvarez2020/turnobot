"""Pruebas focalizadas A-11.72: endpoints públicos /verify/request y /verify/confirm."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from flask import Flask

from routes.public import public_verify_confirm, public_verify_request

pytestmark = pytest.mark.no_pg


@pytest.fixture()
def otp_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TURNOBOT_OTP_SECRET", "test-a1172-otp-secret")
    db_path = tmp_path / "a1172_public_otp.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    mig_dir = Path(__file__).resolve().parent.parent / "migrations"
    for sql_file in sorted(mig_dir.glob("*.sql")):
        conn.executescript(sql_file.read_text(encoding="utf-8"))

    conn.execute(
        "INSERT INTO businesses (id, name, slug, active, pending, created_at) "
        "VALUES (101, 'Comercio A', 'comercio-a', 1, 0, datetime('now'))"
    )
    conn.execute(
        "INSERT INTO businesses (id, name, slug, active, pending, created_at) "
        "VALUES (102, 'Comercio B', 'comercio-b', 1, 0, datetime('now'))"
    )
    conn.execute(
        "INSERT INTO business_settings (business_name, slot_duration, timezone, business_id, customer_identity_enabled) "
        "VALUES ('Comercio A', 30, 'America/Argentina/Buenos_Aires', 101, 1)"
    )
    conn.execute(
        "INSERT INTO business_settings (business_name, slot_duration, timezone, business_id, customer_identity_enabled) "
        "VALUES ('Comercio B', 30, 'America/Argentina/Buenos_Aires', 102, 0)"
    )
    conn.commit()
    conn.close()

    def _get_conn():
        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        return c

    class _FakeApp:
        def get_current_business_id(self):
            return getattr(self, "bid", 101)

    fake_app = _FakeApp()
    monkeypatch.setattr("database.database.get_connection", _get_conn)
    monkeypatch.setattr("extensions.valid_csrf_token", lambda token: token == "valid-csrf")

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.add_url_rule(
        "/verify/request",
        endpoint="verify_request",
        view_func=lambda: public_verify_request(fake_app),
        methods=["POST"],
    )
    app.add_url_rule(
        "/verify/confirm",
        endpoint="verify_confirm",
        view_func=lambda: public_verify_confirm(fake_app),
        methods=["POST"],
    )
    return app, fake_app


def test_request_and_confirm_otp_sets_session(otp_app, monkeypatch: pytest.MonkeyPatch):
    app, _ = otp_app
    captured = {}

    def _mock_deliver(business_id, channel, destination, code, **kwargs):
        captured["code"] = code
        return {"ok": True}

    monkeypatch.setattr("services.identity.delivery.deliver_otp", _mock_deliver)

    client = app.test_client()
    # 1. CSRF inválido -> 403
    r_csrf = client.post(
        "/verify/request", json={"csrf_token": "bad", "destination": "+5491122223333"}
    )
    assert r_csrf.status_code == 403

    # 2. Solicitud válida -> 200 sin exponer código
    r_req = client.post(
        "/verify/request",
        json={"csrf_token": "valid-csrf", "channel": "phone", "destination": "+5491122223333"},
    )
    assert r_req.status_code == 200
    body = r_req.get_json()
    assert body["ok"] is True
    assert "code" not in body
    vid = body["verification_id"]

    # 3. Código incorrecto -> 400
    r_bad = client.post(
        "/verify/confirm",
        json={"csrf_token": "valid-csrf", "verification_id": vid, "code": "000000"},
    )
    assert r_bad.status_code == 400

    # 4. Código válido -> 200 y establece session["verified_identity"] usando
    #    solo el identificador opaco del servidor (ignora customer_id arbitrario).
    r_ok = client.post(
        "/verify/confirm",
        json={
            "csrf_token": "valid-csrf",
            "verification_id": vid,
            "code": captured["code"],
            "customer_id": 999999,
            "consent_granted": True,
        },
    )
    assert r_ok.status_code == 200
    with client.session_transaction() as sess:
        vi = sess.get("verified_identity")
        assert vi is not None
        assert vi["business_id"] == 101
        assert vi["verification_id"] == vid
        assert "customer_id" not in vi


def test_request_disabled_business_rejected(otp_app):
    app, fake_app = otp_app
    fake_app.bid = 102
    client = app.test_client()
    r = client.post(
        "/verify/request",
        json={"csrf_token": "valid-csrf", "channel": "phone", "destination": "+5491122223333"},
    )
    assert r.status_code == 400


def test_request_invalid_purpose_rejected(otp_app, monkeypatch: pytest.MonkeyPatch):
    app, _ = otp_app
    monkeypatch.setattr("services.identity.delivery.deliver_otp", lambda *a, **k: {"ok": True})
    client = app.test_client()
    r = client.post(
        "/verify/request",
        json={
            "csrf_token": "valid-csrf",
            "channel": "phone",
            "destination": "+5491122223333",
            "purpose": "invalid",
        },
    )
    assert r.status_code == 400


def test_confirm_invalid_verification_id_format(otp_app):
    app, _ = otp_app
    client = app.test_client()
    r = client.post(
        "/verify/confirm",
        json={"csrf_token": "valid-csrf", "verification_id": "abc", "code": "123456"},
    )
    assert r.status_code == 400


def test_register_public_api_includes_verify_routes():
    from flask import Flask

    from routes.register_public_api import register

    app = Flask(__name__)
    app.secret_key = "test-secret"
    register(app)
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert "/api/verify/request" in rules
    assert "/b/<slug>/api/verify/request" in rules
    assert "/api/verify/confirm" in rules
    assert "/b/<slug>/api/verify/confirm" in rules


def test_request_delivery_error_handled(otp_app, monkeypatch: pytest.MonkeyPatch):
    app, _ = otp_app
    from services.identity.delivery import DeliveryError

    def _failing_deliver(*a, **k):
        raise DeliveryError("Provider down")

    monkeypatch.setattr("services.identity.delivery.deliver_otp", _failing_deliver)
    client = app.test_client()
    r = client.post(
        "/verify/request",
        json={"csrf_token": "valid-csrf", "channel": "phone", "destination": "+5491122223333"},
    )
    assert r.status_code == 400


def test_confirm_verification_error_handled(otp_app):
    app, _ = otp_app
    client = app.test_client()
    # Non-existent verification_id -> VerificationError from validate_challenge_code
    r = client.post(
        "/verify/confirm",
        json={"csrf_token": "valid-csrf", "verification_id": 99999, "code": "123456"},
    )
    assert r.status_code == 400
