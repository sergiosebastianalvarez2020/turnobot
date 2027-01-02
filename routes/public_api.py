"""
Módulo de rutas públicas: API de servicios, recursos, puntos, disponibilidad,
turnos, reservas, cancelación, reprogramación, chat y gestión de turnos públicos.

Contiene las view functions para:
- /chat                              -> endpoint: chat
- /api/conversations/<public_token>/messages -> endpoint: public_conversation_messages
- /api/servicios                     -> endpoint: api_servicios
- /b/<slug>/api/servicios            -> endpoint: api_servicios
- /api/recursos                      -> endpoint: api_recursos
- /b/<slug>/api/recursos             -> endpoint: api_recursos
- /api/puntos                        -> endpoint: api_puntos
- /b/<slug>/api/puntos               -> endpoint: api_puntos
- /api/disponibilidad/<fecha>        -> endpoint: api_disponibilidad
- /b/<slug>/api/disponibilidad/<fecha> -> endpoint: api_disponibilidad
- /api/turnos                        -> endpoint: api_turnos
- /b/<slug>/api/turnos               -> endpoint: api_turnos
- /api/reservar                      -> endpoint: api_reservar
- /b/<slug>/api/reservar             -> endpoint: api_reservar
- /b/<slug>/turno/<token>            -> endpoint: public_manage_turno
- /api/cancelar                      -> endpoint: api_cancelar
- /b/<slug>/api/cancelar             -> endpoint: api_cancelar
- /api/reprogramar                   -> endpoint: api_reprogramar
- /b/<slug>/api/reprogramar          -> endpoint: api_reprogramar

Estas rutas NO usan Blueprint registrado. Las view functions se
registran vía app.add_url_rule() en routes/__init__.py preservando
los endpoint names globales.
"""

import json
import logging
import secrets
from typing import TYPE_CHECKING

from flask import abort, current_app, g, jsonify, render_template, request, session

from application.frontend import build_public_frontend_config
from application.requests import contact_limit_response
from database.database import (
    ensure_loyalty_settings_scoped,
    get_active_services_scoped,
    get_business_settings_scoped,
    get_connection,
    get_resource_scoped,
    get_resources_scoped,
)
from extensions import valid_csrf_token
from routes.booking_abuse import enforce_public_booking_abuse_checks
from services import loyalty, visual_identity
from services.appointments import (
    cancel_appointment,
    create_appointment,
    get_appointment_by_token,
    get_available_times,
    get_customer_appointments,
    normalize_phone,
    reschedule_appointment,
    validate_email,
)
from services.conversations import (
    confirm_human_handoff_scoped,
    get_conversation_messages_by_public_token_scoped,
    get_public_conversation_session_scoped,
)
from services.notifications import notifications_enabled

if TYPE_CHECKING:
    from services.conversation_flow import LocalReply

logger = logging.getLogger(__name__)
_ANONYMOUS_CHAT_TOKENS_KEY = "anonymous_chat_tokens"
_MANAGE_TURNO_TEMPLATE = "gestionar_turno.html"
_INVALID_JSON_BODY = "El cuerpo JSON no es válido."
_RATE_LIMIT_ERROR = "Demasiadas solicitudes. Esperá un momento."
_NO_ACTIVE_BUSINESS_ERROR = "No hay un negocio activo para esta solicitud."
_CONVERSATION_NOT_FOUND = "Conversación no encontrada."
_PHONE_REQUIRED = "El teléfono es obligatorio."


def _anonymous_chat_tokens():
    """Return the signed-session mapping of business IDs to visitor tokens."""
    tokens = session.get(_ANONYMOUS_CHAT_TOKENS_KEY)
    if not isinstance(tokens, dict):
        tokens = {}
        session[_ANONYMOUS_CHAT_TOKENS_KEY] = tokens
    return tokens


def _chat_rate_limited_response():
    return jsonify(
        {
            "success": False,
            "code": "RATE_LIMITED",
            "error": "Esperá un momento antes de enviar otro mensaje.",
        }
    ), 429


def _parse_chat_content(data, max_message_length, max_history_messages, max_history_content_length):
    """Valida mensaje e historial; devuelve ((mensaje, conversación), error)."""
    raw_message = data.get("message", "")
    if not isinstance(raw_message, str):
        return None, (jsonify({"success": False, "error": "El mensaje debe ser texto."}), 400)

    message = raw_message.strip()

    conversation = data.get("conversation", [])

    if not isinstance(conversation, list) or len(conversation) > max_history_messages:
        return None, (jsonify({"success": False, "error": "El historial no es válido."}), 400)

    if any(
        not isinstance(item, dict)
        or item.get("role") not in ("user", "assistant")
        or not isinstance(item.get("content"), str)
        or len(item["content"]) > max_history_content_length
        for item in conversation
    ):
        return None, (jsonify({"success": False, "error": "El historial no es válido."}), 400)

    if not message:
        return None, (jsonify({"success": False, "error": "No se recibió ningún mensaje."}), 400)

    if len(message) > max_message_length:
        return None, (jsonify({"success": False, "error": "El mensaje es demasiado largo."}), 400)

    return (message, conversation), None


def _chat_customer_identity(data):
    customer_phone_raw = data.get("customer_phone", "")
    customer_phone = (
        normalize_phone(customer_phone_raw) if isinstance(customer_phone_raw, str) else ""
    )
    customer_name = (
        data.get("customer_name", "").strip() if isinstance(data.get("customer_name"), str) else ""
    )
    customer_email = (
        data.get("customer_email", "").strip()
        if isinstance(data.get("customer_email"), str)
        else ""
    )
    return customer_phone, customer_name, customer_email


def _local_scheduling_reply(
    business_id: int | None, message: str, visitor_token: str | None
) -> "LocalReply | None":
    from services.conversation_flow import LocalFlowUnavailable, handle_local_turn

    business = getattr(g, "current_business", None)
    if business_id is None or not business:
        return None
    try:
        return handle_local_turn(business_id, business["slug"], message, visitor_token)
    except Exception as exc:
        # A storage or parsing failure must never send an active local flow to IA.
        logger.exception("Local conversation unavailable: %s", type(exc).__name__, exc_info=False)
        from services.conversation_flow import LocalReply

        return LocalReply(
            "No pude recuperar la gestión con seguridad. Usá el selector o Mis turnos; tu sesión se conserva.",
            exc.visitor_token if isinstance(exc, LocalFlowUnavailable) else visitor_token or "",
            {"kind": "manage", "label": "Abrir Mis turnos"},
        )


