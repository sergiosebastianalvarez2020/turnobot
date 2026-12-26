"""Public privacy and terms access and rendered links without external services."""

from html.parser import HTMLParser

import pytest
from flask import render_template

import app as application

pytestmark = pytest.mark.no_pg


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
        "/b/el-corte/reservar/datos?servicio=Corte&fecha=2027-01-10&hora=10:00",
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
            "/b/el-corte/reservar/confirmar?servicio=Corte&fecha=2027-01-10&hora=10:00"
        )
        assert wiz.status_code == 200
        assert 'id="termsAccepted"' in wiz.text
        checkbox_tag = wiz.text.split('id="termsAccepted"')[1].split(">")[0]
        assert "checked" not in checkbox_tag


def test_express_terms_acceptance_validation_and_audit_trail(tmp_path, monkeypatch):
    import database.database as database
    from services.legal_acceptance import TERMS_VERSION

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
                "fecha": "2027-01-10",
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
                "fecha": "2027-01-10",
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
        monkeypatch.setattr(
            "routes.public_api.create_appointment",
            lambda **kwargs: {"success": True, "appointment_id": 77, "management_token": "tok"},
        )
        monkeypatch.setattr(
            "services.appointments.create_appointment",
            lambda **kwargs: {"success": True, "appointment_id": 78, "management_token": "tok2"},
        )
        api_ok = client.post(
            "/b/el-corte/api/reservar",
            json={
                "nombre": "Ana Perez",
                "telefono": "3834000001",
                "email": "ana@example.com",
                "servicio": "Corte",
                "fecha": "2027-01-10",
                "hora": "10:00",
                "terms_accepted": True,
                "terms_version": TERMS_VERSION,
            },
        )
        assert api_ok.status_code == 201, api_ok.get_json()

        # 3. Cliente wizard /b/<slug>/reservar/confirmar: sin aceptación -> 400 terms_required
        wiz_get = client.get(
            "/b/el-corte/reservar/confirmar?servicio=Corte&fecha=2027-01-10&hora=10:00"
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
                "fecha": "2027-01-10",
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
                "fecha": "2027-01-10",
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
