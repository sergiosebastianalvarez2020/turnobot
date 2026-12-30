"""Pruebas SQLite para A-15.7 (cobros manuales, pagos y constancias)."""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from database import database as db
from services import billing
from services import commercial_plans as plans_svc
from services import subscriptions as subs
from tests.test_superadmin_management import EMAIL, PASSWORD, db_connect, management  # noqa: F401

pytestmark = pytest.mark.no_pg

ACTOR = {"id": 1, "email": EMAIL, "ip": "127.0.0.1"}
T0 = dt.datetime(2027, 1, 31, 10, 0, tzinfo=dt.UTC)
T1 = dt.datetime(2027, 2, 5, 10, 0, tzinfo=dt.UTC)
T2 = dt.datetime(2027, 2, 10, 10, 0, tzinfo=dt.UTC)
T3 = dt.datetime(2027, 3, 1, 10, 0, tzinfo=dt.UTC)
T4 = dt.datetime(2027, 3, 5, 10, 0, tzinfo=dt.UTC)
WINDOW_START = "2027-01-01T00:00:00+00:00"
WINDOW_END = "2027-12-31T23:59:59+00:00"


def _key(prefix: str = "k") -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_financial_commands_recheck_tenant_inside_transaction(management, monkeypatch):  # noqa: F811
    business, other = management
    _, sub = _paid_subscription(business, "tenant-recheck")
    charge = billing.create_manual_charge(
        business, 1000, T3, "Cargo de prueba", ACTOR, None, _key(), T1
    )
    payment = billing.register_payment(
        business, 100, T1, "cash", actor=ACTOR, idempotency_key=_key(), at_time=T1
    )
    # Simula una resolución de pertenencia obsoleta antes de adquirir el bloqueo.
    monkeypatch.setattr(billing, "_subscription_business_id", lambda _: other)
    monkeypatch.setattr(billing, "_payment_business_id", lambda _: other)
    monkeypatch.setattr(billing, "_charge_business_id", lambda _: other)
    sid, cid, pid = sub["id"], charge["charge_id"], payment["payment_id"]
    commands = (
        (billing.issue_charges_for_subscription_event, (sid, 1, ACTOR, _key(), T1)),
        (billing.issue_charges_for_current_period, (sid, ACTOR, _key(), T1)),
        (billing.waive_setup_fee, (sid, "Motivo válido", ACTOR, _key(), T1)),
        (billing.confirm_payment, (pid, ACTOR, _key(), T1)),
        (billing.reject_payment, (pid, "Motivo válido", ACTOR, _key(), T1)),
        (billing.void_payment, (pid, "Motivo válido", ACTOR, _key(), T1)),
        (billing.apply_payment_credit, (pid, cid, 1, ACTOR, _key(), T1)),
        (billing.extend_charge_due_date, (cid, T4, "Motivo válido", ACTOR, _key(), T1)),
        (billing.void_charge, (cid, "Motivo válido", ACTOR, _key(), T1)),
        (billing.write_off_charge, (cid, 1, "Motivo válido", ACTOR, _key(), T1)),
    )
    for command, args in commands:
        with pytest.raises(billing.BillingNotFoundError):
            command(*args)
    assert billing.get_charge_detail(cid)["outstanding_cents"] == 1000
    assert billing.get_payment_detail(pid)["status"] == "pending"


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_future_payment_dates_and_missing_resources(management):  # noqa: F811
    business, _ = management
    for register in (billing.register_payment, billing.register_and_confirm_payment):
        key = _key()
        with pytest.raises(billing.BillingValidationError, match="fecha del pago"):
            register(business, 100, T2, "cash", actor=ACTOR, idempotency_key=key, at_time=T1)
    missing_key = _key("missing")
    with pytest.raises(billing.BillingNotFoundError):
        billing.issue_charges_for_current_period(-1, ACTOR, missing_key, T1)
    with pytest.raises(billing.BillingNotFoundError):
        billing.confirm_payment(-1, ACTOR, "missing-payment", T1)
    with pytest.raises(billing.BillingNotFoundError):
        billing.void_charge(-1, "Motivo válido", ACTOR, "missing-charge", T1)


def _plan(
    code: str,
    *,
    period: str = "monthly",
    price: str = "10000.00",
    setup: str = "2000.00",
    trial: str = "14",
):
    return plans_svc.create_plan(
        {
            "code": code,
            "name": f"Plan {code}",
            "status": "active",
            "available_for_new": "1",
            "billing_period": period,
            "price_ars": price,
            "setup_fee_ars": setup,
            "trial_days": trial,
            "service_mode": "self_service",
        },
        ACTOR,
    )


