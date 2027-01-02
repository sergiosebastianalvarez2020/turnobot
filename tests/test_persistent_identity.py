"""Customer auth and booking boundaries on SQLite and disposable PostgreSQL."""

from __future__ import annotations

import json
import secrets
import shlex
from contextlib import closing
from datetime import date, timedelta
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest
from waitress import create_server  # type: ignore[import-untyped]
from waitress.adjustments import Adjustments  # type: ignore[import-untyped]
from werkzeug.middleware.proxy_fix import ProxyFix

import app as application
from database import database
from services import appointments
from services.identity import config, sessions
from tests.test_google_calendar_hybrid import db_connect  # noqa:F401

pytestmark = pytest.mark.no_pg
ORIGIN = "https://turnobot.test"
PHONE = "3838439222"


@pytest.fixture
def identity_env(db_connect, monkeypatch):  # noqa:F811
    import application.tenant as tenant
    import routes.customer_identity as routes
    import routes.customer_identity_admin as controls
    from services import domicilio
    from services.identity import chat

    for module in [
        database,
        appointments,
        config,
        routes,
        tenant,
        controls,
        chat,
        application,
        domicilio,
    ]:
        monkeypatch.setattr(module, "get_connection", db_connect)
    monkeypatch.setenv("TURNOBOT_OTP_SECRET", "synthetic-otp-secret-not-production")
    with closing(db_connect()) as db:
        bid = db.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES ('Identidad','identity',TRUE,FALSE)"
        ).lastrowid
        other = db.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES ('Otro','other-identity',TRUE,FALSE)"
        ).lastrowid
        for identifier in [bid, other]:
            db.execute(
                "INSERT INTO business_settings(business_id,business_name,timezone,customer_identity_enabled) VALUES (?,'Identidad','UTC',TRUE)",
                (identifier,),
            )
            db.execute(
                "INSERT INTO services(business_id,name,duration) VALUES (?,'Consulta',30)",
                (identifier,),
            )
            for day in range(7):
                db.execute(
                    "INSERT INTO weekly_schedules(business_id,day_of_week,is_open,morning_start,morning_end) VALUES (?,?,TRUE,'09:00','18:00')",
                    (identifier, day),
                )
        db.commit()
    config.save({"enabled": True})
    application.rate_limit_state.clear()
    captured = {}

    def deliver(business_id, channel, destination, code, **kwargs):
        captured["code"] = code
        return {"ok": True}

    monkeypatch.setattr("services.identity.delivery.deliver_otp", deliver)
    client = application.app.test_client()
    with client.session_transaction(base_url=ORIGIN) as cookie:
        cookie["csrf_token"] = "valid-test-csrf"
    return SimpleNamespace(
        connect=db_connect, bid=bid, other=other, client=client, captured=captured
    )


def post(env, path, data, *, customer_csrf=False, client=None):
    client = client or env.client
    headers = {}
    if customer_csrf:
        cookie = client.get_cookie(sessions.CSRF_COOKIE, domain="turnobot.test")
        if cookie:
            headers["X-Customer-CSRF"] = cookie.value
    return client.post(path, json=data, headers=headers, base_url=ORIGIN)


def login(env, remember=True, phone=PHONE, channel="phone"):
    request = post(
        env,
        "/b/identity/api/verify/request",
        {
            "csrf_token": "valid-test-csrf",
            "channel": channel,
            "destination": phone,
            "purpose": "booking",
        },
    )
    assert request.status_code == 200, request.text
    identifier = request.json["verification_id"]
    response = post(
        env,
        "/b/identity/api/verify/confirm",
        {
            "csrf_token": "valid-test-csrf",
            "verification_id": identifier,
            "code": env.captured["code"],
            "purpose": "booking",
            "consent_granted": True,
            "remember_device": remember,
            "display_name": "Cliente Sintético",
        },
    )
    assert response.status_code == 200, response.text
    return identifier, response


def booking(env, hour="09:00", **extra):
    return post(
        env,
        "/b/identity/api/reservar",
        {
            "nombre": "Cliente Sintético",
            "telefono": PHONE,
            "servicio": "Consulta",
            "fecha": "2031-02-05",
            "hora": hour,
            "terms_accepted": True,
            "terms_version": "2026-12-26",
            "idempotency_key": secrets.token_urlsafe(16),
            **extra,
        },
        customer_csrf=True,
    )


def test_direct_api_cannot_bypass_otp_or_supply_customer_id(identity_env):
    env = identity_env
    response = booking(env, customer_id=1, authenticated_customer_id=1, verification_id=1)
    assert response.status_code == 400
    assert response.json["reason"] == "verification_required"
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM appointments WHERE business_id=?", (env.bid,)
            ).fetchone()[0]
            == 0
        )


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_aws_waitress_keeps_https_origin_and_csrf_for_customer_booking(identity_env):
    env = identity_env
    login(env)
    config_path = (
        Path(__file__).resolve().parents[1]
        / "deploy/systemd-aws-proposal/turnobot.service.d/nginx-https.conf"
    )
    exec_start = [
        line.removeprefix("ExecStart=")
        for line in config_path.read_text(encoding="utf-8").splitlines()
        if line.startswith("ExecStart=") and line != "ExecStart="
    ]
    (command,) = exec_start
    options, apps = Adjustments.parse_args(shlex.split(command)[1:])
    assert apps == ["wsgi:app"]
    assert options["host"] == "127.0.0.1"
    options.pop("help")
    options.pop("call")
    server = create_server(
        ProxyFix(application.app.wsgi_app, x_proto=1),
        **{**options, "port": 0, "asyncore_loop_timeout": 0.1},
    )
    worker = Thread(target=server.run, daemon=True)
    worker.start()
    cookie_names = [
        sessions.SESSION_COOKIE,
        sessions.DEVICE_COOKIE,
        sessions.CSRF_COOKIE,
        "session",
    ]
    cookies = {
        name: env.client.get_cookie(name, domain="turnobot.test").value for name in cookie_names
    }
    body = json.dumps(
        {
            "nombre": "Cliente Sintético",
            "telefono": PHONE,
            "servicio": "Consulta",
            "fecha": "2031-02-05",
            "hora": "09:00",
            "terms_accepted": True,
            "terms_version": "2026-12-26",
            "idempotency_key": "aws-https-replay",
        }
    )

    def submit(origin, *, csrf):
        headers = {
            "Host": "turnobot.test",
            "X-Forwarded-Proto": "https",
            "Origin": origin,
            "Content-Type": "application/json",
            "Cookie": "; ".join(f"{name}={value}" for name, value in cookies.items()),
        }
        if csrf:
            headers["X-Customer-CSRF"] = cookies[sessions.CSRF_COOKIE]
        with closing(HTTPConnection("127.0.0.1", server.effective_port, timeout=5)) as http:
            http.request("POST", "/b/identity/api/reservar", body, headers)
            response = http.getresponse()
            return response.status, json.loads(response.read())

    try:
        invalid_origin = submit("https://other.invalid", csrf=True)
        assert invalid_origin[0] == 400
        assert invalid_origin[1]["reason"] == "csrf_required"
        missing_csrf = submit(ORIGIN, csrf=False)
        assert missing_csrf[0] == 400
        assert missing_csrf[1]["reason"] == "csrf_required"
        first = submit(ORIGIN, csrf=True)
        replay = submit(ORIGIN, csrf=True)
        assert (first[0], replay[0]) == (201, 200)
        assert first[1]["appointment_id"] == replay[1]["appointment_id"]
    finally:
        server.task_dispatcher.shutdown()
        server.close()
        worker.join(timeout=3)


