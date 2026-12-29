"""Private customer intents execute locally; no appointment or identity is sent to an LLM."""

from __future__ import annotations

import re
import secrets
from typing import Any

from flask import request, session

from database.database import get_connection
from services.identity import sessions
from services.identity.authorization import AuthorizationError, cookie_present, customer


def _prepare_booking(
    conn: Any, business_id: int, principal: sessions.Principal, message: str
) -> str | None:
    match = re.fullmatch(r"reservar\s+(.+?)\s+(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})", message, re.I)
    if not match:
        return None
    service = next(
        (
            r[0]
            for r in conn.execute(
                "SELECT name FROM services WHERE business_id=? AND active=TRUE", (business_id,)
            ).fetchall()
            if r[0].casefold() == match[1].casefold()
        ),
        None,
    )
    if service is None:
        return "Ese servicio no está disponible en este comercio. Revisá el selector de reservas."
    if conn.execute(
        "SELECT 1 FROM resources WHERE business_id=? AND active=TRUE LIMIT 1", (business_id,)
    ).fetchone():
        return "Elegí el recurso y revisá la disponibilidad en el selector de reservas. Tu identidad ya está verificada."
    from services.legal_acceptance import TERMS_VERSION

    session["customer_chat_operation"] = {
        "kind": "book",
        "service": service,
        "date": match[2],
        "time": match[3],
        "business": business_id,
        "customer": principal.customer_id,
        "expires": sessions.now().timestamp() + 300,
        "key": secrets.token_urlsafe(24),
        "terms_version": TERMS_VERSION,
    }
    return f"Reserva propuesta: {service}, {match[2]} {match[3]}. Revisá Términos y condiciones: /terminos y Privacidad: /privacidad. Para reservar y aceptar la versión {TERMS_VERSION}, respondé «confirmar y aceptar términos {TERMS_VERSION}». Podés responder «no» para volver sin cambios."


def _confirm_booking(conn: Any, principal: sessions.Principal, pending: dict[str, Any]) -> str:
    from services.appointments import create_appointment
    from services.legal_acceptance import TERMS_VERSION

    if pending["terms_version"] != TERMS_VERSION:
        return "Los términos cambiaron. Revisá una nueva propuesta antes de confirmar."
    channels = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT channel,normalized_value FROM customer_channels WHERE customer_id=? AND status='active' AND verified_at IS NOT NULL AND is_shared=FALSE",
            (principal.customer_id,),
        ).fetchall()
    }
    if not channels.get("phone") or not principal.display_name:
        return "Completá tu nombre y teléfono de contacto en el selector de reservas. La identidad verificada sigue disponible."
    from routes.public import _current_verification_id

    result = create_appointment(
        principal.display_name,
        channels["phone"],
        pending["service"],
        pending["date"],
        pending["time"],
        pending["business"],
        email=channels.get("email"),
        idempotency_key=pending["key"],
        verification_id=_current_verification_id(pending["business"]),
        terms_acceptance={
            "subject_type": "customer",
            "subject_id": str(principal.customer_id),
            "channel": "customer_chat",
            "terms_version": TERMS_VERSION,
        },
    )
    if result["success"]:
        session.pop("verified_identity", None)
        return f"Reserva confirmada. Turno {result['appointment_id']}. Podés consultarlo en Mis turnos."
    return (
        "No pude reservar: "
        + str(result.get("reason", "error"))
        + ". Revisá disponibilidad y tu identidad antes de confirmar nuevamente."
    )


def tool_guard(business_id: int) -> dict[str, Any] | None:
    if not cookie_present():
        return None
    db = get_connection()
    try:
        principal = customer(db, business_id, write=True)
        if principal is not None:
            return {
                "success": False,
                "reason": "confirmation_required",
                "message": "Continuá en Mis turnos o en la reserva web para revisar y confirmar la operación.",
            }
    except AuthorizationError:
        return {
            "success": False,
            "reason": "verification_required",
            "message": "Verificá tu identidad en la web para continuar.",
        }
    finally:
        db.close()
    return None


