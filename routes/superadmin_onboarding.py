"""Platform-only business setup wizard."""

from __future__ import annotations

import logging
import secrets
from urllib.parse import quote

from flask import abort, redirect, render_template, request, session, url_for

from application.platform import _platform_current_user
from application.public_urls import public_url
from application.qr_code import generate_qr_code
from application.requests import get_client_ip
from extensions import valid_csrf_token
from routes.superadmin import _superadmin_gate
from services import business_onboarding as onboarding
from services import platform as platform_service

logger = logging.getLogger(__name__)


def _actor():
    user, _ = _platform_current_user()
    if user is None:
        abort(403)
    return {"id": user["id"], "email": user["email"], "ip": get_client_ip()}


def _csrf():
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        abort(403)
    if not valid_csrf_token(request.form.get("csrf_token")):
        abort(400)


def _redirect_error(business_id: int, step: int, message: str):
    return redirect(
        url_for("superadmin_onboarding_detail", business_id=business_id, step=step)
        + "&error="
        + quote(message)
    )


def _deliver_invitation(business_id: int, invitation: dict) -> bool:
    from app import send_approved_invitation_email

    try:
        delivery = send_approved_invitation_email(
            invitation["email"],
            invitation["business_name"],
            public_url(invitation["url"]),
            invitation["expires_at"],
            platform_service.invitation_lifetime_hours(),
        )
        if delivery is not None and not delivery[0]:
            raise RuntimeError("Invitación no entregada")
    except Exception:
        logger.exception("La invitación del comercio %s no pudo enviarse", business_id)
        return False
    return True


def new_business():
    denied = _superadmin_gate()
    if denied:
        return denied
    if request.method == "GET":
        session["onboarding_creation_key"] = secrets.token_hex(16)
        return render_template(
            "superadmin_onboarding.html",
            new=True,
            creation_key=session["onboarding_creation_key"],
            superadmin=_actor(),
            error="",
            state={},
            step=1,
        )
    _csrf()
    key = request.form.get("creation_key", "")
    if key != session.get("onboarding_creation_key"):
        abort(400)
    try:
        result = onboarding.create_draft(dict(request.form), key, _actor())
    except onboarding.OnboardingError as exc:
        return render_template(
            "superadmin_onboarding.html",
            new=True,
            creation_key=key,
            superadmin=_actor(),
            error=str(exc),
            state=dict(request.form),
            step=1,
        ), 400
    return redirect(
        url_for("superadmin_onboarding_detail", business_id=result["business_id"], step=2)
    )


def detail(business_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    try:
        state = onboarding.load(business_id)
    except onboarding.OnboardingError:
        abort(404)
    step = request.args.get("step", state["current_step"], type=int)
    if not 1 <= step <= onboarding.MAX_STEP:
        abort(404)
    return render_template(
        "superadmin_onboarding.html",
        new=False,
        superadmin=_actor(),
        state=state,
        step=step,
        checks=onboarding.checklist(state),
        error=request.args.get("error", ""),
        message=request.args.get("message", ""),
        public_business_url=public_url(f"/b/{state['slug']}"),
        qr_code=generate_qr_code(public_url(f"/b/{state['slug']}"))
        if state["active"] and not state["pending"]
        else None,
    )


def save(business_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    step = request.form.get("step", type=int)
    if step is None or not 1 <= step <= onboarding.MAX_STEP:
        abort(400)
    try:
        onboarding.load(business_id)
        actor = _actor()
        invitation_to_send = None
        if step == 1:
            onboarding.save_commercial(business_id, dict(request.form), actor)
        elif step == 2:
            onboarding.save_preference(business_id, actor, mode=request.form.get("mode", ""))
        elif step == 5:
            schedules = []
            for day in range(7):
                opened = request.form.get(f"open_{day}") == "on"
                schedules.append(
                    {
                        "day_of_week": day,
                        "is_open": opened,
                        "morning_start": request.form.get(f"morning_start_{day}") or None
                        if opened
                        else None,
                        "morning_end": request.form.get(f"morning_end_{day}") or None
                        if opened
                        else None,
                        "afternoon_start": request.form.get(f"afternoon_start_{day}") or None
                        if opened
                        else None,
                        "afternoon_end": request.form.get(f"afternoon_end_{day}") or None
                        if opened
                        else None,
                    }
                )
            onboarding.save_hours(
                business_id,
                actor,
                schedules,
                request.form.get("slot_duration"),
                request.form.get("break_between_slots"),
            )
        elif step == 6:
            invitation_choice = request.form.get("invitation", "")
            if invitation_choice not in {"send", "later"}:
                raise onboarding.OnboardingError("Elegí cuándo enviar la invitación.")
            invitation_to_send = onboarding.assign_owner(
                business_id,
                actor,
                request.form.get("owner_email", ""),
                request.form.get("responsible_name", ""),
                invite_on_publish=invitation_choice == "send",
            )
        destination = min(step + 1, onboarding.MAX_STEP)
        if request.form.get("action") == "later":
            destination = step
        onboarding.save_preference(business_id, actor, step=destination)
    except (onboarding.OnboardingError, ValueError) as exc:
        return _redirect_error(business_id, step, str(exc))
    if invitation_to_send and not _deliver_invitation(business_id, invitation_to_send):
        return _redirect_error(
            business_id,
            step,
            "Responsable asignado; la invitación no se entregó. Reenviála desde la ficha.",
        )
    if request.form.get("action") == "later":
        return redirect(url_for("superadmin_negocios_detalle", business_id=business_id))
    return redirect(
        url_for("superadmin_onboarding_detail", business_id=business_id, step=destination)
    )


def service(business_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        onboarding.save_service(
            business_id,
            _actor(),
            service_id=request.form.get("service_id", type=int),
            name=request.form.get("name", ""),
            price=request.form.get("price", ""),
            duration=request.form.get("duration", ""),
            description=request.form.get("description", ""),
            active=request.form.get("active") == "on",
            remove=request.form.get("action") == "remove",
        )
    except onboarding.OnboardingError as exc:
        return _redirect_error(business_id, 4, str(exc))
    return redirect(url_for("superadmin_onboarding_detail", business_id=business_id, step=4))


def resource(business_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        onboarding.save_resource(
            business_id,
            _actor(),
            resource_id=request.form.get("resource_id", type=int),
            name=request.form.get("name", ""),
            active=request.form.get("active") == "on",
            remove=request.form.get("action") == "remove",
        )
    except onboarding.OnboardingError as exc:
        return _redirect_error(business_id, 4, str(exc))
    return redirect(url_for("superadmin_onboarding_detail", business_id=business_id, step=4))


def publish(business_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    if request.form.get("confirm") != "publish":
        return _redirect_error(business_id, 7, "Confirmá la publicación del comercio.")
    try:
        result = onboarding.publish(business_id, _actor())
    except onboarding.OnboardingError as exc:
        return _redirect_error(business_id, 7, str(exc))
    invitation = result["invitation"]
    if invitation and not _deliver_invitation(business_id, invitation):
        return redirect(
            url_for("superadmin_negocios_detalle", business_id=business_id)
            + "?error=Comercio publicado; la invitación no se entregó. Reenviála desde esta ficha."
        )
    return redirect(
        url_for("superadmin_negocios_detalle", business_id=business_id)
        + "?message=Comercio publicado."
    )