def test_first_otp_then_second_booking_without_otp(identity_env):
    env = identity_env
    identifier, response = login(env)
    cookies = response.headers.getlist("Set-Cookie")
    assert any(
        sessions.SESSION_COOKIE in c and "Secure" in c and "HttpOnly" in c and "Max-Age=" in c
        for c in cookies
    )
    one = booking(env)
    assert one.status_code == 201, one.text
    two = booking(env, "10:00")
    assert two.status_code == 201, two.text
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT status FROM contact_verifications WHERE id=?", (identifier,)
            ).fetchone()[0]
            == "consumed"
        )
        assert (
            db.execute(
                "SELECT count(DISTINCT customer_id) FROM appointments WHERE business_id=?",
                (env.bid,),
            ).fetchone()[0]
            == 1
        )
        row = db.execute("SELECT token_hash,csrf_hash FROM customer_sessions").fetchone()
        assert len(row[0]) == 64
        assert (
            env.client.get_cookie(sessions.SESSION_COOKIE, domain="turnobot.test").value != row[0]
        )


def test_valid_code_cannot_issue_multiple_sessions(identity_env):
    env = identity_env
    identifier, _ = login(env)
    again = post(
        env,
        "/b/identity/api/verify/confirm",
        {
            "csrf_token": "valid-test-csrf",
            "verification_id": identifier,
            "code": env.captured["code"],
            "purpose": "booking",
            "consent_granted": True,
        },
    )
    assert again.status_code == 400
    with closing(env.connect()) as db:
        assert db.execute("SELECT count(*) FROM customer_sessions").fetchone()[0] == 1


def test_csrf_rotation_and_old_cookie_replay(identity_env):
    env = identity_env
    login(env)
    old = env.client.get_cookie(sessions.SESSION_COOKIE, domain="turnobot.test").value
    assert post(env, "/b/identity/cliente/sesion", {"action": "rotate"}).status_code == 403
    assert (
        post(
            env, "/b/identity/cliente/sesion", {"action": "rotate"}, customer_csrf=True
        ).status_code
        == 200
    )
    fresh = env.client.get_cookie(sessions.SESSION_COOKIE, domain="turnobot.test").value
    assert fresh != old
    env.client.set_cookie(sessions.SESSION_COOKIE, old, domain="turnobot.test")
    assert (
        env.client.get("/b/identity/cliente/identidad", base_url=ORIGIN).json["authenticated"]
        is False
    )


@pytest.mark.parametrize("kind", ["absolute", "idle", "device", "blocked"])
def test_expiry_revocation_and_identity_status(identity_env, monkeypatch, kind):
    env = identity_env
    login(env)
    if kind in {"absolute", "idle"}:
        instant = sessions.now() + timedelta(days=91 if kind == "absolute" else 31)
        monkeypatch.setattr(sessions, "now", lambda: instant)
    else:
        with closing(env.connect()) as db:
            if kind == "device":
                db.execute("UPDATE trusted_devices SET revoked_at=CURRENT_TIMESTAMP")
            else:
                db.execute("UPDATE customers SET status='blocked'")
            db.commit()
    assert (
        env.client.get("/b/identity/cliente/identidad", base_url=ORIGIN).json["authenticated"]
        is False
    )


def test_global_recognition_does_not_link_on_visit(identity_env):
    env = identity_env
    login(env)
    assert env.client.get("/b/other-identity/cliente/identidad", base_url=ORIGIN).json[
        "authenticated"
    ]
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM business_customers WHERE business_id=?", (env.other,)
            ).fetchone()[0]
            == 0
        )


def test_private_appointments_have_real_values_and_preserve_scope(identity_env):
    env = identity_env
    anonymous = env.client.get("/b/identity/cliente/turnos", base_url=ORIGIN)
    assert anonymous.status_code == 401
    login(env)
    booked = booking(env)
    assert booked.status_code == 201, booked.text
    owned_id = booked.json["appointment_id"]
    with closing(env.connect()) as db:
        customer_id = db.execute(
            "SELECT customer_id FROM appointments WHERE id=?", (owned_id,)
        ).fetchone()[0]
        other_customer = db.execute(
            "INSERT INTO customers(public_id,display_name) VALUES (?,?)",
            ("other-private-customer", "Otro"),
        ).lastrowid
        cancelled_id = db.execute(
            """INSERT INTO appointments(business_id,customer_id,customer_name,service,
                   appointment_date,appointment_time,appointment_end,duration,status)
               VALUES (?,?,?,'Consulta','2031-02-05','12:00','12:30',30,'cancelled')""",
            (env.bid, customer_id, "Cliente Sintético"),
        ).lastrowid
        other_id = db.execute(
            """INSERT INTO appointments(business_id,customer_id,customer_name,service,
                   appointment_date,appointment_time,appointment_end,duration)
               VALUES (?,?,?,'Turno ajeno','2031-02-05','10:00','10:30',30)""",
            (env.bid, other_customer, "Otro"),
        ).lastrowid
        db.execute(
            """INSERT INTO appointments(business_id,customer_id,customer_name,service,
                   appointment_date,appointment_time,appointment_end,duration)
               VALUES (?,?,?,'Otro comercio','2031-02-05','11:00','11:30',30)""",
            (env.other, customer_id, "Cliente Sintético"),
        )
        db.commit()
    response = env.client.get("/b/identity/cliente/turnos", base_url=ORIGIN)
    assert response.status_code == 200
    assert response.json == {
        "success": True,
        "appointments": [
            {
                "id": cancelled_id,
                "service": "Consulta",
                "date": "2031-02-05",
                "time": "12:00",
                "end": "12:30",
                "status": "cancelled",
                "duration": 30,
                "group_booking": None,
                "preparation_instructions": [],
                "technical_visit": None,
                "visit_confirmation": None,
            },
            {
                "id": owned_id,
                "service": "Consulta",
                "date": "2031-02-05",
                "time": "09:00",
                "end": "09:30",
                "status": "confirmed",
                "duration": 30,
                "group_booking": None,
                "preparation_instructions": [],
                "technical_visit": None,
                "visit_confirmation": None,
            },
        ],
    }
    for action in ("cancel", "reschedule"):
        denied = post(
            env,
            "/b/identity/cliente/operacion",
            {"operation": action, "appointment_id": other_id},
            customer_csrf=True,
        )
        assert denied.status_code == 404
    other_business = env.client.get("/b/other-identity/cliente/turnos", base_url=ORIGIN)
    assert other_business.status_code == 200
    assert [item["service"] for item in other_business.json["appointments"]] == ["Otro comercio"]


