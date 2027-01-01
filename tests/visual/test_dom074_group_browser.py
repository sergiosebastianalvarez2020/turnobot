"""DOM-07.4 grouped booking controls at desktop and mobile widths."""

from contextlib import closing
from threading import Thread

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_group_participant_selector_is_responsive(width, height, sqlite_temp_db, monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    import app as application
    from database.database import get_connection
    from services import domicilio_group_bookings as groups

    with closing(get_connection()) as conn:
        services = conn.execute(
            "SELECT id FROM services WHERE business_id=1 AND active=TRUE ORDER BY id LIMIT 3"
        ).fetchall()
        assert len(services) >= 2
        conn.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) "
            "VALUES(1,1,1,'domicilio')"
        )
        for service in services:
            conn.execute(
                "INSERT INTO domicilio_service_modes(business_id,service_id,mode) "
                "VALUES(1,?,'domicilio')",
                (service["id"],),
            )
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(1,'Test City','Centro',500,'ARS')"
        )
        slug = conn.execute("SELECT slug FROM businesses WHERE id=1").fetchone()["slug"]
        conn.commit()
    groups.configure(1, 1, True, 4)

    server = make_server("127.0.0.1", 0, application.app, threaded=True)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            response = page.goto(f"http://127.0.0.1:{server.server_port}/b/{slug}/reservar")
            assert response and response.status == 200
            quote_responses = []
            page.on(
                "response",
                lambda value: (
                    quote_responses.append(value)
                    if value.url.endswith("/api/domicilio/quote")
                    else None
                ),
            )
            page.locator(".service-option").first.click()
            page.locator("#nextToStep2").click()
            page.locator('[name="booking_modality"][value="domicilio"]').check()
            panel = page.get_by_role("region", name="Reserva grupal a domicilio")
            expect(panel).to_be_visible()
            page.get_by_label("Participantes del grupo").select_option("3")
            expect(page.locator("[data-group-service]")).to_have_count(3)
            for selector in page.locator("[data-group-service]").all():
                expect(selector).to_be_visible()
            page.locator("#domZone").select_option("Centro")
            page.locator("#domReference").fill("Entrada del domicilio de prueba")
            page.locator("#domCheckCoverage").click()
            expect(page.locator("#domQuote")).to_contain_text("total")
            assert quote_responses and quote_responses[-1].status == 200, (
                quote_responses[-1].text() if quote_responses else "quote request not observed"
            )
            expect(page.locator("#domGroupSummary")).to_contain_text("3 participantes")
            expect(page.locator("#domGroupSummary")).to_contain_text("minutos consecutivos")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        finally:
            browser.close()
            server.shutdown()
            worker.join(timeout=5)
