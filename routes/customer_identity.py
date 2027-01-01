"""Private customer account endpoints; identities never come from JSON or model arguments."""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import date, time
from typing import Any

from flask import g, jsonify, render_template, request, session

from database.customer_identity import is_identity_enabled
from database.database import get_connection
from services.identity import config, sessions
from services.identity.authorization import AuthorizationError, customer
from services.identity.business_customers import get_business_customer
from services.identity.consent import grant_consent, has_consent
from services.legal_acceptance import PRIVACY_VERSION

logger = logging.getLogger(__name__)

_OPERATION_MESSAGES = {
    "invalid_date": "La fecha elegida no es válida.",
    "past_date": "Elegí una fecha futura.",
    "closed_day": "El comercio no atiende ese día.",
    "invalid_time": "Ese horario no está disponible. Elegí otro de la lista.",
    "past_time": "Ese horario ya pasó.",
    "occupied": "Ese horario acaba de ocuparse. Elegí otro.",
    "contact_limit": "Alcanzaste el límite de turnos activos para este contacto.",
    "busy": "La agenda está ocupada. Intentá nuevamente en unos momentos.",
}


def _operation_rejected(kind: str, reason: str | None):
    code = reason if reason in _OPERATION_MESSAGES else "operation_conflict"
    logger.info("customer_operation_rejected kind=%s code=%s", kind, code)
    return jsonify(
        {
            "success": False,
            "code": code,
            "error": _OPERATION_MESSAGES.get(
                code,
                "No se pudo completar la operación. Actualizá tus turnos e intentá nuevamente.",
            ),
        }
    ), 409


def business_id() -> int | None:
    return getattr(g, "business_id", None)


def set_cookies(response: Any, credentials: sessions.Credentials) -> None:
    age = (
        max(0, int((credentials.expires - sessions.now()).total_seconds()))
        if credentials.remembered
        else None
    )
    for name, value, http_only in [
        (sessions.SESSION_COOKIE, credentials.token, True),
        (sessions.DEVICE_COOKIE, credentials.device, True),
        (sessions.CSRF_COOKIE, credentials.csrf, False),
    ]:
        response.set_cookie(
            name, value, max_age=age, secure=True, httponly=http_only, samesite="Lax", path="/"
        )
    response.headers["Cache-Control"] = "no-store"


def clear_cookies(response: Any) -> None:
    for key in [
        "verified_identity",
        "customer_pending_action",
        "customer_chat_operation",
        "anonymous_chat_tokens",
        "customer_booking_receipts",
        "customer_otp_challenges",
    ]:
        session.pop(key, None)
    for name in [sessions.SESSION_COOKIE, sessions.DEVICE_COOKIE, sessions.CSRF_COOKIE]:
        response.delete_cookie(
            name, path="/", secure=True, httponly=name != sessions.CSRF_COOKIE, samesite="Lax"
        )


def _error(reason: str, status: int = 401):
    return jsonify(
        {"success": False, "code": reason, "error": "Verificá tu identidad para continuar."}
    ), status


