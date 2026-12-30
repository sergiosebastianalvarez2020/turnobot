"""Responsive portal shell in Chromium; business contract is mocked in tests only."""

import pytest
from playwright.sync_api import expect, sync_playwright

import app as application
from routes import business_subscription_portal as portal
from tests.visual.test_customer_identity_browser import https_server
from tests.visual.test_superadmin_management_browser import (
    assert_accessible,
    assert_no_page_overflow,
)

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width", [320, 375, 390, 768, 1440])
def test_subscription_portal_is_responsive_and_accessible(sqlite_temp_db, monkeypatch, width):
    monkeypatch.setattr(portal, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(portal, "get_current_business_id", lambda: 41)
    monkeypatch.setattr(
        portal.billing_portal_svc,
        "get_business_portal_billing_contract",
        lambda _business_id: {"summary": {}, "charges": [], "payments": []},
    )
    monkeypatch.setattr(
        portal,
        "_latest_contract",
        lambda _business_id: {
            "plan_name": "Plan Estudio",
            "effective_price_cents": 1250000,
            "effective_setup_fee_cents": 0,
            "billing_period": "monthly",
            "commercial_status": "trialing",
            "current_period_start": "2026-12-01T00:00:00+00:00",
            "current_period_end": "2027-01-01T00:00:00+00:00",
            "next_billing_at": "2027-01-01T00:00:00+00:00",
            "trial_ends_at": "2027-01-10T00:00:00+00:00",
            "features_snapshot": {"max_resources": 4, "google_calendar": True},
        },
    )

    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/admin/suscripcion", wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Mi suscripción")).to_be_visible()
        expect(page.get_by_role("heading", name="Plan Estudio")).to_be_visible()
        expect(page.get_by_label("Tipo de solicitud")).to_be_visible()
        expect(page.get_by_role("link", name="Contactar soporte de TurnoBot")).to_be_visible()
        page.wait_for_function(
            "() => [...document.styleSheets].some(sheet => sheet.href?.includes('admin_subscription_portal.css'))"
        )
        assert_no_page_overflow(page)
        assert_accessible(page)
        browser.close()
