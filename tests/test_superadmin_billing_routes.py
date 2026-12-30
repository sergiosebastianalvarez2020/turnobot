"""HTTP regressions for platform billing routes (A-15.7)."""

from __future__ import annotations

import datetime as dt
import re
import uuid

import pytest

import app as application
from services import billing
from services import commercial_plans as plans_svc
from services import subscriptions as subs_svc
from tests.test_superadmin_management import (  # noqa: F401
    EMAIL,
    db_connect,
    management,
    platform_login,
)

pytestmark = [pytest.mark.no_pg, pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)]

NOW = dt.datetime(2027, 1, 31, 15, 0, tzinfo=dt.UTC)


@pytest.fixture
def billing_http(management):  # noqa: F811
    active_business, other_business = management
    client = application.app.test_client()
    csrf = platform_login(client)
    actor = {"id": 1, "email": EMAIL, "ip": "127.0.0.1"}
    return client, csrf, actor, active_business, other_business


def _key(label: str) -> str:
    return f"route-{label}-{uuid.uuid4().hex}"


def _subscription(business_id: int, actor: dict, code: str, *, setup: str = "0.00"):
    plan = plans_svc.create_plan(
        {
            "code": code,
            "name": f"Plan {code}",
            "status": "active",
            "available_for_new": "1",
            "billing_period": "monthly",
            "price_ars": "1000.00",
            "setup_fee_ars": setup,
            "trial_days": "0",
            "service_mode": "self_service",
        },
        actor,
    )
    subscription = subs_svc.create_subscription(
        business_id, plan["id"], actor, use_trial=False, at_time=NOW, idempotency_key=_key("sub")
    )
    return subscription


def _manual_charge(business_id: int, actor: dict, amount_cents: int = 10000):
    return billing.create_manual_charge(
        business_id,
        amount_cents,
        NOW + dt.timedelta(days=10),
        "Prueba sintética de ruta",
        actor,
        idempotency_key=_key("charge"),
        at_time=NOW,
    )


def _payment_id(location: str) -> int:
    match = re.search(r"/superadmin/cobros/pagos/(\d+)", location)
    assert match is not None
    return int(match.group(1))


def _post(client, csrf: str, path: str, **data):
    return client.post(path, data={"csrf_token": csrf, **data})


def test_billing_http_gate_pages_csrf_and_settings(billing_http):
    client, csrf, actor, active_business, _other_business = billing_http
    anonymous = application.app.test_client()
    assert anonymous.get("/superadmin/cobros").status_code == 302
    assert anonymous.post("/superadmin/cobros/configuracion").status_code == 302

    billing.create_manual_charge(
        active_business,
        5000,
        NOW + dt.timedelta(days=25),
        "Cargo resumen tardío",
        actor,
        idempotency_key=_key("aggregate-late"),
        at_time=NOW,
    )
    billing.create_manual_charge(
        _other_business,
        5000,
        NOW + dt.timedelta(days=5),
        "Cargo resumen próximo",
        actor,
        idempotency_key=_key("aggregate-early"),
        at_time=NOW,
    )
    assert (
        client.get("/superadmin/cobros?business_id=bad&overdue=yes&method=cash").status_code == 200
    )
    filtered = client.get(
        "/superadmin/cobros"
        f"?business_id={active_business}&subscription_id=1&status=pending"
        "&charge_type=manual_exception&overdue=no&due_from=2027-01-01T00:00:00%2B00:00"
        "&due_to=2027-12-31T23:59:59%2B00:00&payment_status=pending&method=cash&business_q=A151"
    )
    assert filtered.status_code == 200
    assert client.get("/superadmin/cobros?business_id=999999").status_code == 200
    invalid_filter = client.get("/superadmin/cobros?due_from=not-a-date")
    assert invalid_filter.status_code == 200
    assert "Fecha" in invalid_filter.text
    assert client.get("/superadmin/cobros/configuracion").status_code == 200
    assert client.get("/superadmin/cobros/999999").status_code == 404
    assert client.get("/superadmin/cobros/pagos/999999").status_code == 404
    assert client.get("/superadmin/cobros/pagos/999999/constancia").status_code == 404
    assert client.get("/superadmin/pagos/999999/constancia").status_code == 404

    missing_csrf = client.post(
        "/superadmin/cobros/configuracion",
        data={"initial_setup_policy": "waived", "duplicate_window_days": "5"},
    )
    assert missing_csrf.status_code == 400
    foreign_origin = client.post(
        "/superadmin/cobros/configuracion",
        data={"csrf_token": csrf, "initial_setup_policy": "waived", "duplicate_window_days": "5"},
        headers={"Origin": "https://invalid.example"},
    )
    assert foreign_origin.status_code == 403

    bad_settings = _post(
        client,
        csrf,
        "/superadmin/cobros/configuracion",
        initial_setup_policy="invalid",
        duplicate_window_days="5",
        idempotency_key=_key("settings-invalid"),
    )
    assert "error=" in bad_settings.location
    good_settings = _post(
        client,
        csrf,
        "/superadmin/cobros/configuracion",
        initial_setup_policy="direct_and_trial",
        duplicate_window_days="5",
        idempotency_key=_key("settings"),
    )
    assert "message=" in good_settings.location
    assert billing.get_billing_settings()["duplicate_window_days"] == 5

    subscription = _subscription(active_business, actor, "route-issue-plan", setup="100.00")
    paid_event_id = subscription["events"][-1]["id"]
    issued = _post(
        client,
        csrf,
        f"/superadmin/suscripciones/{subscription['id']}/cobros/emitir",
        event_id=str(paid_event_id),
        idempotency_key=_key("issue"),
        next="//invalid.example/",
    )
    assert issued.status_code == 302
    assert issued.location.startswith("/superadmin/cobros/")
    charges = billing.list_charges({"business_id": active_business})
    assert len(charges) == 3
    assert client.get(issued.location).status_code == 200
    invalid_event = _post(
        client,
        csrf,
        f"/superadmin/suscripciones/{subscription['id']}/cobros/emitir",
        event_id="no-es-id",
        idempotency_key=_key("invalid-event"),
    )
    assert "error=" in invalid_event.location
    assert (
        client.post(
            "/superadmin/suscripciones/999999/cobros/emitir", data={"csrf_token": csrf}
        ).status_code
        == 404
    )