def profile(slug: str):
    db = get_connection()
    try:
        bid = business_id()
        enabled = bid is not None and is_identity_enabled(db, bid) and config.load(db)["enabled"]
        principal = customer(db, bid) if enabled else None
        if principal is None or bid is None:
            return jsonify({"authenticated": False, "enabled": enabled})
        channels = {
            r[0]: r[1]
            for r in db.execute(
                "SELECT channel,normalized_value FROM customer_channels WHERE customer_id=? AND status='active' AND verified_at IS NOT NULL AND is_shared=FALSE",
                (principal.customer_id,),
            ).fetchall()
        }
        # A booking contact is a convenience only: it never verifies a channel.
        if not channels.get("phone"):
            contact = db.execute(
                "SELECT phone FROM appointments WHERE business_id=? AND customer_id=? "
                "AND phone IS NOT NULL AND phone<>'' ORDER BY created_at DESC,id DESC LIMIT 1",
                (bid, principal.customer_id),
            ).fetchone()
            if contact:
                channels["phone"] = contact[0]
        link = get_business_customer(db, bid, principal.customer_id)
        devices = [
            {
                "id": r[0],
                "label": r[1],
                "shared": bool(r[2]),
                "current": r[0] == principal.device_id,
            }
            for r in db.execute(
                "SELECT id,label,is_shared_context FROM trusted_devices WHERE customer_id=? AND revoked_at IS NULL AND expires_at>?",
                (principal.customer_id, sessions.stamp(sessions.now())),
            ).fetchall()
        ]
        sessions.resolve(
            db,
            request.cookies.get(sessions.SESSION_COOKIE, ""),
            request.cookies.get(sessions.DEVICE_COOKIE, ""),
            touch=True,
        )
        db.commit()
        return jsonify(
            {
                "authenticated": True,
                "enabled": True,
                "name": principal.display_name,
                "phone": channels.get("phone", ""),
                "email": channels.get("email", ""),
                "linked": bool(link and link["link_status"] == "verified"),
                "consent_required": not has_consent(
                    db, principal.customer_id, "identity_link", bid
                ),
                "devices": devices,
                "rotation_due": (sessions.now() - principal.created_at).total_seconds()
                >= config.load(db)["rotate_hours"] * 3600,
            }
        )
    except AuthorizationError as exc:
        return _error(str(exc), 403)
    finally:
        db.close()


def account(slug: str):
    from flask import abort

    from application.frontend import build_public_frontend_config
    from database.database import get_business_settings_scoped
    from services import visual_identity

    bid = business_id()
    if bid is None:
        abort(404)
    settings = get_business_settings_scoped(bid)
    frontend = build_public_frontend_config(
        visual_identity.effective_public_settings(bid, settings)
    )
    return render_template(
        "customer_account.html",
        business=getattr(g, "current_business", None),
        public_frontend_config=frontend,
    )


_RISKY_SESSION_ACTIONS = {"revoke_others", "revoke_all", "revoke_device"}


def _rotate_customer_session(db, response):
    credentials = sessions.rotate(
        db,
        request.cookies[sessions.SESSION_COOKIE],
        request.cookies[sessions.DEVICE_COOKIE],
        request.headers.get("X-Customer-CSRF", ""),
    )
    set_cookies(response, credentials)


def _clear_customer_session(principal, db, response):
    sessions.revoke_device(db, principal.customer_id, principal.device_id)
    clear_cookies(response)
    for key in (
        "verified_identity",
        "customer_pending_action",
        "customer_chat_operation",
        "anonymous_chat_tokens",
        "customer_booking_receipts",
    ):
        session.pop(key, None)


def _revoke_customer_sessions(db, principal, data, action, response):
    if action in {"revoke_all", "revoke_others"}:
        except_device = principal.device_id if action == "revoke_others" else None
        sessions.revoke_all(db, principal.customer_id, except_device=except_device)
        if action == "revoke_all":
            clear_cookies(response)
        return response, None

    device_id = data.get("device_id")
    if type(device_id) is not int:
        return None, _error("invalid_device", 400)
    sessions.revoke_device(db, principal.customer_id, device_id)
    if device_id == principal.device_id:
        clear_cookies(response)
    return response, None


def _grant_customer_consent(db, principal, data):
    bid = business_id()
    if bid is None or not is_identity_enabled(db, bid) or data.get("granted") is not True:
        return _error("consent_required", 400)
    grant_consent(
        db,
        principal.customer_id,
        "identity_link",
        PRIVACY_VERSION,
        business_id=bid,
        source="customer_account",
    )
    return None


def _apply_session_action(db, principal, data, action):
    response = jsonify({"success": True})
    if action == "rotate":
        _rotate_customer_session(db, response)
        return response, None
    if action in {"logout", "forget", "switch"}:
        _clear_customer_session(principal, db, response)
        return response, None
    if action == "consent":
        error = _grant_customer_consent(db, principal, data)
        return (None, error) if error is not None else (response, None)
    if action in {"revoke_all", "revoke_others", "revoke_device"}:
        return _revoke_customer_sessions(db, principal, data, action, response)
    return None, _error("invalid_action", 400)