def test_management_ownership_confirmation_and_tenant(identity_env):
    env = identity_env
    login(env)
    with closing(env.connect()) as db:
        db.execute(
            """INSERT INTO google_calendar_connections
               (business_id,google_calendar_id,generation,access_token_encrypted)
               VALUES (?,'synthetic-calendar','synthetic-generation','synthetic-token')""",
            (env.bid,),
        )
        db.commit()
    first = booking(env)
    assert first.status_code == 201, first.text
    identifier = first.json["appointment_id"]
    with closing(env.connect()) as db:
        initial_revision = db.execute(
            "SELECT revision FROM google_calendar_outbox WHERE business_id=? AND appointment_id=?",
            (env.bid, identifier),
        ).fetchone()[0]
    assert initial_revision >= 1
    operation_url = "/b/identity/cliente/operacion"
    request_data = {"operation": "cancel", "appointment_id": identifier}
    assert post(env, operation_url, request_data).status_code == 403
    assert (
        env.client.post(
            operation_url,
            json=request_data,
            headers={"X-Customer-CSRF": "invalid"},
            base_url=ORIGIN,
        ).status_code
        == 403
    )
    assert (
        env.client.post(
            operation_url,
            json=request_data,
            headers={
                "Origin": "https://attacker.invalid",
                "X-Customer-CSRF": env.client.get_cookie(
                    sessions.CSRF_COOKIE, domain="turnobot.test"
                ).value,
            },
            base_url=ORIGIN,
        ).status_code
        == 403
    )
    assert (
        application.app.test_client()
        .post(operation_url, json=request_data, base_url=ORIGIN)
        .status_code
        == 401
    )
    assert (
        post(
            env,
            "/b/identity/cliente/operacion",
            {"confirm": True, "confirmation": "forged"},
            customer_csrf=True,
        ).status_code
        == 409
    )
    wrong = post(
        env,
        "/b/other-identity/cliente/operacion",
        {"operation": "cancel", "appointment_id": identifier},
        customer_csrf=True,
    )
    assert wrong.status_code == 404
    preview = post(
        env,
        "/b/identity/cliente/operacion",
        {
            "operation": "reschedule",
            "appointment_id": identifier,
            "date": "2031-02-05",
            "time": "11:00",
        },
        customer_csrf=True,
    )
    assert preview.status_code == 200, preview.text
    done = post(
        env,
        "/b/identity/cliente/operacion",
        {"confirm": True, "confirmation": preview.json["confirmation"]},
        customer_csrf=True,
    )
    assert done.status_code == 200, done.text
    assert done.json["success"], done.text
    with closing(env.connect()) as db:
        row = db.execute(
            "SELECT appointment_time,status FROM appointments WHERE id=?", (identifier,)
        ).fetchone()
        revision = db.execute(
            "SELECT revision,status FROM google_calendar_outbox WHERE business_id=? AND appointment_id=?",
            (env.bid, identifier),
        ).fetchone()
    assert str(row[0]).startswith("11:00")
    assert row[1] == "confirmed"
    assert revision[0] > initial_revision
    assert revision[1] == "queued"
    preview = post(
        env,
        "/b/identity/cliente/operacion",
        {"operation": "cancel", "appointment_id": identifier},
        customer_csrf=True,
    )
    done = post(
        env,
        "/b/identity/cliente/operacion",
        {"confirm": True, "confirmation": preview.json["confirmation"]},
        customer_csrf=True,
    )
    assert done.status_code == 200, done.text
    assert done.json["success"], done.text
    with closing(env.connect()) as db:
        assert (
            db.execute("SELECT status FROM appointments WHERE id=?", (identifier,)).fetchone()[0]
            == "cancelled"
        )
        final_revision = db.execute(
            "SELECT revision,status FROM google_calendar_outbox WHERE business_id=? AND appointment_id=?",
            (env.bid, identifier),
        ).fetchone()
    assert final_revision[0] > revision[0]
    assert final_revision[1] == "queued"
    assert (
        post(
            env,
            operation_url,
            {"confirm": True, "confirmation": preview.json["confirmation"]},
            customer_csrf=True,
        ).status_code
        == 409
    )


def test_shared_device_session_cookies_and_forget(identity_env):
    env = identity_env
    _, response = login(env, False)
    assert all("Max-Age=" not in c for c in response.headers.getlist("Set-Cookie"))
    assert (
        post(
            env, "/b/identity/cliente/sesion", {"action": "forget"}, customer_csrf=True
        ).status_code
        == 200
    )
    assert (
        env.client.get("/b/identity/cliente/identidad", base_url=ORIGIN).json["authenticated"]
        is False
    )


def test_session_action_validates_device_and_unknown_action(identity_env):
    env = identity_env
    login(env)
    url = "/b/identity/cliente/sesion"

    invalid_device = post(
        env, url, {"action": "revoke_device", "device_id": "not-an-integer"}, customer_csrf=True
    )
    assert invalid_device.status_code == 400
    assert invalid_device.json["code"] == "invalid_device"

    unknown_action = post(env, url, {"action": "not-supported"}, customer_csrf=True)
    assert unknown_action.status_code == 400
    assert unknown_action.json["code"] == "invalid_action"
    denied_consent = post(env, url, {"action": "consent", "granted": False}, customer_csrf=True)
    assert denied_consent.status_code == 400
    assert denied_consent.json["code"] == "consent_required"
    assert env.client.get("/b/identity/cliente/identidad", base_url=ORIGIN).json["authenticated"]

    token = env.client.get_cookie(sessions.SESSION_COOKIE, domain="turnobot.test").value
    device = env.client.get_cookie(sessions.DEVICE_COOKIE, domain="turnobot.test").value
    with closing(env.connect()) as db:
        principal = sessions.resolve(db, token, device)
    assert principal is not None
    revoked = post(
        env, url, {"action": "revoke_device", "device_id": principal.device_id}, customer_csrf=True
    )
    assert revoked.status_code == 200
    assert (
        env.client.get("/b/identity/cliente/identidad", base_url=ORIGIN).json["authenticated"]
        is False
    )


