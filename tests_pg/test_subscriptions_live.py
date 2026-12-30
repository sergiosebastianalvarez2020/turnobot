"""Pruebas de integración en PostgreSQL real para A-15.6 (Suscripciones)."""

from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pytest

from database import database as db
from services import commercial_plans as plans_svc
from services import subscriptions as subs
from tests_pg._helpers import make_pg_proxy

pytestmark = pytest.mark.pg_live

ACTOR = {"id": None, "email": "pg-superadmin@example.test", "ip": "127.0.0.1"}
T0 = dt.datetime(2027, 1, 31, 10, 0, tzinfo=dt.UTC)


@pytest.fixture
def subscriptions_pg(pg_pool, pg_seed, monkeypatch):
    monkeypatch.setattr(db, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setattr(db, "get_backend", lambda: "postgresql")
    return pg_seed["business_id"]


def _plan(code: str, *, period: str = "monthly", price: str = "10000.00", trial: str = "14"):
    return plans_svc.create_plan(
        {
            "code": code,
            "name": f"PG {code}",
            "status": "active",
            "available_for_new": "1",
            "billing_period": period,
            "price_ars": price,
            "setup_fee_ars": "2000.00",
            "trial_days": trial,
            "service_mode": "self_service",
        },
        ACTOR,
    )


def _as_dt(value) -> dt.datetime:
    parsed = subs._to_datetime(value)
    assert parsed is not None
    return parsed


def test_pg_create_trial_cancel_contract_b_repeat_a(subscriptions_pg):
    biz = subscriptions_pg
    plan_a = _plan("pg-sub-a")
    plan_b = _plan("pg-sub-b", period="annual", price="80000.00", trial="0")

    trial = subs.create_subscription(biz, plan_a["id"], ACTOR, at_time=T0, idempotency_key="pg-a")
    assert trial["commercial_status"] == "trialing"
    assert _as_dt(trial["current_period_end"]) == T0 + dt.timedelta(days=14)

    subs.cancel_subscription(
        trial["id"], ACTOR, reason="PG cancel A", at_time=T0, idempotency_key="pg-cancel-a"
    )
    sub_b = subs.create_subscription(
        biz, plan_b["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key="pg-b"
    )
    assert sub_b["commercial_status"] == "active"
    assert _as_dt(sub_b["current_period_end"]) == dt.datetime(2028, 1, 31, 10, tzinfo=dt.UTC)

    # Repeating A while B is current conflicts and leaves B untouched.
    b_before = subs.get_subscription(sub_b["id"])
    with pytest.raises(subs.SubscriptionConflictError):
        subs.create_subscription(
            biz, plan_a["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key="pg-a2"
        )
    b_after = subs.get_subscription(sub_b["id"])
    assert b_after["effective_price_cents"] == b_before["effective_price_cents"]
    assert len(b_after["events"]) == len(b_before["events"])

    contract = subs.get_billing_contract(biz)
    assert contract is not None
    assert contract["plan_code"] == "pg-sub-b"
    assert contract["billable_now"] is True


def test_pg_concurrent_create_and_idempotency(subscriptions_pg):
    biz = subscriptions_pg
    plan = _plan("pg-sub-conc")

    def _create(idx: int):
        try:
            return subs.create_subscription(
                biz,
                plan["id"],
                ACTOR,
                use_trial=False,
                at_time=T0,
                idempotency_key=f"pg-conc-{idx}",
            )["id"]
        except subs.SubscriptionConflictError:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_create, range(6)))
    assert len([r for r in results if r is not None]) == 1
    assert len(subs.list_business_subscriptions(biz)) == 1

    sub_id = subs.get_active_subscription(biz)["id"]
    replay = subs.renew_subscription(sub_id, ACTOR, at_time=T0, idempotency_key="pg-renew-1")
    again = subs.renew_subscription(sub_id, ACTOR, at_time=T0, idempotency_key="pg-renew-1")
    assert again["idempotent_replay"] is True
    assert again["renewal_count"] == 1
    assert replay["renewal_count"] == 1
