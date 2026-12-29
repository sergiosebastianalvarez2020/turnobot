"""Rutas de superadministrador para el catálogo comercial de planes y precios."""

from __future__ import annotations

from urllib.parse import quote

from flask import abort, redirect, render_template, request, url_for

from application.platform import _platform_current_user
from application.requests import get_client_ip
from extensions import valid_csrf_token
from routes.superadmin import _superadmin_gate
from services import commercial_plans as plans_svc
from services import platform as platform_service


def _actor() -> dict:
    user, _ = _platform_current_user()
    if user is None:
        abort(403)
    return {"id": user["id"], "email": user["email"], "ip": get_client_ip()}


def _csrf() -> None:
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        abort(403)
    if not valid_csrf_token(request.form.get("csrf_token")):
        abort(400)


def _common_ctx(active_tab: str) -> dict:
    user, expires_at = _platform_current_user()
    return {
        "superadmin": user,
        "session_expires_at": expires_at,
        "active_tab": active_tab,
        "billing_periods": plans_svc.BILLING_PERIODS,
        "service_modes": plans_svc.SERVICE_MODES,
        "plan_statuses": plans_svc.PLAN_STATUSES,
        "discount_types": plans_svc.DISCOUNT_TYPES,
        "condition_types": plans_svc.CONDITION_TYPES,
        "feature_catalog": plans_svc.FEATURE_CATALOG,
        "message": request.args.get("message", ""),
        "error": request.args.get("error", ""),
    }


def _redirect_msg(endpoint: str, *, message: str = "", error: str = "", **values):
    target = url_for(endpoint, **values)
    sep = "&" if "?" in target else "?"
    if message:
        return redirect(f"{target}{sep}message={quote(message)}")
    if error:
        return redirect(f"{target}{sep}error={quote(error)}")
    return redirect(target)


def plans_index():
    denied = _superadmin_gate()
    if denied:
        return denied
    filters = {
        "q": request.args.get("q", ""),
        "status": request.args.get("status", ""),
        "billing_period": request.args.get("billing_period", ""),
        "service_mode": request.args.get("service_mode", ""),
        "available_only": request.args.get("available_only", ""),
    }
    plans = plans_svc.list_plans(filters)
    compare_plans = [p for p in plans if p["current_version"] is not None]
    ctx = _common_ctx("plans")
    ctx.update({"plans": plans, "compare_plans": compare_plans, "filters": filters})
    return render_template("superadmin_plans.html", **ctx)


def plans_create():
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        plan = plans_svc.create_plan(dict(request.form), _actor())
    except plans_svc.CommercialError as exc:
        return _redirect_msg("superadmin_plans", error=str(exc))
    return _redirect_msg(
        "superadmin_plan_detail", plan_id=plan["id"], message=f"Plan '{plan['name']}' creado (v1)."
    )