def _complete_local_scheduling(business_id: int, operation: str) -> None:
    tokens = session.get(_ANONYMOUS_CHAT_TOKENS_KEY)
    visitor_token = tokens.get(str(business_id)) if isinstance(tokens, dict) else None
    if not isinstance(visitor_token, str):
        return
    from services.conversation_flow import finish_local_flow

    try:
        finish_local_flow(business_id, visitor_token, operation)
    except Exception as exc:
        # A completed reservation is not rolled back by a memory-cleanup failure.
        logger.exception(
            "Local conversation cleanup unavailable: %s", type(exc).__name__, exc_info=False
        )


def _private_identity_chat_response(business_id, message):
    from services.identity.chat import reply as identity_reply

    private_reply = identity_reply(business_id, message)
    if private_reply is None:
        return None
    current = getattr(g, "current_business", None) or {}
    booking_action = None
    if current.get("slug"):
        booking_action = {
            "kind": "manage",
            "label": "Mis turnos",
            "url": "/b/" + current["slug"] + "/cliente",
        }
    payload = {"success": True, "response": private_reply}
    if booking_action:
        payload["booking_action"] = booking_action
    return jsonify(payload)


def _update_anonymous_chat_token(business_key, visitor_tokens, token):
    if business_key and token:
        visitor_tokens[business_key] = token
        session[_ANONYMOUS_CHAT_TOKENS_KEY] = visitor_tokens


def _local_chat_response(business_id, business_key, visitor_token, visitor_tokens, message):
    local = _local_scheduling_reply(business_id, message, visitor_token)
    if local is None:
        return None
    _update_anonymous_chat_token(business_key, visitor_tokens, local.visitor_token)
    payload = {"success": True, "response": local.text}
    if local.action:
        payload["booking_action"] = local.action
    return jsonify(payload)


def _ai_chat_response(
    data,
    business_id,
    business_key,
    visitor_token,
    visitor_tokens,
    message,
    conversation,
    phone,
    name,
    email,
):
    from app import ask_ai

    response, _, public_token = ask_ai(
        message,
        conversation,
        business_id=business_id,
        customer_phone=phone,
        customer_name=name,
        customer_email=email,
        public_token=visitor_token,
        idempotency_key=data.get("idempotency_key"),
    )
    _update_anonymous_chat_token(business_key, visitor_tokens, public_token)
    payload = {"success": True, "response": response}
    current_session = get_public_conversation_session_scoped(public_token, business_id)
    payload["offer_human_handoff"] = bool(
        current_session and current_session["status"] == "needs_human"
    )
    from services.ai_router import router as provider_router

    current = getattr(g, "current_business", None) or {}
    if current.get("slug") and isinstance(response, str) and "formulario seguro: " in response:
        from urllib.parse import quote

        base = "/b/" + quote(current["slug"], safe="") + "/reservar"
        payload["booking_action"] = {
            "kind": "book",
            "label": "Abrir formulario seguro",
            "url": base + "?modalidad=domicilio",
        }
    if response == provider_router.contingency_message() and current.get("slug"):
        from urllib.parse import quote

        payload["booking_action"] = {
            "kind": "book",
            "label": "Abrir reserva web",
            "url": "/b/" + quote(current["slug"], safe="") + "/reservar",
        }
    return jsonify(payload)


def _process_chat_message(data, message, conversation, business_id):
    from urllib.parse import quote

    from app import is_chat_phone_request_allowed
    from services.ai import _sanitize_customer_location

    customer_phone, customer_name, customer_email = _chat_customer_identity(data)
    if customer_phone and not is_chat_phone_request_allowed(customer_phone, business_id):
        return _chat_rate_limited_response()
    business_key = str(business_id) if business_id is not None else None
    visitor_tokens = _anonymous_chat_tokens()
    visitor_token = visitor_tokens.get(business_key) if business_key else None
    private_response = _private_identity_chat_response(business_id, message)
    if private_response is not None:
        return private_response
    if _sanitize_customer_location(message) != message:
        payload = {
            "success": True,
            "response": "Continuemos mediante el formulario seguro y sus opciones. No compartas datos privados por chat.",
        }
        current = getattr(g, "current_business", None) or {}
        if current.get("slug"):
            payload["booking_action"] = {
                "kind": "book",
                "label": "Abrir formulario seguro",
                "url": "/b/" + quote(current["slug"], safe="") + "/reservar?modalidad=domicilio",
            }
        return jsonify(payload)
    local_response = _local_chat_response(
        business_id, business_key, visitor_token, visitor_tokens, message
    )
    if local_response is not None:
        return local_response
    # Public queries not handled by the booking flow use business-scoped local
    # facts only. The raw message/history never reaches an external provider.
    from services.local_public_chat import answer

    response = answer(business_id, message)
    payload = {"success": True, "response": response, "offer_human_handoff": False}
    current = getattr(g, "current_business", None) or {}
    if current.get("slug") and "formulario seguro" in response.casefold():
        payload["booking_action"] = {
            "kind": "book",
            "label": "Abrir formulario seguro",
            "url": "/b/" + quote(current["slug"], safe="") + "/reservar?modalidad=domicilio",
        }
    elif current.get("slug") and "selector" in response.casefold():
        payload["booking_action"] = {
            "kind": "book",
            "label": "Abrir selector de turnos",
            "url": "/b/" + quote(current["slug"], safe="") + "/reservar",
        }
    return jsonify(payload)


def chat():
    from app import (
        MAX_HISTORY_CONTENT_LENGTH,
        MAX_HISTORY_MESSAGES,
        MAX_MESSAGE_LENGTH,
        get_client_ip,
        get_current_business_id,
        is_chat_request_allowed,
        json_object,
    )

    try:
        data = json_object()
        if data is None:
            return jsonify({"success": False, "error": _INVALID_JSON_BODY}), 400

        if not isinstance(data, dict):
            return jsonify({"success": False, "error": "El formato enviado no es válido."}), 400

        if not is_chat_request_allowed(get_client_ip(), get_current_business_id()):
            return _chat_rate_limited_response()

        parsed, error = _parse_chat_content(
            data, MAX_MESSAGE_LENGTH, MAX_HISTORY_MESSAGES, MAX_HISTORY_CONTENT_LENGTH
        )
        if error:
            return error
        message, conversation = parsed

        business_id = get_current_business_id()
        return _process_chat_message(data, message, conversation, business_id)

    except Exception:
        logger.exception("Error procesando /chat")

        return jsonify({"success": False, "error": "No se pudo procesar la consulta."}), 500


