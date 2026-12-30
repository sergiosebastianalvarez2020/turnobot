from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from services import billing, billing_notices
from services.billing_notice_policy import ExceptionRule, NoticePolicy, Obligation, evaluate
from tests.test_manual_billing import ACTOR, T0, _key, _paid_subscription
from tests.test_superadmin_management import db_connect, management  # noqa: F401

pytestmark = pytest.mark.no_pg


def decision(
    now,
    *,
    rules=(),
    policy=None,
    pending=False,
    complete=True,
    suspended=False,
    restricted=False,
    amount=100,
):
    return evaluate(
        (Obligation(1, datetime(2027, 1, 31, 15, tzinfo=UTC), amount),),
        rules,
        policy or NoticePolicy(),
        now,
        financial_data_complete=complete,
        pending_payment=pending,
        financial_suspension=suspended,
        administrative_restriction=restricted,
    )


def test_schedule_and_safe_defaults():
    now = datetime(2027, 2, 10, 15, tzinfo=UTC)
    result = decision(now)
    assert [n.offset for n in result.notices] == [-5, 0, 3, 7]
    assert result.notices[0].scheduled_at == datetime(2027, 1, 26, 12, tzinfo=UTC)
    assert not result.suspend
    assert not result.reactivate
    assert decision(now, complete=False).reason == "financial_data_unknown"
    _exception_input0 = datetime(2027, 1, 1)
    with pytest.raises(ValueError):
        decision(_exception_input0)
    with pytest.raises(ValueError):
        NoticePolicy(grace_days=-1)
    with pytest.raises(ValueError):
        NoticePolicy(offsets=(0, 0))
    with pytest.raises(ValueError):
        NoticePolicy(version=0)


