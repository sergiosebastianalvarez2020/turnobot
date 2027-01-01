"""Private customer intents execute locally; no appointment or identity is sent to an LLM."""

from __future__ import annotations

import re
import secrets
from typing import Any

from flask import request, session

from database.database import get_connection
from services.identity import sessions
from services.identity.authorization import AuthorizationError, cookie_present, customer

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIME_RE = re.compile(r"\d{2}:\d{2}")
_PRIVATE_APPOINTMENT_WORDS = {"turnos", "reservas", "citas", "historial"}
_UPCOMING_WORDS = ("próxim", "proxim", "siguient", "futur")
_CANCEL_WORDS = {"cancelar", "cancelá", "cancela"}
_RESCHEDULE_WORDS = {"reprogramar", "reprogramá", "reprograma", "mover"}
_APPOINTMENT_COMMANDS = _CANCEL_WORDS | _RESCHEDULE_WORDS


def _parse_booking_request(message: str) -> tuple[str, str, str] | None:
    parts = message.split()
    if len(parts) < 4 or parts[0].casefold() != "reservar":
        return None
    appointment_date, appointment_time = parts[-2:]
    service = " ".join(parts[1:-2])
    if not service or not _DATE_RE.fullmatch(appointment_date):
        return None
    if not _TIME_RE.fullmatch(appointment_time):
        return None
    return service, appointment_date, appointment_time


def _appointment_command_index(parts: list[str]) -> int | None:
    return next((index for index, part in enumerate(parts) if part in _APPOINTMENT_COMMANDS), None)


def _parse_appointment_target(
    parts: list[str], kind: str
) -> tuple[int, str | None, str | None] | None:
    index = 1
    if index < len(parts) and parts[index] in {"el", "mi"}:
        index += 1
    if index < len(parts) and parts[index] == "turno":
        index += 1
    if index >= len(parts):
        return None
    identifier = parts[index].removeprefix("#")
    if not identifier.isdecimal():
        return None
    index += 1
    if index == len(parts) or kind == "cancel":
        return int(identifier), None, None
    if parts[index] in {"a", "al"}:
        index += 1
    if index >= len(parts) or not _DATE_RE.fullmatch(parts[index]):
        return None
    appointment_date = parts[index]
    index += 1
    if index + 1 < len(parts) and parts[index : index + 2] == ["a", "las"]:
        index += 2
    if index >= len(parts) or not _TIME_RE.fullmatch(parts[index]):
        return None
    return int(identifier), appointment_date, parts[index]


def _parse_appointment_command(message: str) -> tuple[str, int, str | None, str | None] | None:
    parts = message.split()
    command_index = _appointment_command_index(parts)
    if command_index is None:
        return None
    command_parts = parts[command_index:]
    kind = "cancel" if command_parts[0] in _CANCEL_WORDS else "reschedule"
    target = _parse_appointment_target(command_parts, kind)
    if target is None:
        return None
    identifier, appointment_date, appointment_time = target
    return kind, identifier, appointment_date, appointment_time


