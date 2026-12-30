from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from services import billing, billing_notice_delivery, billing_notices, subscriptions
from services.billing_notice_policy import ExceptionRule, NoticePolicy
from tests_pg.test_manual_billing_live import T0, _plan, billing_pg  # noqa: F401

pytestmark = pytest.mark.pg_live


def test_pg_notice_and_hold_serialization(billing_pg):  # noqa: F811
    business, other, actor = billing_pg
    plan = _plan("pg-notices", actor)
    sub = subscriptions.create_subscription(
        business, plan["id"], actor, use_trial=False, at_time=T0, idempotency_key="notice-sub"
    )
    billing.issue_charges_for_current_period(sub["id"], actor, "notice-charge", at_time=T0)
    now = T0 + timedelta(days=10)
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(
            pool.map(lambda _: billing_notices.plan_panel_notices(business, now), range(4))
        )
    assert sum(counts) > 0
    assert counts.count(0) == 3

    def hold(_index: int):
        return billing_notices.transition_hold(
            business,
            suspend=True,
            automatic=False,
            actor=actor,
            reason="Revisión",
            operation_key="same-hold",
            now=now,
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        events = list(pool.map(hold, range(3)))
    assert len(set(events)) == 1
    assert not billing_notices.business_history(other)["events"]


def test_pg_policy_contact_extension_and_payment_revalidation(billing_pg):  # noqa: F811
    business, other, actor = billing_pg
    plan = _plan("pg-notice-payment", actor)
    sub = subscriptions.create_subscription(
        business, plan["id"], actor, use_trial=False, at_time=T0, idempotency_key="sub"
    )
    charge = billing.issue_charges_for_current_period(sub["id"], actor, "charge", at_time=T0)[
        "period_charge"
    ]
    now = T0 + timedelta(days=10)
    billing_notices.update_policy(
        NoticePolicy(version=2, suspend_automatically=True), actor, "Prueba"
    )
    billing_notices.save_contact(
        business, "billing@example.test", "", "", "es_AR", actor, "Verificado", "contact"
    )
    billing_notices.add_rule(
        business,
        ExceptionRule(T0, charge_id=charge["id"], extended_due_at=now),
        actor,
        "Prórroga",
        "extension",
    )
    with pytest.raises(ValueError):
        billing_notices.transition_hold(
            business,
            suspend=True,
            automatic=True,
            actor={},
            reason="Automática",
            operation_key="early",
            now=now,
        )
    billing.register_and_confirm_payment(
        business,
        charge["amount_cents"],
        now,
        "cash",
        actor=actor,
        idempotency_key="payment",
        at_time=now,
        allocations=[{"charge_id": charge["id"], "amount_cents": charge["amount_cents"]}],
    )
    with pytest.raises(ValueError):
        billing_notices.transition_hold(
            business,
            suspend=True,
            automatic=False,
            actor=actor,
            reason="Revisión",
            operation_key="late",
            now=now,
        )
    assert not billing_notices.portal_notices(other, now)["financial_suspension"]


def test_pg_payment_racing_automatic_hold(billing_pg):  # noqa: F811
    business, _, actor = billing_pg
    plan = _plan("pg-race-payment", actor)
    sub = subscriptions.create_subscription(
        business, plan["id"], actor, use_trial=False, at_time=T0, idempotency_key="sub"
    )
    charge = billing.issue_charges_for_current_period(sub["id"], actor, "charge", at_time=T0)[
        "period_charge"
    ]
    now = T0 + timedelta(days=10)
    billing_notices.update_policy(
        NoticePolicy(version=2, suspend_automatically=True, reactivate_automatically=True),
        actor,
        "Prueba",
    )
    barrier = Barrier(2)

    def payment():
        barrier.wait()
        billing.register_and_confirm_payment(
            business,
            charge["amount_cents"],
            now,
            "cash",
            actor=actor,
            at_time=now,
            idempotency_key="payment",
            allocations=[{"charge_id": charge["id"], "amount_cents": charge["amount_cents"]}],
        )

    def suspend():
        barrier.wait()
        try:
            billing_notices.transition_hold(
                business,
                suspend=True,
                automatic=True,
                actor={},
                reason="Política",
                operation_key="automatic",
                now=now,
            )
        except ValueError:
            pass

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(payment), pool.submit(suspend)]
        for future in futures:
            future.result()
    billing_notice_delivery._automatic_transition(business, now)
    assert not billing_notices.portal_notices(business, now)["financial_suspension"]
    assert billing.get_business_billing_summary(business, now)["outstanding_cents"] == 0