def session_action(slug: str | None = None):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("invalid_request", 400)
    action = data.get("action")
    if not isinstance(action, str):
        return _error("invalid_action", 400)
    db = get_connection()
    try:
        db.execute("BEGIN IMMEDIATE")
        principal = customer(db, write=True, risk=action in _RISKY_SESSION_ACTIONS)
        if principal is None:
            return _error("verification_required")
        response, error = _apply_session_action(db, principal, data, action)
        if error is not None:
            return error
        db.commit()
        return response
    except ValueError as exc:
        db.rollback()
        return _error(str(exc), 403)
    finally:
        db.close()


def _visit_confirmation_summary(db, bid, appointment_id, customer_id):
    from services.domicilio_visit_confirmations import get_confirmation

    result = get_confirmation(db, bid, appointment_id, customer_id)
    if result is None:
        return None
    responded = result["responded_at"]
    return {
        "status": result["status"],
        "responded_at": responded.isoformat() if hasattr(responded, "isoformat") else responded,
    }


def _preparation_summary(db, bid, service_name):
    from services.domicilio_preparation import public_for_service_name

    return public_for_service_name(db, bid, service_name)


def _group_summary(db, bid, appointment_id, customer_id):
    from services.domicilio_group_bookings import group_for_customer

    group = group_for_customer(db, bid, appointment_id, customer_id)
    if group is None:
        return None
    return {
        "participant_count": group["participant_count"],
        "service_total_cents": group["service_total_cents"],
        "travel_cents": group["travel_cents"],
        "total_cents": group["service_total_cents"] + group["travel_cents"],
        "currency": group["currency"],
        "participants": group["participants"],
    }


def _technical_visit_summary(db, bid, appointment_id, customer_id):
    from services.domicilio_technical_visits import visit_for_customer

    visit = visit_for_customer(db, bid, appointment_id, customer_id)
    if not visit:
        return None
    for estimate in visit["estimates"]:
        for field in ("valid_until", "created_at", "responded_at"):
            value = estimate.get(field)
            if hasattr(value, "isoformat"):
                estimate[field] = value.isoformat()
        for item in estimate["items"]:
            item["quantity"] = str(item["quantity"])
    for field in ("created_at", "appointment_date", "appointment_time"):
        value = visit.get(field)
        if value is not None and hasattr(value, "isoformat"):
            visit[field] = value.isoformat()
    execution = dict(visit["execution"]) if visit.get("execution") else None
    if execution:
        for field in ("appointment_date", "appointment_time", "appointment_end"):
            value = execution.get(field)
            if value is not None and hasattr(value, "isoformat"):
                execution[field] = value.isoformat()
    return {
        "status": visit["status"],
        "problem_description": visit["problem_description"],
        "visit_fee_cents": visit["visit_fee_cents"],
        "currency": visit["currency"],
        "estimates": visit["estimates"],
        "execution": execution,
    }


def appointments(slug: str):
    db = get_connection()
    try:
        bid = business_id()
        if bid is None:
            return _error("business_not_found", 404)
        principal = customer(db, bid)
        if principal is None:
            return _error("verification_required")
        rows = db.execute(
            "SELECT id,service,appointment_date,appointment_time,appointment_end,status,modality,duration FROM appointments WHERE business_id=? AND customer_id=? ORDER BY appointment_date DESC,appointment_time DESC LIMIT 100",
            (bid, principal.customer_id),
        ).fetchall()
        return jsonify(
            {
                "success": True,
                "appointments": [
                    {
                        "id": row[0],
                        "service": row[1],
                        "date": row[2].isoformat() if isinstance(row[2], date) else row[2],
                        "time": row[3].isoformat().removesuffix(":00")
                        if isinstance(row[3], time)
                        else row[3],
                        "end": row[4].isoformat().removesuffix(":00")
                        if isinstance(row[4], time)
                        else row[4],
                        "status": row[5],
                        "duration": row[7],
                        "preparation_instructions": _preparation_summary(db, bid, row[1])
                        if row[6] == "domicilio"
                        else [],
                        "group_booking": _group_summary(db, bid, row[0], principal.customer_id),
                        "visit_confirmation": _visit_confirmation_summary(
                            db, bid, row[0], principal.customer_id
                        ),
                        "technical_visit": _technical_visit_summary(
                            db, bid, row[0], principal.customer_id
                        ),
                    }
                    for row in rows
                ],
            }
        )
    except AuthorizationError as exc:
        return _error(str(exc), 403)
    finally:
        db.close()


