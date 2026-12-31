"""
Registro de rutas de la API pública - customer-facing API y gestión pública de turnos.
"""

from routes.public import public_verify_confirm, public_verify_request
from routes.public_api import (
    api_cancelar,
    api_disponibilidad,
    api_puntos,
    api_recursos,
    api_reprogramar,
    api_reservar,
    api_servicios,
    api_turnos,
    business_api_cancelar,
    business_api_disponibilidad,
    business_api_puntos,
    business_api_recursos,
    business_api_reprogramar,
    business_api_reservar,
    business_api_servicios,
    business_api_turnos,
    business_chat,
    business_public_confirm_human_handoff,
    business_public_current_conversation_messages,
    chat,
    public_confirm_human_handoff,
    public_conversation_messages,
    public_current_conversation_messages,
    public_manage_turno,
)


def register(app):
    """Registra las rutas de la API pública.

    Args:
        app: Instancia de Flask application.
    """
    # Public API routes - customer-facing API and public turn management
    app.add_url_rule("/chat", endpoint="chat", view_func=chat, methods=["POST"])
    app.add_url_rule(
        "/b/<slug>/chat", endpoint="business_chat", view_func=business_chat, methods=["POST"]
    )
    app.add_url_rule(
        "/api/conversations/current/messages",
        endpoint="public_current_conversation_messages",
        view_func=public_current_conversation_messages,
        methods=["GET"],
    )
    app.add_url_rule(
        "/api/conversations/current/handoff",
        endpoint="public_confirm_human_handoff",
        view_func=public_confirm_human_handoff,
        methods=["POST"],
    )
    app.add_url_rule(
        "/b/<slug>/api/conversations/current/handoff",
        endpoint="business_public_confirm_human_handoff",
        view_func=business_public_confirm_human_handoff,
        methods=["POST"],
    )
    app.add_url_rule(
        "/b/<slug>/api/conversations/current/messages",
        endpoint="business_public_current_conversation_messages",
        view_func=business_public_current_conversation_messages,
        methods=["GET"],
    )
    app.add_url_rule(
        "/api/conversations/<public_token>/messages",
        endpoint="public_conversation_messages",
        view_func=public_conversation_messages,
        methods=["GET"],
    )
    app.add_url_rule(
        "/api/servicios", endpoint="api_servicios", view_func=api_servicios, methods=["GET"]
    )
    app.add_url_rule(
        "/b/<slug>/api/servicios",
        endpoint="business_api_servicios",
        view_func=business_api_servicios,
        methods=["GET"],
    )
    app.add_url_rule(
        "/api/recursos", endpoint="api_recursos", view_func=api_recursos, methods=["GET"]
    )
    app.add_url_rule(
        "/b/<slug>/api/recursos",
        endpoint="business_api_recursos",
        view_func=business_api_recursos,
        methods=["GET"],
    )
    app.add_url_rule("/api/puntos", endpoint="api_puntos", view_func=api_puntos, methods=["GET"])
    app.add_url_rule(
        "/b/<slug>/api/puntos",
        endpoint="business_api_puntos",
        view_func=business_api_puntos,
        methods=["GET"],
    )
    app.add_url_rule(
        "/api/disponibilidad/<fecha>",
        endpoint="api_disponibilidad",
        view_func=api_disponibilidad,
        methods=["GET"],
    )
    app.add_url_rule(
        "/b/<slug>/api/disponibilidad/<fecha>",
        endpoint="business_api_disponibilidad",
        view_func=business_api_disponibilidad,
        methods=["GET"],
    )

    app.add_url_rule(
        "/api/turnos", endpoint="api_turnos", view_func=api_turnos, methods=["GET", "POST"]
    )

    app.add_url_rule(
        "/b/<slug>/api/turnos",
        endpoint="business_api_turnos",
        view_func=business_api_turnos,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/api/reservar", endpoint="api_reservar", view_func=api_reservar, methods=["POST"]
    )
    app.add_url_rule(
        "/b/<slug>/api/reservar",
        endpoint="business_api_reservar",
        view_func=business_api_reservar,
        methods=["POST"],
    )
    app.add_url_rule(
        "/b/<slug>/turno/<token>",
        endpoint="public_manage_turno",
        view_func=public_manage_turno,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/api/cancelar", endpoint="api_cancelar", view_func=api_cancelar, methods=["POST"]
    )
    app.add_url_rule(
        "/b/<slug>/api/cancelar",
        endpoint="business_api_cancelar",
        view_func=business_api_cancelar,
        methods=["POST"],
    )
    app.add_url_rule(
        "/api/reprogramar", endpoint="api_reprogramar", view_func=api_reprogramar, methods=["POST"]
    )
    app.add_url_rule(
        "/b/<slug>/api/reprogramar",
        endpoint="business_api_reprogramar",
        view_func=business_api_reprogramar,
        methods=["POST"],
    )
    app.add_url_rule(
        "/api/verify/request",
        endpoint="public_verify_request",
        view_func=lambda: public_verify_request(app),
        methods=["POST"],
    )
    app.add_url_rule(
        "/b/<slug>/api/verify/request",
        endpoint="business_public_verify_request",
        view_func=lambda slug: public_verify_request(app),
        methods=["POST"],
    )
    app.add_url_rule(
        "/api/verify/confirm",
        endpoint="public_verify_confirm",
        view_func=lambda: public_verify_confirm(app),
        methods=["POST"],
    )
    app.add_url_rule(
        "/b/<slug>/api/verify/confirm",
        endpoint="business_public_verify_confirm",
        view_func=lambda slug: public_verify_confirm(app),
        methods=["POST"],
    )
