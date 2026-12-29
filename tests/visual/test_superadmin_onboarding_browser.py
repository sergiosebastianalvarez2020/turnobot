"""Real Chromium interaction and initial-load layout of assisted onboarding."""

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


def assert_styled_and_accessible(page):
    page.wait_for_function(
        "() => [...document.styleSheets].some(s => s.href?.includes('superadmin_onboarding.css'))"
    )
    assert_accessible(page)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [320, 375, 390, 768, 1440])
def test_business_onboarding_layout_and_flow(management, width):  # noqa: F811
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/superadmin/login", wait_until="commit")
        page.locator('input[name="email"]').fill(EMAIL)
        page.locator('input[name="password"]').fill(PASSWORD)
        page.get_by_role("button", name="Ingresar").click()
        page.get_by_role("link", name="Crear comercio con asistente").click()
        expect(page.get_by_role("heading", name="Nuevo comercio")).to_be_visible()
        assert_no_page_overflow(page)
        assert_styled_and_accessible(page)
        page.locator('input[name="name"]').fill("A152 Visual")
        expect(page.locator('input[name="slug"]')).to_have_value("a152-visual")
        page.locator('input[name="business_type"]').fill("Peluquería")
        page.locator('input[name="responsible_name"]').fill("Responsable visual")
        page.locator('input[name="owner_email"]').fill("owner-visual-a152@example.test")
        page.get_by_role("button", name="Crear borrador y seguir").click()
        expect(page.get_by_role("heading", name="2. Modalidad de configuración")).to_be_visible()
        assert_no_page_overflow(page)
        assert_styled_and_accessible(page)
        page.get_by_role("button", name="Guardar y seguir").click()
        page.get_by_role("button", name="Siguiente").click()
        expect(page.get_by_role("heading", name="4. Servicios y recursos")).to_be_visible()
        assert_no_page_overflow(page)
        assert_styled_and_accessible(page)
        page.get_by_role("button", name="Siguiente").click()
        expect(page.get_by_role("heading", name="5. Horarios y reservas")).to_be_visible()
        assert_no_page_overflow(page)
        assert_styled_and_accessible(page)
        page.get_by_role("link", name="Revisión").click()
        expect(page.get_by_role("heading", name="7. Revisión y publicación")).to_be_visible()
        assert_no_page_overflow(page)
        assert_styled_and_accessible(page)
        assert page.get_by_role("button", name="Publicar comercio").is_disabled()
        # The template's critical layout CSS protects the first paint even
        # while the external stylesheet is still loading.
        page.goto(base + "/superadmin/negocios/nuevo", wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Nuevo comercio")).to_be_visible()
        assert_no_page_overflow(page)
        browser.close()
