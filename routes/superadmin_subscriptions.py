"""Rutas de superadministrador para suscripciones comerciales (A-15.6)."""

from __future__ import annotations

import uuid
from typing import Any

from flask import abort, render_template, request
from werkzeug.exceptions import Forbidden

from application.platform import _platform_current_user
from application.requests import get_client_ip
from extensions import valid_csrf_token
from routes.superadmin import _superadmin_gate
from services import billing as billing_service
from services import commercial_plans as plans_svc
from services import platform as platform_service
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


def _common_ctx(active_tab: str) -> dict[str, Any]:
    user, expires_at = _platform_current_user()
    return {
        "superadmin": user,
        "session_expires_at": expires_at,
        "active_tab": active_tab,
        "commercial_statuses": subs_svc.COMMERCIAL_STATUSES,
        "operational_statuses": subs_svc.OPERATIONAL_STATUSES,
        "billing_periods": plans_svc.BILLING_PERIODS,
        "format_cents": plans_svc.format_cents_ars,
        "message": request.args.get("message", ""),
        "error": request.args.get("error", ""),
        "form_idempotency_key": uuid.uuid4().hex,
    }


def _redirect_detail(subscription_id: int, *, message: str = ""):
    from routes.superadmin_plans import _redirect_msg

    return _redirect_msg(
        "superadmin_subscription_detail", subscription_id=subscription_id, message=message
    )


def _redirect_detail_error(subscription_id: int, error: str):
    from routes.superadmin_plans import _redirect_msg

    return _redirect_msg(
        "superadmin_subscription_detail", subscription_id=subscription_id, error=error
    )


def _parse_optional_int(raw: Any) -> int | None:
    text = str(raw or "").strip()
    return int(text) if text.isdigit() else None


def _form_idempotency_key() -> str:
    return str(request.form.get("idempotency_key") or "").strip() or uuid.uuid4().hex


def subscriptions_index():
    denied = _superadmin_gate()
    if denied:
        return denied
    filters = {
        "q": request.args.get("q", ""),
        "commercial_status": request.args.get("commercial_status", ""),
        "operational_status": request.args.get("operational_status", ""),
        "business_id": request.args.get("business_id", ""),
    }
    clean = {k: v for k, v in filters.items() if v}
    subscriptions = subs_svc.list_subscriptions(clean)
    ctx = _common_ctx("subscriptions")
    ctx.update(
        {
            "subscriptions": subscriptions,
            "filters": filters,
            "plans": [
                p
                for p in plans_svc.list_plans({})
                if p["status"] == "active"
                and p.get("available_for_new")
                and p.get("current_version")
            ],
            "businesses": platform_service.list_businesses_for_platform(),
            "promotions": plans_svc.list_promotions(status="active"),
        }
    )
    return render_template("superadmin_subscriptions.html", **ctx)


def subscriptions_create():
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    business_id = _parse_optional_int(request.form.get("business_id"))
    plan_id = _parse_optional_int(request.form.get("plan_id"))
    if business_id is None or plan_id is None:
        from routes.superadmin_plans import _redirect_msg

        return _redirect_msg(
            "superadmin_subscriptions", error="Seleccioná un comercio y un plan válidos."
        )
    use_trial_raw = str(request.form.get("use_trial") or "").strip()
    use_trial: bool | None = None
    if use_trial_raw == "1":
        use_trial = True
    elif use_trial_raw == "0":
        use_trial = False
    try:
        sub = subs_svc.create_subscription(
            business_id,
            plan_id,
            _actor(),
            promotion_id=_parse_optional_int(request.form.get("promotion_id")),
            business_condition_id=_parse_optional_int(request.form.get("business_condition_id")),
            use_trial=use_trial,
            operational_status=str(request.form.get("operational_status") or "enabled").strip(),
            idempotency_key=_form_idempotency_key(),
            notes=str(request.form.get("notes") or ""),
        )
    except subs_svc.SubscriptionError as exc:
        from routes.superadmin_plans import _redirect_msg

        return _redirect_msg("superadmin_subscriptions", error=str(exc))
    return _redirect_detail(
        sub["id"], message=f"Suscripción #{sub['id']} creada ({sub['commercial_status_label']})."
    )


