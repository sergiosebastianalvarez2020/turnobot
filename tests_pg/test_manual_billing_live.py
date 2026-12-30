"""Validación real PostgreSQL de A-15.7 en bases descartables."""

from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pytest

from database import database as db
from services import billing
from services import commercial_plans as plans_svc
from services import subscriptions as subs
from tests_pg._helpers import make_pg_proxy, seed_business

pytestmark = pytest.mark.pg_live

T0 = dt.datetime(2027, 1, 31, 15, 0, tzinfo=dt.UTC)


@pytest.fixture
def billing_pg(pg_pool, pg_seed, pg_test_database, monkeypatch):
    monkeypatch.setattr(db, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setattr(db, "get_backend", lambda: "postgresql")
    with pg_pool.connection() as conn:
        actor_id = conn.execute(
            "INSERT INTO platform_users (email, display_name, password_hash) "
            "VALUES (%s, %s, %s) RETURNING id",
            ("billing-pg@example.test", "Billing test actor", "not-used-in-tests"),
        ).fetchone()[0]
    actor = {"id": actor_id, "email": "billing-pg@example.test", "ip": "127.0.0.1"}
    return pg_seed["business_id"], seed_business(pg_test_database), actor


def _plan(code: str, actor: dict):
    return plans_svc.create_plan(
        {
            "code": code,
            "name": f"PG {code}",
            "status": "active",
            "available_for_new": "1",
            "billing_period": "monthly",
            "price_ars": "1250.00",
            "setup_fee_ars": "0.00",
            "trial_days": "0",
            "service_mode": "self_service",
        },
        actor,
    )


def test_pg_manual_marketplace_payment_contract_is_safe_and_isolated(billing_pg):
    business_a, business_b, actor = billing_pg
    plan = _plan("pg-manual-payment", actor)
    subscription = subs.create_subscription(
        business_a, plan["id"], actor, use_trial=False, at_time=T0, idempotency_key="pg-billing-sub"
    )
    issued = billing.issue_charges_for_current_period(
        subscription["id"], actor, "pg-billing-charge", at_time=T0
    )
    charge = issued["period_charge"]

    paid = billing.register_and_confirm_payment(
        business_a,
        int(charge["amount_cents"]),
        T0,
        "mercado_pago_manual",
        "MP-PG-SYNTHETIC",
        actor=actor,
        idempotency_key="pg-billing-payment",
        allocations=[{"charge_id": charge["id"], "amount_cents": charge["amount_cents"]}],
        at_time=T0,
    )
    replay = billing.register_and_confirm_payment(
        business_a,
        int(charge["amount_cents"]),
        T0,
        "mercado_pago_manual",
        "MP-PG-SYNTHETIC",
        actor=actor,
        idempotency_key="pg-billing-payment",
        allocations=[{"charge_id": charge["id"], "amount_cents": charge["amount_cents"]}],
        at_time=T0,
    )
    assert replay["idempotent_replay"] is True
    payment = billing.get_payment_detail(paid["payment_id"])
    assert payment is not None
    assert payment["method"] == "mercado_pago_manual"
    assert payment["paid_at"] == "2027-01-31T15:00:00+00:00"
    assert billing.get_charge_detail(charge["id"])["status"] == "paid"

    contract = billing.get_business_portal_billing_contract(business_a, as_of=T0)
    assert (
        contract["payments"][0]["receipt"]["snapshot"]["payment"]["method"] == "mercado_pago_manual"
    )
    assert contract["business_id"] == business_a
    assert billing.list_payments({"business_id": business_b}) == []
    serialized = repr(contract)
    for private_key in (
        "registered_by_email",
        "confirmed_by_email",
        "issued_by_email",
        "registered_by_platform_user_id",
        "confirmed_by_platform_user_id",
    ):
        assert private_key not in serialized


def test_pg_parallel_issue_with_same_key_replays_existing_charge(billing_pg):
    business, _other, actor = billing_pg
    plan = _plan("pg-billing-concurrent", actor)
    subscription = subs.create_subscription(
        business,
        plan["id"],
        actor,
        use_trial=False,
        at_time=T0,
        idempotency_key="pg-concurrent-sub",
    )

    def issue(_index: int):
        return billing.issue_charges_for_current_period(
            subscription["id"], actor, "pg-issue-same-key", at_time=T0
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(issue, (1, 2)))
    charge_ids = {result["period_charge"]["id"] for result in results}
    assert len(charge_ids) == 1
    assert {result["idempotent_replay"] for result in results} == {False, True}
    assert len(billing.list_charges({"business_id": business, "charge_type": "period"})) == 1


def test_pg_parallel_issue_with_distinct_keys_has_one_winner(billing_pg):
    business, _other, actor = billing_pg
    plan = _plan("pg-billing-distinct-keys", actor)
    subscription = subs.create_subscription(
        business,
        plan["id"],
        actor,
        use_trial=False,
        at_time=T0,
        idempotency_key="pg-distinct-keys-sub",
    )

    def issue(key: str):
        try:
            result = billing.issue_charges_for_current_period(
                subscription["id"], actor, key, at_time=T0
            )
            return ("ok", result["period_charge"]["id"])
        except billing.BillingConflictError as exc:
            return ("conflict", exc.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(issue, ("pg-issue-a", "pg-issue-b")))
    assert sum(result[0] == "ok" for result in results) == 1
    assert sum(result == ("conflict", "already_charged") for result in results) == 1
    assert len(billing.list_charges({"business_id": business, "charge_type": "period"})) == 1
