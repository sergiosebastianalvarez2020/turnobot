"""Pruebas Playwright + axe-core para Planes y precios en 320, 375, 390, 768 y 1440 px."""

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


def _assert_plans_page_ok(page) -> None:
    page.wait_for_function(
        "() => [...document.styleSheets].some(s => s.href?.includes('superadmin_plans.css'))"
    )
    assert_no_page_overflow(page)
    assert_accessible(page)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [320, 375, 390, 768, 1440])
def test_commercial_plans_responsive_and_accessible(management, width):  # noqa: F811
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/superadmin/login", wait_until="commit")
        page.locator('input[name="email"]').fill(EMAIL)
        page.locator('input[name="password"]').fill(PASSWORD)
        page.get_by_role("button", name="Ingresar").click()

        page.get_by_role("link", name="Planes y precios").click()
        expect(page.get_by_role("heading", name="Planes y precios")).to_be_visible()
        _assert_plans_page_ok(page)

        if width == 1440:
            page.locator('input[name="code"]').fill("visual-base")
            page.locator('input[name="name"]').fill("Plan Visual")
            page.locator('input[name="price_ars"]').fill("19500.00")
            page.get_by_role("button", name="Crear plan").click()
            expect(page.get_by_role("heading", name="Plan Visual (visual-base)")).to_be_visible()
            _assert_plans_page_ok(page)

            page.get_by_role("link", name="Promociones y descuentos").click()
            expect(page.get_by_role("heading", name="Promociones y descuentos")).to_be_visible()
            _assert_plans_page_ok(page)

            page.get_by_role("link", name="Condiciones por comercio").click()
            expect(
                page.get_by_role("heading", name="Condiciones especiales por comercio")
            ).to_be_visible()
            _assert_plans_page_ok(page)

        browser.close()
