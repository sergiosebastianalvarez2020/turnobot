"""Responsive browser check for optional DOM-07.3 preparation controls."""

from contextlib import closing
from threading import Thread

import pytest
from playwright.sync_api import expect, sync_playwright

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_preparation_checklist_is_optional_and_responsive(
    width, height, sqlite_temp_db, monkeypatch
):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    import app as application
    from database.database import get_connection
    from services import domicilio_preparation

    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    with closing(get_connection()) as conn:
        service = conn.execute(
            "SELECT id,name FROM services WHERE business_id=1 ORDER BY id LIMIT 1"
        ).fetchone()
        conn.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) VALUES(1,1,1,'domicilio')"
        )
        conn.execute(
            "INSERT INTO domicilio_service_modes(business_id,service_id,mode) VALUES(1,?,'domicilio')",
            (service["id"],),
        )
        conn.commit()
    domicilio_preparation.configure(1, 1, True, False)
    domicilio_preparation.save_item(1, None, int(service["id"]), "Tener una silla disponible", 0)
    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", 0, application.app, threaded=True)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": width, "height": height})
            response = page.goto(f"http://127.0.0.1:{server.server_port}/b/el-corte/reservar")
            assert response and response.status == 200
            page.wait_for_load_state("domcontentloaded")
            page.locator(".service-option").first.click()
            page.locator("#nextToStep2").click()
            if page.locator("[name='booking_modality'][value='domicilio']").is_visible():
                page.locator("[name='booking_modality'][value='domicilio']").check()
            expect(page.get_by_role("region", name="Preparación para la visita")).to_be_visible()
            checkbox = page.get_by_role("checkbox", name="Tener una silla disponible")
            expect(checkbox).not_to_be_checked()
            assert checkbox.get_attribute("required") is None
            assert page.locator("#nextToStep2").is_enabled()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            browser.close()
        finally:
            server.shutdown()
            worker.join(timeout=5)
