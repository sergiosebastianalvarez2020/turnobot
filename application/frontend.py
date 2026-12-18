"""Contrato público del frontend y límites de chat (Bloque 5B, Paso 5).

build_public_frontend_config y las constantes de límites de mensajes/chat
extraídos de app.py, manteniendo lógica idéntica.
"""

from application.media import rewrite_external_logo_url
from application.theme_colors import (
    DEFAULT_BACKGROUND,
    DEFAULT_FONT,
    DEFAULT_PRIMARY,
    DEFAULT_SECONDARY,
    DEFAULT_TEXT,
    derive_palette,
    normalize_hex,
)

MAX_MESSAGE_LENGTH = 1_000
MAX_HISTORY_MESSAGES = 12
MAX_HISTORY_CONTENT_LENGTH = 2_000


_DEFAULT_OVERLAY_OPACITY = 0.55


def _settings_get(settings, key):
    try:
        return settings[key]
    except (KeyError, IndexError, TypeError):
        return None


def _media_url(settings, visual_identity, key):
    current = _settings_get(settings, key)
    if current is None:
        current = visual_identity.get(key, "")
    value = str(current or "").strip()
    if value.startswith("/media/") or value.startswith(("http://", "https://")):
        return rewrite_external_logo_url(value) or ""
    return ""


def _overlay_opacity(settings, visual_identity):
    try:
        opacity = float(_settings_get(settings, "header_overlay_opacity"))
    except (TypeError, ValueError):
        try:
            opacity = float(visual_identity.get("header_overlay_opacity", _DEFAULT_OVERLAY_OPACITY))
        except (TypeError, ValueError):
            opacity = _DEFAULT_OVERLAY_OPACITY
    if not 0.0 <= opacity <= 1.0:
        return _DEFAULT_OVERLAY_OPACITY
    return opacity


def build_public_frontend_config(settings=None):
    """Construye el contrato público del frontend sin exponer autoridad tenant."""
    settings = settings or {}
    visual_identity = _settings_get(settings, "visual_identity")
    if not isinstance(visual_identity, dict):
        visual_identity = {}

    def value(key, default):
        return _settings_get(settings, key) or default

    overlay_opacity = _overlay_opacity(settings, visual_identity)
    primary = normalize_hex(_settings_get(settings, "primary_color"), DEFAULT_PRIMARY)
    secondary = normalize_hex(_settings_get(settings, "secondary_color"), DEFAULT_SECONDARY)
    background = normalize_hex(_settings_get(settings, "page_background_color"), DEFAULT_BACKGROUND)
    text = normalize_hex(_settings_get(settings, "page_text_color"), DEFAULT_TEXT)
    font_family = str(value("font_family", DEFAULT_FONT)) or DEFAULT_FONT

    # Paleta completa: derivados (hover/dark/light/rgb) calculados desde primary
    # para que la cascada de style.css no quede pegada al azul por defecto.
    palette = derive_palette(primary=primary, secondary=secondary, background=background, text=text)
    palette["font_family"] = font_family

    return {
        "business": {
            "name": value("business_name", "Mi negocio"),
            "type": value("business_type", "Negocio"),
            "initials": value("business_initials", ""),
            "description": value("business_description", ""),
            "timezone": value("timezone", "UTC"),
            "notifications_enabled": bool(value("notifications_enabled", 0)),
        },
        "branding": {
            "logo_url": _media_url(settings, visual_identity, "logo_url"),
            "favicon_url": _media_url(settings, visual_identity, "favicon_url"),
            "cover_image_url": _media_url(settings, visual_identity, "cover_image_url"),
            "header_bg_image_url": _media_url(settings, visual_identity, "header_bg_image_url"),
            "header_overlay_opacity": overlay_opacity,
            "primary_color": primary,
            "secondary_color": secondary,
        },
        "content": {
            "welcome_label": "BIENVENIDO A {business_name}",
            "welcome_title": "Tu próxima visita empieza acá.",
            "welcome_description": "Soy el recepcionista virtual de {business_name}, {business_description}. Puedo ayudarte con servicios, horarios y turnos.",
            "initial_message": "¡Hola! 👋\n\n¿En qué puedo ayudarte hoy?",
            "quick_actions": [
                {
                    "label": "Servicios",
                    "sub": "Ver todos los servicios",
                    "message": "¿Qué servicios tienen y cuánto cuestan?",
                },
                {
                    "label": "Disponibilidad",
                    "sub": "Ver horarios disponibles",
                    "message": "¿Qué horarios hay disponibles?",
                },
                {
                    "label": "Reservar",
                    "sub": "Agendar un turno",
                    "message": "Quiero reservar un turno",
                },
                {
                    "label": "Mis turnos",
                    "sub": "Ver mis reservas",
                    "message": "Quiero consultar mis turnos",
                },
            ],
        },
        "theme": palette,
    }