def test_billing_http_all_endpoints_require_platform_session(db_connect):  # noqa: F811
    assert callable(db_connect)
    client = application.app.test_client()
    get_paths = (
        "/superadmin/cobros",
        "/superadmin/cobros/configuracion",
        "/superadmin/cobros/1",
        "/superadmin/cobros/pagos/1",
        "/superadmin/cobros/pagos/1/constancia",
        "/superadmin/pagos/1/constancia",
    )
    post_paths = (
        "/superadmin/cobros/configuracion",
        "/superadmin/suscripciones/1/cobros/emitir",
        "/superadmin/cobros/1/vencimiento",
        "/superadmin/cobros/1/anular",
        "/superadmin/cobros/1/condonar",
        "/superadmin/cobros/excepcion",
        "/superadmin/suscripciones/1/costo-inicial/bonificar",
        "/superadmin/cobros/pagos/registrar",
        "/superadmin/cobros/pagos/registrar-y-confirmar",
        "/superadmin/cobros/pagos/1/confirmar",
        "/superadmin/cobros/pagos/1/rechazar",
        "/superadmin/cobros/pagos/1/anular",
        "/superadmin/cobros/pagos/1/aplicar-saldo",
    )
    for path in get_paths:
        response = client.get(path)
        assert response.status_code == 302
        assert "/superadmin/login" in response.location
    for path in post_paths:
        response = client.post(path, data={"csrf_token": "missing-session"})
        assert response.status_code == 302
        assert "/superadmin/login" in response.location