def test_stolen_session_cookie_alone_cannot_authenticate(identity_env):
    env = identity_env
    login(env)
    attacker = application.app.test_client()
    attacker.set_cookie(
        sessions.SESSION_COOKIE,
        env.client.get_cookie(sessions.SESSION_COOKIE, domain="turnobot.test").value,
        domain="turnobot.test",
    )
    assert (
        attacker.get("/b/identity/cliente/identidad", base_url=ORIGIN).json["authenticated"]
        is False
    )


def test_identity_disabled_preserves_classic_booking(identity_env):
    env = identity_env
    with closing(env.connect()) as db:
        db.execute(
            "UPDATE business_settings SET customer_identity_enabled=FALSE WHERE business_id=?",
            (env.bid,),
        )
        db.commit()
    assert booking(env).status_code == 201


def test_forged_session_and_fixation_are_not_adopted(identity_env):
    env = identity_env
    env.client.set_cookie(sessions.SESSION_COOKIE, "attacker-chosen", domain="turnobot.test")
    login(env)
    assert (
        env.client.get_cookie(sessions.SESSION_COOKIE, domain="turnobot.test").value
        != "attacker-chosen"
    )
    env.client.set_cookie(sessions.DEVICE_COOKIE, "forged-device", domain="turnobot.test")
    assert (
        env.client.get("/b/identity/cliente/identidad", base_url=ORIGIN).json["authenticated"]
        is False
    )


def test_idempotency_cannot_disclose_another_customers_booking(identity_env):
    env = identity_env
    login(env)
    one = booking(env, idempotency_key="private-receipt")
    assert one.status_code == 201, one.text
    attacker = application.app.test_client()
    response = post(
        env,
        "/b/identity/api/reservar",
        {
            "nombre": "Intruso",
            "telefono": PHONE,
            "servicio": "Consulta",
            "fecha": "2031-02-05",
            "hora": "09:00",
            "terms_accepted": True,
            "terms_version": "2026-12-26",
            "idempotency_key": "private-receipt",
        },
        client=attacker,
    )
    assert response.status_code == 400
    assert "Cliente Sint" not in response.text
    replay = booking(env, idempotency_key="private-receipt")
    assert replay.status_code == 200
    assert replay.json["appointment_id"] == one.json["appointment_id"]


def test_booking_replay_requires_owner_or_scoped_receipt(identity_env):
    from flask import session

    from services.identity.authorization import (
        AuthorizationError,
        booking_verification,
        operator_booking,
        replay_allowed,
    )

    env = identity_env
    verification_id, _ = login(env)
    result = booking(env, idempotency_key="replay-security")
    assert result.status_code == 201
    appointment_id = result.json["appointment_id"]
    cookies = {}
    for name in (sessions.SESSION_COOKIE, sessions.DEVICE_COOKIE, sessions.CSRF_COOKIE):
        cookies[name] = env.client.get_cookie(name, domain="turnobot.test").value
    headers = {
        "Cookie": "; ".join(f"{key}={value}" for key, value in cookies.items()),
        "X-Customer-CSRF": cookies[sessions.CSRF_COOKIE],
        "Origin": ORIGIN,
    }
    with closing(env.connect()) as db:
        customer_id = db.execute(
            "SELECT customer_id FROM appointments WHERE id=? AND business_id=?",
            (appointment_id, env.bid),
        ).fetchone()[0]
        with application.app.test_request_context("/", base_url=ORIGIN, headers=headers):
            assert replay_allowed(db, env.bid, appointment_id, customer_id)
            assert not replay_allowed(db, env.bid, appointment_id, customer_id + 1)
            assert booking_verification(db, env.bid, verification_id) is None
        with application.app.test_request_context("/", base_url=ORIGIN):
            assert not replay_allowed(db, env.bid, appointment_id, customer_id)
            session["customer_booking_receipts"] = {str(env.bid): [appointment_id]}
            assert replay_allowed(db, env.bid, appointment_id, None)
            assert not replay_allowed(db, env.other, appointment_id, None)
            with operator_booking(env.bid):
                assert replay_allowed(db, env.bid, appointment_id, customer_id)
        without_csrf = {"Cookie": headers["Cookie"], "Origin": ORIGIN}
        with application.app.test_request_context("/", base_url=ORIGIN, headers=without_csrf):
            with pytest.raises(AuthorizationError, match="csrf_required"):
                replay_allowed(db, env.bid, appointment_id, customer_id)


def test_cross_site_post_and_revoked_cookie_replay(identity_env):
    env = identity_env
    login(env)
    token = env.client.get_cookie(sessions.SESSION_COOKIE, domain="turnobot.test").value
    device = env.client.get_cookie(sessions.DEVICE_COOKIE, domain="turnobot.test").value
    nonce = env.client.get_cookie(sessions.CSRF_COOKIE, domain="turnobot.test").value
    attack = env.client.post(
        "/b/identity/cliente/sesion",
        json={"action": "logout"},
        headers={"X-Customer-CSRF": nonce, "Origin": "https://attacker.invalid"},
        base_url=ORIGIN,
    )
    assert attack.status_code == 403
    assert (
        post(
            env, "/b/identity/cliente/sesion", {"action": "revoke_all"}, customer_csrf=True
        ).status_code
        == 200
    )
    with closing(env.connect()) as db:
        assert sessions.resolve(db, token, device) is None


def test_global_limits_clamp_existing_sessions_and_disabling_revokes(identity_env, monkeypatch):
    env = identity_env
    login(env)
    token = env.client.get_cookie(sessions.SESSION_COOKIE, domain="turnobot.test").value
    device = env.client.get_cookie(sessions.DEVICE_COOKIE, domain="turnobot.test").value
    config.save({"enabled": True, "absolute_days": 1, "idle_days": 1})
    instant = sessions.now() + timedelta(days=2)
    with monkeypatch.context() as patcher:
        patcher.setattr(sessions, "now", lambda: instant)
        with closing(env.connect()) as db:
            assert sessions.resolve(db, token, device) is None
    config.save({"enabled": False})
    config.save({"enabled": True})
    with closing(env.connect()) as db:
        assert sessions.resolve(db, token, device) is None


