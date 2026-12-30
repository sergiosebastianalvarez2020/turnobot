"""Pruebas de integración en PostgreSQL real para A-15.5 (Planes y precios)."""

from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pytest

from database import database as db
from services import commercial_plans as plans_svc
from tests_pg._helpers import make_pg_proxy

pytestmark = pytest.mark.pg_live

ACTOR = {"id": None, "email": "pg-superadmin@example.test", "ip": "127.0.0.1"}


@pytest.fixture
def commercial_pg(pg_pool, pg_seed, monkeypatch):
    monkeypatch.setattr(db, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setattr(db, "get_backend", lambda: "postgresql")
    return pg_seed["business_id"]


def test_pg_plan_versioning_promotions_and_conditions(commercial_pg):
    plan = plans_svc.create_plan(
        {
            "code": "pg-pro",
            "name": "PG Pro",
            "status": "active",
            "available_for_new": "1",
            "billing_period": "quarterly",
            "price_ars": "60000.00",
            "setup_fee_ars": "12000.00",
            "trial_days": "14",
            "service_mode": "hybrid",
            "feature_whatsapp": "1",
        },
        ACTOR,
    )
    assert plan["current_version"]["price_cents"] == 6000000
    assert plan["current_version"]["features"]["whatsapp"] is True

    updated = plans_svc.update_plan_and_version(
        plan["id"],
        {
            "name": "PG Pro",
            "available_for_new": "1",
            "billing_period": "quarterly",
            "price_ars": "65000.00",
            "setup_fee_ars": "12000.00",
            "trial_days": "14",
            "service_mode": "hybrid",
            "feature_whatsapp": "1",
            "change_reason": "Actualización PG",
        },
        ACTOR,
    )
    assert updated["current_version"]["version_number"] == 2
    assert len(updated["versions"]) == 2

    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    starts = (now - dt.timedelta(days=1)).isoformat()
    ends = (now + dt.timedelta(days=5)).isoformat()
    promo = plans_svc.create_promotion(
        {
            "code": "pg-promo",
            "name": "10% PG",
            "plan_id": str(plan["id"]),
            "discount_type": "percentage",
            "discount_percent": "10",
            "starts_at": starts,
            "ends_at": ends,
        },
        ACTOR,
    )
    cond = plans_svc.create_business_condition(
        {
            "business_id": str(commercial_pg),
            "plan_id": str(plan["id"]),
            "condition_type": "special_price",
            "special_price_ars": "50000.00",
            "waive_setup_fee": "1",
            "starts_at": starts,
            "ends_at": ends,
        },
        ACTOR,
    )
    offer = plans_svc.calculate_effective_offer(
        updated["current_version"], promotion=promo, business_condition=cond, at_time=now
    )
    assert offer["final_price_cents"] == 5000000
    assert offer["final_setup_fee_cents"] == 0


def test_pg_concurrent_version_updates(commercial_pg):
    plan = plans_svc.create_plan(
        {
            "code": "pg-conc",
            "name": "PG Conc",
            "status": "active",
            "billing_period": "monthly",
            "price_ars": "10000.00",
            "service_mode": "self_service",
        },
        ACTOR,
    )

    def _bump(idx: int) -> int:
        res = plans_svc.update_plan_and_version(
            plan["id"],
            {
                "name": "PG Conc",
                "billing_period": "monthly",
                "price_ars": f"{10000 + idx * 500}.00",
                "service_mode": "self_service",
                "change_reason": f"PG concurrent {idx}",
            },
            ACTOR,
        )
        return res["current_version"]["version_number"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        versions = list(pool.map(_bump, range(1, 5)))
    assert sorted(versions) == [2, 3, 4, 5]