def _set_business_context(slug):
    from app import resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)
    g.current_business = business


def business_chat(slug):
    _set_business_context(slug)
    return chat()


def public_conversation_messages(public_token):
    from app import get_current_business_id

    business_id = get_current_business_id()
    if business_id is None:
        return jsonify(
            {"success": False, "error": "No hay un negocio activo para esta solicitud."}
        ), 404

    visitor_token = _anonymous_chat_tokens().get(str(business_id))
    if not isinstance(visitor_token, str) or not secrets.compare_digest(
        visitor_token, public_token
    ):
        return jsonify({"success": False, "error": _CONVERSATION_NOT_FOUND}), 404

    messages = get_conversation_messages_by_public_token_scoped(public_token, business_id)
    if messages is None:
        return jsonify({"success": False, "error": _CONVERSATION_NOT_FOUND}), 404

    return jsonify({"success": True, "messages": messages})


def public_current_conversation_messages():
    """Return the current visitor's history using the business-scoped session cookie."""
    from app import get_current_business_id

    business_id = get_current_business_id()
    if business_id is None:
        return jsonify({"success": False, "error": _CONVERSATION_NOT_FOUND}), 404
    public_token = _anonymous_chat_tokens().get(str(business_id))
    if not isinstance(public_token, str):
        return jsonify({"success": True, "messages": []})
    messages = get_conversation_messages_by_public_token_scoped(public_token, business_id)
    if messages is None:
        return jsonify({"success": True, "messages": []})
    return jsonify({"success": True, "messages": messages})


def business_public_current_conversation_messages(slug):
    _set_business_context(slug)
    return public_current_conversation_messages()


def public_confirm_human_handoff():
    """Confirma un handoff solo para la sesión pública firmada del visitante."""
    from app import get_current_business_id

    business_id = get_current_business_id()
    visitor_token = _anonymous_chat_tokens().get(str(business_id)) if business_id else None
    if business_id is None or not isinstance(visitor_token, str):
        return jsonify({"success": False, "error": _CONVERSATION_NOT_FOUND}), 404

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("confirmed") is not True:
        return jsonify({"success": False, "error": "Confirmá si necesitás atención humana."}), 400

    result = confirm_human_handoff_scoped(
        visitor_token, business_id, str(current_app.config.get("PUBLIC_BASE_URL") or "")
    )
    if not result["found"]:
        return jsonify({"success": False, "error": _CONVERSATION_NOT_FOUND}), 404
    if result["created"]:
        return jsonify(
            {
                "success": True,
                "registered": True,
                "response": "Tu solicitud quedó registrada para que el comercio la revise en su panel. El envío de un correo de aviso no se confirma desde aquí.",
            }
        )
    return jsonify(
        {
            "success": True,
            "registered": True,
            "response": "Tu solicitud ya estaba registrada para que el comercio la revise en su panel.",
        }
    )


def business_public_confirm_human_handoff(slug):
    _set_business_context(slug)
    return public_confirm_human_handoff()


# ============================================================


def _get_public_services_response(business_id):
    from app import get_client_ip, is_api_request_allowed

    if not is_api_request_allowed(get_client_ip(), "api:servicios", business_id):
        return jsonify({"success": False, "code": "RATE_LIMITED", "error": _RATE_LIMIT_ERROR}), 429
    if business_id is None:
        return jsonify(
            {"success": False, "code": "NOT_FOUND", "error": _NO_ACTIVE_BUSINESS_ERROR}
        ), 404

    services = get_active_services_scoped(business_id)
    servicios = []
    for row in services:
        servicios.append(
            {"nombre": row["name"], "precio": row["price"], "duracion": row["duration"]}
        )

    return jsonify({"success": True, "servicios": servicios})


def api_servicios():
    from app import get_current_business_id

    return _get_public_services_response(get_current_business_id())


def business_api_servicios(slug):
    from app import get_current_business_id, resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)

    g.current_business = business
    return _get_public_services_response(get_current_business_id())


# ============================================================


def _get_public_resources_response(business_id):
    from app import get_client_ip, is_api_request_allowed

    """Devuelve los recursos activos del negocio actual."""
    if not is_api_request_allowed(get_client_ip(), "api:recursos", business_id):
        return jsonify({"success": False, "code": "RATE_LIMITED", "error": _RATE_LIMIT_ERROR}), 429
    if business_id is None:
        return jsonify(
            {"success": False, "code": "NOT_FOUND", "error": _NO_ACTIVE_BUSINESS_ERROR}
        ), 404

    resources = get_resources_scoped(business_id, only_active=True)
    recursos = []
    for row in resources:
        recursos.append({"id": row["id"], "nombre": row["name"]})

    return jsonify({"success": True, "recursos": recursos})


def api_recursos():
    from app import get_current_business_id

    return _get_public_resources_response(get_current_business_id())


def business_api_recursos(slug):
    from app import get_current_business_id, resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)

    g.current_business = business
    return _get_public_resources_response(get_current_business_id())


# ============================================================


def _get_public_points_response(business_id):
    from app import get_client_ip, is_api_request_allowed

    """Saldo de puntos del cliente para una consulta pública del negocio.

    Solo devuelve el saldo si fidelización está habilitada y el phone es válido.
    No expone el ledger completo (es info sensible; en v1 el cliente ve el saldo,
    el historial detallado queda para el panel admin).
    """
    if not is_api_request_allowed(get_client_ip(), "api:puntos", business_id):
        return jsonify({"success": False, "code": "RATE_LIMITED", "error": _RATE_LIMIT_ERROR}), 429
    if business_id is None:
        return jsonify(
            {"success": False, "code": "NOT_FOUND", "error": _NO_ACTIVE_BUSINESS_ERROR}
        ), 404

    settings = ensure_loyalty_settings_scoped(business_id)
    if not settings or not settings.get("enabled"):
        return jsonify({"success": True, "enabled": False, "balance": 0})

    # A phone number is an identifier, not proof of ownership. Preserve the
    # numeric response field for existing clients but never query its balance
    # without an authenticated verification flow.
    return jsonify(
        {
            "success": True,
            "enabled": True,
            "points_per_completed": settings.get("points_per_completed_appointment"),
            "balance": 0,
            "verification_required": True,
        }
    )


def api_puntos():
    from app import get_current_business_id

    return _get_public_points_response(get_current_business_id())


