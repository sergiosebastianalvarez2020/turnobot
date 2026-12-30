"""Reintentos financieros tras cambios posteriores del recurso."""

import pytest

from services import billing
from tests.test_manual_billing import ACTOR, T1, T2, T3, _key
from tests.test_superadmin_management import db_connect, management  # noqa: F401

pytestmark = [pytest.mark.no_pg, pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)]


def test_credit_and_extension_replay_after_charge_changes(management):  # noqa: F811
    business, _ = management
    charge = billing.create_manual_charge(
        business, 10000, T3, "Cargo de prueba", ACTOR, None, _key(), T1
    )
    payment = billing.register_and_confirm_payment(
        business, 12000, T1, "cash", "", actor=ACTOR, idempotency_key=_key(), at_time=T1
    )
    extension_key, credit_key = _key(), _key()
    extension = billing.extend_charge_due_date(
        charge["charge_id"], T3.replace(day=15), "Prórroga", ACTOR, extension_key, T1
    )
    credit = billing.apply_payment_credit(
        payment["payment_id"], charge["charge_id"], 7000, ACTOR, credit_key, T1
    )
    assert credit["credit_remaining_cents"] == 5000
    assert credit["charge"]["outstanding_cents"] == 3000

    billing.write_off_charge(charge["charge_id"], 3000, "Bonificación", ACTOR, _key(), T2)
    replay = billing.apply_payment_credit(
        payment["payment_id"], charge["charge_id"], 7000, ACTOR, credit_key, T1
    )
    assert replay["idempotent_replay"] is True
    assert replay["operation_id"] == credit["operation_id"]
    assert replay["credit_remaining_cents"] == 5000
    replay_extension = billing.extend_charge_due_date(
        charge["charge_id"], T3.replace(day=15), "Prórroga", ACTOR, extension_key, T1
    )
    assert replay_extension["operation_id"] == extension["operation_id"]
    assert replay_extension["idempotent_replay"] is True
    with pytest.raises(billing.BillingIdempotencyConflictError):
        billing.apply_payment_credit(
            payment["payment_id"], charge["charge_id"], 6000, ACTOR, credit_key, T1
        )


def test_void_and_writeoff_replays_preserve_audit_and_balances(management):  # noqa: F811
    business, _ = management
    first = billing.create_manual_charge(
        business, 9000, T3, "Cargo a anular", ACTOR, None, _key(), T1
    )["charge_id"]
    second = billing.create_manual_charge(
        business, 8000, T3, "Cargo a bonificar", ACTOR, None, _key(), T1
    )["charge_id"]
    void_key, write_key = _key(), _key()
    void = billing.void_charge(first, "Duplicado", ACTOR, void_key, T1)
    write = billing.write_off_charge(second, 2000, "Bonificación", ACTOR, write_key, T1)
    assert void["charge"]["status"] == "void"
    assert write["charge"]["outstanding_cents"] == 6000
    void_replay = billing.void_charge(first, "Duplicado", ACTOR, void_key, T1)
    write_replay = billing.write_off_charge(second, 2000, "Bonificación", ACTOR, write_key, T1)
    assert void_replay["operation_id"] == void["operation_id"]
    assert write_replay["operation_id"] == write["operation_id"]
    assert billing.get_charge_detail(second)["outstanding_cents"] == 6000
    with pytest.raises(billing.BillingConflictError, match="condonaciones"):
        billing.void_charge(second, "No permitido", ACTOR, _key(), T2)


def test_payment_state_guards_prevent_credit_after_void(management):  # noqa: F811
    business, _ = management
    charge = billing.create_manual_charge(business, 1000, T3, "Cargo", ACTOR, None, _key(), T1)[
        "charge_id"
    ]
    payment = billing.register_payment(
        business, 1000, T1, "cash", actor=ACTOR, idempotency_key=_key(), at_time=T1
    )["payment_id"]
    with pytest.raises(billing.BillingConflictError) as pending:
        billing.apply_payment_credit(payment, charge, 100, ACTOR, _key(), T1)
    assert pending.value.code == "payment_not_confirmed"
    billing.confirm_payment(payment, ACTOR, _key(), T1)
    billing.void_payment(payment, "Error de registro", ACTOR, _key(), T2)
    with pytest.raises(billing.BillingConflictError) as voided:
        billing.apply_payment_credit(payment, charge, 100, ACTOR, _key(), T2)
    assert voided.value.code == "payment_not_confirmed"
    assert billing.get_charge_detail(charge)["outstanding_cents"] == 1000