def plan_detail(plan_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    plan = plans_svc.get_plan_detail(plan_id)
    if not plan:
        abort(404)
    ctx = _common_ctx("plans")
    ctx.update({"plan": plan})
    return render_template("superadmin_plan_detail.html", **ctx)


def plan_update(plan_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        result = plans_svc.update_plan_and_version(plan_id, dict(request.form), _actor())
    except plans_svc.CommercialNotFoundError:
        abort(404)
    except plans_svc.CommercialError as exc:
        return _redirect_msg("superadmin_plan_detail", plan_id=plan_id, error=str(exc))
    msg = (
        f"Plan actualizado con nueva versión v{result['current_version']['version_number']}."
        if result.get("version_created")
        else "Datos del plan actualizados."
    )
    return _redirect_msg("superadmin_plan_detail", plan_id=plan_id, message=msg)


def plan_status(plan_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    new_status = str(request.form.get("status") or "").strip()
    if new_status == "archived" and request.form.get("confirm_archive") != "1":
        return _redirect_msg(
            "superadmin_plan_detail",
            plan_id=plan_id,
            error="Confirmá el archivado del plan antes de continuar.",
        )
    try:
        plan = plans_svc.set_plan_status(
            plan_id, new_status, _actor(), reason=request.form.get("reason", "")
        )
    except plans_svc.CommercialNotFoundError:
        abort(404)
    except plans_svc.CommercialError as exc:
        return _redirect_msg("superadmin_plan_detail", plan_id=plan_id, error=str(exc))
    return _redirect_msg(
        "superadmin_plan_detail",
        plan_id=plan_id,
        message=f"Estado del plan actualizado a '{plan['status_label']}'.",
    )


def promotions_index():
    denied = _superadmin_gate()
    if denied:
        return denied
    status_filter = request.args.get("status", "")
    promotions = plans_svc.list_promotions(status=status_filter or None)
    plans = plans_svc.list_plans({})
    ctx = _common_ctx("promotions")
    ctx.update({"promotions": promotions, "plans": plans, "status_filter": status_filter})
    return render_template("superadmin_plans_promotions.html", **ctx)


def promotions_create():
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        promo = plans_svc.create_promotion(dict(request.form), _actor())
    except plans_svc.CommercialError as exc:
        return _redirect_msg("superadmin_plans_promotions", error=str(exc))
    return _redirect_msg(
        "superadmin_plans_promotions", message=f"Promoción '{promo['code']}' creada."
    )


def promotions_status(promo_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    new_status = str(request.form.get("status") or "").strip()
    try:
        promo = plans_svc.set_promotion_status(promo_id, new_status, _actor())
    except plans_svc.CommercialNotFoundError:
        abort(404)
    except plans_svc.CommercialError as exc:
        return _redirect_msg("superadmin_plans_promotions", error=str(exc))
    return _redirect_msg(
        "superadmin_plans_promotions",
        message=f"Promoción '{promo['code']}' actualizada a {promo['status_label']}.",
    )


def conditions_index():
    denied = _superadmin_gate()
    if denied:
        return denied
    business_id_raw = str(request.args.get("business_id") or "").strip()
    business_id = int(business_id_raw) if business_id_raw.isdigit() else None
    conditions = plans_svc.list_business_conditions(business_id=business_id)
    plans = plans_svc.list_plans({})
    businesses = platform_service.list_businesses_for_platform()
    promotions = plans_svc.list_promotions(status="active")

    simulation = None
    sim_plan_id = str(request.args.get("sim_plan_id") or "").strip()
    if sim_plan_id.isdigit():
        sim_plan = plans_svc.get_plan_detail(int(sim_plan_id))
        if sim_plan and sim_plan.get("current_version"):
            sim_promo_id = str(request.args.get("sim_promo_id") or "").strip()
            sim_cond_id = str(request.args.get("sim_cond_id") or "").strip()
            promo_obj = (
                plans_svc.get_promotion(int(sim_promo_id)) if sim_promo_id.isdigit() else None
            )
            cond_obj = (
                plans_svc.get_business_condition(int(sim_cond_id))
                if sim_cond_id.isdigit()
                else None
            )
            simulation = plans_svc.calculate_effective_offer(
                sim_plan["current_version"], promotion=promo_obj, business_condition=cond_obj
            )

    ctx = _common_ctx("conditions")
    ctx.update(
        {
            "conditions": conditions,
            "plans": plans,
            "businesses": businesses,
            "promotions": promotions,
            "filter_business_id": business_id,
            "simulation": simulation,
        }
    )
    return render_template("superadmin_plans_conditions.html", **ctx)


def conditions_create():
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        cond = plans_svc.create_business_condition(dict(request.form), _actor())
    except plans_svc.CommercialError as exc:
        return _redirect_msg("superadmin_plans_conditions", error=str(exc))
    return _redirect_msg(
        "superadmin_plans_conditions",
        message=f"Condición especial #{cond['id']} registrada para {cond['business_name']}.",
    )


def conditions_status(condition_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    new_status = str(request.form.get("status") or "").strip()
    try:
        cond = plans_svc.set_business_condition_status(condition_id, new_status, _actor())
    except plans_svc.CommercialNotFoundError:
        abort(404)
    except plans_svc.CommercialError as exc:
        return _redirect_msg("superadmin_plans_conditions", error=str(exc))
    return _redirect_msg(
        "superadmin_plans_conditions",
        message=f"Condición #{cond['id']} actualizada a {cond['status_label']}.",
    )


def register(app) -> None:
    """Registra las rutas comerciales de planes y precios en el superadmin."""
    app.add_url_rule(
        "/superadmin/planes", endpoint="superadmin_plans", view_func=plans_index, methods=["GET"]
    )
    app.add_url_rule(
        "/superadmin/planes/crear",
        endpoint="superadmin_plans_create",
        view_func=plans_create,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/planes/<int:plan_id>",
        endpoint="superadmin_plan_detail",
        view_func=plan_detail,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/planes/<int:plan_id>/guardar",
        endpoint="superadmin_plan_update",
        view_func=plan_update,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/planes/<int:plan_id>/estado",
        endpoint="superadmin_plan_status",
        view_func=plan_status,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/planes/promociones",
        endpoint="superadmin_plans_promotions",
        view_func=promotions_index,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/planes/promociones/crear",
        endpoint="superadmin_plans_promotions_create",
        view_func=promotions_create,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/planes/promociones/<int:promo_id>/estado",
        endpoint="superadmin_plans_promotions_status",
        view_func=promotions_status,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/planes/condiciones",
        endpoint="superadmin_plans_conditions",
        view_func=conditions_index,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/planes/condiciones/crear",
        endpoint="superadmin_plans_conditions_create",
        view_func=conditions_create,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/planes/condiciones/<int:condition_id>/estado",
        endpoint="superadmin_plans_conditions_status",
        view_func=conditions_status,
        methods=["POST"],
    )
