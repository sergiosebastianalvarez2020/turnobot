"""Local multi-turn scheduling. No history, state or Calendar data enters an LLM."""

import logging
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from time import time
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from database.database import get_all_services_scoped, get_resources_scoped
from services.appointments import (
    get_appointment_by_token,
    get_available_times,
    get_business_timezone,
)
from services.conversation_flow_store import FlowState, load_state, save_state
from services.conversations import (
    add_conversation_message_scoped,
    get_or_create_public_conversation_session_scoped,
)

FLOW_TTL_SECONDS = 1800
_MANAGEMENT_INTENTS = frozenset({"lookup", "reschedule", "cancel"})
logger = logging.getLogger(__name__)


@dataclass
class LocalReply:
    text: str
    visitor_token: str
    action: dict[str, str] | None = None


class LocalFlowUnavailable(Exception):
    def __init__(self, visitor_token: str):
        super().__init__("Local conversation unavailable")
        self.visitor_token = visitor_token


def _normalize(message: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", message.lower()) if not unicodedata.combining(c)
    ).strip(" .?!¿¡")


def _intent(message: str) -> str | None:
    if "/turno/" in message:
        return "reschedule"
    for pattern, intent in (
        (r"\b(estado de (?:mi |la )?visita|ya llego|esta en camino)\b", "lookup"),
        (r"\b(consultar|ver|buscar) mis turnos\b", "lookup"),
        (r"\b(reprogramar|reprogramacion|mover|cambiar mi turno)\b", "reschedule"),
        (r"\b(cancelar|cancelacion|anular)\b", "cancel"),
        (r"\b(disponibilidad|disponibles|horarios|consultar turnos)\b", "availability"),
        (
            r"\b(reservar|reserva|reservame|agendar|sacar un turno|sacar turno|quiero un turno|necesito un turno)\b",
            "book",
        ),
    ):
        if re.search(pattern, message):
            return intent
    return None


def _choice(message: str, rows: list[dict[str, Any]]) -> int | None:
    if message.isdecimal() and 1 <= int(message) <= len(rows):
        return int(rows[int(message) - 1]["id"])
    exact = [row for row in rows if _normalize(str(row["name"])) == message]
    if len(exact) == 1:
        return int(exact[0]["id"])
    return None


def _date(message: str, business_id: int) -> str | None:
    today = datetime.now(ZoneInfo(get_business_timezone(business_id))).date()
    if message in {"hoy", "manana", "pasado manana"}:
        return (
            today + timedelta(days={"hoy": 0, "manana": 1, "pasado manana": 2}[message])
        ).isoformat()
    for pattern in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            value = datetime.strptime(message, pattern).date()
            return value.isoformat() if value >= today else None
        except ValueError:
            pass
    return None


def _book_action(state: FlowState, slug: str, service: dict[str, Any] | None) -> dict[str, str]:
    base = f"/b/{quote(slug, safe='')}/reservar"
    params: dict[str, Any] = {}
    if service:
        params["servicio"] = service["name"]
    if state.resource_id is not None:
        params["resource_id"] = state.resource_id
    if state.local_date:
        params["fecha"] = state.local_date
    if service and state.local_date and state.local_time:
        base += "/datos"
        params.update(fecha=state.local_date, hora=state.local_time)
    elif service:
        base += "/fecha"
    return {
        "kind": "book",
        "url": base + ("?" + urlencode(params) if params else ""),
        "label": "Continuar en el selector de turnos",
    }


def _management(message: str, state: FlowState, slug: str) -> tuple[str, dict[str, str]]:
    action = {"kind": "manage", "label": "Abrir Mis turnos"}
    # Never persist the capability or reflect an arbitrary client URL.
    candidate = urlsplit(message.strip())
    match = re.fullmatch(r"/b/([^/]+)/turno/([A-Za-z0-9_-]{20,200})", candidate.path)
    ids = parse_qs(candidate.query).get("id", [])
    if match and match[1] == slug and len(ids) == 1 and ids[0].isdecimal():
        appointment = get_appointment_by_token(int(ids[0]), state.business_id, match[2])
        if appointment is not None:
            state.pending = "handoff"
            action["url"] = f"/b/{quote(slug, safe='')}/turno/{match[2]}?id={int(ids[0])}"
            if state.intent == "lookup" and appointment.get("modality") == "domicilio":
                return (
                    "Abrí el turno verificado para consultar el estado actual de la visita.",
                    action,
                )
            return (
                "El enlace de gestión fue verificado. Continuá en el formulario para revisar y confirmar la operación.",
                action,
            )
    state.pending = "management"
    return (
        "Para esta gestión necesitás tu enlace o código de gestión. Podés pegar el enlace completo o abrir Mis turnos. La conversación se conserva; no se modifica ningún turno sin autorización.",
        action,
    )


