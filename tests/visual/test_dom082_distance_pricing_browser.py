"""Responsive DOM-08.2 customer quote display with simulated-route fallback."""

from contextlib import closing
from threading import Thread

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_distance_quote_fallback_is_clear_and_responsive(
    width, height, sqlite_temp_db, monkeypatch
):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-dom082-ui-key-0123456789abcdef")
    import app as application
    from database.database import get_connection
    from services import domicilio_distance_pricing, domicilio_route_estimator

    with closing(get_connection()) as conn:
        service = conn.execute(
            "SELECT id,name FROM services WHERE business_id=1 AND active=TRUE ORDER BY id LIMIT 1"
        ).fetchone()
        conn.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) "
            "VALUES(1,1,1,'domicilio')"
        )
        conn.execute(
            "INSERT INTO domicilio_service_modes(business_id,service_id,mode) "
            "VALUES(1,?,'domicilio')",
            (service["id"],),
        )
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(1,'Catamarca','Centro',800,'ARS')"
        )
        conn.execute(
            "INSERT INTO domicilio_pricing(business_id,tariff_mode,fixed_fee_cents,currency) "
            "VALUES(1,'fixed',500,'ARS')"
        )
        conn.commit()
        zone_id = int(
            conn.execute("SELECT id FROM domicilio_zones WHERE business_id=1").fetchone()[0]
        )
        slug = conn.execute("SELECT slug FROM businesses WHERE id=1").fetchone()[0]

    domicilio_route_estimator.configure(1, True)
    domicilio_distance_pricing.configure(
        1,
        1,
        True,
        "fixed",
        1000,
        250,
        0,
        "zone",
        [zone_id],
        {"latitude": -34.5, "longitude": -58.3},
    )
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
            page.locator("#domLocality").fill("Catamarca")
            page.locator("#domZone").select_option("Centro")
            page.locator("#domStreet").fill("Calle de prueba 123")
            page.locator("#domLat").fill("-34.6")
            page.locator("#domLon").fill("-58.4")
            page.locator("#domCheckCoverage").click()
            expect(page.locator("#domQuote")).to_contain_text("Respaldo aplicado: zone")
            expect(page.locator("#domQuote")).to_contain_text("simulated no facturable")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        finally:
            browser.close()
            server.shutdown()
            worker.join(timeout=5)