def test_business_consent_is_explicit_and_not_created_by_visiting(identity_env):
    env = identity_env
    login(env)
    assert env.client.get("/b/other-identity/cliente/identidad", base_url=ORIGIN).json[
        "consent_required"
    ]
    data = {
        "nombre": "Cliente",
        "telefono": PHONE,
        "servicio": "Consulta",
        "fecha": "2031-02-05",
        "hora": "09:00",
        "terms_accepted": True,
        "terms_version": "2026-12-26",
    }
    denied = post(env, "/b/other-identity/api/reservar", data, customer_csrf=True)
    assert denied.status_code == 400
    assert denied.json["reason"] == "identity_consent_required"
    assert (
        post(
            env,
            "/b/other-identity/cliente/sesion",
            {"action": "consent", "granted": True},
            customer_csrf=True,
        ).status_code
        == 200
    )
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM business_customers WHERE business_id=?", (env.other,)
            ).fetchone()[0]
            == 0
        )
    assert post(env, "/b/other-identity/api/reservar", data, customer_csrf=True).status_code == 201


def test_otp_resend_and_attempt_limits_are_persistent(identity_env):
    env = identity_env
    data = {
        "csrf_token": "valid-test-csrf",
        "channel": "phone",
        "destination": PHONE,
        "purpose": "booking",
    }
    first = post(env, "/b/identity/api/verify/request", data)
    assert first.status_code == 200
    assert post(env, "/b/identity/api/verify/request", data).status_code == 400
    wrong = "111111" if env.captured["code"] != "111111" else "222222"
    confirm = {
        "csrf_token": "valid-test-csrf",
        "verification_id": first.json["verification_id"],
        "code": wrong,
        "purpose": "booking",
    }
    for _ in range(5):
        assert post(env, "/b/identity/api/verify/confirm", confirm).status_code == 400
    confirm["code"] = env.captured["code"]
    assert post(env, "/b/identity/api/verify/confirm", confirm).status_code == 400
    with closing(env.connect()) as db:
        row = db.execute(
            "SELECT attempts,status FROM contact_verifications WHERE id=?",
            (first.json["verification_id"],),
        ).fetchone()
        assert row[0] == 5
        assert row[1] == "locked"


def test_risk_action_requires_recent_otp(identity_env, monkeypatch):
    env = identity_env
    login(env)
    instant = sessions.now() + timedelta(minutes=16)
    monkeypatch.setattr(sessions, "now", lambda: instant)
    response = post(
        env, "/b/identity/cliente/sesion", {"action": "revoke_others"}, customer_csrf=True
    )
    assert response.status_code == 403
    assert response.json["code"] == "step_up_required"


def test_authenticated_chat_is_local_and_requires_confirmation(identity_env, monkeypatch):
    env = identity_env
    login(env)
    booked = booking(env)
    assert booked.status_code == 201
    from unittest.mock import Mock

    model = Mock(side_effect=AssertionError("Private appointments must not reach a provider"))
    monkeypatch.setattr(application, "ask_ai", model)
    for phrase in [
        "Mostrame mis pr\u00f3ximos turnos",
        "Quiero ver mis reservas",
        "Mis siguientes turnos",
    ]:
        private = post(env, "/b/identity/chat", {"message": phrase}, customer_csrf=True)
        assert private.status_code == 200
        assert "Consulta" in private.json["response"]
    result = post(env, "/b/identity/chat", {"message": "Mis turnos"}, customer_csrf=True)
    assert result.status_code == 200
    assert "Consulta" in result.json["response"]
    identifier = booked.json["appointment_id"]
    proposed = post(
        env,
        "/b/identity/chat",
        {"message": f"Quiero mover mi turno {identifier} a 2031-02-05 a las 10:00"},
        customer_csrf=True,
    )
    assert "confirmar" in proposed.json["response"]
    with closing(env.connect()) as db:
        assert (
            str(
                db.execute(
                    "SELECT appointment_time FROM appointments WHERE id=?", (identifier,)
                ).fetchone()[0]
            )[:5]
            == "09:00"
        )
    moved = post(env, "/b/identity/chat", {"message": "confirmar"}, customer_csrf=True)
    assert "confirmada" in moved.json["response"]
    with closing(env.connect()) as db:
        assert (
            str(
                db.execute(
                    "SELECT appointment_time FROM appointments WHERE id=?", (identifier,)
                ).fetchone()[0]
            )[:5]
            == "10:00"
        )

    staged = post(
        env,
        "/b/identity/chat",
        {"message": "Quiero cancelar mi turno " + str(identifier), "customer_id": 999},
        customer_csrf=True,
    )
    assert "confirmar" in staged.json["response"]
    with closing(env.connect()) as db:
        assert (
            db.execute("SELECT status FROM appointments WHERE id=?", (identifier,)).fetchone()[0]
            == "confirmed"
        )
    done = post(env, "/b/identity/chat", {"message": "confirmar"}, customer_csrf=True)
    assert "confirmada" in done.json["response"]
    with closing(env.connect()) as db:
        assert (
            db.execute("SELECT status FROM appointments WHERE id=?", (identifier,)).fetchone()[0]
            == "cancelled"
        )
    model.assert_not_called()


def test_model_cannot_bypass_otp_or_modify_an_authenticated_booking(identity_env):
    from services import ai

    env = identity_env
    arguments = {
        "nombre": "Impostor",
        "telefono": PHONE,
        "servicio": "Consulta",
        "fecha": "2031-02-05",
        "hora": "09:00",
        "customer_id": 123,
    }
    with application.app.test_request_context("/b/identity/chat", base_url=ORIGIN):
        result = ai._execute_reservar_turno(arguments, env.bid)
    assert not result["success"]
    assert result["reason"] == "verification_required"
    login(env)
    with application.app.test_request_context(
        "/b/identity/chat",
        base_url=ORIGIN,
        headers={
            "Cookie": "; ".join(
                name + "=" + env.client.get_cookie(name, domain="turnobot.test").value
                for name in [sessions.SESSION_COOKIE, sessions.DEVICE_COOKIE, sessions.CSRF_COOKIE]
            ),
            "X-Customer-CSRF": env.client.get_cookie(
                sessions.CSRF_COOKIE, domain="turnobot.test"
            ).value,
        },
    ):
        result = ai._execute_reservar_turno(arguments, env.bid)
    assert not result["success"]
    assert result["reason"] == "confirmation_required"


@pytest.mark.parametrize(
    "phone,expected",
    [
        ("011 15 2345 6789", "+5491123456789"),
        ("+54 9 11 2345-6789", "+5491123456789"),
        ("3838439222", "+543838439222"),
    ],
)
def test_argentine_phone_normalization_preserves_verified_channel(phone, expected):
    from services.identity.channels import normalize_phone_e164

    assert normalize_phone_e164(phone, "AR") == expected