def available_reschedule_times(slug: str, appointment_id: int):
    raw_date = request.args.get("date", "")
    try:
        if len(raw_date) != 10 or date.fromisoformat(raw_date).isoformat() != raw_date:
            raise ValueError
    except ValueError:
        return _error("invalid_date", 400)
    db = get_connection()
    try:
        bid = business_id()
        if bid is None:
            return _error("business_not_found", 404)
        principal = customer(db, bid)
        if principal is None:
            return _error("verification_required")
        row = db.execute(
            "SELECT service,duration,resource_id,modality FROM appointments "
            "WHERE id=? AND business_id=? AND customer_id=? AND status='confirmed'",
            (appointment_id, bid, principal.customer_id),
        ).fetchone()
        if row is None:
            return _error("not_found", 404)
        service, duration, resource_id = row[0], row[1], row[2]
        modality = row[3] or "local"
        from services.domicilio_group_bookings import group_for_customer

        group = group_for_customer(db, bid, appointment_id, principal.customer_id)
        technical_execution = None
        if not group:
            from services.domicilio_technical_visits import (
                execution_for_booking,
                visit_for_customer,
            )

            technical = visit_for_customer(db, bid, appointment_id, principal.customer_id)
            if technical and technical["estimates"]:
                latest_estimate = technical["estimates"][0]
                if latest_estimate["status"] == "accepted":
                    technical_execution = execution_for_booking(
                        db, bid, int(latest_estimate["id"]), principal.customer_id
                    )
                    if technical_execution:
                        duration = int(technical_execution["execution_duration_minutes"])
        current = db.execute(
            "SELECT duration FROM services WHERE business_id=? AND name=? AND active=true",
            (bid, service),
        ).fetchone()
        if current is None or (
            not group and technical_execution is None and current[0] != duration
        ):
            return jsonify(
                {
                    "success": False,
                    "code": "service_changed",
                    "error": "La duración del servicio cambió. Contactá al comercio para reprogramar.",
                }
            ), 409
    except AuthorizationError as exc:
        return _error(str(exc), 403)
    finally:
        db.close()
    from services.appointments import get_available_times

    slots = get_available_times(
        raw_date,
        bid,
        service=service,
        resource_id=resource_id,
        modality=modality,
        duration=duration,
    )
    if group:
        from services.domicilio_group_bookings import service_intervals_fit

        conn = get_connection()
        try:
            summary = {
                "participants": [
                    {"service": item["service_name"], "duration": item["duration"]}
                    for item in group["participants"]
                ]
            }
            slots = [
                value
                for value in slots
                if service_intervals_fit(conn, bid, raw_date, value, resource_id, summary)
            ]
        finally:
            conn.close()
    return jsonify({"success": True, "date": raw_date, "times": slots})