def _options(label: str, rows: list[dict[str, Any]]) -> str:
    return (
        f"Elegí {label}: " + "; ".join(f"{i}. {row['name']}" for i, row in enumerate(rows, 1)) + "."
    )


def _availability(
    state: FlowState, service: dict[str, Any], slug: str
) -> tuple[str, dict[str, str]]:
    slots = get_available_times(
        state.local_date, state.business_id, service["name"], state.resource_id
    )
    if state.local_time and state.local_time in slots:
        state.pending = "handoff"
        return (
            "La selección se conserva. Completá tus datos y confirmá en el formulario; el horario se vuelve a validar al reservar.",
            _book_action(state, slug, service),
        )
    state.local_time = None
    state.pending = "slot"
    text = "No hay horarios verificables para esa consulta. Volvé a consultar o usá el selector."
    if slots:
        text = (
            "Horarios disponibles: "
            + ", ".join(slots)
            + ". Indicá uno en formato HH:MM, otra fecha o usá el selector."
        )
    return text, _book_action(state, slug, service)


def _resource_step(
    state: FlowState, message: str, resources: list[dict[str, Any]]
) -> tuple[str, str | None]:
    active_ids = {row["id"] for row in resources}
    if state.resource_id is not None and state.resource_id not in active_ids:
        state.resource_id = state.local_date = state.local_time = None
        state.pending = "resource"
        prompt = (
            _options("el recurso", resources)
            if resources
            else "Usá el selector para revisar los recursos."
        )
        return "", "El recurso elegido ya no está disponible. " + prompt
    if not resources or state.resource_id in active_ids:
        return message, None
    if len(resources) == 1 and state.pending != "resource":
        state.resource_id = int(resources[0]["id"])
    else:
        state.resource_id = _choice(message, resources)
    if state.resource_id is None:
        state.local_date = state.local_time = None
        state.pending = "resource"
        return "", _options("el recurso", resources)
    return "", None


def _advance_booking(state: FlowState, message: str, slug: str) -> tuple[str, dict[str, str]]:
    services = [dict(row) for row in get_all_services_scoped(state.business_id) if row["active"]]
    resources = [dict(row) for row in get_resources_scoped(state.business_id, only_active=True)]
    service = next((row for row in services if row["id"] == state.service_id), None)
    if service is None:
        state.service_id = _choice(message, services)
        state.resource_id = state.local_date = state.local_time = None
        service = next((row for row in services if row["id"] == state.service_id), None)
        if service is None:
            state.pending = "service"
            text = (
                _options("el servicio", services)
                if services
                else "No hay servicios activos. Consultá al negocio."
            )
            return text, _book_action(state, slug, None)
        message = ""
    from services.ai import _booking_modes

    modes = _booking_modes(state.business_id, service["name"])
    if modes == {"domicilio"} or (
        state.pending == "modality"
        and message in {"domicilio", "a domicilio"}
        and "domicilio" in modes
    ):
        state.pending = "handoff"
        return (
            "Completá el domicilio, elegí un horario y confirmá en el formulario seguro.",
            {
                "kind": "book",
                "label": "Abrir formulario seguro",
                "url": f"/b/{quote(slug, safe='')}/reservar?"
                + urlencode({"servicio": service["name"], "modalidad": "domicilio"}),
            },
        )
    if modes == {"local", "domicilio"} and state.pending in {"service", "modality"}:
        if message not in {"local", "en el local"}:
            state.pending = "modality"
            return "¿Preferís atención en el local o a domicilio?", _book_action(
                state, slug, service
            )
        message = ""
        state.pending = "resource"
    message, prompt = _resource_step(state, message, resources)
    if prompt:
        return prompt, _book_action(state, slug, service)
    day = _date(message, state.business_id)
    if day is not None:
        state.local_date, state.local_time = day, None
    if state.local_date is None:
        state.pending = "date"
        return (
            "Indicá la fecha (AAAA-MM-DD, DD/MM/AAAA, hoy o mañana). Conservo el servicio y el recurso elegidos.",
            _book_action(state, slug, service),
        )
    if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", message):
        state.local_time = message
        state.intent = "book"
    return _availability(state, service, slug)