def test_billing_http_charge_waive_manual_due_writeoff_void_and_errors(billing_http):
    client, csrf, actor, active_business, other_business = billing_http

    manual = _post(
        client,
        csrf,
        "/superadmin/cobros/excepcion",
        business_id=str(active_business),
        amount_ars="120.00",
        due_at="2027-02-10T12:30",
        reason="Cargo manual verificable",
        idempotency_key=_key("manual"),
    )
    assert manual.status_code == 302
    assert "/superadmin/cobros/" in manual.location
    charge = billing.list_charges({"business_id": active_business})[0]
    assert charge["due_at"] == "2027-02-10T15:30:00+00:00"

    invalid_business = _post(
        client,
        csrf,
        "/superadmin/cobros/excepcion",
        business_id="x",
        amount_ars="100.00",
        due_at="2027-02-10T12:30",
        reason="Error esperado",
        next="//invalid.example/",
    )
    assert invalid_business.location.startswith("/superadmin/cobros?")
    assert "error=" in invalid_business.location
    invalid_amount = _post(
        client,
        csrf,
        "/superadmin/cobros/excepcion",
        business_id=str(active_business),
        amount_ars="mal",
        due_at="2027-02-10T12:30",
        reason="Error de importe",
        next="/superadmin/cobros?business_id=2",
    )
    assert invalid_amount.location.startswith("/superadmin/cobros?business_id=2&error=")

    extended = _post(
        client,
        csrf,
        f"/superadmin/cobros/{charge['id']}/vencimiento",
        new_due_at="2027-02-12T09:00",
        reason="Nueva fecha acordada",
        idempotency_key=_key("extend"),
    )
    assert "message=" in extended.location
    assert billing.get_charge_detail(charge["id"])["due_at"] == "2027-02-12T12:00:00+00:00"
    invalid_due = _post(
        client,
        csrf,
        f"/superadmin/cobros/{charge['id']}/vencimiento",
        new_due_at="no-es-fecha",
        reason="Fecha inválida",
        idempotency_key=_key("invalid-due"),
    )
    assert "error=" in invalid_due.location

    written = _post(
        client,
        csrf,
        f"/superadmin/cobros/{charge['id']}/condonar",
        amount_ars="20.00",
        reason="Ajuste aprobado",
        idempotency_key=_key("writeoff"),
    )
    assert "Saldo%20condonado" in written.location or "Saldo+condonado" in written.location
    assert billing.get_charge_detail(charge["id"])["written_off_cents"] == 2000
    invalid_writeoff = _post(
        client,
        csrf,
        f"/superadmin/cobros/{charge['id']}/condonar",
        amount_ars="0",
        reason="Importe cero",
        idempotency_key=_key("invalid-writeoff"),
    )
    assert "error=" in invalid_writeoff.location

    void_target = _manual_charge(active_business, actor, 5000)
    voided = _post(
        client,
        csrf,
        f"/superadmin/cobros/{void_target['charge_id']}/anular",
        reason="Cargo duplicado en origen",
        idempotency_key=_key("void-charge"),
    )
    assert "message=" in voided.location
    assert billing.get_charge_detail(void_target["charge_id"])["status"] == "void"

    waived_sub = _subscription(other_business, actor, "route-waive-setup", setup="40.00")
    waived = _post(
        client,
        csrf,
        f"/superadmin/suscripciones/{waived_sub['id']}/costo-inicial/bonificar",
        reason="Bonificación autorizada",
        idempotency_key=_key("waive-setup"),
    )
    assert "message=" in waived.location
    assert (
        billing.get_charge_eligibility(waived_sub["id"])["setup_decision"]["waived_reason"]
        == "manual_waiver"
    )
    assert (
        client.post(
            "/superadmin/suscripciones/999999/costo-inicial/bonificar", data={"csrf_token": csrf}
        ).status_code
        == 404
    )

    other_charge = _manual_charge(other_business, actor, 5000)
    cross_business_payment = _post(
        client,
        csrf,
        "/superadmin/cobros/pagos/registrar-y-confirmar",
        business_id=str(active_business),
        amount_ars="50.00",
        method="cash",
        charge_id=str(other_charge["charge_id"]),
        allocation_amount="50.00",
        idempotency_key=_key("cross-business"),
    )
    assert cross_business_payment.status_code == 404
    missing_charge = _post(
        client,
        csrf,
        "/superadmin/cobros/pagos/registrar-y-confirmar",
        business_id=str(active_business),
        amount_ars="50.00",
        method="cash",
        charge_id="999999",
        idempotency_key=_key("missing-charge"),
    )
    assert missing_charge.status_code == 404
    assert billing.list_payments({"business_id": active_business}) == []

    assert (
        client.post("/superadmin/cobros/999999/anular", data={"csrf_token": csrf}).status_code
        == 404
    )