def business_api_puntos(slug):
    from app import get_current_business_id, resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)
    g.current_business = business
    return _get_public_points_response(get_current_business_id())


# ============================================================


def _get_public_availability_response(fecha, business_id):
    from app import get_client_ip, is_api_request_allowed

    if not is_api_request_allowed(get_client_ip(), "api:disponibilidad", business_id):
        return jsonify({"success": False, "code": "RATE_LIMITED", "error": _RATE_LIMIT_ERROR}), 429

    # resource_id opcional: permite filtrar disponibilidad por recurso
    resource_id_raw = request.args.get("resource_id")
    resource_id = None
    if resource_id_raw:
        try:
            resource_id = int(resource_id_raw)
        except (ValueError, TypeError):
            return jsonify({"success": False, "error": "resource_id inválido."}), 400

    try:
        modality = request.args.get("modality", "local")
        duration = None
        group_summary = None
        if modality not in {"local", "domicilio"}:
            return jsonify({"success": False, "error": "Modalidad inválida."}), 400
        if modality == "domicilio":
            from services import (
                domicilio_booking,
                domicilio_group_bookings,
                domicilio_technical_visits,
            )

            group_services = None
            raw_group = request.args.get("group_services")
            technical_visit = request.args.get("technical_visit") == "1"
            if raw_group:
                try:
                    group_services = json.loads(raw_group)
                except (TypeError, ValueError):
                    return jsonify({"success": False, "error": "Grupo inválido."}), 400
            if technical_visit and group_services is not None:
                return jsonify(
                    {"success": False, "error": "Una visita técnica no puede ser grupal."}
                ), 400

            conn = get_connection()
            try:
                location = {
                    "locality": request.args.get("locality", ""),
                    "zone": request.args.get("zone", ""),
                    "reference": "Consulta de cobertura",
                }
                if group_services is not None:
                    group_summary = domicilio_group_bookings.quote_group(
                        conn, business_id, group_services, location
                    )
                    duration = group_summary["duration"]
                elif technical_visit:
                    config = domicilio_technical_visits.configuration_for_booking(
                        conn, business_id, request.args.get("servicio", "")
                    )
                    if config is None:
                        return jsonify(
                            {"success": False, "error": "Visita técnica no disponible."}
                        ), 400
                    domicilio_booking.quote(
                        conn, business_id, request.args.get("servicio"), location
                    )
                    duration = int(config["duration_minutes"])
                else:
                    domicilio_booking.quote(
                        conn, business_id, request.args.get("servicio"), location
                    )
            except (domicilio_booking.DomicilioBookingError, ValueError):
                return jsonify({"success": False, "error": "Zona fuera de cobertura."}), 400
            finally:
                conn.close()
        horarios = get_available_times(
            fecha,
            business_id,
            request.args.get("servicio"),
            resource_id,
            modality=modality,
            duration=duration,
        )
        if group_summary is not None:
            from services.domicilio_group_bookings import service_intervals_fit

            if not resource_id:
                return jsonify({"success": True, "fecha": fecha, "horarios_disponibles": []})
            conn = get_connection()
            try:
                horarios = [
                    time_value
                    for time_value in horarios
                    if service_intervals_fit(
                        conn, business_id, fecha, time_value, resource_id, group_summary
                    )
                ]
            finally:
                conn.close()
        return jsonify({"success": True, "fecha": fecha, "horarios_disponibles": horarios})
    except Exception:
        logger.exception("Error consultando disponibilidad")
        return jsonify({"success": False, "error": "No se pudo consultar la disponibilidad."}), 500


def api_disponibilidad(fecha):
    from app import get_current_business_id

    return _get_public_availability_response(fecha, get_current_business_id())


def business_api_disponibilidad(slug, fecha):
    from app import get_current_business_id, resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)

    g.current_business = business
    return _get_public_availability_response(fecha, get_current_business_id())


# ============================================================


# Mensaje ÚNICO para toda falla de verificación (sin token, token inválido,
# token de otra persona o de otro negocio): idéntico en todos los casos para
# no revelar si el cliente o el turno existen (anti-enumeración).
_TURNOS_VERIFICATION_ERROR = (
    "No pudimos verificar tu consulta. Ingresá el código de gestión del enlace de confirmación "
    "que recibiste al reservar (en el enlace de gestión del turno)."
)


def _verification_required_response():
    return (
        jsonify(
            {"success": False, "code": "verification_required", "error": _TURNOS_VERIFICATION_ERROR}
        ),
        401,
    )


def _request_value(name):
    """Lee un valor no sensible de JSON body, formulario o query string.

    Precedencia: JSON body > formulario > query string. Se usa para campos
    como `nombre` y `telefono`. El `management_token` NO usa este helper:
    tiene su propio resolver (`_management_token`) cuya prioridad máxima es
    el encabezado `X-Management-Token`.
    """
    data = request.get_json(silent=True)
    if isinstance(data, dict) and name in data and data[name] is not None:
        return str(data[name]).strip()
    if request.form and name in request.form:
        return (request.form.get(name) or "").strip()
    return (request.args.get(name) or "").strip()


def _management_token():
    """Resuelve el `management_token` de la petición.

    Precedencia (gana siempre la primera fuente con valor no vacío):

    1. Encabezado `X-Management-Token` — mecanismo recomendado.
    2. Campo `management_token` del cuerpo JSON.
    3. Campo `management_token` del formulario.
    4. Parámetro `management_token` del query string — compatibilidad con
       consumidores anteriores; el frontend ya no lo envía allí.

    Los valores vacíos se ignoran y se consulta la siguiente fuente. El token
    nunca se registra en logs ni se devuelve en respuestas.
    """
    header = (request.headers.get("X-Management-Token") or "").strip()
    if header:
        return header
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        value = data.get("management_token")
        if value is not None and str(value).strip():
            return str(value).strip()
    for source in (request.form, request.args):
        value = (source.get("management_token") or "").strip()
        if value:
            return value
    return ""


