"""The portal reads the frozen A-15.6 contract through its service on PostgreSQL."""

from __future__ import annotations

import datetime as dt

import pytest

import app as application
import application.tenant as tenant
from database import database as db
from routes import business_subscription_portal as portal
from routes import customer_identity
from services import commercial_plans as plans_svc
from services import subscriptions as subs_svc
from tests_pg._helpers import make_pg_proxy

pytestmark = pytest.mark.pg_live

ACTOR = {"id": None, "email": "portal-test@example.test", "ip": "127.0.0.1"}
AT_TIME = dt.datetime(2027, 1, 10, 12, 0, tzinfo=dt.UTC)


@pytest.fixture
def subscription_portal_pg(pg_pool, pg_seed, monkeypatch):
    def connect():
        return make_pg_proxy(pg_pool)

    for module in (db, application, tenant, customer_identity):
        monkeypatch.setattr(module, "get_connection", connect)
    monkeypatch.setattr(db, "get_backend", lambda: "postgresql")
    monkeypatch.setattr(portal, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(portal, "get_current_business_id", lambda: pg_seed["business_id"])
    return pg_seed["business_id"]


def test_pg_portal_reads_current_contract_without_exposing_internal_fields(subscription_portal_pg):
    business_id = subscription_portal_pg
    plan = plans_svc.create_plan(
        {
            "code": "a158-portal-pg",
            "name": "Portal PostgreSQL",
            "status": "active",
            "available_for_new": "1",
            "billing_period": "monthly",
            "price_ars": "12500.00",
            "setup_fee_ars": "0.00",
            "trial_days": "0",
            "service_mode": "self_service",
        },
        ACTOR,
    )
    subs_svc.create_subscription(
        business_id,
        plan["id"],
        ACTOR,
        use_trial=False,
        at_time=AT_TIME,
        idempotency_key="a158-portal-pg-create",
        notes="internal subscription note",
    )

    response = application.app.test_client().get("/admin/suscripcion")

    assert response.status_code == 200
    assert "Portal PostgreSQL" in response.text
    assert "12.500,00" in response.text
    assert "Activa" in response.text
    assert "internal subscription note" not in response.text