def clone_client(env):
    client = application.app.test_client()
    for name in ["session", sessions.SESSION_COOKIE, sessions.DEVICE_COOKIE, sessions.CSRF_COOKIE]:
        cookie = env.client.get_cookie(name, domain="turnobot.test")
        if cookie:
            client.set_cookie(name, cookie.value, domain="turnobot.test")
    return client


def test_parallel_booking_is_idempotent_and_keeps_one_legal_record(identity_env):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    env = identity_env
    login(env)
    clients = [clone_client(env), clone_client(env)]
    barrier = Barrier(2)

    def reserve(client):
        barrier.wait(timeout=5)
        return post(
            env,
            "/b/identity/api/reservar",
            {
                "nombre": "Cliente",
                "telefono": PHONE,
                "servicio": "Consulta",
                "fecha": "2031-02-05",
                "hora": "09:00",
                "terms_accepted": True,
                "terms_version": "2026-12-26",
                "idempotency_key": "same-operation",
            },
            customer_csrf=True,
            client=client,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(reserve, clients))
    assert sorted(r.status_code for r in responses) == [200, 201], [r.text for r in responses]
    assert len({r.json["appointment_id"] for r in responses}) == 1
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM appointments WHERE business_id=?", (env.bid,)
            ).fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT count(*) FROM terms_acceptances WHERE business_id=?", (env.bid,)
            ).fetchone()[0]
            == 1
        )


def test_parallel_rotation_has_one_winner(identity_env):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    env = identity_env
    login(env)
    clients = [clone_client(env), clone_client(env)]
    barrier = Barrier(2)

    def rotate(client):
        barrier.wait(timeout=5)
        return post(
            env,
            "/b/identity/cliente/sesion",
            {"action": "rotate"},
            customer_csrf=True,
            client=client,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(rotate, clients))
    assert sum(r.status_code == 200 for r in results) == 1
    assert all(r.status_code in {200, 401, 403} for r in results), [r.text for r in results]
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM customer_sessions WHERE revoked_at IS NULL"
            ).fetchone()[0]
            == 1
        )


def test_legal_failure_rolls_back_booking_link_and_otp(identity_env, monkeypatch):
    env = identity_env
    vid, _ = login(env)

    def unavailable(*args, **kwargs):
        raise RuntimeError("synthetic persistence error")

    monkeypatch.setattr("services.legal_acceptance.record_terms_acceptance", unavailable)
    response = booking(env)
    assert response.status_code == 500
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM appointments WHERE business_id=?", (env.bid,)
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute(
                "SELECT count(*) FROM business_customers WHERE business_id=?", (env.bid,)
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute("SELECT status FROM contact_verifications WHERE id=?", (vid,)).fetchone()[0]
            == "pending"
        )


def test_chat_booking_requires_explicit_versioned_acceptance(identity_env, monkeypatch):
    env = identity_env
    login(env)
    monkeypatch.setattr(
        application,
        "ask_ai",
        lambda *a, **kw: pytest.fail("Private booking reached an AI provider"),
    )
    preview = post(
        env,
        "/b/identity/chat",
        {"message": "reservar Consulta 2031-02-05 09:00"},
        customer_csrf=True,
    )
    assert "2026-12-26" in preview.json["response"]
    assert (
        "explícitamente"
        in post(env, "/b/identity/chat", {"message": "confirmar"}, customer_csrf=True).json[
            "response"
        ]
    )
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM appointments WHERE business_id=?", (env.bid,)
            ).fetchone()[0]
            == 0
        )
    done = post(
        env,
        "/b/identity/chat",
        {"message": "confirmar y aceptar términos 2026-12-26"},
        customer_csrf=True,
    )
    assert "Reserva confirmada" in done.json["response"], done.text
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT channel,terms_version FROM terms_acceptances WHERE business_id=?",
                (env.bid,),
            ).fetchone()[0]
            == "customer_chat"
        )


def test_customer_session_never_grants_administrative_access(identity_env):
    env = identity_env
    login(env)
    for path in [
        "/b/identity/admin/clientes",
        "/b/other-identity/admin/clientes",
        "/superadmin/clientes",
    ]:
        assert env.client.get(path, base_url=ORIGIN).status_code in {302, 403}


def test_revocation_cannot_fall_back_to_the_initial_otp_cookie(identity_env):
    env = identity_env
    login(env)
    old_browser = clone_client(env)
    assert (
        post(
            env, "/b/identity/cliente/sesion", {"action": "revoke_all"}, customer_csrf=True
        ).status_code
        == 200
    )
    stale = SimpleNamespace(**{**vars(env), "client": old_browser})
    assert booking(stale).status_code == 400
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM appointments WHERE business_id=?", (env.bid,)
            ).fetchone()[0]
            == 0
        )


def test_cleanup_preserves_live_sessions_and_removes_only_old_records(identity_env, monkeypatch):
    env = identity_env
    login(env)
    with closing(env.connect()) as db:
        cid = db.execute("SELECT id FROM customers").fetchone()[0]
        old_instant = sessions.now() - timedelta(days=40)
        with monkeypatch.context() as patcher:
            patcher.setattr(sessions, "now", lambda: old_instant)
            stale = sessions.issue(db, cid, remember=False)
            owner = sessions.resolve(db, stale.token, stale.device)
            sessions.revoke_device(db, cid, owner.device_id)
        assert sessions.cleanup(db) == 1
        assert db.execute("SELECT count(*) FROM customer_sessions").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM trusted_devices").fetchone()[0] == 1
        db.commit()


def test_email_identity_and_foreign_authenticated_customer_are_isolated(identity_env):
    env = identity_env
    login(env, phone="first@example.test", channel="email")
    first = booking(env, email="first@example.test", idempotency_key="owned-appointment")
    assert first.status_code == 201, first.text
    other = SimpleNamespace(**{**vars(env), "client": application.app.test_client()})
    with other.client.session_transaction(base_url=ORIGIN) as cookie:
        cookie["csrf_token"] = "valid-test-csrf"
    login(other, phone="second@example.test", channel="email")
    assert (
        other.client.get("/b/identity/cliente/turnos", base_url=ORIGIN).json["appointments"] == []
    )
    denied = post(
        other,
        "/b/identity/cliente/operacion",
        {"operation": "cancel", "appointment_id": first.json["appointment_id"]},
        customer_csrf=True,
    )
    assert denied.status_code == 404
    replay = booking(other, email="second@example.test", idempotency_key="owned-appointment")
    assert replay.status_code == 400
    assert "first@example.test" not in replay.text
    assert (
        post(
            env, "/b/identity/cliente/sesion", {"action": "logout"}, customer_csrf=True
        ).status_code
        == 200
    )
    assert (
        booking(env, email="first@example.test", idempotency_key="owned-appointment").status_code
        == 400
    )