def _get_public_appointments_response(business_id):
    """Consulta de turnos del cliente con VERIFICACIÓN de posesión.

    Exige nombre + teléfono y `management_token`. El token se acepta por
    encabezado `X-Management-Token` (mecanismo recomendado y de mayor
    prioridad) y, por compatibilidad, en el cuerpo JSON, el formulario o el
    query string —en ese orden de prioridad, ver `_management_token`—; el
    frontend no debe enviarlo en query strings. Sin un token válido
    perteneciente a UNO de los turnos de ese cliente en ESTE negocio, la
    respuesta es 401 `verification_required` sin datos personales. El filtro
    por business_id (tenant de la URL) se mantiene en la capa de servicio.
    """
    from app import get_client_ip, is_api_request_allowed

    if not is_api_request_allowed(get_client_ip(), "api:turnos", business_id):
        return jsonify({"success": False, "code": "RATE_LIMITED", "error": _RATE_LIMIT_ERROR}), 429

    nombre = _request_value("nombre")

    telefono = _request_value("telefono")

    if not nombre:
        return jsonify({"success": False, "error": "El nombre es obligatorio."}), 400

    if not telefono:
        return jsonify(
            {"success": False, "error": "El teléfono es obligatorio para consultar tus turnos."}
        ), 400

    management_token = _management_token()

    if not management_token:
        return _verification_required_response()

    try:
        turnos = get_customer_appointments(nombre, telefono, business_id, management_token)

        if turnos is None:
            return _verification_required_response()

        return jsonify({"success": True, "turnos": turnos})

    except Exception:
        logger.exception("Error buscando turnos")

        return jsonify({"success": False, "error": "No se pudieron consultar los turnos."}), 500


def api_turnos():
    from app import get_current_business_id

    business_id = get_current_business_id()
    if business_id is None:
        abort(404)

    return _get_public_appointments_response(business_id)


def business_api_turnos(slug):
    from app import get_current_business_id, resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)

    g.current_business = business
    business_id = get_current_business_id()
    if business_id is None:
        abort(404)

    return _get_public_appointments_response(business_id)


# ============================================================


_BOOKING_REASON_ERRORS = {
    "location_unavailable": (
        "location_unavailable",
        "La reserva a domicilio no está disponible en este momento.",
    ),
    "price_changed": ("price_changed", "La tarifa cambió. Revisá el total antes de confirmar."),
    "invalid_location_or_coverage": (
        "invalid_location_or_coverage",
        "La dirección o zona no tiene cobertura automática.",
    ),
    **{
        reason: (reason, "Verificá tu identidad y consentimiento para continuar.")
        for reason in [
            "verification_required",
            "identity_consent_required",
            "identity_mismatch",
            "identity_blocked",
            "csrf_required",
            "step_up_required",
            "invalid_verification",
        ]
    },
    "past_date": ("past_date", "No podés reservar una fecha que ya pasó."),
    "closed_day": ("closed_day", "Ese día estamos cerrados."),
    "invalid_date": ("invalid_date", "La fecha seleccionada no es válida."),
    "invalid_time": ("invalid_time", "El horario seleccionado no es válido."),
    "occupied": ("occupied", "Ese horario ya está ocupado."),
    "booking_unavailable": (
        "booking_unavailable",
        "No se pueden gestionar nuevas reservas en este momento.",
    ),
    "invalid_name": ("invalid_name", "El nombre y apellido deben tener al menos 2 caracteres."),
    "invalid_phone": ("invalid_phone", "El teléfono debe tener al menos 7 dígitos."),
    "past_time": ("past_time", "Ese horario ya pasó."),
    "invalid_service": ("invalid_service", "El servicio seleccionado no está disponible."),
    "invalid_resource": (
        "invalid_resource",
        "El recurso seleccionado no es válido o no está disponible.",
    ),
}


def _booking_contact_error(nombre, telefono, email, business_id):
    if not nombre:
        return (jsonify({"success": False, "error": "El nombre y apellido son obligatorios."}), 400)
    if not telefono:
        return (jsonify({"success": False, "error": _PHONE_REQUIRED}), 400)
    if email and not validate_email(email):
        return (jsonify({"success": False, "error": "El email no es válido."}), 400)
    if not email and notifications_enabled(business_id):
        return (
            jsonify(
                {
                    "success": False,
                    "code": "email_required",
                    "reason": "email_required",
                    "error": "El email es obligatorio para poder enviarte la confirmación del turno.",
                }
            ),
            400,
        )

    return None


def _booking_resource_id(resource_id_raw):
    resource_id = None
    if resource_id_raw is not None:
        try:
            resource_id = int(resource_id_raw)
            if resource_id <= 0:
                resource_id = None
        except (ValueError, TypeError):
            return None, (jsonify({"success": False, "error": "resource_id inválido."}), 400)

    return resource_id, None


def _validate_booking_payload(data, business_id):
    """Valida el cuerpo de /api/reservar; devuelve (valores, error)."""
    nombre = data.get("nombre", "")
    telefono = data.get("telefono", "")
    if not isinstance(nombre, str) or not isinstance(telefono, str):
        return None, (
            jsonify({"success": False, "error": "Nombre y teléfono deben ser texto."}),
            400,
        )
    nombre = nombre.strip()
    telefono = telefono.strip()

    email = data.get("email", "")
    if not isinstance(email, str):
        email = ""
    email = email.strip()

    servicio = data.get("servicio")
    fecha = data.get("fecha")
    hora = data.get("hora")

    contact_error = _booking_contact_error(nombre, telefono, email, business_id)
    if contact_error is not None:
        return None, contact_error

    from services.legal_acceptance import validate_terms_acceptance

    terms_ok, terms_error = validate_terms_acceptance(data)
    if not terms_ok:
        return None, (
            jsonify({"success": False, "code": "terms_required", "error": terms_error}),
            400,
        )

    abuse_check = enforce_public_booking_abuse_checks(data, telefono, email, business_id)
    if abuse_check is not None:
        return None, abuse_check

    services = get_active_services_scoped(business_id) if business_id is not None else []
    if servicio not in {row["name"] for row in services}:
        return None, (
            jsonify({"success": False, "error": "El servicio seleccionado no es válido."}),
            400,
        )
    if not fecha or not hora:
        return None, (
            jsonify({"success": False, "error": "La fecha y el horario son obligatorios."}),
            400,
        )

    resource_id, resource_error = _booking_resource_id(data.get("resource_id"))
    if resource_error is not None:
        return None, resource_error

    idempotency_key = data.get("idempotency_key")
    if idempotency_key is not None and (
        not isinstance(idempotency_key, str) or not idempotency_key
    ):
        idempotency_key = None

    return (
        {
            "nombre": nombre,
            "telefono": telefono,
            "email": email,
            "servicio": servicio,
            "fecha": fecha,
            "hora": hora,
            "resource_id": resource_id,
            "idempotency_key": idempotency_key,
            "terms_version": data.get("terms_version", "").strip(),
            "modality": data.get("modality", "local"),
            "domicilio_location": data.get("domicilio_location"),
            "accepted_total_cents": data.get("accepted_total_cents"),
        },
        None,
    )