def test_grace_protection_and_reactivation():
    due = datetime(2027, 1, 31, 15, tzinfo=UTC)
    policy = NoticePolicy(suspend_automatically=True, reactivate_automatically=True)
    limit = due + timedelta(days=7)
    assert not decision(limit - timedelta(seconds=1), policy=policy).suspend
    assert decision(limit, policy=policy).suspend
    assert not decision(limit, policy=policy, pending=True).suspend
    assert not decision(limit, policy=policy, restricted=True).suspend
    assert not decision(limit, policy=policy, suspended=True).suspend
    assert decision(limit, policy=policy, suspended=True, amount=0).reactivate
    assert not decision(limit, policy=policy, suspended=True, amount=0, pending=True).reactivate
    rule = ExceptionRule(due, suppress_notices=True)
    protected = decision(limit, policy=policy, rules=(rule,))
    assert not protected.suspend
    assert not protected.notices
    extension = ExceptionRule(due, charge_id=1, extended_due_at=limit)
    assert not decision(limit, policy=policy, rules=(extension,)).suspend
    expired = ExceptionRule(due, ends_at=limit, charge_id=1)
    assert decision(limit, policy=policy, rules=(expired,)).suspend


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_notice_planning_rules_and_concurrency(management):  # noqa: F811
    business, other = management
    _, sub = _paid_subscription(business, "notice-plan")
    issued = billing.issue_charges_for_current_period(sub["id"], ACTOR, _key(), at_time=T0)
    charge = issued["period_charge"]["id"]
    now = T0 + timedelta(days=10)
    assert billing_notices.simulate(business, now).notices
    assert billing_notices.simulate_suspension(business, now).suspend
    assert not billing_notices.portal_notices(business, now)["financial_suspension"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(
            pool.map(lambda _: billing_notices.plan_panel_notices(business, now), range(4))
        )
    assert sum(counts) > 0
    assert counts.count(0) == 3
    rule = ExceptionRule(T0, charge_id=charge, extended_due_at=now + timedelta(days=2))
    key = _key()
    rule_id = billing_notices.add_rule(business, rule, ACTOR, "Prórroga aprobada", key)
    assert billing_notices.add_rule(business, rule, ACTOR, "Prórroga aprobada", key) == rule_id
    with pytest.raises(ValueError):
        billing_notices.add_rule(business, rule, ACTOR, "Otro motivo", key)
    _exception_input0 = _key()
    with pytest.raises(ValueError):
        billing_notices.add_rule(other, rule, ACTOR, "Cargo ajeno", _exception_input0)
    billing_notices.update_policy(NoticePolicy(version=2), ACTOR, "Revisión")
    _exception_input0 = NoticePolicy(version=2)
    with pytest.raises(ValueError):
        billing_notices.update_policy(_exception_input0, ACTOR, "Revisión")


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_holds_revalidate_and_replay(management):  # noqa: F811
    business, _ = management
    _, sub = _paid_subscription(business, "hold-plan")
    billing.issue_charges_for_current_period(sub["id"], ACTOR, _key(), at_time=T0)
    now = T0 + timedelta(days=10)
    _exception_input0 = _key()
    with pytest.raises(ValueError):
        billing_notices.transition_hold(
            business,
            suspend=True,
            automatic=True,
            actor={},
            reason="Automática",
            operation_key=_exception_input0,
            now=now,
        )
    key = _key()
    event = billing_notices.transition_hold(
        business,
        suspend=True,
        automatic=False,
        actor=ACTOR,
        reason="Revisión manual",
        operation_key=key,
        now=now,
    )
    assert (
        billing_notices.transition_hold(
            business,
            suspend=True,
            automatic=False,
            actor=ACTOR,
            reason="Revisión manual",
            operation_key=key,
            now=now,
        )
        == event
    )
    with pytest.raises(ValueError):
        billing_notices.transition_hold(
            business,
            suspend=False,
            automatic=False,
            actor=ACTOR,
            reason="Cambio",
            operation_key=key,
            now=now,
        )
    billing_notices.transition_hold(
        business,
        suspend=False,
        automatic=False,
        actor=ACTOR,
        reason="Reactivación",
        operation_key=_key(),
        now=now,
    )


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_contact_and_delivery_without_external_sends(management, monkeypatch):  # noqa: F811
    from services import billing_notice_delivery as delivery

    business, _ = management
    _, sub = _paid_subscription(business, "delivery-plan")
    billing.issue_charges_for_current_period(sub["id"], ACTOR, _key(), at_time=T0)
    key = _key()
    billing_notices.save_contact(
        business, "billing@example.test", "", "", "es_AR", ACTOR, "Verificado", key
    )
    _exception_input0 = _key()
    with pytest.raises(ValueError):
        billing_notices.save_contact(
            business, "bad", "", "", "es_AR", ACTOR, "Verificado", _exception_input0
        )
    now = T0 + timedelta(days=3, hours=3)
    assert delivery.plan_deliveries(business, now) > 0
    assert delivery.plan_deliveries(business, now) == 0
    sent = []
    monkeypatch.setattr(
        "services.notifications._send_email", lambda *a, **kw: (sent.append(a) or True, None)
    )
    monkeypatch.setattr(delivery, "_current_notice", lambda *a: None)
    monkeypatch.setattr(
        "services.whatsapp.crypto.decrypt_secret", lambda _: '{"notice_id":"synthetic"}'
    )
    assert delivery.dispatch(
        {
            "business_id": business,
            "channel": "email",
            "destination": "billing@example.test",
            "payload_encrypted": "test",
        }
    ) == (True, None)
    assert not sent


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_pending_payment_and_invalid_rules_protect_business(management):  # noqa: F811
    business, _ = management
    now = T0 + timedelta(days=20)
    charge = billing.create_manual_charge(
        business, 1000, T0, "Cargo de prueba", ACTOR, idempotency_key="charge", at_time=T0
    )
    charge_id = charge["charge_id"]
    billing.register_payment(
        business,
        1000,
        now,
        "cash",
        actor=ACTOR,
        idempotency_key="pending",
        at_time=now,
        allocations=[{"charge_id": charge_id, "amount_cents": 1000}],
    )
    billing_notices.update_policy(
        NoticePolicy(version=2, suspend_automatically=True), ACTOR, "Prueba"
    )
    assert billing_notices.simulate(business, now).reason == "payment_pending"
    with pytest.raises(ValueError):
        billing_notices.transition_hold(
            business,
            suspend=True,
            automatic=False,
            actor=ACTOR,
            reason="Revisión",
            operation_key="hold",
            now=now,
        )
    invalid_rules = (
        ExceptionRule(T0, ends_at=T0),
        ExceptionRule(T0, extended_due_at=now),
        ExceptionRule(T0, charge_id=charge_id, extended_due_at=T0 - timedelta(days=1)),
    )
    for index, rule in enumerate(invalid_rules):
        with pytest.raises(ValueError):
            billing_notices.add_rule(business, rule, ACTOR, "Prueba", f"invalid-{index}")
    _exception_input0 = NoticePolicy(version=3)
    with pytest.raises(ValueError):
        billing_notices.update_policy(_exception_input0, {}, "")


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_financial_panel_labels_and_manual_hold(management):  # noqa: F811
    business, _ = management
    billing.create_manual_charge(
        business, 1000, T0, "Cargo", ACTOR, idempotency_key="charge", at_time=T0
    )

    def label(now):
        return next(
            row["financial_label"]
            for row in billing_notices.panel_data(now)["rows"]
            if row["id"] == business
        )

    assert label(T0 - timedelta(days=1)) == "Por vencer"
    assert label(T0 + timedelta(days=1)) == "En gracia"
    assert label(T0 + timedelta(days=10)) == "Moroso"
    billing_notices.transition_hold(
        business,
        suspend=True,
        automatic=False,
        actor=ACTOR,
        reason="Revisión",
        operation_key="hold",
        now=T0 + timedelta(days=10),
    )
    assert label(T0 + timedelta(days=10)) == "Suspendido"
