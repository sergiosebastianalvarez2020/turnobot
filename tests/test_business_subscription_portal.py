"""Read-only tenant portal tests; billing rows are intentionally not fabricated."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from flask import redirect
from werkzeug.exceptions import Forbidden, NotFound

import app as application
from routes import business_subscription_portal as portal

pytestmark = pytest.mark.no_pg


@pytest.fixture
def portal_client(sqlite_temp_db, monkeypatch):
    monkeypatch.setattr(portal, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(portal, "get_current_business_id", lambda: 41)
    monkeypatch.setattr(portal, "_latest_contract", lambda business_id: None)
    monkeypatch.setattr(
        portal.billing_portal_svc,
        "get_business_portal_billing_contract",
        lambda _business_id: {"summary": {}, "charges": [], "payments": []},
    )
    return application.app.test_client()


def _contract(status: str = "active") -> dict:
    return {
        "business_id": 41,
        "subscription_id": 51,
        "plan_name": "Plan Estudio",
        "effective_price_cents": 1250000,
        "effective_setup_fee_cents": 0,
        "billing_period": "monthly",
        "commercial_status": status,
        "current_period_start": "2026-12-01T00:00:00+00:00",
        "current_period_end": "2027-01-01T00:00:00+00:00",
        "next_billing_at": "2027-01-01T00:00:00+00:00",
        "trial_ends_at": "2027-01-10T00:00:00+00:00",
        "features_snapshot": {
            "max_resources": 4,
            "google_calendar": True,
            "whatsapp": False,
            "support_level": "priority",
        },
        # The portal must never serialize private subscription/audit fields.
        "notes": "nota interna confidencial",
        "created_by_email": "platform-private@example.test",
        "audit_ip": "192.0.2.4",
    }


@pytest.mark.parametrize("status", ["active", "trialing", "past_due", "expired", "canceled"])
def test_portal_renders_only_allowlisted_subscription_contract(portal_client, monkeypatch, status):
    contract = _contract(status)
    latest = Mock(return_value=contract)
    monkeypatch.setattr(portal, "_latest_contract", lambda business_id: latest(business_id))

    response = portal_client.get("/admin/suscripcion?business_id=999")

    assert response.status_code == 200
    assert "Plan Estudio" in response.text
    assert "$ 12.500,00" in response.text
    assert "nota interna confidencial" not in response.text
    assert "platform-private@example.test" not in response.text
    assert "192.0.2.4" not in response.text
    assert "No hay pagos confirmados." in response.text
    latest.assert_called_once_with(41)


def test_portal_shows_no_subscription_without_claiming_zero_debt(portal_client):
    response = portal_client.get("/admin/suscripcion")

    assert response.status_code == 200
    assert "No encontramos una suscripción vigente" in response.text
    assert "Saldo a favor" in response.text
    assert "No hay cargos registrados." in response.text


def test_portal_respects_existing_owner_admin_gate(portal_client, monkeypatch):
    monkeypatch.setattr(portal, "_require_admin_membership", lambda: redirect("/login"))

    response = portal_client.get("/admin/suscripcion", follow_redirects=False)

    assert response.status_code == 302
    assert response.location == "/login"


def test_portal_denies_delegated_management(sqlite_temp_db, monkeypatch):
    monkeypatch.setattr(portal, "_require_admin_membership", lambda: None)
    with application.app.test_request_context("/admin/suscripcion"):
        from flask import g

        g.delegated_management = {"business_id": 41}
        with pytest.raises(Forbidden):
            portal.business_subscription_portal()
        with pytest.raises(Forbidden):
            portal.business_subscription_receipt(1)
        with pytest.raises(Forbidden):
            portal.business_subscription_request()


def test_portal_rejects_mismatched_tenant_slug(sqlite_temp_db, monkeypatch):
    monkeypatch.setattr(portal, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(portal, "get_current_business_id", lambda: 41)
    with application.app.test_request_context("/b/other/admin/suscripcion"):
        from flask import g

        g.current_business = {"id": 41, "slug": "owned-business", "name": "Negocio propio"}
        with pytest.raises(NotFound):
            portal.business_subscription_portal("other")


def test_portal_navigation_uses_read_only_get_routes():
    rules = {
        rule.rule: rule.methods
        for rule in application.app.url_map.iter_rules()
        if rule.endpoint.startswith("admin_subscription_portal")
    }

    assert "/admin/suscripcion" in rules
    assert "/b/<slug>/admin/suscripcion" in rules
    assert rules["/admin/suscripcion"] == {"GET", "HEAD", "OPTIONS"}
    assert rules["/b/<slug>/admin/suscripcion"] == {"GET", "HEAD", "OPTIONS"}


def test_latest_contract_uses_newest_service_subscription(monkeypatch):
    subscriptions = Mock(return_value=[{"id": 52}, {"id": 51}])
    contract = _contract()
    details = Mock(return_value=contract)
    monkeypatch.setattr(portal.subs_svc, "list_business_subscriptions", subscriptions)
    monkeypatch.setattr(portal.subs_svc, "get_subscription_billing_contract", details)

    assert portal._latest_contract(41) == contract
    subscriptions.assert_called_once_with(41)
    details.assert_called_once_with(52)


def test_date_and_feature_helpers_handle_invalid_optional_values():
    import datetime as dt

    assert portal._date_label(dt.datetime(2027, 1, 2, tzinfo=dt.UTC)) == "02/01/2027"
    assert portal._date_label("not a date") is None
    assert portal._trial_days_remaining("not a date") is None
    assert (
        portal._trial_days_remaining(
            "2027-01-03T00:00:00+00:00", now=dt.datetime(2027, 1, 1, tzinfo=dt.UTC)
        )
        == 2
    )
    assert portal._feature_labels(None) == []
    assert portal._feature_labels({"whatsapp": False, "metrics_reports": "none"}) == []