def operation(slug: str):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("invalid_request", 400)
    db = get_connection()
    try:
        bid = business_id()
        principal = customer(db, bid, write=True)
        if principal is None:
            return _error("verification_required")
        if data.get("confirm") is not True:
            identifier = data.get("appointment_id")
            kind = data.get("operation")
            if type(identifier) is not int or kind not in {"cancel", "reschedule"}:
                return _error("invalid_operation", 400)
            row = db.execute(
                "SELECT id FROM appointments WHERE id=? AND business_id=? AND customer_id=? AND status='confirmed'",
                (identifier, bid, principal.customer_id),
            ).fetchone()
            if row is None:
                return _error("not_found", 404)
            nonce = secrets.token_urlsafe(24)
            session["customer_pending_action"] = {
                "hash": hashlib.sha256(nonce.encode()).hexdigest(),
                "business": bid,
                "customer": principal.customer_id,
                "id": identifier,
                "operation": kind,
                "date": data.get("date"),
                "time": data.get("time"),
                "expires": sessions.now().timestamp() + 300,
            }
            return jsonify({"success": True, "confirmation_required": True, "confirmation": nonce})
        pending = session.pop("customer_pending_action", None)
        confirmation_nonce = data.get("confirmation")
        if (
            not isinstance(pending, dict)
            or not isinstance(confirmation_nonce, str)
            or pending["business"] != bid
            or pending["customer"] != principal.customer_id
            or pending["expires"] < sessions.now().timestamp()
            or not secrets.compare_digest(
                pending["hash"], hashlib.sha256(confirmation_nonce.encode()).hexdigest()
            )
        ):
            return _error("confirmation_required", 409)
    except AuthorizationError as exc:
        return _error(str(exc), 403)
    finally:
        db.close()
    from services.appointments import cancel_appointment, reschedule_appointment

    try:
        if pending["operation"] == "cancel":
            success = cancel_appointment(pending["id"], None, bid)
            reason = None
        else:
            result = reschedule_appointment(
                pending["id"], pending["date"], pending["time"], None, bid
            )
            success = result["success"]
            reason = result.get("reason")
    except AuthorizationError as exc:
        return _error(str(exc), 403)
    if not success:
        return _operation_rejected(pending["operation"], reason)
    return jsonify({"success": True}), 200


def visit_confirmation(slug: str, appointment_id: int):
    from services.domicilio_visit_confirmations import confirm_for_principal, get_confirmation

    db = get_connection()
    try:
        bid = business_id()
        if bid is None:
            return _error("not_found", 404)
        principal = customer(db, bid, write=request.method == "POST")
        if principal is None:
            return _error("verification_required")
        # Session resolution can write idle timestamps. Finish that transaction
        # before the confirmation service takes its own write lock.
        db.commit()
        if request.method == "POST":
            result = confirm_for_principal(db, bid, appointment_id, principal)
        else:
            result = get_confirmation(db, bid, appointment_id, principal.customer_id)
        if result is None:
            return _error("not_found", 404)
        return jsonify(
            {
                "success": True,
                "confirmation": {
                    "status": result["status"],
                    "responded_at": result["responded_at"],
                },
            }
        )
    except AuthorizationError as exc:
        return _error(str(exc), 403)
    except ValueError:
        return _error("confirmation_unavailable", 409)
    finally:
        db.close()


def technical_estimate_response(slug: str, appointment_id: int):
    from services.domicilio_technical_visits import respond_to_estimate

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or type(data.get("estimate_id")) is not int:
        return _error("invalid_request", 400)
    db = get_connection()
    try:
        bid = business_id()
        if bid is None:
            return _error("not_found", 404)
        principal = customer(db, bid, write=True)
        if principal is None:
            return _error("verification_required")
        db.commit()
        result = respond_to_estimate(
            bid,
            appointment_id,
            principal.customer_id,
            data["estimate_id"],
            data.get("action", ""),
            data.get("clarification", ""),
        )
        return jsonify({"success": True, "estimate": result})
    except AuthorizationError as exc:
        return _error(str(exc), 403)
    except ValueError as exc:
        return _error(str(exc), 409)
    finally:
        db.close()


