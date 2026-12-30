"""Rutas de superadministrador para cobros manuales (A-15.7)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any
from urllib.parse import quote

from flask import Response, abort, redirect, render_template, request, url_for
from werkzeug.exceptions import Forbidden

from application.platform import _platform_current_user
from application.requests import get_client_ip
from extensions import valid_csrf_token
from routes.superadmin import _superadmin_gate
from services import billing
from services import commercial_plans as plans_svc
from services import platform as platform_service
from services import subscription_portal as portal_service
from services import subscriptions as subs_svc


def _actor() -> dict[str, Any]:
    user, _ = _platform_current_user()
    if user is None:
        raise Forbidden()
    return {"id": user["id"], "email": user["email"], "ip": get_client_ip()}


def _csrf() -> None:
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        abort(403)
    if not valid_csrf_token(request.form.get("csrf_token")):
        abort(400)


def _default_due_at() -> str:
    due = dt.datetime.now(dt.UTC) + dt.timedelta(days=7)
    return billing.datetime_local_value(due)


def _common_ctx(active_tab: str) -> dict[str, Any]:
    user, expires_at = _platform_current_user()
    return {
        "superadmin": user,
        "session_expires_at": expires_at,
        "active_tab": active_tab,
        "charge_statuses": billing.CHARGE_STATUS_LABELS,
        "charge_types": billing.CHARGE_TYPE_LABELS,
        "payment_statuses": billing.PAYMENT_STATUS_LABELS,
        "payment_methods": billing.PAYMENT_METHOD_LABELS,
        "confirmation_modes": billing.CONFIRMATION_MODE_LABELS,
        "setup_policies": billing.SETUP_POLICY_LABELS,
        "event_type_labels": billing.EVENT_TYPE_LABELS,
        "receipt_legend": billing.RECEIPT_LEGEND,
        "default_due_at": _default_due_at(),
        "format_datetime": billing.format_datetime_argentina,
        "billing_datetime_local": billing.datetime_local_value,
        "format_cents": plans_svc.format_cents_ars,
        "message": request.args.get("message", ""),
        "error": request.args.get("error", ""),
        "form_idempotency_key": uuid.uuid4().hex,
    }


def _optional_int(raw: Any) -> int | None:
    text = str(raw if raw is not None else "").strip()
    return int(text) if text.isdigit() else None


def _form_idempotency_key() -> str:
    return str(request.form.get("idempotency_key") or "").strip() or uuid.uuid4().hex


def _checkbox(name: str) -> bool:
    return str(request.form.get(name) or "").strip().lower() in ("1", "on", "true", "yes", "si")


def _redirect_url(url: str, *, message: str = "", error: str = ""):
    sep = "&" if "?" in url else "?"
    if message:
        return redirect(f"{url}{sep}message={quote(message)}")
    if error:
        return redirect(f"{url}{sep}error={quote(error)}")
    return redirect(url)


def _safe_next(default_url: str) -> str:
    raw = str(request.form.get("next") or "").strip()
    if raw.startswith("/superadmin/") and not raw.startswith("//") and "\\" not in raw:
        return raw
    return default_url


def _charge_url(charge_id: int) -> str:
    return url_for("superadmin_billing_charge_detail", charge_id=charge_id)


def _payment_url(payment_id: int) -> str:
    return url_for("superadmin_billing_payment_detail", payment_id=payment_id)


def _subscription_url(subscription_id: int) -> str:
    return url_for("superadmin_subscription_detail", subscription_id=subscription_id)


def _duplicate_error_message(exc: billing.BillingDuplicateSuspectedError) -> str:
    ids = ", ".join(f"#{item.get('id')}" for item in exc.candidates)
    return (
        f"Posible pago duplicado (candidatos: {ids or 'ninguno'}). "
        "Si es un cobro distinto, marque el reconocimiento e indique un motivo."
    )


def _formatted_summary(summary: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "total_charged_cents",
        "money_received_cents",
        "applied_to_charges_cents",
        "written_off_cents",
        "outstanding_cents",
        "overdue_cents",
        "not_due_cents",
        "credit_cents",
        "voided_charges_cents",
        "voided_payments_cents",
    )
    enriched = dict(summary)
    for key in keys:
        enriched[f"{key.replace('_cents', '')}_formatted"] = plans_svc.format_cents_ars(
            int(summary.get(key) or 0)
        )
    return enriched


def _aggregate_summaries(businesses: list[Any]) -> dict[str, Any]:
    keys = (
        "total_charged_cents",
        "money_received_cents",
        "applied_to_charges_cents",
        "written_off_cents",
        "outstanding_cents",
        "overdue_cents",
        "not_due_cents",
        "credit_cents",
        "voided_charges_cents",
        "voided_payments_cents",
    )
    totals = dict.fromkeys(keys, 0)
    next_due: str | None = None
    generated_at: str | None = None
    as_of: str | None = None
    for business in businesses:
        summary = billing.get_business_billing_summary(int(business["id"]))
        for key in keys:
            totals[key] += int(summary.get(key) or 0)
        candidate = summary.get("next_due_at")
        if candidate and (next_due is None or str(candidate) < next_due):
            next_due = str(candidate)
        if generated_at is None:
            generated_at = summary.get("generated_at")
            as_of = summary.get("as_of")
    return {
        "business_id": None,
        "currency": billing.CURRENCY,
        "basis": "current",
        "as_of": as_of,
        "generated_at": generated_at,
        **totals,
        "next_due_at": next_due,
        "aggregate": True,
    }


def _businesses() -> list[Any]:
    return platform_service.list_businesses_for_platform()


def _load_payment_or_404(payment_id: int) -> dict[str, Any]:
    payment = billing.get_payment_detail(payment_id)
    if payment is None:
        abort(404)
    return payment


def _payment_form_allocations(amount_cents: int) -> list[dict[str, int]]:
    allocations: list[dict[str, int]] = []
    charge_id = _optional_int(request.form.get("charge_id"))
    if charge_id is not None:
        charge = billing.get_charge_detail(charge_id)
        if charge is None:
            raise billing.BillingNotFoundError("Cargo no encontrado.", code="charge_not_found")
        allocation_raw = str(request.form.get("allocation_amount") or "").strip()
        if allocation_raw:
            allocation_cents = billing.parse_ars_to_cents(allocation_raw, label="Importe a imputar")
        else:
            allocation_cents = min(amount_cents, int(charge["outstanding_cents"]))
        if allocation_cents > 0:
            allocations.append({"charge_id": charge_id, "amount_cents": allocation_cents})
    return allocations


def _parse_payment_form() -> dict[str, Any]:
    amount_raw = request.form.get("amount_ars")
    if amount_raw in (None, ""):
        amount_raw = request.form.get("amount")
    amount_cents = billing.parse_ars_to_cents(amount_raw, label="Importe del pago")
    paid_at_input = str(request.form.get("paid_at") or "").strip()
    paid_at = (
        billing.parse_local_datetime(paid_at_input, "Fecha del pago")
        if paid_at_input
        else dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()
    )
    return {
        "amount_cents": amount_cents,
        "paid_at": paid_at,
        "method": str(request.form.get("method") or "").strip(),
        "external_reference": str(request.form.get("external_reference") or ""),
        "notes": str(request.form.get("notes") or ""),
        "allocations": _payment_form_allocations(amount_cents),
        "duplicate_acknowledged": _checkbox("duplicate_acknowledged"),
        "duplicate_ack_reason": str(request.form.get("duplicate_ack_reason") or ""),
    }


def _billing_request_filters() -> dict[str, str]:
    return {
        "business_q": request.args.get("business_q", "").strip(),
        "business_id": request.args.get("business_id", "").strip(),
        "subscription_id": request.args.get("subscription_id", "").strip(),
        "status": request.args.get("status", "").strip(),
        "charge_type": request.args.get("charge_type", "").strip(),
        "overdue": request.args.get("overdue", "").strip(),
        "due_from": request.args.get("due_from", "").strip(),
        "due_to": request.args.get("due_to", "").strip(),
        "payment_status": request.args.get("payment_status", "").strip(),
        "method": request.args.get("method", "").strip(),
    }


def _billing_query_filters(
    filters: dict[str, str], business_id_filter: int | None
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    numeric_keys = {"business_id", "subscription_id"}
    charge_keys = ("business_q", "business_id", "subscription_id", "status", "charge_type")
    charge_filters = {
        key: filters[key]
        for key in charge_keys
        if filters[key] and (key not in numeric_keys or filters[key].isdigit())
    }
    charge_filters.update(
        {
            key: filters[key]
            for key in ("overdue", "due_from", "due_to")
            if filters[key] and (key != "overdue" or filters[key] in ("yes", "no"))
        }
    )
    payment_filters: dict[str, Any] = {"limit": 100}
    if filters["business_id"].isdigit():
        payment_filters["business_id"] = int(filters["business_id"])
    payment_filters.update(
        {
            key: filters[source]
            for key, source in (
                ("business_q", "business_q"),
                ("status", "payment_status"),
                ("method", "method"),
            )
            if filters[source]
        }
    )
    credit_filters: dict[str, Any] = {"status": "confirmed", "has_credit": True, "limit": 100}
    if business_id_filter is not None:
        credit_filters["business_id"] = business_id_filter
    if filters["business_q"]:
        credit_filters["business_q"] = filters["business_q"]
    return charge_filters, payment_filters, credit_filters


def _billing_table_data(
    charge_filters: dict[str, Any], payment_filters: dict[str, Any], business_id_filter: int | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], str]:
    summary_error = ""
    try:
        charges = billing.list_charges(charge_filters)
        payments = billing.list_payments(payment_filters)
        if business_id_filter is not None:
            try:
                summary = billing.get_business_billing_summary(business_id_filter)
            except billing.BillingNotFoundError:
                summary = _empty_summary()
                summary_error = "Comercio no encontrado para el resumen solicitado."
        else:
            summary = _aggregate_summaries(_businesses())
    except billing.BillingValidationError as exc:
        charges, payments = [], []
        summary = _empty_summary()
        summary_error = str(exc)
    return charges, payments, _formatted_summary(summary), summary_error


def billing_panel():
    denied = _superadmin_gate()
    if denied:
        return denied
    filters = _billing_request_filters()
    business_id_filter = _optional_int(filters["business_id"])
    charge_filters, payment_filters, credit_filters = _billing_query_filters(
        filters, business_id_filter
    )
    charges, payments, summary, summary_error = _billing_table_data(
        charge_filters, payment_filters, business_id_filter
    )
    credit_payments = billing.list_payments(credit_filters)
    ctx = _common_ctx("billing")
    ctx.update(
        {
            "filters": filters,
            "summary": summary,
            "charges": charges,
            "payments": payments,
            "credit_payments": credit_payments,
            "businesses": _businesses(),
            "subscriptions": subs_svc.list_subscriptions({}),
        }
    )
    if summary_error and not ctx["error"]:
        ctx["error"] = summary_error
    return render_template("superadmin_billing.html", **ctx)


def _empty_summary() -> dict[str, Any]:
    return {
        "business_id": None,
        "currency": billing.CURRENCY,
        "basis": "current",
        "as_of": None,
        "generated_at": None,
        "total_charged_cents": 0,
        "money_received_cents": 0,
        "applied_to_charges_cents": 0,
        "written_off_cents": 0,
        "outstanding_cents": 0,
        "overdue_cents": 0,
        "not_due_cents": 0,
        "credit_cents": 0,
        "voided_charges_cents": 0,
        "voided_payments_cents": 0,
        "next_due_at": None,
    }


def billing_settings_view():
    denied = _superadmin_gate()
    if denied:
        return denied
    ctx = _common_ctx("billing")
    ctx.update({"settings": billing.get_billing_settings()})
    ctx.update(
        payment_instructions=portal_service.payment_instructions(),
        commercial_requests=portal_service.list_requests(),
        request_labels=portal_service.REQUEST_LABELS,
    )
    return render_template("superadmin_billing_settings.html", **ctx)


def billing_payment_instructions_update():
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    destination = url_for("superadmin_billing_settings")
    try:
        portal_service.save_payment_instructions(
            request.form.get("method", ""), request.form.get("instructions", ""), _actor()
        )
    except billing.BillingValidationError as exc:
        return _redirect_url(destination, error=str(exc))
    return _redirect_url(destination, message="Instrucciones de pago actualizadas.")


def billing_commercial_request_review(request_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    if not portal_service.review_request(request_id, _actor()):
        abort(404)
    return _redirect_url(url_for("superadmin_billing_settings"), message="Solicitud revisada.")


def billing_settings_update():
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    policy = str(request.form.get("initial_setup_policy") or "").strip()
    raw_days = str(request.form.get("duplicate_window_days") or "").strip()
    days: Any = int(raw_days) if raw_days.isdigit() else raw_days
    try:
        result = billing.update_billing_settings(
            policy, days, _actor(), idempotency_key=_form_idempotency_key()
        )
    except billing.BillingError as exc:
        return _redirect_url(url_for("superadmin_billing_settings"), error=str(exc))
    return _redirect_url(
        url_for("superadmin_billing_settings"),
        message=(
            "Configuracion financiera actualizada "
            f"(politica: {result['settings']['initial_setup_policy']}, "
            f"ventana: {result['settings']['duplicate_window_days']} dias)."
        ),
    )


def billing_charge_detail(charge_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    charge = billing.get_charge_detail(charge_id)
    if charge is None:
        abort(404)
    ctx = _common_ctx("billing")
    ctx.update(
        {
            "charge": charge,
            "open_charges": [
                c
                for c in billing.list_charges({"business_id": charge["business_id"]})
                if c["outstanding_cents"] > 0 and c["status"] != "void"
            ],
            "payment_methods": billing.PAYMENT_METHOD_LABELS,
        }
    )
    return render_template("superadmin_billing_charge_detail.html", **ctx)


def billing_payment_detail(payment_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    payment = _load_payment_or_404(payment_id)
    ctx = _common_ctx("billing")
    ctx.update(
        {
            "payment": payment,
            "open_charges": [
                c
                for c in billing.list_charges({"business_id": payment["business_id"]})
                if c["outstanding_cents"] > 0 and c["status"] != "void"
            ],
        }
    )
    return render_template("superadmin_billing_payment_detail.html", **ctx)


def billing_issue(subscription_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    if subs_svc.get_subscription(subscription_id) is None:
        abort(404)
    default_url = _subscription_url(subscription_id)
    target = _safe_next(default_url)
    event_id = _optional_int(request.form.get("event_id"))
    try:
        if request.form.get("event_id") and event_id is None:
            raise billing.BillingValidationError("Evento contractual invalido.")
        if event_id is not None:
            result = billing.issue_charges_for_subscription_event(
                subscription_id, event_id, _actor(), idempotency_key=_form_idempotency_key()
            )
        else:
            result = billing.issue_charges_for_current_period(
                subscription_id, _actor(), idempotency_key=_form_idempotency_key()
            )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    charge_ids = [int(cid) for cid in result.get("created_charge_ids", [])]
    destination = target
    if destination == default_url and result.get("period_charge"):
        destination = _charge_url(int(result["period_charge"]["id"]))
    return _redirect_url(
        destination,
        message=f"Cargos emitidos: {', '.join(f'#{cid}' for cid in charge_ids) or 'ninguno'}.",
    )


def billing_extend_due(charge_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    if billing.get_charge_detail(charge_id) is None:
        abort(404)
    target = _safe_next(_charge_url(charge_id))
    try:
        billing.extend_charge_due_date(
            charge_id,
            billing.parse_local_datetime(request.form.get("new_due_at"), "Vencimiento"),
            str(request.form.get("reason") or ""),
            _actor(),
            idempotency_key=_form_idempotency_key(),
        )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    return _redirect_url(target, message="Vencimiento actualizado.")


def billing_void_charge(charge_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    if billing.get_charge_detail(charge_id) is None:
        abort(404)
    target = _safe_next(_charge_url(charge_id))
    try:
        billing.void_charge(
            charge_id,
            str(request.form.get("reason") or ""),
            _actor(),
            idempotency_key=_form_idempotency_key(),
        )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    return _redirect_url(target, message="Cargo anulado.")


def billing_write_off(charge_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    if billing.get_charge_detail(charge_id) is None:
        abort(404)
    target = _safe_next(_charge_url(charge_id))
    try:
        amount_cents = billing.parse_ars_to_cents(
            request.form.get("amount_ars"), label="Importe a condonar"
        )
        result = billing.write_off_charge(
            charge_id,
            amount_cents,
            str(request.form.get("reason") or ""),
            _actor(),
            idempotency_key=_form_idempotency_key(),
        )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    return _redirect_url(
        target, message=(f"Saldo condonado: {result['charge']['written_off_formatted']}.")
    )


def billing_manual_charge():
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    default_url = url_for("superadmin_billing")
    target = _safe_next(default_url)
    business_id = _optional_int(request.form.get("business_id"))
    if business_id is None:
        return _redirect_url(target, error="Seleccione un comercio valido.")
    subscription_id = _optional_int(request.form.get("subscription_id"))
    try:
        amount_cents = billing.parse_ars_to_cents(
            request.form.get("amount_ars"), label="Importe del cargo excepcional"
        )
        result = billing.create_manual_charge(
            business_id,
            amount_cents,
            billing.parse_local_datetime(request.form.get("due_at"), "Vencimiento"),
            str(request.form.get("reason") or ""),
            _actor(),
            subscription_id=subscription_id,
            idempotency_key=_form_idempotency_key(),
        )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    return _redirect_url(_charge_url(int(result["charge_id"])), message="Cargo excepcional creado.")


def billing_waive_setup(subscription_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    if subs_svc.get_subscription(subscription_id) is None:
        abort(404)
    target = _safe_next(_subscription_url(subscription_id))
    try:
        billing.waive_setup_fee(
            subscription_id,
            str(request.form.get("reason") or ""),
            _actor(),
            idempotency_key=_form_idempotency_key(),
        )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    return _redirect_url(target, message="Costo inicial bonificado.")


def _payment_create(confirm: bool):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    default_url = url_for("superadmin_billing")
    target = _safe_next(default_url)
    business_id = _optional_int(request.form.get("business_id"))
    if business_id is None:
        return _redirect_url(target, error="Seleccione un comercio valido.")
    try:
        values = _parse_payment_form()
        if confirm:
            result = billing.register_and_confirm_payment(
                business_id, actor=_actor(), idempotency_key=_form_idempotency_key(), **values
            )
        else:
            result = billing.register_payment(
                business_id, actor=_actor(), idempotency_key=_form_idempotency_key(), **values
            )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingDuplicateSuspectedError as exc:
        return _redirect_url(target, error=_duplicate_error_message(exc))
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    if target == default_url:
        destination = _payment_url(int(result["payment_id"]))
    else:
        destination = target
    action = "confirmado" if confirm else "registrado como pendiente"
    return _redirect_url(destination, message=f"Pago #{result['payment_id']} {action}.")


def billing_register_payment():
    return _payment_create(confirm=False)


def billing_register_confirm_payment():
    return _payment_create(confirm=True)


def billing_confirm_payment(payment_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    _load_payment_or_404(payment_id)
    target = _safe_next(_payment_url(payment_id))
    try:
        billing.confirm_payment(
            payment_id,
            _actor(),
            idempotency_key=_form_idempotency_key(),
            duplicate_acknowledged=_checkbox("duplicate_acknowledged"),
            duplicate_ack_reason=str(request.form.get("duplicate_ack_reason") or ""),
        )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingDuplicateSuspectedError as exc:
        return _redirect_url(target, error=_duplicate_error_message(exc))
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    return _redirect_url(target, message="Pago confirmado y constancia emitida.")


def billing_reject_payment(payment_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    _load_payment_or_404(payment_id)
    target = _safe_next(_payment_url(payment_id))
    try:
        billing.reject_payment(
            payment_id,
            str(request.form.get("reason") or ""),
            _actor(),
            idempotency_key=_form_idempotency_key(),
        )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    return _redirect_url(target, message="Pago rechazado.")


def billing_void_payment(payment_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    _load_payment_or_404(payment_id)
    target = _safe_next(_payment_url(payment_id))
    try:
        billing.void_payment(
            payment_id,
            str(request.form.get("reason") or ""),
            _actor(),
            idempotency_key=_form_idempotency_key(),
        )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    return _redirect_url(target, message="Pago anulado.")


def billing_apply_credit(payment_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    payment = _load_payment_or_404(payment_id)
    target = _safe_next(_payment_url(payment_id))
    charge_id = _optional_int(request.form.get("charge_id"))
    if charge_id is None:
        return _redirect_url(target, error="Seleccione un cargo valido.")
    try:
        raw_amount = str(request.form.get("amount_ars") or "").strip()
        if raw_amount:
            amount_cents = billing.parse_ars_to_cents(raw_amount, label="Importe a imputar")
        else:
            charge = billing.get_charge_detail(charge_id)
            if charge is None:
                raise billing.BillingNotFoundError("Cargo no encontrado.", code="charge_not_found")
            amount_cents = min(int(payment["credit_cents"]), int(charge["outstanding_cents"]))
            if amount_cents <= 0:
                raise billing.BillingValidationError("No hay saldo a favor o deuda para aplicar.")
        result = billing.apply_payment_credit(
            payment_id, charge_id, amount_cents, _actor(), idempotency_key=_form_idempotency_key()
        )
    except billing.BillingNotFoundError:
        abort(404)
    except billing.BillingError as exc:
        return _redirect_url(target, error=str(exc))
    return _redirect_url(
        target,
        message=(
            "Saldo a favor aplicado. Credito restante: "
            f"{plans_svc.format_cents_ars(int(result['credit_remaining_cents']))}."
        ),
    )


def _receipt_response(payment_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    payment = billing.get_payment_detail(payment_id)
    if payment is None:
        abort(404)
    receipt = billing.get_payment_receipt(payment_id)
    if receipt is None:
        abort(404)
    snapshot = receipt.get("snapshot") or {}
    rendered = render_template(
        "superadmin_billing_receipt.html",
        receipt=receipt,
        snapshot=snapshot,
        payment=payment,
        legend=billing.RECEIPT_LEGEND,
        format_cents=plans_svc.format_cents_ars,
        method_labels=billing.PAYMENT_METHOD_LABELS,
        charge_type_labels=billing.CHARGE_TYPE_LABELS,
        format_datetime=billing.format_datetime_argentina,
        show_internal_operators=True,
    )
    inline = request.args.get("vista") in ("1", "true", "yes")
    disposition = "inline" if inline else "attachment"
    resp = Response(rendered, mimetype="text/html")
    resp.headers["Content-Disposition"] = (
        f'{disposition}; filename="constancia-interna-{payment["business_id"]}-{payment_id}.html"'
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


def billing_receipt(payment_id: int):
    return _receipt_response(payment_id)


def billing_receipt_short(payment_id: int):
    return _receipt_response(payment_id)


def register(app) -> None:
    """Registra las rutas de cobros manuales del superadmin."""
    routes = (
        (
            "/superadmin/cobros/configuracion/medios",
            "superadmin_billing_payment_instructions",
            billing_payment_instructions_update,
            ["POST"],
        ),
        (
            "/superadmin/cobros/solicitudes/<int:request_id>/revisar",
            "superadmin_billing_request_review",
            billing_commercial_request_review,
            ["POST"],
        ),
        ("/superadmin/cobros", "superadmin_billing", billing_panel, ["GET"]),
        (
            "/superadmin/cobros/configuracion",
            "superadmin_billing_settings",
            billing_settings_view,
            ["GET"],
        ),
        (
            "/superadmin/cobros/configuracion",
            "superadmin_billing_settings_update",
            billing_settings_update,
            ["POST"],
        ),
        (
            "/superadmin/cobros/<int:charge_id>",
            "superadmin_billing_charge_detail",
            billing_charge_detail,
            ["GET"],
        ),
        (
            "/superadmin/cobros/pagos/<int:payment_id>",
            "superadmin_billing_payment_detail",
            billing_payment_detail,
            ["GET"],
        ),
        (
            "/superadmin/suscripciones/<int:subscription_id>/cobros/emitir",
            "superadmin_billing_issue",
            billing_issue,
            ["POST"],
        ),
        (
            "/superadmin/cobros/<int:charge_id>/vencimiento",
            "superadmin_billing_extend_due",
            billing_extend_due,
            ["POST"],
        ),
        (
            "/superadmin/cobros/<int:charge_id>/anular",
            "superadmin_billing_void_charge",
            billing_void_charge,
            ["POST"],
        ),
        (
            "/superadmin/cobros/<int:charge_id>/condonar",
            "superadmin_billing_write_off",
            billing_write_off,
            ["POST"],
        ),
        (
            "/superadmin/cobros/excepcion",
            "superadmin_billing_manual_charge",
            billing_manual_charge,
            ["POST"],
        ),
        (
            "/superadmin/suscripciones/<int:subscription_id>/costo-inicial/bonificar",
            "superadmin_billing_waive_setup",
            billing_waive_setup,
            ["POST"],
        ),
        (
            "/superadmin/cobros/pagos/registrar",
            "superadmin_billing_register_payment",
            billing_register_payment,
            ["POST"],
        ),
        (
            "/superadmin/cobros/pagos/registrar-y-confirmar",
            "superadmin_billing_register_confirm_payment",
            billing_register_confirm_payment,
            ["POST"],
        ),
        (
            "/superadmin/cobros/pagos/<int:payment_id>/confirmar",
            "superadmin_billing_confirm_payment",
            billing_confirm_payment,
            ["POST"],
        ),
        (
            "/superadmin/cobros/pagos/<int:payment_id>/rechazar",
            "superadmin_billing_reject_payment",
            billing_reject_payment,
            ["POST"],
        ),
        (
            "/superadmin/cobros/pagos/<int:payment_id>/anular",
            "superadmin_billing_void_payment",
            billing_void_payment,
            ["POST"],
        ),
        (
            "/superadmin/cobros/pagos/<int:payment_id>/aplicar-saldo",
            "superadmin_billing_apply_credit",
            billing_apply_credit,
            ["POST"],
        ),
        (
            "/superadmin/cobros/pagos/<int:payment_id>/constancia",
            "superadmin_billing_receipt",
            billing_receipt,
            ["GET"],
        ),
        (
            "/superadmin/pagos/<int:payment_id>/constancia",
            "superadmin_billing_receipt_short",
            billing_receipt_short,
            ["GET"],
        ),
    )
    for rule, endpoint, view_func, methods in routes:
        app.add_url_rule(rule, endpoint=endpoint, view_func=view_func, methods=methods)