def _paid_subscription(business_id: int, code: str, **plan_kwargs):
    plan = _plan(code, **plan_kwargs)
    sub = subs.create_subscription(
        business_id, plan["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key=_key("sub")
    )
    return plan, sub


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_settings_validation_idempotency_and_schema_fk(management):  # noqa: F811
    active, pending = management
    defaults = billing.get_billing_settings()
    assert defaults["initial_setup_policy"] == "direct_only"
    assert defaults["duplicate_window_days"] == 3

    key = _key("cfg")
    updated = billing.update_billing_settings(
        "direct_and_trial", 5, ACTOR, idempotency_key=key, at_time=T1
    )
    assert updated["settings"]["initial_setup_policy"] == "direct_and_trial"
    assert updated["settings"]["duplicate_window_days"] == 5
    assert updated["idempotent_replay"] is False

    replay = billing.update_billing_settings(
        "direct_and_trial", 5, ACTOR, idempotency_key=key, at_time=T1
    )
    assert replay["idempotent_replay"] is True
    assert replay["operation_id"] == updated["operation_id"]

    with pytest.raises(billing.BillingIdempotencyConflictError):
        billing.update_billing_settings("waived", 5, ACTOR, idempotency_key=key, at_time=T1)
    with pytest.raises(billing.BillingValidationError):
        billing.update_billing_settings("bogus", 5, ACTOR)
    with pytest.raises(billing.BillingValidationError):
        billing.update_billing_settings("waived", 31, ACTOR)
    with pytest.raises(billing.BillingValidationError):
        billing.update_billing_settings("waived", True, ACTOR)

    # Composite FK rejects cross-business links even bypassing the service.
    _p1, sub = _paid_subscription(active, "fk-plan")
    result = billing.issue_charges_for_current_period(sub["id"], ACTOR, _key("issue"), at_time=T0)
    charge_id = result["period_charge"]["id"]
    conn = db.get_connection()
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        # Setting business_id of an event/charge to another business must fail.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO billing_events(business_id, charge_id, event_type, idempotency_key, occurred_at) "
                "VALUES (?, ?, 'charge_issued', 'x-cross', ?)",
                (pending, charge_id, "2027-01-01T00:00:00+00:00"),
            )
        conn.rollback()
    finally:
        conn.close()


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_issue_period_and_setup_direct_paid_frozen_policy(management):  # noqa: F811
    active, _pending = management
    plan, sub = _paid_subscription(active, "direct-paid", price="12345.67", setup="2500.50")
    eligibility = billing.get_charge_eligibility(sub["id"], at_time=T0)
    assert eligibility["eligible_periods"][0]["state"] == "eligible"
    assert eligibility["setup_decision"]["status"] == "pending"
    assert eligibility["setup_decision"]["amount_cents"] == 250050

    issue_key = _key("issue")
    result = billing.issue_charges_for_current_period(sub["id"], ACTOR, issue_key, at_time=T0)
    assert result["period_charge"]["amount_cents"] == 1234567
    assert result["period_charge"]["due_at"] == "2027-01-31T10:00:00+00:00"
    assert result["period_charge"]["plan_code_snapshot"] == "direct-paid"
    assert result["setup_charge"]["amount_cents"] == 250050
    assert result["setup_charge"]["service_started_at"] == "2027-01-31T10:00:00+00:00"
    assert result["setup_charge"]["period_start"] is None
    assert result["setup_charge"]["due_at"] == "2027-01-31T10:00:00+00:00"
    assert result["setup_decision"]["outcome"] == "charged"
    assert result["setup_decision"]["policy_value"] == "direct_only"

    # Same key exact replay returns original result; different key conflicts.
    assert result["idempotent_replay"] is False
    again = billing.issue_charges_for_current_period(sub["id"], ACTOR, issue_key, at_time=T0)
    assert again["idempotent_replay"] is True
    assert again["created_charge_ids"] == result["created_charge_ids"]
    with pytest.raises(billing.BillingIdempotencyConflictError):
        billing.issue_charges_for_current_period(sub["id"], ACTOR, issue_key, at_time=T1)
    _exception_input0 = _key("again")
    with pytest.raises(billing.BillingConflictError):
        billing.issue_charges_for_current_period(sub["id"], ACTOR, _exception_input0, at_time=T0)

    # Changing policy and plan price does not alter frozen decisions or charges.
    billing.update_billing_settings("waived", 3, ACTOR, at_time=T1)
    eligibility2 = billing.get_charge_eligibility(sub["id"], at_time=T1)
    assert eligibility2["setup_decision"]["status"] == "decided"
    charges = billing.list_charges({"business_id": active})
    assert len(charges) == 2
    assert sorted(c["amount_cents"] for c in charges) == [250050, 1234567]


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_setup_policies_trial_conversion_waived_and_manual(management):  # noqa: F811
    active, _pending = management
    # direct_only: trial conversion waives setup.
    plan_t = _plan("trial-direct", price="9000.00", setup="1500.00")
    trial = subs.create_subscription(
        active, plan_t["id"], ACTOR, at_time=T0, idempotency_key=_key()
    )
    assert trial["commercial_status"] == "trialing"
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.issue_charges_for_current_period(trial["id"], ACTOR, _exception_input0, at_time=T0)
    converted = subs.renew_subscription(trial["id"], ACTOR, at_time=T2, idempotency_key=_key())
    assert converted["commercial_status"] == "active"
    issued = billing.issue_charges_for_current_period(trial["id"], ACTOR, _key(), at_time=T2)
    assert issued["period_charge"]["amount_cents"] == 900000
    assert issued["setup_charge"] is None
    assert issued["setup_decision"]["outcome"] == "waived"
    assert issued["setup_decision"]["waived_reason"] == "trial_not_included"

    # direct_and_trial: trial conversion charges setup once.
    pending_biz = management[1]
    billing.update_billing_settings("direct_and_trial", 3, ACTOR, at_time=T0)
    plan_t2 = _plan("trial-and-direct", price="8000.00", setup="1200.00")
    trial2 = subs.create_subscription(
        pending_biz, plan_t2["id"], ACTOR, at_time=T0, idempotency_key=_key()
    )
    subs.renew_subscription(trial2["id"], ACTOR, at_time=T2, idempotency_key=_key())
    issued2 = billing.issue_charges_for_current_period(trial2["id"], ACTOR, _key(), at_time=T2)
    assert issued2["period_charge"]["amount_cents"] == 800000
    assert issued2["setup_charge"]["amount_cents"] == 120000
    assert issued2["setup_decision"]["outcome"] == "charged"

    # waived policy: all subscriptions get waived decision, no setup charge.
    billing.update_billing_settings("waived", 3, ACTOR, at_time=T0)
    plan_w = _plan("waived-plan", price="7000.00", setup="1000.00")
    # Reuse active after canceling its current? Another business is not available; use fresh sqlite? Use active after cancel.
    subs.cancel_subscription(
        trial["id"], ACTOR, reason="Cierre", at_time=T2, idempotency_key=_key()
    )
    waived_sub = subs.create_subscription(
        active, plan_w["id"], ACTOR, use_trial=False, at_time=T2, idempotency_key=_key()
    )
    issued_w = billing.issue_charges_for_current_period(waived_sub["id"], ACTOR, _key(), at_time=T2)
    assert issued_w["setup_charge"] is None
    assert issued_w["setup_decision"]["outcome"] == "waived"
    assert issued_w["setup_decision"]["waived_reason"] == "policy_waived"

    # contract_zero under direct_only: waived reason contract_zero.
    billing.update_billing_settings("direct_only", 3, ACTOR, at_time=T0)
    subs.cancel_subscription(
        waived_sub["id"], ACTOR, reason="Cierre", at_time=T2, idempotency_key=_key()
    )
    plan_zero = _plan("zero-setup", price="5000.00", setup="0.00")
    zero_sub = subs.create_subscription(
        active, plan_zero["id"], ACTOR, use_trial=False, at_time=T2, idempotency_key=_key()
    )
    issued_zero = billing.issue_charges_for_current_period(
        zero_sub["id"], ACTOR, _key(), at_time=T2
    )
    assert issued_zero["setup_charge"] is None
    assert issued_zero["setup_decision"]["waived_reason"] == "contract_zero"

    # Manual waive before any decision.
    subs.cancel_subscription(
        zero_sub["id"], ACTOR, reason="Cierre", at_time=T2, idempotency_key=_key()
    )
    plan_m = _plan("manual-waive", price="5000.00", setup="900.00")
    manual_sub = subs.create_subscription(
        active, plan_m["id"], ACTOR, use_trial=False, at_time=T2, idempotency_key=_key()
    )
    waived = billing.waive_setup_fee(manual_sub["id"], "Acuerdo comercial", ACTOR, _key(), T2)
    assert waived["setup_decision"]["waived_reason"] == "manual_waiver"
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.waive_setup_fee(manual_sub["id"], "Otra vez", ACTOR, _exception_input0, T2)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_payments_two_step_partial_credit_void_and_duplicates(management):  # noqa: F811
    active, pending = management
    _plan_a, sub = _paid_subscription(active, "pay-plan", price="10000.00", setup="0.00")
    issued = billing.issue_charges_for_current_period(sub["id"], ACTOR, _key(), at_time=T0)
    charge_id = issued["period_charge"]["id"]

    # Pending does not affect balance.
    reg = billing.register_payment(
        active,
        600000,
        T1,
        "bank_transfer",
        "TRF-001",
        "Primer pago",
        [{"charge_id": charge_id, "amount_cents": 600000}],
        ACTOR,
        _key("reg"),
        T1,
    )
    assert reg["payment"]["status"] == "pending"
    assert reg["payment"]["confirmation_mode"] == "two_step"
    assert billing.get_business_billing_summary(active, as_of=T1)["outstanding_cents"] == 1000000

    conf = billing.confirm_payment(reg["payment_id"], ACTOR, _key("conf"), T1)
    assert conf["payment"]["status"] == "confirmed"
    assert conf["payment"]["receipt"]["state"] == "valid"
    assert conf["charges"][0]["status"] == "partial"
    summary = billing.get_business_billing_summary(active, as_of=T1)
    assert summary["money_received_cents"] == 600000
    assert summary["applied_to_charges_cents"] == 600000
    assert summary["outstanding_cents"] == 400000
    assert summary["credit_cents"] == 0
    # Mapping: same amount/date in another business does not leak candidates.
    _exception_input0 = _key()
    with pytest.raises(billing.BillingDuplicateSuspectedError) as exc:
        billing.register_and_confirm_payment(
            active,
            600000,
            T1,
            "bank_transfer",
            "trf_001",
            actor=ACTOR,
            idempotency_key=_exception_input0,
            at_time=T1,
        )
    assert exc.value.details["duplicate_window_days"] == 3
    assert all(c["id"] == reg["payment_id"] for c in exc.value.candidates)

    # Different business has no candidate.
    other = billing.register_and_confirm_payment(
        pending, 600000, T1, "cash", "", actor=ACTOR, idempotency_key=_key(), at_time=T1
    )
    assert other["payment"]["status"] == "confirmed"
    assert other["payment"]["business_id"] == pending

    # Duplicate acknowledgement creates one-step payment, events/audits/credit.
    key_ack = _key("one")
    ack = billing.register_and_confirm_payment(
        active,
        500000,
        T1,
        "bank_transfer",
        " TRF_001 ",
        "Duplicado legitimo",
        [{"charge_id": charge_id, "amount_cents": 300000}],
        ACTOR,
        key_ack,
        T1,
        True,
        "Pago distinto confirmado por banco",
    )
    assert ack["payment"]["status"] == "confirmed"
    assert ack["payment"]["confirmation_mode"] == "one_step"
    assert ack["payment"]["duplicate_acknowledged"] is True
    assert ack["payment"]["credit_cents"] == 200000
    assert ack["charges"][0]["status"] == "partial"
    assert ack["charges"][0]["outstanding_cents"] == 100000
    s2 = billing.get_business_billing_summary(active, as_of=T1)
    assert s2["money_received_cents"] == 1100000
    assert s2["applied_to_charges_cents"] == 900000
    assert s2["credit_cents"] == 200000
    assert s2["outstanding_cents"] == 100000
    assert s2["money_received_cents"] == s2["applied_to_charges_cents"] + s2["credit_cents"]

    # Idempotent replay does not duplicate events or receipt.
    replay = billing.register_and_confirm_payment(
        active,
        500000,
        T1,
        "bank_transfer",
        " TRF_001 ",
        "Duplicado legitimo",
        [{"charge_id": charge_id, "amount_cents": 300000}],
        ACTOR,
        key_ack,
        T1,
        True,
        "Pago distinto confirmado por banco",
    )
    assert replay["idempotent_replay"] is True
    assert replay["payment"]["id"] == ack["payment"]["id"]
    with pytest.raises(billing.BillingIdempotencyConflictError):
        billing.register_and_confirm_payment(
            active,
            500000,
            T1,
            "bank_transfer",
            "TRF_001",
            "Otro",
            [],
            ACTOR,
            key_ack,
            T1,
            True,
            "Pago distinto confirmado por banco",
        )

    # Receipt state becomes voided after voiding payment; allocations stop counting.
    receipt_before = billing.get_payment_receipt(reg["payment_id"])
    assert receipt_before["state"] == "valid"
    voided = billing.void_payment(
        reg["payment_id"], "Transferencia devuelta", ACTOR, _key("void"), T1
    )
    assert voided["payment"]["status"] == "voided"
    assert billing.get_payment_receipt(reg["payment_id"])["state"] == "voided"
    assert billing.get_payment_receipt(reg["payment_id"])["state_label"] == "ANULADA"
    s3 = billing.get_business_billing_summary(active, as_of=T1)
    assert s3["money_received_cents"] == 500000
    assert s3["applied_to_charges_cents"] == 300000
    assert s3["credit_cents"] == 200000
    assert s3["outstanding_cents"] == 700000
    assert s3["voided_payments_cents"] == 600000

    # Two-step cannot confirm an already pending via one-step, and reject/void guards.
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.confirm_payment(reg["payment_id"], ACTOR, _exception_input0, T1)
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.reject_payment(reg["payment_id"], "Motivo", ACTOR, _exception_input0, T1)
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.void_payment(reg["payment_id"], "Motivo", ACTOR, _exception_input0, T1)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_reject_pending_and_confirm_rechecks_duplicate(management):  # noqa: F811
    active, _pending = management
    _plan_a, sub = _paid_subscription(active, "dup-plan", price="10000.00", setup="0.00")
    billing.issue_charges_for_current_period(sub["id"], ACTOR, _key(), at_time=T0)

    second = billing.register_payment(active, 300000, T1, "cash", "", "", [], ACTOR, _key(), T1)
    # A payment registered later as confirmed becomes a new candidate for the
    # pending payment; confirmation must detect it and fail without a new ack.
    first = billing.register_and_confirm_payment(
        active,
        300000,
        T1,
        "cash",
        "",
        actor=ACTOR,
        idempotency_key=_key(),
        at_time=T1,
        duplicate_acknowledged=True,
        duplicate_ack_reason="Dos cobros en efectivo distintos",
    )
    assert first["payment"]["status"] == "confirmed"
    _exception_input0 = _key()
    with pytest.raises(billing.BillingDuplicateSuspectedError):
        billing.confirm_payment(second["payment_id"], ACTOR, _exception_input0, T1)
    # Still pending, no receipt.
    assert billing.get_payment_detail(second["payment_id"])["status"] == "pending"
    assert billing.get_payment_receipt(second["payment_id"]) is None
    # Acknowledge and confirm.
    confirmed = billing.confirm_payment(
        second["payment_id"],
        ACTOR,
        _key(),
        T1,
        duplicate_acknowledged=True,
        duplicate_ack_reason="Dos cobros en efectivo",
    )
    assert confirmed["payment"]["status"] == "confirmed"
    assert confirmed["payment"]["duplicate_acknowledged"] is True

    third = billing.register_payment(
        active,
        300000,
        T1,
        "cash",
        "",
        "",
        [],
        ACTOR,
        _key(),
        T1,
        duplicate_acknowledged=True,
        duplicate_ack_reason="Tercer cobro en efectivo a revisar",
    )
    rejected = billing.reject_payment(third["payment_id"], "Se cargó dos veces", ACTOR, _key(), T1)
    assert rejected["payment"]["status"] == "rejected"
    assert billing.get_payment_receipt(third["payment_id"]) is None
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.confirm_payment(third["payment_id"], ACTOR, _exception_input0, T1)
    # Duplicate acknowledgement requires a reason of 3..300 characters.
    fourth = billing.register_payment(
        active,
        300000,
        T1,
        "cash",
        "",
        "",
        [],
        ACTOR,
        _key(),
        T1,
        duplicate_acknowledged=True,
        duplicate_ack_reason="Cuarto cobro en efectivo a revisar",
    )
    _exception_input0 = _key()
    with pytest.raises(billing.BillingValidationError):
        billing.register_and_confirm_payment(
            active,
            300000,
            T1,
            "cash",
            "",
            actor=ACTOR,
            idempotency_key=_exception_input0,
            at_time=T1,
            duplicate_acknowledged=True,
            duplicate_ack_reason="",
        )
    _exception_input0 = _key()
    with pytest.raises(billing.BillingValidationError):
        billing.confirm_payment(
            fourth["payment_id"],
            ACTOR,
            _exception_input0,
            T1,
            duplicate_acknowledged=True,
            duplicate_ack_reason="",
        )


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_credit_application_and_limited_allocations(management):  # noqa: F811
    active, _pending = management
    _plan_a, sub = _paid_subscription(active, "credit-plan", price="10000.00", setup="0.00")
    charge_id = billing.issue_charges_for_current_period(sub["id"], ACTOR, _key(), at_time=T0)[
        "period_charge"
    ]["id"]
    pay = billing.register_and_confirm_payment(
        active, 1500000, T1, "cash", "", actor=ACTOR, idempotency_key=_key(), at_time=T1
    )
    summary = billing.get_business_billing_summary(active, as_of=T1)
    assert summary["outstanding_cents"] == 1000000
    assert summary["credit_cents"] == 1500000

    applied = billing.apply_payment_credit(pay["payment_id"], charge_id, 1000000, ACTOR, _key(), T1)
    assert applied["credit_remaining_cents"] == 500000
    assert applied["charge"]["status"] == "paid"
    summary2 = billing.get_business_billing_summary(active, as_of=T1)
    assert summary2["outstanding_cents"] == 0
    assert summary2["credit_cents"] == 500000
    assert summary2["applied_to_charges_cents"] == 1000000

    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.apply_payment_credit(pay["payment_id"], charge_id, 1, ACTOR, _exception_input0, T1)
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.register_payment(
            active,
            1000,
            T1,
            "cash",
            "",
            "",
            [{"charge_id": charge_id, "amount_cents": 1000}],
            ACTOR,
            _exception_input0,
            T1,
        )
    _exception_input0 = _key()
    with pytest.raises(billing.BillingValidationError):
        billing.register_payment(
            active,
            1000,
            T1,
            "cash",
            "",
            "",
            [
                {"charge_id": charge_id, "amount_cents": 500},
                {"charge_id": charge_id, "amount_cents": 500},
            ],
            ACTOR,
            _exception_input0,
            T1,
        )

    # Manual exception, due extension, write-off and void rules.
    manual = billing.create_manual_charge(
        active, 2599, T3, "Recargo acordado", ACTOR, None, _key(), T1
    )
    manual_id = manual["charge_id"]
    assert manual["charge"]["charge_type"] == "manual_exception"
    assert manual["charge"]["due_at"] == "2027-03-01T10:00:00+00:00"
    extended = billing.extend_charge_due_date(
        manual_id, "2027-03-15T10:00:00+00:00", "Acuerdo de pago", ACTOR, _key(), T1
    )
    assert extended["new_due_at"] == "2027-03-15T10:00:00+00:00"
    written = billing.write_off_charge(manual_id, 1000, "Bonificacion parcial", ACTOR, _key(), T1)
    assert written["charge"]["status"] == "partial"
    assert written["charge"]["outstanding_cents"] == 1599
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.void_charge(manual_id, "No se puede", ACTOR, _exception_input0, T1)
    written2 = billing.write_off_charge(manual_id, 1599, "Bonificacion total", ACTOR, _key(), T1)
    assert written2["charge"]["status"] == "written_off"
    assert written2["charge"]["outstanding_cents"] == 0
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.write_off_charge(manual_id, 1, "Excede", ACTOR, _exception_input0, T1)

    # Charge without payments/adjustments can be voided; then it cannot receive allocations.
    manual2 = billing.create_manual_charge(active, 500, T3, "Cargo errado", ACTOR, None, _key(), T1)
    voided = billing.void_charge(manual2["charge_id"], "Error de carga", ACTOR, _key(), T1)
    assert voided["charge"]["status"] == "void"
    assert voided["charge"]["outstanding_cents"] == 0
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.void_charge(manual2["charge_id"], "Otra vez", ACTOR, _exception_input0, T1)
    _exception_input0 = _key()
    with pytest.raises(billing.BillingConflictError):
        billing.write_off_charge(manual2["charge_id"], 1, "No aplica", ACTOR, _exception_input0, T1)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_summary_current_historical_and_replay_after_state_change(management):  # noqa: F811
    active, _pending = management
    _plan_a, sub = _paid_subscription(active, "hist-plan", price="10000.00", setup="0.00")
    issued = billing.issue_charges_for_current_period(sub["id"], ACTOR, _key(), at_time=T0)
    charge_id = issued["period_charge"]["id"]
    pay_key = _key("confirm")
    reg = billing.register_and_confirm_payment(
        active,
        1000000,
        T1,
        "cash",
        "",
        allocations=[{"charge_id": charge_id, "amount_cents": 1000000}],
        actor=ACTOR,
        idempotency_key=pay_key,
        at_time=T1,
    )
    # Payment is confirmed at T1; voided later at T2.
    void = billing.void_payment(reg["payment_id"], "Anulacion posterior", ACTOR, _key(), T2)
    assert void["payment"]["status"] == "voided"

    # Replay returns original confirmation even though payment is now voided.
    replay = billing.register_and_confirm_payment(
        active,
        1000000,
        T1,
        "cash",
        "",
        allocations=[{"charge_id": charge_id, "amount_cents": 1000000}],
        actor=ACTOR,
        idempotency_key=pay_key,
        at_time=T1,
    )
    assert replay["idempotent_replay"] is True
    assert replay["payment"]["id"] == reg["payment_id"]

    current = billing.get_business_billing_summary(active, as_of=T1)
    assert current["money_received_cents"] == 0
    assert current["outstanding_cents"] == 1000000
    assert current["overdue_cents"] == 1000000  # due 2027-01-31 < T1
    assert current["not_due_cents"] == 0

    # Historical at T0 + just after payment before void: payment confirmed at T1, void at T2.
    at_payment = billing.get_business_billing_summary(active, as_of=T1, basis="historical")
    assert at_payment["money_received_cents"] == 1000000
    assert at_payment["applied_to_charges_cents"] == 1000000
    assert at_payment["outstanding_cents"] == 0
    assert at_payment["credit_cents"] == 0
    assert at_payment["overdue_cents"] == 0

    before_payment = billing.get_business_billing_summary(active, as_of=T0, basis="historical")
    assert before_payment["money_received_cents"] == 0
    assert before_payment["outstanding_cents"] == 1000000
    assert before_payment["overdue_cents"] == 0  # due == as_of is not overdue

    after_void = billing.get_business_billing_summary(active, as_of=T2, basis="historical")
    assert after_void["money_received_cents"] == 0
    assert after_void["outstanding_cents"] == 1000000
    assert after_void["voided_payments_cents"] == 1000000
    assert after_void["overdue_cents"] == 1000000

    with pytest.raises(billing.BillingValidationError):
        billing.get_business_billing_summary(active, basis="historical")
    with pytest.raises(billing.BillingValidationError):
        billing.get_business_billing_summary(active, basis="bogus")

    contract = billing.get_collections_contract(active)
    assert contract["informative"] is True
    assert contract["authorizes_charges"] is False
    assert contract["billing_contract"] is not None
    assert contract["summary"]["business_id"] == active


