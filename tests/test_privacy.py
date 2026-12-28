"""Public privacy and terms access and rendered links without external services."""

import sqlite3
from datetime import datetime, timedelta
from html.parser import HTMLParser
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from flask import render_template

import app as application

pytestmark = pytest.mark.no_pg

_two_weeks_out = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date() + timedelta(
    days=14
)
BOOKING_DATE = (_two_weeks_out + timedelta(days=(7 - _two_weeks_out.weekday()) % 7)).isoformat()


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.hrefs.append(dict(attrs).get("href"))


def test_privacy_is_public_and_has_owner_calendar_ai_isolation_and_rights():
    with application.app.test_client() as client:
        response = client.get("/privacidad")
        assert response.status_code == 200
        assert response.mimetype == "text/html"
        assert "Política de privacidad" in response.text
        assert "Fecha de vigencia:" in response.text
        assert "26/12/2026" in response.text
        assert "2026-12-26" in response.text
        assert "Sebastián Álvarez" in response.text
        assert "General Roca 76, Belén, Catamarca, Argentina" in response.text
        assert "turnobot.sistema@gmail.com" in response.text
        assert "pendientes de confirmación" not in response.text
        assert 'id="google-calendar"' in response.text
        assert "calendar.events.owned" in response.text
        assert "calendar.calendars.readonly" in response.text
        assert "conversation_flow_state" in response.text
        assert "1.800 segundos" in response.text
        assert "no afirma cumplimiento certificado" in response.text
        assert "art. 14, Ley 25.326" in response.text
        assert "10 días corridos" in response.text
        assert "art. 16, Ley 25.326" in response.text
        assert "5 días hábiles" in response.text
        assert "AAIP" in response.text
        assert "/terminos" in response.text


def test_terms_is_public_and_delimits_responsibilities():
    with application.app.test_client() as client:
        response = client.get("/terminos")
        assert response.status_code == 200
        assert response.mimetype == "text/html"
        assert "Términos y condiciones" in response.text
        assert "Fecha de vigencia:" in response.text
        assert "26/12/2026" in response.text
        assert "2026-12-26" in response.text
        assert "Sebastián Álvarez" in response.text
        assert "General Roca 76, Belén, Catamarca, Argentina" in response.text
        assert "turnobot.sistema@gmail.com" in response.text
        assert "Comercios adheridos" in response.text
        assert "Clientes y personas usuarias" in response.text
        assert "Ley 25.326" in response.text
        assert "dolo o culpa grave" in response.text
        assert "/privacidad" in response.text


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/b/el-corte",
        "/b/el-corte/reservar",
        f"/b/el-corte/reservar/datos?servicio=Corte&fecha={BOOKING_DATE}&hora=10:00",
    ],
)
def test_public_pages_link_privacy_and_terms(path, monkeypatch):
    monkeypatch.setattr(
        application,
        "get_active_services_scoped",
        lambda business_id: [{"id": 1, "name": "Corte", "duration": 30, "price": 100}],
    )
    with application.app.test_client() as client:
        response = client.get(path)
        assert response.status_code == 200
        links = Links()
        links.feed(response.text)
        assert "/privacidad" in links.hrefs
        assert "/terminos" in links.hrefs
        if "/datos?" in path:
            assert 'id="nombre"' in response.text
        assert client.get("/privacidad").status_code == 200
        assert client.get("/terminos").status_code == 200


@pytest.mark.parametrize("connected", [False, True])
def test_calendar_settings_link_privacy_before_or_after_consent(connected):
    with application.app.test_request_context("/admin/agenda/config"):
        html = render_template(
            "admin_agenda_config.html",
            config={},
            channels=[],
            schedules=[],
            google_connected=connected,
            google_connection={"sync_error": None, "sync_enabled": True},
            google_oauth_configured=True,
            calendar_resources=[],
            hybrid_calendar=None,
            calendar_sync_summary={},
        )
        links = Links()
        links.feed(html)
        assert "/privacidad#google-calendar" in links.hrefs


def _extract_csrf(html: str) -> str:
    import re

    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match, "Missing csrf_token"
    return match.group(1)