def _prepare_booking(
    conn: Any, business_id: int, principal: sessions.Principal, message: str
) -> str | None:
    request_data = _parse_booking_request(message)
    if request_data is None:
        return None
    requested_service, appointment_date, appointment_time = request_data
    service = next(
        (
            r[0]
            for r in conn.execute(
                "SELECT name FROM services WHERE business_id=? AND active=TRUE", (business_id,)
            ).fetchall()
            if r[0].casefold() == requested_service.casefold()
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
        "date": appointment_date,
        "time": appointment_time,
        "business": business_id,
        "customer": principal.customer_id,
        "expires": sessions.now().timestamp() + 300,
        "key": secrets.token_urlsafe(24),
        "terms_version": TERMS_VERSION,
    }
    return f"Reserva propuesta: {service}, {appointment_date} {appointment_time}. Revisá Términos y condiciones: /terminos y Privacidad: /privacidad. Para reservar y aceptar la versión {TERMS_VERSION}, respondé «confirmar y aceptar términos {TERMS_VERSION}». Podés responder «no» para volver sin cambios."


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


def _is_booking_confirmation(pending: Any, lower: str) -> bool:
    if not isinstance(pending, dict) or pending.get("kind") != "book":
        return False
    version = pending.get("terms_version")
    return isinstance(version, str) and lower in {
        "confirmar y aceptar términos " + version,
        "confirmar y aceptar terminos " + version,
    }


def _handle_pending_operation(
    db: Any, principal: sessions.Principal, business_id: int, pending: Any, lower: str
) -> str | None:
    booking_confirmation = _is_booking_confirmation(pending, lower)
    simple_confirmation = lower in {"confirmar", "confirmo", "no", "cancelar operación"}
    if not isinstance(pending, dict) or not (booking_confirmation or simple_confirmation):
        return None
    if pending.get("kind") == "book" and lower in {"confirmar", "confirmo"}:
        return "Para esta reserva hace falta aceptar explícitamente la versión de los términos indicada en la propuesta."
    session.pop("customer_chat_operation", None)
    if lower in {"no", "cancelar operación"}:
        return "No hice cambios en tus turnos."
    if (
        pending.get("business") != business_id
        or pending.get("customer") != principal.customer_id
        or pending.get("expires", 0) < sessions.now().timestamp()
    ):
        return "La confirmación venció. Consultá nuevamente Mis turnos."
    if pending.get("kind") == "book":
        return _confirm_booking(db, principal, pending)
    from services.appointments import cancel_appointment, reschedule_appointment

    if pending.get("kind") == "cancel":
        success = cancel_appointment(pending["id"], None, business_id)
    elif pending.get("kind") == "reschedule":
        success = reschedule_appointment(
            pending["id"], pending["date"], pending["time"], None, business_id
        )["success"]
    else:
        return "La confirmación no es válida. Consultá nuevamente Mis turnos."
    if success:
        return "Operación confirmada."
    return "No pude completar el cambio. Revisá tus turnos y la disponibilidad antes de intentarlo nuevamente."


def _is_appointment_query(lower: str) -> bool:
    parts = lower.split()
    for index, part in enumerate(parts[:-1]):
        if part not in {"mis", "mi"}:
            continue
        next_index = index + 1
        if next_index < len(parts) and parts[next_index].startswith(_UPCOMING_WORDS):
            next_index += 1
        if next_index < len(parts) and parts[next_index] in _PRIVATE_APPOINTMENT_WORDS:
            return True
    return False


def _list_private_appointments(db: Any, business_id: int, customer_id: int, lower: str) -> str:
    upcoming = any(word in lower for word in _UPCOMING_WORDS)
    query = (
        "SELECT id,service,appointment_date,appointment_time,status FROM appointments "
        "WHERE business_id=? AND customer_id=?"
    )
    params: tuple[Any, ...] = (business_id, customer_id)
    if upcoming:
        query += " AND status='confirmed' AND appointment_date>=?"
        params += (sessions.now().date().isoformat(),)
    query += " ORDER BY appointment_date,appointment_time LIMIT 10"
    rows = db.execute(query, params).fetchall()
    status_labels = {"confirmed": "confirmado", "cancelled": "cancelado", "completed": "completado"}
    if not rows:
        return "No encontré turnos vinculados a tu identidad en este comercio."
    return "\n".join(
        f"Turno {row[0]}: {row[1]}, {str(row[2])[8:10]}/{str(row[2])[5:7]}/{str(row[2])[:4]} "
        f"{str(row[3])[:5]} ({status_labels.get(row[4], row[4])})."
        for row in rows
    )


def _prepare_appointment_operation(
    db: Any, business_id: int, principal: sessions.Principal, lower: str
) -> str | None:
    command = _parse_appointment_command(lower)
    if command is None:
        return None
    kind, identifier, appointment_date, appointment_time = command
    row = db.execute(
        "SELECT id FROM appointments WHERE id=? AND business_id=? AND customer_id=? AND status='confirmed'",
        (identifier, business_id, principal.customer_id),
    ).fetchone()
    if row is None:
        return "No pude autorizar ese turno. Consultá Mis turnos de este comercio."
    if kind == "reschedule" and appointment_date is None:
        return "Indicá el turno, la nueva fecha YYYY-MM-DD y la hora HH:MM, o usá Mis turnos."
    session["customer_chat_operation"] = {
        "kind": kind,
        "id": identifier,
        "business": business_id,
        "customer": principal.customer_id,
        "date": appointment_date,
        "time": appointment_time,
        "expires": sessions.now().timestamp() + 300,
    }
    details = (
        f". Nueva fecha {appointment_date} {appointment_time}"
        if kind == "reschedule"
        else ": cancelar"
    )
    return (
        f"Revisá la operación sobre el turno {identifier}{details}. "
        "Respondé «confirmar» para aplicarla o «no» para volver sin cambios."
    )


def reply(business_id: int, message: str) -> str | None:
    if not cookie_present():
        return None
    db = get_connection()
    try:
        principal = customer(db, business_id, write=True)
        if principal is None:
            return None
        lower = message.lower().strip()
        visit_query = re.fullmatch(r"estado de (?:mi |la )?visita(?:\s+(\d{1,9}))?[.!?]?", lower)
        if visit_query:
            visit_id = int(visit_query[1]) if visit_query[1] else None
            query = (
                "SELECT a.id,a.appointment_date,a.appointment_time,v.state FROM appointments a "
                "LEFT JOIN domicilio_visit_state v ON v.appointment_id=a.id "
                "AND v.business_id=a.business_id AND v.appointment_date=a.appointment_date "
                "AND v.appointment_time=a.appointment_time "
                "WHERE a.business_id=? AND a.customer_id=? AND a.modality='domicilio' "
                "AND a.status='confirmed'"
            )
            if visit_id is not None:
                rows = db.execute(
                    query + " AND a.id=?", (business_id, principal.customer_id, visit_id)
                ).fetchall()
            else:
                rows = db.execute(
                    query + " ORDER BY a.appointment_date DESC LIMIT 2",
                    (business_id, principal.customer_id),
                ).fetchall()
            if not rows:
                return "No encontré una visita confirmada que puedas consultar."
            if len(rows) != 1:
                return "Indicá el número de turno que figura en Mis turnos."
            row = rows[0]
            label = {"en_route": "En camino", "arrived": "Llegó"}.get(row[3], "Confirmada")
            return f"Visita {row[0]} del {row[1]} a las {str(row[2])[:5]}. Estado: {label}."
        pending_reply = _handle_pending_operation(
            db, principal, business_id, session.get("customer_chat_operation"), lower
        )
        if pending_reply is not None:
            return pending_reply
        if lower in {"hola", "hola!", "buen día", "buenas"}:
            greeting = ", " + principal.display_name if principal.display_name else ""
            return f"Hola{greeting}. Tu identidad está verificada. Podés reservar o consultar Mis turnos."
        prepared = _prepare_booking(db, business_id, principal, message.strip())
        if prepared is not None:
            return prepared
        if _is_appointment_query(lower):
            return _list_private_appointments(db, business_id, principal.customer_id, lower)
        operation_reply = _prepare_appointment_operation(db, business_id, principal, lower)
        if operation_reply is not None:
            return operation_reply
        if any(word in lower for word in ("cancelar", "reprogramar", "mis datos", "mi identidad")):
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