def _send_booking_confirmation_emails(resultado, business_id):
    from app import send_business_confirmation_email, send_confirmation_email

    try:
        current = getattr(g, "current_business", None) or {}
        slug = current.get("slug") or None
        from application.public_urls import public_url

        base_url = public_url("").rstrip("/")
        appointment_data = {
            "id": resultado.get("appointment_id"),
            "customer_name": resultado.get("customer_name"),
            "customer_email": resultado.get("customer_email"),
            "service": resultado.get("service"),
            "appointment_date": resultado.get("appointment_date"),
            "appointment_time": resultado.get("appointment_time"),
            "appointment_end": resultado.get("appointment_end"),
        }
        send_confirmation_email(
            business_id,
            appointment_data,
            management_token=resultado.get("management_token"),
            slug=slug,
            public_base_url=base_url,
        )
        send_business_confirmation_email(business_id, appointment_data)
    except Exception:
        logger.exception("Error enviando confirmación de turno")


def _booking_success_response(resultado, business_id):
    from database.customer_identity import is_identity_enabled
    from database.database import get_connection

    conn = get_connection()
    try:
        enabled = is_identity_enabled(conn, business_id)
    finally:
        conn.close()
    if enabled:
        from services.identity.authorization import record_booking_receipt

        record_booking_receipt(business_id, resultado["appointment_id"])
    _complete_local_scheduling(business_id, "book")
    if resultado.get("idempotent_replay"):
        return (
            jsonify(
                {
                    "success": True,
                    "appointment_id": resultado.get("appointment_id"),
                    "idempotent_replay": True,
                    "message": "Este turno ya estaba reservado.",
                }
            ),
            200,
        )

    _send_booking_confirmation_emails(resultado, business_id)

    response_data = {
        "success": True,
        "appointment_id": resultado.get("appointment_id"),
        "management_token": resultado.get("management_token"),
        "message": "El turno fue reservado correctamente.",
    }
    if resultado.get("resource_id"):
        response_data["resource_id"] = resultado["resource_id"]
        resource = get_resource_scoped(resultado["resource_id"], business_id)
        if resource:
            response_data["resource_nombre"] = resource["name"]

    return jsonify(response_data), 201


def _create_public_appointment_response(business_id):
    from app import get_client_ip, is_api_request_allowed, json_object

    if not is_api_request_allowed(get_client_ip(), "api:reservar", business_id):
        return jsonify({"success": False, "code": "RATE_LIMITED", "error": _RATE_LIMIT_ERROR}), 429

    try:
        data = json_object()
        if data is None:
            return jsonify({"success": False, "error": _INVALID_JSON_BODY}), 400

        values, error = _validate_booking_payload(data, business_id)
        if error:
            return error

        nombre = values["nombre"]
        telefono = values["telefono"]
        email = values["email"]
        servicio = values["servicio"]
        fecha = values["fecha"]
        hora = values["hora"]
        resource_id = values["resource_id"]
        idempotency_key = values["idempotency_key"]

        terms_acceptance = {
            "subject_type": "customer",
            "subject_id": telefono,
            "channel": "api_reservar",
            "terms_version": values["terms_version"],
            "ip_address": get_client_ip(),
            "user_agent": request.headers.get("User-Agent"),
        }
        from routes.public import _current_verification_id

        resultado = create_appointment(
            customer_name=nombre,
            phone=telefono,
            service=servicio,
            appointment_date=fecha,
            appointment_time=hora,
            business_id=business_id,
            email=email or None,
            resource_id=resource_id,
            idempotency_key=idempotency_key,
            terms_acceptance=terms_acceptance,
            verification_id=_current_verification_id(business_id),
            modality=values["modality"],
            domicilio_location=values["domicilio_location"],
            accepted_total_cents=values["accepted_total_cents"],
        )

        # ----------------------------------------------------
        # CUPO DE RESERVAS ACTIVAS POR CONTACTO (ENFORCEMENT)
        #
        # El chequeo de arriba es fail-fast: corre fuera de la transacción. Este
        # es el resultado del recontaje atómico dentro de `create_appointment`,
        # que es el que no puede eludirse con solicitudes simultáneas.
        # ----------------------------------------------------

        if resultado.get("reason") == "contact_limit":
            return contact_limit_response(resultado.get("contact_limit_kind"))

        if resultado.get("success"):
            session.pop("verified_identity", None)
            return _booking_success_response(resultado, business_id)

        reason = resultado.get("reason")
        code, message = _BOOKING_REASON_ERRORS.get(
            reason, ("INTERNAL_ERROR", "No se pudo realizar la reserva.")
        )
        if code == "INTERNAL_ERROR":
            return jsonify({"success": False, "code": code, "error": message}), 500
        return jsonify({"success": False, "code": code, "reason": reason, "error": message}), 400

    except Exception:
        logger.exception("Error reservando turno")

        return jsonify(
            {
                "success": False,
                "code": "INTERNAL_ERROR",
                "error": "No pudimos confirmar tu reserva. Revisá tus turnos antes de volver a intentar. Si el problema sigue, contactá al comercio.",
            }
        ), 500


def api_reservar():
    from app import get_current_business_id

    return _create_public_appointment_response(get_current_business_id())


def business_api_reservar(slug):
    from app import get_current_business_id, resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)

    g.current_business = business
    business_id = get_current_business_id()
    if business_id is None:
        abort(404)

    return _create_public_appointment_response(business_id)


# ============================================================


def _parse_manage_appointment_id():
    raw = request.args.get("id") or (request.form.get("id") or request.view_args.get("id"))
    try:
        appointment_id = int(raw)
    except (TypeError, ValueError):
        return None
    return appointment_id if appointment_id > 0 else None


def _reload_appointment(appointment_id, business_id, token):
    appointment = get_appointment_by_token(appointment_id, business_id, token)
    return dict(appointment) if appointment is not None else None


def _handle_cancel_action(appointment_id, appointment, business_id, token):
    if not cancel_appointment(
        appointment_id, appointment.get("phone") or "", business_id, management_token=token
    ):
        return None, "No se pudo cancelar el turno. Puede que ya haya sido cancelado.", appointment
    _complete_local_scheduling(business_id, "cancel")
    return (
        "Tu turno fue cancelado correctamente.",
        None,
        _reload_appointment(appointment_id, business_id, token),
    )