def test_billing_http_payment_duplicates_credit_reject_void_and_receipts(billing_http):
    client, csrf, actor, active_business, _other_business = billing_http
    charge = _manual_charge(active_business, actor, 10000)
    pending = _post(
        client,
        csrf,
        "/superadmin/cobros/pagos/registrar",
        business_id=str(active_business),
        amount_ars="60.00",
        method="bank_transfer",
        external_reference="TRF-HTTP-1",
        charge_id=str(charge["charge_id"]),
        allocation_amount="60.00",
        idempotency_key=_key("pending"),
    )
    payment_id = _payment_id(pending.location)
    assert client.get(f"/superadmin/cobros/pagos/{payment_id}").status_code == 200

    duplicate = _post(
        client,
        csrf,
        "/superadmin/cobros/pagos/registrar-y-confirmar",
        business_id=str(active_business),
        amount_ars="60.00",
        method="bank_transfer",
        external_reference="TRF-HTTP-1",
        idempotency_key=_key("duplicate"),
    )
    assert (
        "Posible%20pago%20duplicado" in duplicate.location
        or "Posible+pago+duplicado" in duplicate.location
    )

    confirmed = _post(
        client,
        csrf,
        "/superadmin/cobros/pagos/registrar-y-confirmar",
        business_id=str(active_business),
        amount_ars="60.00",
        method="bank_transfer",
        external_reference="TRF-HTTP-1",
        duplicate_acknowledged="1",
        duplicate_ack_reason="Se verificaron dos transferencias",
        idempotency_key=_key("duplicate-ack"),
    )
    confirmed_id = _payment_id(confirmed.location)
    assert billing.get_payment_detail(confirmed_id)["status"] == "confirmed"
    receipt = client.get(f"/superadmin/cobros/pagos/{confirmed_id}/constancia")
    assert receipt.status_code == 200
    assert 'attachment; filename="constancia-interna-' in receipt.headers["Content-Disposition"]
    assert receipt.headers["Cache-Control"] == "no-store"
    assert "Transferencia bancaria" in receipt.text
    inline = client.get(f"/superadmin/pagos/{confirmed_id}/constancia")
    assert 'attachment; filename="constancia-interna-' in inline.headers["Content-Disposition"]
    assert client.get(f"/superadmin/cobros/pagos/{payment_id}/constancia").status_code == 404

    confirm_error = _post(
        client,
        csrf,
        f"/superadmin/cobros/pagos/{payment_id}/confirmar",
        idempotency_key=_key("confirm-no-ack"),
    )
    assert (
        "Posible%20pago%20duplicado" in confirm_error.location
        or "Posible+pago+duplicado" in confirm_error.location
    )
    confirm_ok = _post(
        client,
        csrf,
        f"/superadmin/cobros/pagos/{payment_id}/confirmar",
        duplicate_acknowledged="1",
        duplicate_ack_reason="Transferencia cotejada",
        idempotency_key=_key("confirm-ack"),
    )
    assert "message=" in confirm_ok.location

    credit_charge = _manual_charge(active_business, actor, 3000)
    apply_credit = _post(
        client,
        csrf,
        f"/superadmin/cobros/pagos/{confirmed_id}/aplicar-saldo",
        charge_id=str(credit_charge["charge_id"]),
        idempotency_key=_key("apply-credit"),
    )
    assert "Saldo%20a%20favor%20aplicado" in apply_credit.location
    assert billing.get_charge_detail(credit_charge["charge_id"])["status"] == "paid"

    reject_pending = _post(
        client,
        csrf,
        "/superadmin/cobros/pagos/registrar",
        business_id=str(active_business),
        amount_ars="31.00",
        method="cash",
        idempotency_key=_key("reject-pending"),
    )
    reject_id = _payment_id(reject_pending.location)
    rejected = _post(
        client,
        csrf,
        f"/superadmin/cobros/pagos/{reject_id}/rechazar",
        reason="Comprobante no válido",
        idempotency_key=_key("reject"),
    )
    assert "message=" in rejected.location
    assert billing.get_payment_detail(reject_id)["status"] == "rejected"

    confirmed_for_void = _post(
        client,
        csrf,
        "/superadmin/cobros/pagos/registrar-y-confirmar",
        business_id=str(active_business),
        amount_ars="32.00",
        method="cash",
        idempotency_key=_key("void-pending"),
    )
    void_id = _payment_id(confirmed_for_void.location)
    voided = _post(
        client,
        csrf,
        f"/superadmin/cobros/pagos/{void_id}/anular",
        reason="Registro de prueba",
        idempotency_key=_key("void-payment"),
    )
    assert "message=" in voided.location
    assert billing.get_payment_detail(void_id)["status"] == "voided"

    invalid_credit = _post(
        client,
        csrf,
        f"/superadmin/cobros/pagos/{confirmed_id}/aplicar-saldo",
        idempotency_key=_key("invalid-credit"),
    )
    assert (
        "Seleccione%20un%20cargo" in invalid_credit.location
        or "Seleccione+un+cargo" in invalid_credit.location
    )