def test_registro_and_wizard_checkboxes_are_never_prechecked():
    with application.app.test_client() as client:
        reg = client.get("/registro")
        assert reg.status_code == 200
        assert 'id="terms_accepted"' in reg.text
        assert 'name="terms_accepted" value="1" required' in reg.text
        assert (
            'name="terms_accepted" value="1" required\n' not in reg.text
            or "checked" not in reg.text.split('id="terms_accepted"')[1].split(">")[0]
        )

        wiz = client.get(
            f"/b/el-corte/reservar/confirmar?servicio=Corte&fecha={BOOKING_DATE}&hora=10:00"
        )
        assert wiz.status_code == 200
        assert 'id="termsAccepted"' in wiz.text
        checkbox_tag = wiz.text.split('id="termsAccepted"')[1].split(">")[0]
        assert "checked" not in checkbox_tag


def test_express_terms_acceptance_validation_and_audit_trail(tmp_path, monkeypatch):
    import database.database as database
    from services.legal_acceptance import TERMS_VERSION, record_terms_acceptance

    def _fake_booking(appointment_id):
        def _inner(**kwargs):
            acceptance = kwargs["terms_acceptance"]
            record_terms_acceptance(
                acceptance["subject_type"],
                acceptance["subject_id"],
                business_id=kwargs.get("business_id"),
                appointment_id=appointment_id,
                channel=acceptance["channel"],
                terms_version=acceptance["terms_version"],
                ip_address=acceptance.get("ip_address"),
                user_agent=acceptance.get("user_agent"),
            )
            return {
                "success": True,
                "appointment_id": appointment_id,
                "management_token": f"tok-{appointment_id}",
            }

        return _inner

    db_path = tmp_path / "terms_audit.db"
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)
    monkeypatch.setattr(database, "get_backend", lambda: "sqlite")
    database.init_database()

    with application.app.test_client() as client:
        # 1. Comercio registro: sin aceptación -> redirige con error y no provisiona
        reg_get = client.get("/registro")
        csrf_reg = _extract_csrf(reg_get.text)
        rejected_reg = client.post(
            "/registro",
            data={
                "csrf_token": csrf_reg,
                "business_name": "Barberia Legal",
                "slug": "barberia-legal",
                "owner_email": "dueno@barberialegal.com",
            },
        )
        assert rejected_reg.status_code == 302
        assert "error=" in rejected_reg.location

        # Comercio registro: con aceptación expresa -> crea negocio y registra auditoría
        accepted_reg = client.post(
            "/registro",
            data={
                "csrf_token": csrf_reg,
                "business_name": "Barberia Legal",
                "slug": "barberia-legal",
                "owner_email": "dueno@barberialegal.com",
                "terms_accepted": "1",
                "terms_version": TERMS_VERSION,
            },
        )
        assert accepted_reg.status_code == 302
        assert "sent=1" in accepted_reg.location

        # 2. Cliente API /b/<slug>/api/reservar: sin aceptación -> 400 terms_required
        api_rejected = client.post(
            "/b/el-corte/api/reservar",
            json={
                "nombre": "Ana Perez",
                "telefono": "3834000001",
                "email": "ana@example.com",
                "servicio": "Corte",
                "fecha": BOOKING_DATE,
                "hora": "10:00",
            },
        )
        assert api_rejected.status_code == 400
        assert api_rejected.get_json()["code"] == "terms_required"

        # Versión incorrecta -> 400 terms_required
        api_wrong_ver = client.post(
            "/b/el-corte/api/reservar",
            json={
                "nombre": "Ana Perez",
                "telefono": "3834000001",
                "email": "ana@example.com",
                "servicio": "Corte",
                "fecha": BOOKING_DATE,
                "hora": "10:00",
                "terms_accepted": True,
                "terms_version": "1999-01-01",
            },
        )
        assert api_wrong_ver.status_code == 400
        assert api_wrong_ver.get_json()["code"] == "terms_required"

        # Con aceptación expresa -> 201 y registro auditable
        monkeypatch.setattr(
            "routes.public_api.get_active_services_scoped",
            lambda business_id: [{"id": 1, "name": "Corte", "duration": 30, "price": 100}],
        )
        monkeypatch.setattr(
            application,
            "get_active_services_scoped",
            lambda business_id: [{"id": 1, "name": "Corte", "duration": 30, "price": 100}],
        )
        monkeypatch.setattr(
            "database.database.get_active_services_scoped",
            lambda business_id: [{"id": 1, "name": "Corte", "duration": 30, "price": 100}],
        )
        monkeypatch.setattr("routes.public_api.create_appointment", _fake_booking(77))
        monkeypatch.setattr("services.appointments.create_appointment", _fake_booking(78))
        api_ok = client.post(
            "/b/el-corte/api/reservar",
            json={
                "nombre": "Ana Perez",
                "telefono": "3834000001",
                "email": "ana@example.com",
                "servicio": "Corte",
                "fecha": BOOKING_DATE,
                "hora": "10:00",
                "terms_accepted": True,
                "terms_version": TERMS_VERSION,
            },
        )
        assert api_ok.status_code == 201, api_ok.get_json()

        # 3. Cliente wizard /b/<slug>/reservar/confirmar: sin aceptación -> 400 terms_required
        wiz_get = client.get(
            f"/b/el-corte/reservar/confirmar?servicio=Corte&fecha={BOOKING_DATE}&hora=10:00"
        )
        csrf_wiz = _extract_csrf(wiz_get.text)
        wiz_rejected = client.post(
            "/b/el-corte/reservar/confirmar",
            json={
                "csrf_token": csrf_wiz,
                "nombre": "Luis Gomez",
                "telefono": "3834000002",
                "email": "luis@example.com",
                "servicio": "Corte",
                "fecha": BOOKING_DATE,
                "hora": "10:00",
            },
        )
        assert wiz_rejected.status_code == 400
        assert wiz_rejected.get_json()["code"] == "terms_required"

        monkeypatch.setattr(
            "routes.public.enforce_public_booking_abuse_checks", lambda *a, **kw: None
        )
        wiz_ok = client.post(
            "/b/el-corte/reservar/confirmar",
            json={
                "csrf_token": csrf_wiz,
                "nombre": "Luis Gomez",
                "telefono": "3834000002",
                "email": "luis@example.com",
                "servicio": "Corte",
                "fecha": BOOKING_DATE,
                "hora": "10:00",
                "terms_accepted": True,
                "terms_version": TERMS_VERSION,
            },
        )
        assert wiz_ok.status_code == 201, wiz_ok.get_json()

    conn = database.get_connection()
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT subject_type, subject_id, business_id, appointment_id, terms_version, privacy_version, channel, accepted_at FROM terms_acceptances ORDER BY id"
            ).fetchall()
        ]
    finally:
        conn.close()

    assert len(rows) == 3
    assert rows[0]["subject_type"] == "business_owner"
    assert rows[0]["subject_id"] == "dueno@barberialegal.com"
    assert rows[0]["channel"] == "registro"
    assert rows[0]["terms_version"] == TERMS_VERSION
    assert rows[1]["subject_type"] == "customer"
    assert rows[1]["subject_id"] == "3834000001"
    assert rows[1]["appointment_id"] == 77
    assert rows[1]["channel"] == "api_reservar"
    assert rows[2]["subject_type"] == "customer"
    assert rows[2]["subject_id"] == "3834000002"
    assert rows[2]["channel"] == "wizard"
    assert all(r["accepted_at"] for r in rows)