def _handle_reschedule_action(appointment_id, appointment, business_id, token):
    from app import _human_reschedule_error

    nueva_fecha = (request.form.get("fecha") or "").strip()
    nueva_hora = (request.form.get("hora") or "").strip()
    domicile_location = None
    accepted_total = None
    if appointment.get("modality") == "domicilio":
        domicile_location = {
            field: request.form.get(field, "")
            for field in (
                "locality",
                "zone",
                "street",
                "reference",
                "floor",
                "instructions",
                "latitude",
                "longitude",
            )
        }
        raw_total = request.form.get("accepted_total_cents", "")
        accepted_total = int(raw_total) if raw_total.isdecimal() else None
    res = reschedule_appointment(
        appointment_id,
        nueva_fecha,
        nueva_hora,
        appointment.get("phone") or "",
        business_id,
        management_token=token,
        domicilio_location=domicile_location,
        accepted_total_cents=accepted_total,
    )
    if not res.get("success"):
        return (
            None,
            "No se pudo reprogramar el turno: " + _human_reschedule_error(res.get("reason")),
            appointment,
        )
    _complete_local_scheduling(business_id, "reschedule")
    return (
        "Tu turno fue reprogramado correctamente.",
        None,
        _reload_appointment(appointment_id, business_id, token),
    )


def _redeem_reward(business_id, appointment):
    settings = ensure_loyalty_settings_scoped(business_id)
    account = None
    if settings and settings.get("enabled"):
        account = loyalty.get_account(business_id, appointment.get("phone") or "")
    if not account:
        return {"success": False, "reason": "disabled"}
    return loyalty.redeem(
        business_id,
        account["id"],
        request.form.get("reward_id"),
        request.form.get("idempotency_key"),
    )


def _handle_manage_action(appointment_id, appointment, business_id, token):
    """Devuelve (message, error, appointment) tras procesar la acción POST."""
    action = request.form.get("action", "")
    if action == "cancelar":
        return _handle_cancel_action(appointment_id, appointment, business_id, token)
    if action == "reprogramar":
        return _handle_reschedule_action(appointment_id, appointment, business_id, token)
    if action == "canjear":
        result = _redeem_reward(business_id, appointment)
        if result["success"]:
            return "Canje realizado correctamente.", None, appointment
        return None, "No se pudo realizar el canje: " + result["reason"], appointment
    return None, None, appointment


def public_manage_turno(slug, token):
    from app import get_current_business_id, resolve_business

    business = resolve_business(slug)
    if business is None or business.get("slug") != slug:
        abort(404)

    g.current_business = business
    business_id = get_current_business_id()
    if business_id is None:
        abort(404)

    settings = get_business_settings_scoped(business_id)
    frontend_config = build_public_frontend_config(
        visual_identity.effective_public_settings(business_id, settings)
    )

    appointment_id = _parse_manage_appointment_id()
    appointment = (
        _reload_appointment(appointment_id, business_id, token)
        if appointment_id is not None
        else None
    )
    if appointment is None:
        return render_template(
            _MANAGE_TURNO_TEMPLATE,
            business=business,
            appointment=None,
            error="El enlace no es válido o el turno no existe.",
            message=None,
            public_frontend_config=frontend_config,
        ), 404

    error = None
    message = None

    if request.method == "POST":
        if not valid_csrf_token(request.form.get("csrf_token")):
            abort(403)
        message, error, appointment = _handle_manage_action(
            appointment_id, appointment, business_id, token
        )

    domicile_detail = None
    visit_status = None
    if appointment and appointment.get("modality") == "domicilio":
        from services.domicilio_booking import private_detail

        conn = get_connection()
        try:
            domicile_detail = private_detail(conn, business_id, appointment_id)
            if appointment["status"] == "confirmed":
                visit = conn.execute(
                    "SELECT state FROM domicilio_visit_state WHERE business_id=? AND appointment_id=? "
                    "AND appointment_date=? AND appointment_time=?",
                    (
                        business_id,
                        appointment_id,
                        appointment["appointment_date"],
                        str(appointment["appointment_time"])[:5],
                    ),
                ).fetchone()
                visit_status = {"en_route": "En camino", "arrived": "Llegó"}.get(
                    visit["state"] if visit else "", "Confirmada"
                )
        finally:
            conn.close()
    return render_template(
        _MANAGE_TURNO_TEMPLATE,
        business=business,
        appointment=appointment,
        error=error,
        message=message,
        loyalty=_loyalty_public_context(business_id, appointment),
        management_code=token,
        domicile_detail=domicile_detail,
        visit_status=visit_status,
        public_frontend_config=frontend_config,
    )


def _loyalty_public_context(business_id, appointment):
    """Contexto público de fidelización para la vista del cliente.

    Devuelve un dict que la plantilla usa para mostrar el bloque "Mis puntos".
    Si fidelización está desactivada o no hay cuenta, devuelve un estado minimal
    para no inventar puntos de un sistema apagado.
    """
    if appointment is None:
        return {"enabled": False, "balance": 0, "settings": None}
    settings = ensure_loyalty_settings_scoped(business_id)
    enabled = bool(settings and settings.get("enabled"))
    if not enabled:
        return {"enabled": False, "balance": 0, "settings": settings}
    phone = (appointment.get("phone") or "").strip()
    balance = loyalty.get_balance(business_id, phone) if phone else 0
    return {
        "enabled": True,
        "balance": balance,
        "points_per_completed": settings.get("points_per_completed_appointment") if settings else 0,
        "rewards": loyalty.list_rewards(business_id, active_only=True),
        "idempotency_key": secrets.token_urlsafe(24),
    }


# ============================================================


