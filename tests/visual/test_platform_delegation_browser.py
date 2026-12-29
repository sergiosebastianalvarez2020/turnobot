"""Delegated business administration in a real browser at supported widths."""

import pytest
from playwright.sync_api import expect, sync_playwright

import app as application
from tests.test_superadmin_management import EMAIL, PASSWORD, db_connect, management  # noqa: F401
from tests.visual.test_customer_identity_browser import https_server
from tests.visual.test_superadmin_management_browser import (
    assert_accessible,
    assert_no_page_overflow,
)

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [320, 375, 390, 768, 1440])
def test_delegated_management_browser(management, width):  # noqa: F811
    business_id, _ = management
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/superadmin/login", wait_until="domcontentloaded")
        page.locator('input[name="email"]').fill(EMAIL)
        page.locator('input[name="password"]').fill(PASSWORD)
        page.locator('button[type="submit"]').click()
        page.goto(f"{base}/superadmin/negocios/{business_id}", wait_until="domcontentloaded")
        page.get_by_role("button", name="Gestionar comercio").click()
        expect(page).to_have_url(base + "/b/a151-alfa/admin")
        expect(page.get_by_text("Modo gestión asistida", exact=False)).to_be_visible()
        expect(page.locator('link[href*="delegated_management.css"]')).to_have_count(1)
        return_button = page.locator("#main-content").get_by_role(
            "button", name="Volver al superadministrador"
        )
        expect(return_button).to_be_visible()
        assert_no_page_overflow(page)
        assert_accessible(page)
        return_button.click()
        expect(page).to_have_url(f"{base}/superadmin/negocios/{business_id}")
        browser.close()
