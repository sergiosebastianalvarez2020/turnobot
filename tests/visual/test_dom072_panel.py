"""Real local browser checks for the prior confirmation settings panel."""

from contextlib import closing

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.security import generate_password_hash

import app as application
from database.database import get_connection
from database.seed_auth import provision_owner_from_bootstrap
from services import domicilio_confirmation_notices as notices
from services.identity import config
from tests.test_domicilio import _configure_agenda
from tests.visual.test_customer_identity_browser import https_server
from tests.visual.test_superadmin_management_browser import assert_no_page_overflow

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width", [390, 1440])
def test_confirmation_panel_responsive(sqlite_temp_db, monkeypatch, width):
    _configure_agenda(monkeypatch)
    config.save({"enabled": True})
    with closing(get_connection()) as conn:
        conn.execute("UPDATE business_settings SET customer_identity_enabled=1 WHERE business_id=1")
        conn.commit()
    provision_owner_from_bootstrap(
        1, "panel-confirm@example.test", generate_password_hash("test-password")
    )
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/login")
        page.locator('input[name="email"]').fill("panel-confirm@example.test")
        page.locator('input[name="password"]').fill("test-password")
        page.locator('button[type="submit"]').first.click()
        page.goto(base + "/admin/domicilio")
        enabled = page.get_by_label("Activar confirmación previa")
        expect(enabled).not_to_be_checked()
        enabled.check()
        page.get_by_label("Anticipación del aviso (minutos)").fill("90")
        page.get_by_label("Canal de confirmación previa").select_option("whatsapp_manual")
        page.get_by_role("button", name="Guardar confirmación previa").click()
        expect(enabled).to_be_checked()
        expect(page.get_by_label("Anticipación del aviso (minutos)")).to_have_value("90")
        assert_no_page_overflow(page)
        with closing(get_connection()) as conn:
            assert notices.preferences(conn, 1)["advance_minutes"] == 90
        browser.close()