def reserve_technical_execution(slug: str, appointment_id: int):
    from services.appointments import create_appointment
    from services.domicilio_technical_visits import execution_for_booking, visit_for_customer

    data = request.get_json(silent=True)
    if (
        not isinstance(data, dict)
        or type(data.get("estimate_id")) is not int
        or not isinstance(data.get("date"), str)
        or not isinstance(data.get("time"), str)
        or not isinstance(data.get("idempotency_key"), str)
    ):
        return _error("invalid_request", 400)
    db = get_connection()
    try:
        bid = business_id()
        if bid is None:
            return _error("not_found", 404)
        principal = customer(db, bid, write=True)
        if principal is None:
            return _error("verification_required")
        visit = visit_for_customer(db, bid, appointment_id, principal.customer_id)
        estimate = execution_for_booking(db, bid, data["estimate_id"], principal.customer_id)
        if (
            visit is None
            or estimate is None
            or int(estimate["diagnostic_appointment_id"]) != appointment_id
        ):
            return _error("accepted_estimate_required", 409)
        source = db.execute(
            "SELECT customer_name,phone,customer_email,service,resource_id FROM appointments "
            "WHERE id=? AND business_id=? AND customer_id=? AND status='confirmed'",
            (appointment_id, bid, principal.customer_id),
        ).fetchone()
        if source is None:
            return _error("not_found", 404)
        db.commit()
        result = create_appointment(
            source["customer_name"],
            source["phone"],
            source["service"],
            data["date"],
            data["time"],
            bid,
            email=source["customer_email"],
            resource_id=source["resource_id"],
            idempotency_key=data["idempotency_key"],
            modality="domicilio",
            accepted_total_cents=int(estimate["total_cents"]),
            authenticated_customer_id=principal.customer_id,
            technical_execution_estimate_id=data["estimate_id"],
        )
        if not result.get("success"):
            return _error(str(result.get("reason") or "execution_unavailable"), 409)
        return jsonify({"success": True, "appointment_id": result["appointment_id"]})
    except AuthorizationError as exc:
        return _error(str(exc), 403)
    finally:
        db.close()


def register(app: Any) -> None:
    app.add_url_rule(
        "/b/<slug>/cliente/turnos/<int:appointment_id>/presupuesto",
        endpoint="customer_technical_estimate_response",
        view_func=technical_estimate_response,
        methods=["POST"],
    )
    app.add_url_rule(
        "/b/<slug>/cliente/turnos/<int:appointment_id>/presupuesto/ejecutar",
        endpoint="customer_technical_execution_reserve",
        view_func=reserve_technical_execution,
        methods=["POST"],
    )
    app.add_url_rule(
        "/b/<slug>/cliente/turnos/<int:appointment_id>/confirmacion-visita",
        endpoint="customer_visit_confirmation",
        view_func=visit_confirmation,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/b/<slug>/cliente", endpoint="customer_account", view_func=account, methods=["GET"]
    )
    app.add_url_rule(
        "/b/<slug>/cliente/turnos/<int:appointment_id>/horarios",
        endpoint="customer_reschedule_times",
        view_func=available_reschedule_times,
        methods=["GET"],
    )
    for path, view, methods in [
        ("identidad", profile, ["GET"]),
        ("sesion", session_action, ["POST"]),
        ("turnos", appointments, ["GET"]),
        ("operacion", operation, ["POST"]),
    ]:
        app.add_url_rule(
            "/b/<slug>/cliente/" + path,
            endpoint="customer_" + path,
            view_func=view,
            methods=methods,
        )
    app.add_url_rule(
        "/cliente/sesion",
        endpoint="customer_session_global",
        view_func=session_action,
        methods=["POST"],
    )

    @app.context_processor
    def identity_context():
        bid = business_id()
        enabled = False
        if bid is not None:
            db = get_connection()
            try:
                enabled = is_identity_enabled(db, bid) and config.load(db)["enabled"]
            finally:
                db.close()
        return {"persistent_identity_enabled": enabled}

    @app.after_request
    def private_customer_response(response):
        if "/cliente" in request.path:
            response.headers["Cache-Control"] = "no-store, private"
            response.headers["Vary"] = "Cookie"
        return response