def _operation_key(business_id: int, operation_type: str) -> str:
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT idempotency_key FROM billing_operations WHERE business_id = ? AND operation_type = ? ORDER BY id DESC LIMIT 1",
            (business_id, operation_type),
        ).fetchone()
        return str(row["idempotency_key"])
    finally:
        conn.close()


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_tenant_isolation_of_commands_and_filters(management):  # noqa: F811
    active, pending = management
    _pa, sub_a = _paid_subscription(active, "iso-a", price="5000.00", setup="0.00")
    _pb, sub_b = _paid_subscription(pending, "iso-b", price="7000.00", setup="0.00")
    ca = billing.issue_charges_for_current_period(sub_a["id"], ACTOR, _key(), at_time=T0)[
        "period_charge"
    ]["id"]
    cb = billing.issue_charges_for_current_period(sub_b["id"], ACTOR, _key(), at_time=T0)[
        "period_charge"
    ]["id"]

    # Pay of A cannot be allocated to charge of B.
    _exception_input0 = _key()
    with pytest.raises(billing.BillingNotFoundError):
        billing.register_payment(
            active,
            1000,
            T1,
            "cash",
            "",
            "",
            [{"charge_id": cb, "amount_cents": 1000}],
            ACTOR,
            _exception_input0,
            T1,
        )
    _exception_input0 = _key()
    with pytest.raises(billing.BillingNotFoundError):
        billing.register_payment(
            pending,
            1000,
            T1,
            "cash",
            "",
            "",
            [{"charge_id": ca, "amount_cents": 1000}],
            ACTOR,
            _exception_input0,
            T1,
        )
    # Operations on other business ids/resources reject.
    _exception_input0 = _key()
    with pytest.raises(billing.BillingNotFoundError):
        billing.issue_charges_for_subscription_event(999999, 1, ACTOR, _exception_input0, T1)
    pay_a = billing.register_and_confirm_payment(
        active, 1000, T1, "cash", "", actor=ACTOR, idempotency_key=_key(), at_time=T1
    )
    _exception_input0 = _key()
    with pytest.raises(billing.BillingNotFoundError):
        billing.apply_payment_credit(pay_a["payment_id"], cb, 100, ACTOR, _exception_input0, T1)
    assert [c["id"] for c in billing.list_charges({"business_id": pending})] == [cb]
    assert [c["id"] for c in billing.list_charges({"business_id": active})] == [ca]
    assert [p["business_id"] for p in billing.list_payments({"business_id": pending})] == []
    assert [p["id"] for p in billing.list_payments({"business_id": active})] == [
        pay_a["payment_id"]
    ]
    # Filters and due-date queries.
    assert len(billing.list_charges({"business_q": "Beta"})) == 1
    assert (
        len(
            billing.list_charges(
                {"status": "pending", "overdue": "yes", "due_to": "2027-02-01T00:00:00+00:00"},
                as_of=T2,
            )
        )
        == 2
    )
    assert billing.get_charge_detail(ca)["business_id"] == active
    assert billing.get_charge_detail(999999) is None
    assert billing.get_payment_detail(999999) is None
    assert billing.get_payment_receipt(999999) is None


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_amount_parsing_validation_and_cancel_eligibility(management):  # noqa: F811
    active, _pending = management
    assert billing.parse_ars_to_cents("0.01") == 1
    assert billing.parse_ars_to_cents("1250.5") == 125050
    assert billing.parse_ars_to_cents("999999999.99") == billing.MAX_AMOUNT_CENTS
    for bad in (
        "",
        "0",
        "0.00",
        "-1",
        "1,25",
        "1.234",
        "NaN",
        "Infinity",
        "1e3",
        "1٢",
        "1.٢",
        "１２",
        " 1 2",
        1.0,
        True,
    ):
        with pytest.raises(billing.BillingValidationError):
            billing.parse_ars_to_cents(bad)
    with pytest.raises(billing.BillingValidationError):
        billing.validate_amount_cents(billing.MAX_AMOUNT_CENTS + 1)
    with pytest.raises(billing.BillingValidationError):
        billing.validate_amount_cents(True)
    with pytest.raises(billing.BillingValidationError):
        billing.validate_amount_cents(1.0)

    plan = _plan("cancel-plan", price="6000.00", setup="0.00")
    sub = subs.create_subscription(
        active, plan["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key=_key()
    )
    canceled = subs.cancel_subscription(
        sub["id"], ACTOR, reason="Cierre", at_time=T1, idempotency_key=_key()
    )
    assert canceled["commercial_status"] == "canceled"
    # Event before cancel (created at T0, period starts T0) remains eligible.
    elig = billing.get_charge_eligibility(sub["id"], at_time=T1)
    assert elig["eligible_periods"][0]["event_id"] == sub["events"][0]["id"]
    issued = billing.issue_charges_for_subscription_event(
        sub["id"], sub["events"][0]["id"], ACTOR, _key(), T1
    )
    assert issued["period_charge"]["status"] == "pending"
    # A renewed event after cancel can't be eligible; no new event can be created anyway.
    assert billing.get_business_billing_summary(active, as_of=T2)["overdue_cents"] == 600000


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_concurrent_issue_and_confirm_only_one_wins(management):  # noqa: F811
    active, _pending = management
    _plan_a, sub = _paid_subscription(active, "conc-pay", price="10000.00", setup="0.00")

    def _issue(idx: int):
        try:
            result = billing.issue_charges_for_current_period(sub["id"], ACTOR, _key(f"i{idx}"), T0)
            return ("ok", result["period_charge"]["id"])
        except billing.BillingError as exc:
            return ("err", type(exc).__name__)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_issue, [1, 2]))
    ok = [r for r in results if r[0] == "ok"]
    assert len(ok) == 1
    charge_id = ok[0][1]
    assert len(billing.list_charges({"business_id": active, "charge_type": "period"})) == 1

    # Two pending payments each allocated full charge; only one can confirm.
    p1 = billing.register_payment(
        active,
        1000000,
        T1,
        "cash",
        "",
        "",
        [{"charge_id": charge_id, "amount_cents": 1000000}],
        ACTOR,
        _key("p1"),
        T1,
    )
    # Different amount avoids duplicate gate and can both be pending; only one confirms.
    p2 = billing.register_payment(
        active,
        999999,
        T1,
        "other",
        "",
        "",
        [{"charge_id": charge_id, "amount_cents": 999999}],
        ACTOR,
        _key("p2"),
        T2,
    )
    _exception_input0 = _key("p3")
    with pytest.raises(billing.BillingDuplicateSuspectedError):
        billing.register_payment(
            active,
            1000000,
            T1,
            "other",
            "",
            "",
            [{"charge_id": charge_id, "amount_cents": 1000000}],
            ACTOR,
            _exception_input0,
            T1,
        )

    def _confirm(pid: int):
        try:
            return ("ok", billing.confirm_payment(pid, ACTOR, _key("c"), T2)["payment"]["id"])
        except billing.BillingError as exc:
            return ("err", type(exc).__name__)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_confirm, [p1["payment_id"], p2["payment_id"]]))
    assert sum(1 for r in results if r[0] == "ok") == 1
    assert billing.get_business_billing_summary(active, as_of=T2)["outstanding_cents"] <= 1


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_argentina_datetime_and_safe_business_portal_contract(management):  # noqa: F811
    active, _pending = management
    assert billing.parse_local_datetime("2027-01-31T12:00", "Pago") == "2027-01-31T15:00:00+00:00"
    assert billing.format_datetime_argentina("2027-01-31T15:00:00+00:00") == "31/01/2027 12:00"
    assert billing.datetime_local_value("2027-01-31T15:00:00+00:00") == "2027-01-31T12:00"

    _plan_row, sub = _paid_subscription(active, "portal-contract", price="2500.00", setup="0.00")
    charge = billing.issue_charges_for_current_period(
        sub["id"], ACTOR, _key("portal-charge"), at_time=T0
    )["period_charge"]
    payment = billing.register_and_confirm_payment(
        active,
        charge["amount_cents"],
        T0,
        "mercado_pago_manual",
        "MP-REF-TEST",
        actor=ACTOR,
        idempotency_key=_key("portal-payment"),
        allocations=[{"charge_id": charge["id"], "amount_cents": charge["amount_cents"]}],
        at_time=T1,
    )
    contract = billing.get_business_portal_billing_contract(active, as_of=T1)
    assert contract["read_only"] is True
    assert contract["business_id"] == active
    assert contract["payments"][0]["method"] == "mercado_pago_manual"
    assert (
        contract["payments"][0]["receipt"]["snapshot"]["payment"]["method_label"]
        == "Mercado Pago (registro manual)"
    )
    assert payment["payment_id"] == contract["payments"][0]["id"]
    serialized = repr(contract)
    assert "registered_by_email" not in serialized
    assert "confirmed_by_email" not in serialized
    assert "issued_by_email" not in serialized
    assert "registered_by_platform_user_id" not in serialized
    assert "confirmed_by_platform_user_id" not in serialized


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_payment_and_charge_query_filters_cover_business_scope(management):  # noqa: F811
    active, pending = management
    _plan_row, sub = _paid_subscription(active, "query-filter-plan", price="10000.00", setup="0.00")
    charge = billing.issue_charges_for_current_period(
        sub["id"], ACTOR, _key("query-charge"), at_time=T0
    )["period_charge"]
    payment = billing.register_and_confirm_payment(
        active,
        1200000,
        T1,
        "cash",
        "QUERY-FILTER-1",
        actor=ACTOR,
        idempotency_key=_key("query-payment"),
        allocations=[(charge["id"], 600000)],
        at_time=T1,
        duplicate_acknowledged=True,
        duplicate_ack_reason="Referencia sintética para filtro",
    )

    charges = billing.list_charges(
        {
            "business_id": active,
            "subscription_id": sub["id"],
            "status": "partial",
            "charge_type": "period",
            "due_from": "2027-01-01T00:00:00+00:00",
            "due_to": "2027-12-31T23:59:59+00:00",
            "business_q": "A151 Alfa",
            "limit": 1,
            "overdue": "yes",
        },
        as_of=T1,
    )
    assert [item["id"] for item in charges] == [charge["id"]]
    assert billing.list_charges({"business_id": pending}) == []

    payments = billing.list_payments(
        {
            "business_id": active,
            "status": "confirmed",
            "method": "cash",
            "paid_from": "2027-02-01T00:00:00+00:00",
            "paid_to": "2027-02-10T23:59:59+00:00",
            "business_q": "A151 Alfa",
            "limit": 1,
            "has_credit": "yes",
            "duplicate_flagged": True,
        }
    )
    assert [item["id"] for item in payments] == [payment["payment_id"]]
    assert billing.list_payments({"business_id": pending}) == []


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_allocation_validation_and_settled_charge_state(management):  # noqa: F811
    active, _pending = management
    _plan_row, sub = _paid_subscription(active, "settled-state-plan", price="100.00", setup="0.00")
    charge = billing.issue_charges_for_current_period(
        sub["id"], ACTOR, _key("settled-charge"), at_time=T0
    )["period_charge"]

    assert billing._normalize_allocations(None) == []
    for invalid in ("not-a-list", b"not-a-list", {"charge_id": 1}, 1, [None]):
        with pytest.raises(billing.BillingValidationError):
            billing._normalize_allocations(invalid)
    with pytest.raises(billing.BillingValidationError, match="No se puede repetir"):
        billing._normalize_allocations(
            [{"charge_id": charge["id"], "amount_cents": 1}, (charge["id"], 1)]
        )
    with pytest.raises(billing.BillingValidationError, match="mas de"):
        billing._normalize_allocations([{"charge_id": 1, "amount_cents": 1}] * 201)

    payment = billing.register_and_confirm_payment(
        active,
        8000,
        T1,
        "cash",
        "SETTLED-1",
        actor=ACTOR,
        idempotency_key=_key("settled-payment"),
        allocations=[(charge["id"], 8000)],
        at_time=T1,
    )
    adjusted = billing.write_off_charge(
        charge["id"], 2000, "Diferencia acordada", ACTOR, _key("settled-writeoff"), T2
    )
    assert adjusted["charge"]["status"] == "settled"
    assert billing.get_payment_receipt(payment["payment_id"])["state"] == "valid"


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_financial_time_and_input_helpers_cover_invalid_boundaries(management):  # noqa: F811
    active, pending = management
    assert active > 0
    assert pending > 0
    assert billing.parse_local_datetime("2027-01-31T12:00:00-03:00") == "2027-01-31T15:00:00+00:00"
    with pytest.raises(billing.BillingValidationError):
        billing.parse_local_datetime("no-es-fecha")
    assert billing.format_datetime_argentina(None) == ""
    assert billing.datetime_local_value(None) == ""
    assert billing._format_utc(None) is None
    assert billing._format_utc(dt.datetime(2027, 1, 31, 15, 0)) == "2027-01-31T15:00:00+00:00"
    assert billing._parse_utc(None, "opcional", required=False) is None
    with pytest.raises(billing.BillingValidationError):
        billing._parse_utc(None, "requerido")
    with pytest.raises(billing.BillingValidationError):
        billing._parse_utc("no-es-utc", "fecha")

    assert billing.validate_amount_cents(0, allow_zero=True) == 0
    with pytest.raises(billing.BillingValidationError):
        billing.validate_amount_cents(0)
    with pytest.raises(billing.BillingValidationError):
        billing.validate_amount_cents(-1, allow_zero=True)
    with pytest.raises(billing.BillingValidationError):
        billing.validate_amount_cents(billing.MAX_AMOUNT_CENTS + 1)

    with pytest.raises(billing.BillingValidationError):
        billing._clean_text("", 10, "Motivo", required=True)
    with pytest.raises(billing.BillingValidationError):
        billing._clean_text("ab", 10, "Motivo", min_len=3)
    with pytest.raises(billing.BillingValidationError):
        billing._clean_text("demasiado largo", 5, "Motivo")
    assert billing._clean_text(None, 10, "Nota") == ""
    assert billing._clean_idempotency_key(None)
    assert billing._clean_idempotency_key("")
    with pytest.raises(billing.BillingValidationError):
        billing._clean_idempotency_key("x" * 129)
    with pytest.raises(billing.BillingValidationError):
        billing._clean_actor(None)
    assert billing._clean_actor({"id": 7, "email": " x@example.test ", "ip": None}) == {
        "id": 7,
        "email": "x@example.test",
        "ip": "",
    }

    assert billing._json_loads(None, {}) == {}
    assert billing._json_loads({"ok": True}, {}) == {"ok": True}
    assert billing._json_loads("{bad", []) == []
    assert billing._is_unique_error(sqlite3.IntegrityError("UNIQUE constraint failed"))
    assert not billing._is_unique_error(sqlite3.IntegrityError("foreign key failed"))

    class PgUniqueError(Exception):
        sqlstate = "23505"

    assert billing._is_unique_error(PgUniqueError())


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_billing_domain_status_and_identifier_boundaries(management):  # noqa: F811
    _active, _pending = management
    assert billing._clean_business_id(7) == 7
    assert billing._clean_business_id(" 8 ") == 8
    for invalid in (True, 0, -1, "0", "7x", None):
        with pytest.raises(billing.BillingValidationError):
            billing._clean_business_id(invalid)

    assert billing._status_rank("pending") == 0
    assert billing._status_rank("void") == 5
    assert billing._status_rank("unexpected") == 99
    assert billing._compute_charge_status(100, 0, 0) == "pending"
    assert billing._compute_charge_status(100, 25, 0) == "partial"
    assert billing._compute_charge_status(100, 0, 100) == "written_off"
    assert billing._compute_charge_status(100, 25, 75) == "settled"
    assert billing._compute_charge_status(100, 100, 0) == "paid"
    assert billing._compute_charge_status(100, 100, 1) == "settled"


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_billing_missing_rows_and_snapshot_hydration(management):  # noqa: F811
    _active, _pending = management

    class EmptyCursor:
        def fetchone(self):
            return None

    class EmptyConnection:
        def execute(self, _sql, _params=()):
            return EmptyCursor()

    conn = EmptyConnection()
    defaults = billing._load_settings(conn)
    assert defaults["initial_setup_policy"] == "direct_only"
    assert defaults["updated_at"] is None
    assert billing._operation_lookup(conn, 4, "payment", "missing", "fingerprint") is None
    assert billing._hydrate_decision(None) is None
    with pytest.raises(billing.BillingNotFoundError, match="Comercio no encontrado"):
        billing._load_business_row(conn, 999999)

    hydrated = billing._hydrate_decision(
        {
            "amount_cents": None,
            "outcome": "waived",
            "waived_reason": "unlisted_reason",
            "created_at": None,
        }
    )
    assert hydrated == {
        "amount_cents": 0,
        "amount_formatted": "$ 0,00 ARS",
        "outcome": "waived",
        "outcome_label": "Bonificado",
        "waived_reason": "unlisted_reason",
        "waived_reason_label": "unlisted_reason",
        "created_at": None,
    }