def test_validate_terms_requires_affirmative_acceptance_and_current_version():
    from services.legal_acceptance import TERMS_VERSION, validate_terms_acceptance

    ok, error = validate_terms_acceptance({"terms_accepted": True})
    assert ok is False
    assert "obligatoria" in error

    ok, error = validate_terms_acceptance({"terms_accepted": "1", "terms_version": ""})
    assert ok is False
    assert "obligatoria" in error

    ok, error = validate_terms_acceptance({"terms_accepted": True, "terms_version": "1999-01-01"})
    assert ok is False
    assert "no coincide" in error

    ok, error = validate_terms_acceptance({"terms_accepted": True, "terms_version": TERMS_VERSION})
    assert ok is True
    assert error is None


def test_record_terms_acceptance_respects_caller_transaction(sqlite_temp_db):
    import database.database as database
    from services.legal_acceptance import TERMS_VERSION, record_terms_acceptance

    connection = database.get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        record_terms_acceptance(
            "customer",
            "3834000099",
            channel="api_reservar",
            terms_version=TERMS_VERSION,
            connection=connection,
        )
        connection.rollback()
        count = connection.execute("SELECT COUNT(*) FROM terms_acceptances").fetchone()[0]
        assert count == 0

        with pytest.raises(ValueError):
            record_terms_acceptance(
                "customer",
                "3834000099",
                channel="api_reservar",
                terms_version="1999-01-01",
                connection=connection,
            )
        assert connection.execute("SELECT COUNT(*) FROM terms_acceptances").fetchone()[0] == 0
    finally:
        connection.close()


