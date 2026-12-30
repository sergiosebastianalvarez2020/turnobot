from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect, sync_playwright

import app as application
from routes import business_subscription_portal as portal
from services import billing, billing_notices
from tests.test_superadmin_management import EMAIL, PASSWORD, db_connect, management  # noqa: F401
from tests.visual.test_customer_identity_browser import https_server
from tests.visual.test_superadmin_management_browser import (
    assert_accessible,
    assert_no_page_overflow,
)

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [320, 375, 390, 768, 1440])
def test_notices_and_portal_accessibility(management, monkeypatch, width):  # noqa: F811
    business, _ = management
    actor = {"id": 1, "email": EMAIL, "ip": "127.0.0.1"}
    now = datetime.now(UTC)
    billing.create_manual_charge(
        business,
        123400,
        now - timedelta(days=2),
        "Cargo visual",
        actor,
        idempotency_key=f"visual-{width}",
        at_time=now,
    )
    billing_notices.plan_panel_notices(business, now)
    monkeypatch.setattr(portal, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(portal, "get_current_business_id", lambda: business)
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/superadmin/login")
        page.get_by_label("Email").fill(EMAIL)
        page.get_by_label("Contraseña").fill(PASSWORD)
        page.get_by_role("button", name="Ingresar").click()
        for path, title in (
            (f"/superadmin/vencimientos?business_id={business}", "Vencimientos y avisos"),
            ("/admin/suscripcion", "Mi suscripción"),
        ):
            page.goto(base + path, wait_until="networkidle")
            expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
            assert_no_page_overflow(page)
            assert_accessible(page)
        browser.close()
