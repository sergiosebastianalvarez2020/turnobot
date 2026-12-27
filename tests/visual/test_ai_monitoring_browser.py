"""Real HTTP navigation and native controls against isolated SQLite."""

from threading import Thread

import pytest
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

import app as application
from services import ai_adaptive_store as store
from services import platform

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width", [360, 390, 1440])
def test_monitoring_real_buttons_and_layout(sqlite_temp_db, width):
    application.rate_limit_state.clear()
    platform.create_superadmin(
        "a15-browser@example.com", "a15-browser-test-password", "a15-browser@example.com"
    )
    server = make_server("127.0.0.1", 0, application.app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.route("https://**/*", lambda route: route.abort())
            page.goto(base + "/superadmin/login")
            page.locator("input[name=email]").fill("a15-browser@example.com")
            page.locator("input[name=password]").fill("a15-browser-test-password")
            page.locator("button[type=submit]").click()
            page.wait_for_url("**/superadmin")
            page.goto(base + "/superadmin/ia/monitoreo")
            assert page.get_by_role("heading", name="Monitoreo y rendimiento IA").is_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_text("Administrar selección y recuperación", exact=True).click()
            page.locator("input[name=timeout_groq]").fill("6")
            gemini = page.locator("input[name=timeout_gemini]")
            for value in ["9.999", "30.001"]:
                gemini.fill(value)
                assert not gemini.evaluate("element => element.checkValidity()")
            gemini.fill("12.5")
            assert gemini.evaluate("element => element.checkValidity()")
            page.get_by_role("button", name="Guardar configuración", exact=True).click()
            page.wait_for_url("**/superadmin/ia/monitoreo?saved=1")
            assert page.get_by_role("status").inner_text() == "Cambios guardados."
            assert store.load_config()["provider_timeouts"]["groq"] == 6
            assert store.load_config()["provider_timeouts"]["gemini"] == 12.5
            page.locator("select[name=days]").select_option("7")
            page.get_by_role("button", name="Consultar", exact=True).click()
            page.wait_for_url("**/superadmin/ia/monitoreo?days=7**")
            page.get_by_role("link", name="Proveedores y credenciales").click()
            page.wait_for_url("**/superadmin/ia")
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