def test_record_terms_acceptance_uses_lastrowid_when_pg_proxy_consumes_returning():
    from services.legal_acceptance import TERMS_VERSION, record_terms_acceptance

    class _PgLikeInsertCursor:
        lastrowid = 321

        def fetchone(self):
            return None

    class _PgLikeConnection:
        def __init__(self):
            self.committed = False
            self.query = None

        def execute(self, query, params=None):
            self.query = query
            return _PgLikeInsertCursor()

        def commit(self):
            self.committed = True

    connection = _PgLikeConnection()
    acceptance_id = record_terms_acceptance(
        "customer",
        "3834000099",
        channel="api_reservar",
        terms_version=TERMS_VERSION,
        connection=connection,
    )

    assert acceptance_id == 321
    assert "INSERT INTO terms_acceptances" in connection.query
    assert connection.committed is False


def test_business_provisioning_rolls_back_when_acceptance_fails(sqlite_temp_db):
    import database.database as database

    terms_acceptance = {
        "subject_type": "business_owner",
        "subject_id": "fallido@example.com",
        "channel": "registro",
        "terms_version": "1999-01-01",
    }
    with pytest.raises(ValueError):
        database.create_business_with_owner(
            "Negocio Fallido",
            "fallido@example.com",
            slug="negocio-fallido",
            terms_acceptance=terms_acceptance,
        )

    connection = database.get_connection()
    try:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM businesses WHERE slug = ?", ("negocio-fallido",)
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM users WHERE email = ?", ("fallido@example.com",)
            ).fetchone()[0]
            == 0
        )
        assert connection.execute("SELECT COUNT(*) FROM terms_acceptances").fetchone()[0] == 0
    finally:
        connection.close()


def _post_registration(client, name, email):
    import re

    from services.legal_acceptance import TERMS_VERSION

    page = client.get("/registro")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert csrf is not None
    return client.post(
        "/registro",
        data={
            "business_name": name,
            "owner_email": email,
            "csrf_token": csrf.group(1),
            "terms_accepted": "1",
            "terms_version": TERMS_VERSION,
        },
    )


