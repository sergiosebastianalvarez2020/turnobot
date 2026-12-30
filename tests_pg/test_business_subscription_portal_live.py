"""The portal reads the frozen A-15.6 contract through its service on PostgreSQL."""

from __future__ import annotations

import datetime as dt
from contextlib import closing

import pytest
from psycopg.conninfo import conninfo_to_dict

from database.database import get_connection
from database.pg_pool import close_pg_pool
from routes import business_subscription_portal as portal
from services import commercial_plans as plans_svc
from services import subscriptions as subs_svc
from tests_pg._helpers import conninfo_to_url

pytestmark = pytest.mark.pg_live

ACTOR = {"id": None, "email": "portal-test@example.test", "ip": "127.0.0.1"}
AT_TIME = dt.datetime(2027, 1, 10, 12, 0, tzinfo=dt.UTC)


@pytest.fixture
def subscription_portal_pg(pg_test_database, pg_seed, monkeypatch):
    from application import create_app

    # Build the app after the fixture creates the database. The maintenance URL
    # in TURNOBOT_PG_URL is only for creating and dropping disposable databases.
    database_url = conninfo_to_url(pg_test_database)
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(portal, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(portal, "get_current_business_id", lambda: pg_seed["business_id"])
    app = create_app()
    try:
        assert app.config["DB_BACKEND"] == "postgresql"
        with app.app_context(), closing(get_connection()) as conn:
            assert (
                conn.execute("SELECT current_database()").fetchone()[0]
                == conninfo_to_dict(pg_test_database)["dbname"]
            )
        yield app, pg_seed["business_id"]
    finally:
        close_pg_pool(app=app)


def test_pg_portal_reads_current_contract_without_exposing_internal_fields(subscription_portal_pg):
    app, business_id = subscription_portal_pg
    with app.app_context():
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

    response = app.test_client().get("/admin/suscripcion")

    assert response.status_code == 200
    assert "Portal PostgreSQL" in response.text
    assert "12.500,00" in response.text
    assert "Activa" in response.text
    assert "internal subscription note" not in response.text