def test_email_identity_reschedules_twenty_minute_service(identity_env):
    env = identity_env
    first_day = (date.today() + timedelta(days=7)).isoformat()
    second_day = (date.today() + timedelta(days=8)).isoformat()
    with closing(env.connect()) as db:
        db.execute(
            "UPDATE business_settings SET slot_duration=15, break_between_slots=5 "
            "WHERE business_id=?",
            (env.bid,),
        )
        db.execute(
            "INSERT INTO services(business_id,name,duration) VALUES (?,'Barba',20)", (env.bid,)
        )
        db.commit()
    login(env, phone="pilot@example.test", channel="email")
    created = booking(
        env, servicio="Barba", email="pilot@example.test", fecha=first_day, hora="17:00"
    )
    assert created.status_code == 201, created.text
    available = env.client.get(
        f"/b/identity/cliente/turnos/{created.json['appointment_id']}/horarios?date={second_day}",
        base_url=ORIGIN,
    )
    assert available.status_code == 200
    assert "09:40" in available.json["times"]
    preview = post(
        env,
        "/b/identity/cliente/operacion",
        {
            "operation": "reschedule",
            "appointment_id": created.json["appointment_id"],
            "date": second_day,
            "time": "09:40",
        },
        customer_csrf=True,
    )
    assert preview.status_code == 200, preview.text
    confirmed = post(
        env,
        "/b/identity/cliente/operacion",
        {"confirm": True, "confirmation": preview.json["confirmation"]},
        customer_csrf=True,
    )
    assert confirmed.status_code == 200, confirmed.text


def test_reschedule_rejection_has_safe_reason_and_unchanged_booking(identity_env, caplog):
    env = identity_env
    caplog.set_level("INFO", logger="routes.customer_identity")
    login(env)
    created = booking(env)
    assert created.status_code == 201
    preview = post(
        env,
        "/b/identity/cliente/operacion",
        {
            "operation": "reschedule",
            "appointment_id": created.json["appointment_id"],
            "date": "2031-02-05",
            "time": "09:41",
        },
        customer_csrf=True,
    )
    rejected = post(
        env,
        "/b/identity/cliente/operacion",
        {"confirm": True, "confirmation": preview.json["confirmation"]},
        customer_csrf=True,
    )
    assert rejected.status_code == 409
    assert rejected.json["code"] == "invalid_time"
    assert "horario" in rejected.json["error"].lower()
    assert "customer_operation_rejected kind=reschedule code=invalid_time" in caplog.text
    assert PHONE not in caplog.text
    with closing(env.connect()) as db:
        row = db.execute(
            "SELECT appointment_time,status FROM appointments WHERE id=?",
            (created.json["appointment_id"],),
        ).fetchone()
    assert str(row[0]).startswith("09:00")
    assert row[1] == "confirmed"


def test_reschedule_availability_is_scoped_and_checks_historical_duration(identity_env):
    env = identity_env
    login(env)
    created = booking(env)
    assert created.status_code == 201
    identifier = created.json["appointment_id"]
    path = f"/b/identity/cliente/turnos/{identifier}/horarios?date=2031-02-05"
    available = env.client.get(path, base_url=ORIGIN)
    assert available.status_code == 200
    assert "11:00" in available.json["times"]
    assert application.app.test_client().get(path, base_url=ORIGIN).status_code == 401
    assert (
        env.client.get(
            f"/b/other-identity/cliente/turnos/{identifier}/horarios?date=2031-02-05",
            base_url=ORIGIN,
        ).status_code
        == 404
    )
    assert (
        env.client.get(
            f"/b/identity/cliente/turnos/{identifier}/horarios?date=invalid", base_url=ORIGIN
        ).status_code
        == 400
    )
    with closing(env.connect()) as db:
        db.execute(
            "UPDATE services SET duration=45 WHERE business_id=? AND name='Consulta'", (env.bid,)
        )
        db.commit()
    changed = env.client.get(path, base_url=ORIGIN)
    assert changed.status_code == 409
    assert changed.json["code"] == "service_changed"
    assert "pilot@example.test" not in changed.text


def test_blocked_identity_cannot_reuse_otp_or_reactivate_with_new_code(identity_env):
    env = identity_env
    login(env)
    with closing(env.connect()) as db:
        db.execute("UPDATE customers SET status='blocked'")
        db.commit()
    assert booking(env).status_code == 400
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM appointments WHERE business_id=?", (env.bid,)
            ).fetchone()[0]
            == 0
        )


def test_parallel_confirmation_issues_only_one_session(identity_env):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    env = identity_env
    challenge = post(
        env,
        "/b/identity/api/verify/request",
        {"csrf_token": "valid-test-csrf", "destination": PHONE},
    )
    assert challenge.status_code == 200
    clients = [clone_client(env), clone_client(env)]
    barrier = Barrier(2)

    def confirm(client):
        barrier.wait(timeout=5)
        return post(
            env,
            "/b/identity/api/verify/confirm",
            {
                "csrf_token": "valid-test-csrf",
                "verification_id": challenge.json["verification_id"],
                "code": env.captured["code"],
                "consent_granted": True,
            },
            client=client,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(confirm, clients))
    assert sorted(r.status_code for r in results) == [200, 400], [r.text for r in results]
    with closing(env.connect()) as db:
        assert db.execute("SELECT count(*) FROM customer_sessions").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM customers").fetchone()[0] == 1


