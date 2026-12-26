"""Public privacy access and rendered links without external services."""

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


def test_privacy_is_public_and_has_calendar_and_rights():
    with application.app.test_client() as client:
        response = client.get("/privacidad")
        assert response.status_code == 200
        assert response.mimetype == "text/html"
        assert "Política de privacidad" in response.text
        assert 'id="google-calendar"' in response.text
        assert "calendar.events.owned" in response.text
        assert "calendar.calendars.readonly" in response.text
        assert "AAIP" in response.text
        assert "pendientes de confirmación" in response.text
        assert "aún no se incluye una declaración" in response.text
        assert "proveedor de IA" in response.text


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/b/el-corte",
        "/b/el-corte/reservar",
        "/b/el-corte/reservar/datos?servicio=Corte&fecha=2027-01-10&hora=10:00",
    ],
)
def test_public_pages_link_privacy(path, monkeypatch):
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
        if "/datos?" in path:
            assert 'id="nombre"' in response.text
        assert client.get("/privacidad").status_code == 200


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
