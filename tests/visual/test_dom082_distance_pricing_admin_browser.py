"""Responsive owner configuration and preview for DOM-08.2."""

from contextlib import closing

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.security import generate_password_hash

import app as application
from database.database import get_connection
from database.seed_auth import provision_owner_from_bootstrap
from services import domicilio_distance_pricing
from services.identity import config
from tests.test_domicilio import _configure_agenda
from tests.visual.test_customer_identity_browser import https_server
from tests.visual.test_superadmin_management_browser import assert_no_page_overflow

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width", [390, 1440])
def test_distance_pricing_admin_form_and_preview_are_responsive(sqlite_temp_db, monkeypatch, width):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-dom082-admin-key-0123456789abcdef")
    _configure_agenda(monkeypatch)
    config.save({"enabled": True})
    with closing(get_connection()) as conn:
        conn.execute("UPDATE business_settings SET customer_identity_enabled=1 WHERE business_id=1")
        conn.commit()
        zone_id = int(
            conn.execute(
                "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
                "VALUES(1,'Catamarca','Centro',800,'ARS') RETURNING id"
            ).fetchone()["id"]
        )
        conn.commit()
    provision_owner_from_bootstrap(
        1, "distance-panel@example.test", generate_password_hash("test-password")
    )
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(
                ignore_https_errors=True, viewport={"width": width, "height": 900}
            )
            page.goto(base + "/login")
            page.locator('input[name="email"]').fill("distance-panel@example.test")
            page.locator('input[name="password"]').fill("test-password")
            page.locator('button[type="submit"]').first.click()
            page.goto(base + "/admin/domicilio")
            enabled = page.get_by_label("Usar tarifa avanzada cuando la distancia sea facturable")
            expect(enabled).not_to_be_checked()
            enabled.check()
            page.get_by_label("Tarifa base").select_option("fixed")
            page.get_by_label("Distancia incluida (km)").fill("2")
            page.get_by_label("Adicional por km").fill("2.50")
            page.get_by_label("Máximo total de traslado (0 = sin máximo)").fill("0")
            page.get_by_label("Respaldo sin distancia facturable").select_option("zone")
            page.get_by_label("Latitud").fill("-34.5")
            page.get_by_label("Longitud").fill("-58.3")
            page.locator(f'input[name="zone_ids"][value="{zone_id}"]').check()
            page.get_by_role("button", name="Guardar tarifa por distancia").click()
            expect(enabled).to_be_checked()
            assert_no_page_overflow(page)
            with closing(get_connection()) as conn:
                saved = domicilio_distance_pricing.settings(conn, 1)
                assert saved["enabled"] is True
                assert saved["base_mode"] == "fixed"
                assert saved["included_meters"] == 2000
                assert saved["rate_cents_per_km"] == 250
                assert saved["zone_ids"] == [zone_id]
                assert "-34.5" not in str(saved)
            page.get_by_label("Vista previa · distancia de ejemplo (km)").fill("10")
            page.locator('form[method="get"]').get_by_role(
                "button", name="Ver cotización de ejemplo"
            ).click()
            expect(page.get_by_role("heading", name="Vista previa de traslado")).to_be_visible()
            expect(page.locator("main")).to_contain_text("No reserva un turno ni inicia un cobro")
            assert_no_page_overflow(page)
        finally:
            browser.close()