def reply(business_id: int, slug: str, message: str) -> str | None:
    if not cookie_present():
        return None
    db = get_connection()
    try:
        principal = customer(db, business_id, write=True)
        if principal is None:
            return None
        lower = message.lower().strip()
        pending = session.get("customer_chat_operation")
        booking_confirmation = bool(
            isinstance(pending, dict)
            and pending.get("kind") == "book"
            and lower
            in {
                "confirmar y aceptar términos " + pending["terms_version"],
                "confirmar y aceptar terminos " + pending["terms_version"],
            }
        )
        if isinstance(pending, dict) and (
            booking_confirmation or lower in {"confirmar", "confirmo", "no", "cancelar operación"}
        ):
            if pending["kind"] == "book" and lower in {"confirmar", "confirmo"}:
                return "Para esta reserva hace falta aceptar explícitamente la versión de los términos indicada en la propuesta."
            session.pop("customer_chat_operation", None)
            if lower in {"no", "cancelar operación"}:
                return "No hice cambios en tus turnos."
            if (
                pending["business"] != business_id
                or pending["customer"] != principal.customer_id
                or pending["expires"] < sessions.now().timestamp()
            ):
                return "La confirmación venció. Consultá nuevamente Mis turnos."
            if pending["kind"] == "book":
                return _confirm_booking(db, principal, pending)
            from services.appointments import cancel_appointment, reschedule_appointment

            if pending["kind"] == "cancel":
                success = cancel_appointment(pending["id"], None, business_id)
            else:
                success = reschedule_appointment(
                    pending["id"], pending["date"], pending["time"], None, business_id
                )["success"]
            return (
                "Operación confirmada."
                if success
                else "No pude completar el cambio. Revisá tus turnos y la disponibilidad antes de intentarlo nuevamente."
            )
        if lower in {"hola", "hola!", "buen día", "buenas"}:
            return (
                "Hola"
                + (", " + principal.display_name if principal.display_name else "")
                + ". Tu identidad está verificada. Podés reservar o consultar Mis turnos."
            )
        prepared = _prepare_booking(db, business_id, principal, message.strip())
        if prepared:
            return prepared
        if re.search(
            r"\b(?:mis|mi)\s+(?:(?:próximos|proximos|siguientes|futuros|próximas|proximas)\s+)?(?:turnos|reservas|citas|historial)\b",
            lower,
        ):
            upcoming = any(word in lower for word in ("próxim", "proxim", "siguient", "futur"))
            query = "SELECT id,service,appointment_date,appointment_time,status FROM appointments WHERE business_id=? AND customer_id=?"
            params: tuple[Any, ...] = (business_id, principal.customer_id)
            if upcoming:
                query += " AND status='confirmed' AND appointment_date>=?"
                params += (sessions.now().date().isoformat(),)
            query += " ORDER BY appointment_date,appointment_time LIMIT 10"
            rows = db.execute(query, params).fetchall()
            return (
                "\n".join(
                    f"Turno {r[0]}: {r[1]}, {str(r[2])[8:10]}/{str(r[2])[5:7]}/{str(r[2])[:4]} {str(r[3])[:5]} ({dict(confirmed='confirmado', cancelled='cancelado', completed='completado').get(r[4], r[4])})."
                    for r in rows
                )
                if rows
                else "No encontré turnos vinculados a tu identidad en este comercio."
            )
        match = re.search(
            r"(cancelar|cancelá|cancela|reprogramar|reprogramá|reprograma|mover)\s+(?:(?:el|mi)\s+)?(?:turno\s+)?#?(\d+)(?:\s+(?:al?\s+)?(\d{4}-\d{2}-\d{2})\s+(?:a\s+las\s+)?(\d{2}:\d{2}))?",
            lower,
        )
        if match:
            identifier = int(match[2])
            row = db.execute(
                "SELECT id FROM appointments WHERE id=? AND business_id=? AND customer_id=? AND status='confirmed'",
                (identifier, business_id, principal.customer_id),
            ).fetchone()
            if row is None:
                return "No pude autorizar ese turno. Consultá Mis turnos de este comercio."
            kind = "cancel" if match[1].startswith("cancel") else "reschedule"
            if kind == "reschedule" and not match[3]:
                return (
                    "Indicá el turno, la nueva fecha YYYY-MM-DD y la hora HH:MM, o usá Mis turnos."
                )
            session["customer_chat_operation"] = {
                "kind": kind,
                "id": identifier,
                "business": business_id,
                "customer": principal.customer_id,
                "date": match[3],
                "time": match[4],
                "expires": sessions.now().timestamp() + 300,
            }
            return (
                "Revisá la operación sobre el turno "
                + str(identifier)
                + (
                    ". Nueva fecha " + match[3] + " " + match[4]
                    if kind == "reschedule"
                    else ": cancelar"
                )
                + ". Respondé «confirmar» para aplicarla o «no» para volver sin cambios."
            )
        if any(word in lower for word in ["cancelar", "reprogramar", "mis datos", "mi identidad"]):
            return "Abrí Mis turnos para consultar y confirmar cambios de forma privada."
        return None
    except AuthorizationError:
        return (
            "Verificá nuevamente tu identidad en la web para continuar con esta operación privada."
        )
    finally:
        db.close()


def redact_for_provider(business_id: int, message: str) -> str:
    db = get_connection()
    try:
        principal = customer(db, business_id)
        if principal is None:
            return message
        values = [
            r[0]
            for r in db.execute(
                "SELECT normalized_value FROM customer_channels WHERE customer_id=? AND status='active'",
                (principal.customer_id,),
            ).fetchall()
        ]
        values.extend(
            [
                request.cookies.get(sessions.SESSION_COOKIE, ""),
                request.cookies.get(sessions.DEVICE_COOKIE, ""),
                request.cookies.get(sessions.CSRF_COOKIE, ""),
            ]
        )
        if principal.display_name:
            values.append(principal.display_name)
        for value in values:
            if value:
                message = message.replace(value, "[dato privado]")
        return message
    finally:
        db.close()


def authenticated(business_id: int) -> bool:
    if not cookie_present():
        return False
    db = get_connection()
    try:
        return customer(db, business_id) is not None
    except AuthorizationError:
        return False
    finally:
        db.close()
