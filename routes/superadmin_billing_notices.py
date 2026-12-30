"""Consola de avisos financieros de plataforma."""

from datetime import UTC, datetime
from uuid import uuid4

from flask import abort, redirect, render_template, request, session, url_for

from routes.superadmin import _superadmin_gate
from routes.superadmin_billing import _actor, _csrf
from services import billing, billing_notices
from services.billing_notice_policy import ARGENTINA, ExceptionRule, NoticePolicy


def _gate():
    denied = _superadmin_gate()
    if denied:
        return denied
    if session.get("delegated_token"):
        abort(403)
    return None


def _local_date(raw: str) -> datetime:
    value = datetime.fromisoformat(raw)
    if value.tzinfo is not None:
        raise ValueError("Ingrese una fecha local sin zona")
    return value.replace(tzinfo=ARGENTINA).astimezone(UTC)


def panel():
    denied = _gate()
    if denied:
        return denied
    page = max(1, request.args.get("page", 1, type=int))
    business = request.args.get("business_id", type=int)
    now = datetime.now(UTC)
    data = billing_notices.panel_data(now, page)
    history = billing_notices.business_history(business) if business else None
    simulation = billing_notices.simulate_suspension(business, now) if business else None
    return render_template(
        "superadmin_billing_notices.html",
        data=data,
        page=page,
        business=business,
        history=history,
        simulation=simulation,
        operation_key=uuid4().hex,
        now_local=now.astimezone(ARGENTINA).strftime("%Y-%m-%dT%H:%M"),
        format_datetime=billing.format_datetime_argentina,
        message=request.args.get("message", ""),
    )


def save_policy():
    denied = _gate()
    if denied:
        return denied
    _csrf()
    try:
        offsets = tuple(int(x.strip()) for x in request.form["offsets"].split(","))
        if not offsets or any(abs(x) > 365 for x in offsets):
            raise ValueError("Los desplazamientos deben estar entre -365 y 365")
        policy = NoticePolicy(
            offsets=offsets,
            grace_days=int(request.form["grace_days"]),
            version=int(request.form["version"]) + 1,
            suspend_automatically=request.form.get("suspend_automatically") == "on",
            reactivate_automatically=request.form.get("reactivate_automatically") == "on",
        )
        billing_notices.update_policy(policy, _actor(), request.form["reason"])
    except (ValueError, KeyError) as exc:
        abort(400, description=str(exc))
    return redirect(url_for("superadmin_billing_notices", message="Política guardada"))


def save_rule(business_id: int):
    denied = _gate()
    if denied:
        return denied
    _csrf()
    try:
        charge = request.form.get("charge_id", "").strip()
        end = request.form.get("ends_at", "").strip()
        extension = request.form.get("extended_due_at", "").strip()
        rule = ExceptionRule(
            starts_at=_local_date(request.form["starts_at"]),
            ends_at=_local_date(end) if end else None,
            charge_id=int(charge) if charge else None,
            protect_suspension=request.form.get("protect_suspension") == "on",
            suppress_notices=request.form.get("suppress_notices") == "on",
            extended_due_at=_local_date(extension) if extension else None,
        )
        billing_notices.add_rule(
            business_id, rule, _actor(), request.form["reason"], request.form["operation_key"]
        )
    except (ValueError, KeyError) as exc:
        abort(400, description=str(exc))
    return redirect(url_for("superadmin_billing_notices", business_id=business_id))


def save_contact(business_id: int):
    denied = _gate()
    if denied:
        return denied
    _csrf()
    if request.form.get("verified") != "on":
        abort(400, description="Confirme la verificación y el consentimiento del contacto")
    try:
        billing_notices.save_contact(
            business_id,
            request.form.get("email", ""),
            request.form.get("phone", ""),
            request.form.get("template", ""),
            request.form.get("language", "es_AR"),
            _actor(),
            request.form["reason"],
            request.form["operation_key"],
        )
    except (ValueError, KeyError) as exc:
        abort(400, description=str(exc))
    return redirect(url_for("superadmin_billing_notices", business_id=business_id))


def change_hold(business_id: int):
    denied = _gate()
    if denied:
        return denied
    _csrf()
    if request.form.get("confirm") != "on" or request.form.get("action") not in (
        "suspend",
        "reactivate",
    ):
        abort(400, description="Confirme la operación")
    try:
        billing_notices.transition_hold(
            business_id,
            suspend=request.form["action"] == "suspend",
            automatic=False,
            actor=_actor(),
            reason=request.form["reason"],
            operation_key=request.form["operation_key"],
            now=datetime.now(UTC),
        )
    except (ValueError, KeyError) as exc:
        abort(400, description=str(exc))
    return redirect(url_for("superadmin_billing_notices", business_id=business_id))


def register(app):
    app.add_url_rule(
        "/superadmin/vencimientos/<int:business_id>/estado",
        "superadmin_notice_hold",
        change_hold,
        methods=["POST"],
    )
    app.add_url_rule("/superadmin/vencimientos", "superadmin_billing_notices", panel)
    app.add_url_rule(
        "/superadmin/vencimientos/politica",
        "superadmin_notice_policy",
        save_policy,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/vencimientos/<int:business_id>/excepcion",
        "superadmin_notice_rule",
        save_rule,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/vencimientos/<int:business_id>/contacto",
        "superadmin_notice_contact",
        save_contact,
        methods=["POST"],
    )
