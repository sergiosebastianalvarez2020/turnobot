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
        assert "AAIP" in response.text
        assert "/terminos" in response.text


def test_terms_is_public_and_delimits_responsibilities():
    with application.app.test_client() as client:
        response = client.get("/terminos")
        assert response.status_code == 200
        assert response.mimetype == "text/html"
        assert "Términos y condiciones" in response.text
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