def _advance(state: FlowState, message: str, slug: str) -> tuple[str, dict[str, str] | None]:
    normalized = _normalize(message)
    if normalized in {"salir", "salir de la gestion", "terminar gestion"}:
        state.intent, state.pending = "idle", "idle"
        state.service_id = state.resource_id = state.local_date = state.local_time = None
        return (
            "Cerré la gestión local. La sesión se conserva; podés iniciar otra gestión o hacer una consulta general.",
            None,
        )
    intent = (
        None
        if "/turno/" in normalized and state.intent in _MANAGEMENT_INTENTS
        else _intent(normalized)
    )
    if intent and intent != state.intent:
        state.intent = intent
        if intent not in {"book", "availability"}:
            state.service_id = state.resource_id = state.local_date = state.local_time = None
    if normalized in {"cambiar servicio", "empezar de nuevo"}:
        state.service_id = state.resource_id = state.local_date = state.local_time = None
    elif normalized == "cambiar recurso":
        state.resource_id = state.local_date = state.local_time = None
    if state.intent in _MANAGEMENT_INTENTS:
        return _management(message, state, slug)
    return _advance_booking(state, normalized, slug)


def handle_local_turn(
    business_id: int, slug: str, message: str, visitor_token: str | None
) -> LocalReply | None:
    """Identity comes exclusively from the route's signed cookie, never phone/body IDs."""
    state = load_state(business_id, visitor_token)
    normalized = _normalize(message)
    intent = _intent(normalized)
    if re.search(r"\b(cancelar|anular|reprogramar|cambiar|mover)\b.*\bvisita\b", normalized):
        intent = "cancel" if re.search(r"\b(cancelar|anular)\b", normalized) else "reschedule"
    if (
        (state is None or state.pending != "modality")
        and intent not in _MANAGEMENT_INTENTS
        and re.search(
            r"\b(a domicilio|cobertura|mi barrio|tarifa de traslado|cuanto cuesta el traslado)\b",
            normalized,
        )
    ):
        return None
    if (state is None or state.intent == "idle") and intent is None:
        return None
    session = get_or_create_public_conversation_session_scoped(business_id, visitor_token)
    if not session:
        raise RuntimeError("No local conversation session")
    prefix = ""
    if state is None:
        state = FlowState(business_id, session["id"], intent or "book")
    elif state.expires_at <= int(time()):
        state = replace(
            state,
            intent=intent or state.intent,
            pending="service",
            service_id=None,
            resource_id=None,
            local_date=None,
            local_time=None,
        )
        prefix = "La selección anterior venció. Conservamos tu sesión; elegí nuevamente. "
        message = ""
    try:
        return _local_reply(state, message, slug, prefix, session["public_token"])
    except Exception:
        logger.exception("Local scheduling flow failed")
        # Preserve the opaque session even when a new state's first save fails.
        raise LocalFlowUnavailable(session["public_token"]) from None


def _local_reply(
    state: FlowState, message: str, slug: str, prefix: str, visitor_token: str
) -> LocalReply:
    text, action = _advance(state, message, slug)
    if state.revision == 0:
        text += " Para cerrar esta gestión o hacer otra consulta, escribí salir."
    state.expires_at = int(time()) + FLOW_TTL_SECONDS
    if not save_state(state):
        text = "Otra solicitud actualizó esta gestión. Indicá seguir o usá el selector; no se confirmó ninguna operación."
        action = (
            {"kind": "manage", "label": "Abrir Mis turnos"}
            if state.intent in _MANAGEMENT_INTENTS
            else {
                "kind": "book",
                "url": f"/b/{quote(slug, safe='')}/reservar",
                "label": "Abrir selector",
            }
        )
    # Keep only a local status in display history: never persist management URLs/tokens.
    add_conversation_message_scoped(
        state.session_id,
        state.business_id,
        "assistant",
        "Gestión local: " + state.intent + ". " + (prefix + text),
    )
    return LocalReply(prefix + text, visitor_token, action)


def finish_local_flow(business_id: int, visitor_token: str, operation: str) -> None:
    """Called only after native authorization and mutation have succeeded.

    This updates conversation memory, never authorizes or performs a reservation.
    """
    state = load_state(business_id, visitor_token)
    allowed = {
        "book": {"book", "availability"},
        "reschedule": {"reschedule", "lookup"},
        "cancel": {"cancel", "lookup"},
    }
    if state is None or state.intent not in allowed.get(operation, set()):
        return
    state.intent, state.pending = "idle", "idle"
    state.service_id = state.resource_id = state.local_date = state.local_time = None
    state.expires_at = int(time()) + FLOW_TTL_SECONDS
    save_state(state)