def _cancel_public_appointment_response(business_id):
    from app import get_client_ip, is_api_request_allowed, json_object

    if not is_api_request_allowed(get_client_ip(), "api:cancelar", business_id):
        return jsonify({"success": False, "code": "RATE_LIMITED", "error": _RATE_LIMIT_ERROR}), 429

    try:
        data = json_object()
        if data is None:
            return jsonify({"success": False, "error": _INVALID_JSON_BODY}), 400

        appointment_id = data.get("appointment_id")

        telefono = data.get("telefono", "").strip()

        if not appointment_id:
            return jsonify({"success": False, "error": "Falta el ID del turno."}), 400

        management_token = _management_token()

        telefono = data.get("telefono", "").strip()
        customer_name = data.get("customer_name", "").strip()

        if not telefono:
            return jsonify({"success": False, "error": _PHONE_REQUIRED}), 400

        if not management_token:
            return jsonify(
                {
                    "success": False,
                    "error": "El token de gestión es obligatorio para cancelar un turno.",
                }
            ), 400

        if not customer_name:
            return jsonify(
                {"success": False, "error": "El nombre del cliente es obligatorio."}
            ), 400

        resultado = cancel_appointment(
            appointment_id,
            telefono,
            business_id,
            management_token,
            customer_name if customer_name else None,
        )

        if not resultado:
            return jsonify(
                {
                    "success": False,
                    "error": "No pudimos encontrar ese turno con el token de gestión indicado. Verificá el enlace de gestión e intentá nuevamente.",
                }
            ), 400

        _complete_local_scheduling(business_id, "cancel")
        return jsonify(
            {
                "success": True,
                "appointment_id": appointment_id,
                "message": "El turno fue cancelado correctamente.",
            }
        )

    except Exception:
        logger.exception("Error cancelando turno")

        return jsonify(
            {"success": False, "code": "INTERNAL_ERROR", "error": "No se pudo cancelar el turno."}
        ), 500


def api_cancelar():
    from app import get_current_business_id

    return _cancel_public_appointment_response(get_current_business_id())


def business_api_cancelar(slug):
    from app import get_current_business_id, resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)

    g.current_business = business
    business_id = get_current_business_id()
    if business_id is None:
        abort(404)

    return _cancel_public_appointment_response(business_id)


# ============================================================


_RESCHEDULE_REASON_ERRORS = {
    "occupied": ("occupied", "El nuevo horario ya está ocupado.", None),
    "booking_unavailable": (
        "booking_unavailable",
        "No se pueden gestionar reservas en este momento.",
        409,
    ),
    "not_found": (
        "not_found",
        "No pudimos encontrar ese turno con el token de gestión indicado. "
        "Verificá el enlace de gestión e intentá nuevamente.",
        None,
    ),
    "invalid_appointment_id": ("invalid_appointment_id", "El ID del turno no es válido.", 400),
    "invalid_time": ("invalid_time", "El horario seleccionado no es válido.", 400),
    "past_time": ("past_time", "Ese horario ya pasó.", 400),
    "past_date": ("past_date", "No podés reprogramar el turno para una fecha que ya pasó.", 400),
    "closed_day": ("closed_day", "Ese día estamos cerrados.", 400),
    "invalid_date": ("invalid_date", "La fecha seleccionada no es válida.", 400),
}


def _validate_reschedule_payload(data):
    appointment_id = data.get("appointment_id")
    nueva_fecha = data.get("nueva_fecha")
    nueva_hora = data.get("nueva_hora")
    if not appointment_id:
        return None, (jsonify({"success": False, "error": "Falta el ID del turno."}), 400)
    management_token = _management_token()
    telefono = data.get("telefono", "").strip()
    customer_name = data.get("customer_name", "").strip()
    if not nueva_fecha or not nueva_hora:
        return None, (
            jsonify({"success": False, "error": "La nueva fecha y hora son obligatorias."}),
            400,
        )
    if not telefono:
        return None, (jsonify({"success": False, "error": _PHONE_REQUIRED}), 400)
    if not management_token:
        return None, (
            jsonify(
                {
                    "success": False,
                    "error": "El token de gestión es obligatorio para reprogramar un turno.",
                }
            ),
            400,
        )
    if not customer_name:
        return None, (
            jsonify({"success": False, "error": "El nombre del cliente es obligatorio."}),
            400,
        )
    return {
        "appointment_id": appointment_id,
        "nueva_fecha": nueva_fecha,
        "nueva_hora": nueva_hora,
        "telefono": telefono,
        "customer_name": customer_name,
        "management_token": management_token,
    }, None


def _get_public_reschedule_response(business_id):
    from app import get_client_ip, is_api_request_allowed, json_object

    if not is_api_request_allowed(get_client_ip(), "api:reprogramar", business_id):
        return jsonify({"success": False, "code": "RATE_LIMITED", "error": _RATE_LIMIT_ERROR}), 429

    try:
        data = json_object()
        if data is None:
            return jsonify({"success": False, "error": _INVALID_JSON_BODY}), 400

        values, error = _validate_reschedule_payload(data)
        if error:
            return error

        resultado = reschedule_appointment(
            values["appointment_id"],
            values["nueva_fecha"],
            values["nueva_hora"],
            values["telefono"],
            business_id,
            values["management_token"],
            values["customer_name"] if values["customer_name"] else None,
        )

        # ----------------------------------------------------
        # CUPO DE RESERVAS ACTIVAS POR CONTACTO
        #
        # Mismo enforcement atómico que en la creación: el turno que se mueve se
        # excluye del recontaje, así que reprogramar uno de los turnos que ya se
        # tienen sigue permitido. Solo se rechaza cuando la jugada dejaría al
        # contacto por encima del máximo (típicamente: mover una reserva vieja a
        # una fecha futura estando ya al límite).
        # ----------------------------------------------------

        if resultado.get("reason") == "contact_limit":
            return contact_limit_response(resultado.get("contact_limit_kind"))

        reason = resultado.get("reason")
        if reason in _RESCHEDULE_REASON_ERRORS:
            code, message, status = _RESCHEDULE_REASON_ERRORS[reason]
            body = jsonify({"success": False, "code": code, "reason": reason, "error": message})
            return (body, status) if status is not None else body

        # ----------------------------------------------------
        # CORRECTO
        # ----------------------------------------------------

        if resultado.get("success") is True:
            _complete_local_scheduling(business_id, "reschedule")
        return jsonify(
            {
                "success": True,
                "appointment_id": values["appointment_id"],
                "message": "El turno fue reprogramado correctamente.",
            }
        )

    except Exception:
        logger.exception("Error reprogramando turno")

        return jsonify(
            {
                "success": False,
                "code": "INTERNAL_ERROR",
                "error": "No se pudo reprogramar el turno.",
            }
        ), 500


def api_reprogramar():
    from app import get_current_business_id

    return _get_public_reschedule_response(get_current_business_id())


def business_api_reprogramar(slug):
    from app import get_current_business_id, resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)

    g.current_business = business
    business_id = get_current_business_id()
    if business_id is None:
        abort(404)

    return _get_public_reschedule_response(business_id)


# ============================================================