def test_registration_duplicate_email_is_neutral_and_rolls_back(sqlite_temp_db):
    import database.database as database
    from services.legal_acceptance import PRIVACY_VERSION, TERMS_VERSION

    application.rate_limit_state.clear()
    with (
        application.app.test_client() as client,
        mock.patch("services.notifications.send_apply_confirmation_email") as confirmation,
        mock.patch("services.notifications.send_apply_notice_to_superadmin") as notice,
    ):
        first = _post_registration(client, "Primero", "duplicate@example.com")
        assert first.headers["Location"] == "/registro?sent=1"
        confirmation.reset_mock()
        notice.reset_mock()
        duplicate = _post_registration(client, "Segundo", "DUPLICATE@example.com")
        assert duplicate.headers["Location"] == first.headers["Location"]
        confirmation.assert_not_called()
        notice.assert_not_called()

    connection = database.get_connection()
    try:
        assert (
            connection.execute("SELECT 1 FROM businesses WHERE slug = 'segundo'").fetchone() is None
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM users WHERE email = 'duplicate@example.com'"
            ).fetchone()[0]
            == 1
        )
        rows = connection.execute(
            "SELECT terms_version, privacy_version FROM terms_acceptances WHERE subject_id = ?",
            ("duplicate@example.com",),
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["terms_version"] == TERMS_VERSION
        assert rows[0]["privacy_version"] == PRIVACY_VERSION
    finally:
        connection.close()


@pytest.mark.parametrize("failure", [sqlite3.IntegrityError, RuntimeError, ValueError])
def test_registration_acceptance_failure_is_not_a_duplicate(sqlite_temp_db, failure):
    import database.database as database

    application.rate_limit_state.clear()
    with (
        application.app.test_client() as client,
        mock.patch(
            "services.legal_acceptance.record_terms_acceptance", side_effect=failure("failure")
        ),
        mock.patch("services.notifications.send_apply_confirmation_email") as confirmation,
        mock.patch("services.notifications.send_apply_notice_to_superadmin") as notice,
        mock.patch.object(application.app.logger, "error") as log_error,
    ):
        response = _post_registration(client, "Fallido", "failed@example.com")
        assert response.status_code == 302
        assert "error=" in response.headers["Location"]
        assert "sent=1" not in response.headers["Location"]
        assert "failure" not in response.headers["Location"]
        log_error.assert_called_once()
        confirmation.assert_not_called()
        notice.assert_not_called()

    connection = database.get_connection()
    try:
        assert (
            connection.execute("SELECT 1 FROM businesses WHERE slug = 'fallido'").fetchone() is None
        )
        assert (
            connection.execute("SELECT 1 FROM users WHERE email = 'failed@example.com'").fetchone()
            is None
        )
        assert connection.execute("SELECT COUNT(*) FROM terms_acceptances").fetchone()[0] == 0
    finally:
        connection.close()


def test_invitation_acceptance_rolls_back_when_acceptance_fails(sqlite_temp_db):
    import database.database as database
    from services import platform as platform_service
    from services.legal_acceptance import TERMS_VERSION

    created = database.create_business_with_owner(
        "Negocio Invitacion", "invitado@example.com", password="PasswordInicial123"
    )
    business_id = created["business_id"]
    user_id = created["user_id"]
    token, _expires_at = platform_service.resend_invitation(
        business_id, user_id, "invitado@example.com"
    )
    bad_acceptance = {
        "subject_type": "business_owner",
        "subject_id": "invitado@example.com",
        "channel": "invitacion",
        "terms_version": "1999-01-01",
    }
    with pytest.raises(ValueError):
        platform_service.accept_invitation(
            business_id, token, "PasswordNueva123", terms_acceptance=bad_acceptance
        )

    assert platform_service.get_invitation_for_business(business_id, token) is not None
    connection = database.get_connection()
    try:
        assert connection.execute("SELECT COUNT(*) FROM terms_acceptances").fetchone()[0] == 0
    finally:
        connection.close()

    good_acceptance = dict(bad_acceptance, terms_version=TERMS_VERSION)
    result = platform_service.accept_invitation(
        business_id, token, "PasswordNueva123", terms_acceptance=good_acceptance
    )
    assert result["success"] is True
    connection = database.get_connection()
    try:
        assert connection.execute("SELECT COUNT(*) FROM terms_acceptances").fetchone()[0] == 1
    finally:
        connection.close()


def test_appointment_acceptance_is_atomic_and_idempotent(sqlite_temp_db, monkeypatch):
    from datetime import date, timedelta

    import database.database as database
    from services import appointments, legal_acceptance
    from services.legal_acceptance import TERMS_VERSION

    day = date.today() + timedelta(days=1)
    while day.weekday() == 6:
        day += timedelta(days=1)

    terms_acceptance = {
        "subject_type": "customer",
        "subject_id": "3834000077",
        "channel": "api_reservar",
        "terms_version": TERMS_VERSION,
    }
    original_record = legal_acceptance.record_terms_acceptance

    def _fail_insert(*args, **kwargs):
        raise RuntimeError("insert failed")

    monkeypatch.setattr(legal_acceptance, "record_terms_acceptance", _fail_insert)
    failed = appointments.create_appointment(
        customer_name="Cliente Legal",
        phone="3834000077",
        service="Corte",
        appointment_date=day.isoformat(),
        appointment_time="10:00",
        business_id=1,
        idempotency_key="legal-atomic-key",
        terms_acceptance=terms_acceptance,
    )
    assert failed["success"] is False
    assert failed["reason"] == "legal_acceptance_failed"
    connection = database.get_connection()
    try:
        assert connection.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM terms_acceptances").fetchone()[0] == 0
    finally:
        connection.close()

    monkeypatch.setattr(legal_acceptance, "record_terms_acceptance", original_record)
    created = appointments.create_appointment(
        customer_name="Cliente Legal",
        phone="3834000077",
        service="Corte",
        appointment_date=day.isoformat(),
        appointment_time="10:00",
        business_id=1,
        idempotency_key="legal-atomic-key",
        terms_acceptance=terms_acceptance,
    )
    assert created["success"] is True
    replay = appointments.create_appointment(
        customer_name="Cliente Legal",
        phone="3834000077",
        service="Corte",
        appointment_date=day.isoformat(),
        appointment_time="10:00",
        business_id=1,
        idempotency_key="legal-atomic-key",
        terms_acceptance=terms_acceptance,
    )
    assert replay.get("idempotent_replay") is True
    connection = database.get_connection()
    try:
        assert connection.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 1
        rows = connection.execute(
            "SELECT appointment_id, channel, terms_version FROM terms_acceptances"
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["appointment_id"] == created["appointment_id"]
        assert rows[0]["channel"] == "api_reservar"
    finally:
        connection.close()
