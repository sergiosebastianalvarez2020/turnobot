"""Advanced editor and template library in Chromium at supported widths."""

import pytest
from playwright.sync_api import expect, sync_playwright

import app as application
import services.business_templates as templates
import services.visual_editor as editor
from tests.test_superadmin_management import EMAIL, PASSWORD, db_connect, management  # noqa: F401
from tests.visual.test_customer_identity_browser import https_server
from tests.visual.test_superadmin_management_browser import (
    assert_accessible,
    assert_no_page_overflow,
)

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [320, 375, 390, 768, 1440])
def test_visual_editor_and_library_browser(management, width, monkeypatch, db_connect):  # noqa: F811
    business_id, _ = management
    monkeypatch.setattr(editor, "get_connection", db_connect)
    monkeypatch.setattr(templates, "get_connection", db_connect)
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/superadmin/login", wait_until="domcontentloaded")
        page.locator('input[name="email"]').fill(EMAIL)
        page.locator('input[name="password"]').fill(PASSWORD)
        page.locator('button[type="submit"]').click()
        page.goto(f"{base}/superadmin/negocios/{business_id}/visual", wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Editor visual de A151 Alfa")).to_be_visible()
        assert_no_page_overflow(page)
        assert_accessible(page)
        page.get_by_label("Título de bienvenida").fill("Vista previa A154")
        page.get_by_role("button", name="Guardar borrador").click()
        expect(page.get_by_text("Borrador pendiente")).to_be_visible()
        expect(
            page.frame_locator('iframe[title="Vista previa no interactiva"]').get_by_text(
                "Vista previa A154"
            )
        ).to_be_visible()
        page.get_by_role("button", name="Celular").click()
        expect(page.get_by_role("button", name="Celular")).to_have_attribute("aria-pressed", "true")
        assert_no_page_overflow(page)
        assert_accessible(page)
        page.get_by_role("link", name="Plantillas").click()
        expect(page.get_by_role("heading", name="Plantillas por rubro")).to_be_visible()
        assert_no_page_overflow(page)
        assert_accessible(page)
        page.get_by_role("button", name="Barbería", exact=True).click()
        expect(page.get_by_role("heading", name="Vista previa orientativa")).to_be_visible()
        assert_no_page_overflow(page)
        assert_accessible(page)
        page.get_by_role("button", name="Celular").click()
        expect(page.get_by_role("button", name="Celular")).to_have_attribute("aria-pressed", "true")
        assert_no_page_overflow(page)
        assert_accessible(page)
        browser.close()