def test_period_eligibility_covers_trial_cancel_overlap_and_price_states():
    sub = {"id": 1, "canceled_at": None}

    def event(event_id: int, **overrides):
        return {
            "id": event_id,
            "event_type": "renewed",
            "from_commercial_status": "active",
            "to_commercial_status": "active",
            "period_start": "2027-01-01T00:00:00+00:00",
            "period_end": "2027-02-01T00:00:00+00:00",
            "effective_price_cents": 1000,
            "effective_setup_fee_cents": 0,
            "plan_version_id": 1,
            "created_at": "2027-01-01T00:00:00+00:00",
            **overrides,
        }

    trial = billing._evaluate_periods_for_events(
        sub, [event(1, event_type="created", to_commercial_status="trialing")], []
    )[0]
    assert trial["reason"] == "trial"

    invalid_period = billing._evaluate_periods_for_events(sub, [event(2, period_start=None)], [])[0]
    assert invalid_period["reason"] == "no_paid_event"

    canceled_sub = {"id": 1, "canceled_at": "2027-01-15T00:00:00+00:00"}
    canceled_event = event(3, period_start="2027-01-20T00:00:00+00:00")
    assert (
        billing._evaluate_periods_for_events(canceled_sub, [canceled_event], [])[0]["reason"]
        == "canceled"
    )

    zero_price = billing._evaluate_periods_for_events(sub, [event(4, effective_price_cents=0)], [])[
        0
    ]
    assert zero_price["reason"] == "zero_price"

    overlap_charge = {
        "id": 90,
        "charge_type": "period",
        "status": "pending",
        "period_start": "2027-01-15T00:00:00+00:00",
        "period_end": "2027-02-15T00:00:00+00:00",
    }
    overlap = billing._evaluate_periods_for_events(sub, [event(5)], [overlap_charge])[0]
    assert overlap["reason"] == "overlap"
    assert overlap["overlap_charge_ids"] == [90]

    charged = billing._evaluate_periods_for_events(
        sub, [event(6)], [{**overlap_charge, "id": 91, "source_subscription_event_id": 6}]
    )[0]
    assert charged["state"] == "charged"
    assert charged["charge_id"] == 91