def subscription_detail(subscription_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    sub = subs_svc.get_subscription(subscription_id)
    if not sub:
        abort(404)
    ctx = _common_ctx("subscriptions")
    ctx.update(
        {
            "subscription": sub,
            "events": sub.get("events", []),
            "billing_contract": subs_svc.get_subscription_billing_contract(subscription_id),
            "plans": [
                p
                for p in plans_svc.list_plans({})
                if p["status"] == "active"
                and p.get("available_for_new")
                and p.get("current_version")
            ],
            "promotions": plans_svc.list_promotions(status="active"),
            "business_conditions": plans_svc.list_business_conditions(
                business_id=sub["business_id"]
            ),
            "charge_eligibility": billing_service.get_charge_eligibility(subscription_id),
            "subscription_charges": billing_service.list_charges(
                {"subscription_id": subscription_id}
            ),
            "event_type_labels": billing_service.EVENT_TYPE_LABELS,
            "charge_statuses": billing_service.CHARGE_STATUS_LABELS,
            "charge_types": billing_service.CHARGE_TYPE_LABELS,
            "waived_reason_labels": billing_service.WAIVED_REASON_LABELS,
            "setup_policy_labels": billing_service.SETUP_POLICY_LABELS,
            "period_state_labels": {
                "charged": "Cargado",
                "eligible": "Elegible",
                "not_eligible": "No elegible",
            },
            "period_reason_labels": {
                "already_charged": "Ya cargado",
                "trial": "Periodo de prueba",
                "canceled": "Cancelado",
                "zero_price": "Precio cero",
                "overlap": "Solapa con otro cargo",
                "no_paid_event": "Sin evento pago",
                "eligible": "Elegible para emitir",
            },
        }
    )
    return render_template("superadmin_subscription_detail.html", **ctx)


def subscription_change_plan(subscription_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    new_plan_id = _parse_optional_int(request.form.get("new_plan_id"))
    if new_plan_id is None:
        return _redirect_detail_error(subscription_id, "Seleccioná un plan válido.")
    try:
        subs_svc.change_subscription_plan(
            subscription_id,
            new_plan_id,
            _actor(),
            promotion_id=_parse_optional_int(request.form.get("promotion_id")),
            business_condition_id=_parse_optional_int(request.form.get("business_condition_id")),
            reason=str(request.form.get("reason") or ""),
            idempotency_key=_form_idempotency_key(),
        )
    except subs_svc.SubscriptionNotFoundError:
        abort(404)
    except subs_svc.SubscriptionError as exc:
        return _redirect_detail_error(subscription_id, str(exc))
    return _redirect_detail(subscription_id, message="Plan actualizado.")


def _run_action(subscription_id: int, action):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        action()
    except subs_svc.SubscriptionNotFoundError:
        abort(404)
    except subs_svc.SubscriptionError as exc:
        return _redirect_detail_error(subscription_id, str(exc))
    return _redirect_detail(subscription_id, message="Operación registrada.")


def subscription_renew(subscription_id: int):
    return _run_action(
        subscription_id,
        lambda: subs_svc.renew_subscription(
            subscription_id,
            _actor(),
            reason=str(request.form.get("reason") or ""),
            idempotency_key=_form_idempotency_key(),
        ),
    )


def subscription_expire(subscription_id: int):
    def _act() -> None:
        subs_svc.expire_subscription(
            subscription_id,
            _actor(),
            to_status=str(request.form.get("to_status") or "expired").strip(),
            reason=str(request.form.get("reason") or ""),
            idempotency_key=_form_idempotency_key(),
        )

    return _run_action(subscription_id, _act)


def subscription_reactivate(subscription_id: int):
    return _run_action(
        subscription_id,
        lambda: subs_svc.reactivate_subscription(
            subscription_id,
            _actor(),
            reason=str(request.form.get("reason") or ""),
            idempotency_key=_form_idempotency_key(),
        ),
    )


def subscription_cancel(subscription_id: int):
    return _run_action(
        subscription_id,
        lambda: subs_svc.cancel_subscription(
            subscription_id,
            _actor(),
            reason=str(request.form.get("reason") or ""),
            idempotency_key=_form_idempotency_key(),
        ),
    )


def subscription_operational_status(subscription_id: int):
    def _act() -> None:
        subs_svc.set_operational_status(
            subscription_id,
            str(request.form.get("operational_status") or "").strip(),
            _actor(),
            reason=str(request.form.get("reason") or ""),
            idempotency_key=_form_idempotency_key(),
        )

    return _run_action(subscription_id, _act)


def register(app) -> None:
    """Registra las rutas de suscripciones comerciales del superadmin."""
    app.add_url_rule(
        "/superadmin/suscripciones",
        endpoint="superadmin_subscriptions",
        view_func=subscriptions_index,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/suscripciones/crear",
        endpoint="superadmin_subscriptions_create",
        view_func=subscriptions_create,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/suscripciones/<int:subscription_id>",
        endpoint="superadmin_subscription_detail",
        view_func=subscription_detail,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/suscripciones/<int:subscription_id>/cambiar-plan",
        endpoint="superadmin_subscription_change_plan",
        view_func=subscription_change_plan,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/suscripciones/<int:subscription_id>/renovar",
        endpoint="superadmin_subscription_renew",
        view_func=subscription_renew,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/suscripciones/<int:subscription_id>/vencer",
        endpoint="superadmin_subscription_expire",
        view_func=subscription_expire,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/suscripciones/<int:subscription_id>/reactivar",
        endpoint="superadmin_subscription_reactivate",
        view_func=subscription_reactivate,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/suscripciones/<int:subscription_id>/cancelar",
        endpoint="superadmin_subscription_cancel",
        view_func=subscription_cancel,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/suscripciones/<int:subscription_id>/estado-operativo",
        endpoint="superadmin_subscription_operational_status",
        view_func=subscription_operational_status,
        methods=["POST"],
    )