def test_configuration_limits_and_admin_gates_are_real(identity_env, monkeypatch):
    from services import platform

    env = identity_env
    created = platform.create_superadmin(
        "identity-admin@example.test", "synthetic-test-password-123"
    )
    assert created["success"]
    response = env.client.post(
        "/superadmin/login",
        data={
            "csrf_token": "valid-test-csrf",
            "email": "identity-admin@example.test",
            "password": "synthetic-test-password-123",
        },
        base_url=ORIGIN,
    )
    assert response.status_code == 302
    assert env.client.get("/superadmin/clientes", base_url=ORIGIN).status_code == 200
    assert (
        env.client.post(
            "/superadmin/clientes", data={"absolute_days": "91"}, base_url=ORIGIN
        ).status_code
        == 403
    )
    invalid = env.client.post(
        "/superadmin/clientes",
        data={"csrf_token": "valid-test-csrf", "absolute_days": "91", "enabled": "1"},
        base_url=ORIGIN,
    )
    assert invalid.status_code == 200
    assert "Revis" in invalid.text
    assert config.load()["absolute_days"] == 90
    for key, value in [
        ("absolute_days", 0),
        ("absolute_days", 91),
        ("idle_days", 91),
        ("shared_hours", 25),
        ("recent_minutes", 0),
        ("rotate_hours", 169),
        ("retention_days", 0),
    ]:
        with pytest.raises(ValueError):
            config.validate({key: value})
    with closing(env.connect()) as db:
        uid = db.execute(
            "INSERT INTO users(email,password_hash,active) VALUES ('merchant@example.test','synthetic',TRUE)"
        ).lastrowid
        role = db.execute("SELECT id FROM roles WHERE name='owner'").fetchone()[0]
        db.execute(
            "INSERT INTO business_users(user_id,business_id,role_id) VALUES (?,?,?)",
            (uid, env.bid, role),
        )
        db.commit()
    database.create_session_scoped(
        uid,
        sessions.digest("synthetic-admin-session"),
        sessions.stamp(sessions.now() + timedelta(hours=1)),
    )
    with env.client.session_transaction(base_url=ORIGIN) as cookie:
        cookie["user_id"] = uid
        cookie["session_token"] = "synthetic-admin-session"
    assert env.client.get("/b/identity/admin/clientes", base_url=ORIGIN).status_code == 200
    denied = env.client.post(
        "/b/other-identity/admin/clientes",
        data={
            "csrf_token": "valid-test-csrf",
            "enabled": "1",
            "level": "1",
            "fallback": "allow_unverified_booking",
        },
        base_url=ORIGIN,
    )
    assert denied.status_code == 302
    with closing(env.connect()) as db:
        assert (
            db.execute(
                "SELECT customer_security_level FROM business_settings WHERE business_id=?",
                (env.other,),
            ).fetchone()[0]
            == 2
        )


@pytest.mark.parametrize("state", ["expired", "consumed"])
def test_valid_session_does_not_repeat_expired_or_consumed_initial_otp(
    identity_env, monkeypatch, state
):
    env = identity_env
    vid, _ = login(env)
    if state == "expired":
        future = sessions.now() + timedelta(minutes=11)
        monkeypatch.setattr(sessions, "now", lambda: future)
        assert booking(env).status_code == 201
    else:
        assert booking(env).status_code == 201
        with env.client.session_transaction(base_url=ORIGIN) as cookie:
            cookie["verified_identity"] = {"business_id": env.bid, "verification_id": vid}
        assert booking(env, "10:00").status_code == 201
    with closing(env.connect()) as db:
        assert (
            db.execute("SELECT status FROM contact_verifications WHERE id=?", (vid,)).fetchone()[0]
            == state
        )


def test_change_notifications_transactional_and_retryable(identity_env, monkeypatch):
    from services import appointment_changes, notifications
    from services.whatsapp.crypto import decrypt_secret

    env = identity_env
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "synthetic-acceptance-key-32-characters")
    monkeypatch.setenv("SMTP_HOST", "synthetic-smtp.invalid")
    monkeypatch.setattr(
        notifications, "get_business_settings_scoped", lambda bid: {"notifications_enabled": True}
    )
    monkeypatch.setattr(notifications, "get_connection", env.connect, raising=False)
    monkeypatch.setattr(notifications, "_send_email", lambda *args, **kwargs: (True, ""))
    login(env, channel="email", phone="synthetic@example.test")
    with closing(env.connect()) as db:
        db.execute(
            "UPDATE business_settings SET notifications_enabled=TRUE WHERE business_id=?",
            (env.bid,),
        )
        db.commit()
    booked = booking(env, email="synthetic@example.test")
    assert booked.status_code == 201, booked.text
    identifier = booked.json["appointment_id"]
    profile = env.client.get("/b/identity/cliente/identidad", base_url=ORIGIN)
    assert profile.status_code == 200
    assert profile.json["phone"] == PHONE
    # The contact is retained on the owned booking; it is never a verified channel.
    with closing(env.connect()) as db:
        customer_id = db.execute(
            "SELECT customer_id FROM appointments WHERE id=?", (identifier,)
        ).fetchone()[0]
        assert not db.execute(
            "SELECT 1 FROM customer_channels WHERE customer_id=? AND channel='phone' AND verified_at IS NOT NULL",
            (customer_id,),
        ).fetchone()
    for operation, extra in [
        ("reschedule", {"date": "2031-02-05", "time": "10:00"}),
        ("cancel", {}),
    ]:
        proposed = post(
            env,
            "/b/identity/cliente/operacion",
            {"operation": operation, "appointment_id": identifier, **extra},
            customer_csrf=True,
        )
        assert proposed.status_code == 200, proposed.text
        done = post(
            env,
            "/b/identity/cliente/operacion",
            {"confirm": True, "confirmation": proposed.json["confirmation"]},
            customer_csrf=True,
        )
        assert done.status_code == 200, done.text
    with closing(env.connect()) as db:
        rows = db.execute(
            "SELECT notification_type,payload_encrypted FROM notification_queue WHERE business_id=? ORDER BY id",
            (env.bid,),
        ).fetchall()
        assert [r[0] for r in rows] == ["appointment_rescheduled", "appointment_cancelled"]
        payload = json.loads(decrypt_secret(rows[0][1]))
        assert payload["previous"] == ["2031-02-05", "09:00"]
        assert payload["time"] == "10:00"
        assert json.loads(decrypt_secret(rows[1][1]))["status"] == "cancelled"
        db.execute("BEGIN")
        appointment_changes.enqueue_change(db, env.bid, identifier, "appointment_cancelled")
        db.rollback()
        assert (
            db.execute(
                "SELECT count(*) FROM notification_queue WHERE business_id=?", (env.bid,)
            ).fetchone()[0]
            == 2
        )

    with closing(env.connect()) as db:
        task = dict(
            db.execute(
                "SELECT * FROM notification_queue WHERE business_id=? ORDER BY id LIMIT 1",
                (env.bid,),
            ).fetchone()
        )
    sent = []

    def smtp(*args, **kwargs):
        sent.append(args)
        return (len(sent) > 1, "synthetic_failure")

    monkeypatch.setattr(notifications, "_send_email", smtp)
    monkeypatch.setattr(notifications, "_next_retry_at", lambda _: "2000-01-01 00:00:00+00:00")
    assert appointment_changes.dispatch_change(task)[0] is False
    assert appointment_changes.dispatch_change(task)[0] is True
    assert appointment_changes.dispatch_change(task)[0] is True
    assert len(sent) == 2
    assert "05/02/2031" in sent[-1][-1]
    assert "09:00" in sent[-1][-1]
    assert "10:00" in sent[-1][-1]

    plain, html = notifications._build_confirmation(
        {"service": "Consulta", "appointment_date": "2031-02-05", "appointment_time": "09:00"},
        {"business_name": "Synthetic"},
        "https://example.test/secure",
        "synthetic-code",
    )
    assert "05/02/2031" in plain
    assert "synthetic-code" in plain
    assert "synthetic-code" in html
