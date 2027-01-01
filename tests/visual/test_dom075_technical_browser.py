"""Responsive diagnostic-visit booking controls for DOM-07.5."""

from contextlib import closing
from threading import Thread

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width,height", [(1440, 1400), (390, 844)])
def test_diagnostic_visit_controls_are_responsive(width, height, sqlite_temp_db, monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    import app as application
    from database.database import get_connection
    from services import domicilio_technical_visits as technical
    from tests.test_domicilio import _configure_agenda

    service, mappings, _ = _configure_agenda(monkeypatch)
    with closing(get_connection()) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(1,'Catamarca','Centro',500,'ARS')"
        )
        slug = conn.execute("SELECT slug FROM businesses WHERE id=1").fetchone()[0]
        conn.commit()
    technical.configure_service(1, int(service["id"]), mappings[0]["user_id"], True, 2500, 60)

    server = make_server("127.0.0.1", 0, application.app, threaded=True)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            response = page.goto(f"http://127.0.0.1:{server.server_port}/b/{slug}/reservar")
            assert response and response.status == 200
            page.locator(".service-option").first.click()
            page.locator("#nextToStep2").click()
            page.locator('[name="booking_modality"][value="domicilio"]').check()
            technical_panel = page.locator("#domTechnicalPanel")
            public_config = page.evaluate("window.DOMICILIO_PUBLIC")
            assert bool(public_config["services"][0]["technical_visit"]["enabled"]), public_config
            expect(technical_panel).to_be_visible()
            expect(page.locator("#domTechnicalFee")).to_contain_text("25.00")
            page.locator("#domTechnicalVisit").check(force=True)
            description = page.locator("#domTechnicalDescription")
            expect(description).to_be_visible()
            expect(description).to_have_attribute("required", "")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        finally:
            browser.close()
            server.shutdown()
            worker.join(timeout=5)
