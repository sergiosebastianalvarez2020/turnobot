"""Local, business-scoped answers for common public chat questions."""

from __future__ import annotations

import re
import unicodedata

_COORDINATES = re.compile(r"-?\d{1,2}[,.]\d{4,}\s*[,;/ ]\s*-?\d{1,3}[,.]\d{4,}")


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFD", value.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(plain.split()).strip(" ¿?¡!.,;:")


def _has_phrase(message: str, *phrases: str) -> bool:
    return any(phrase in message for phrase in phrases)


def answer(business_id: int | None, message: str) -> str:
    """Answer common public questions without sending their text to a provider."""
    if business_id is None:
        return "No pude identificar el comercio. Abrí su página y probá nuevamente."

    normalized = _normalize(message)
    if _has_phrase(
        normalized,
        "domicilio",
        "a domicilio",
        "cobertura",
        "traslado",
        "direccion",
        "calle",
        "coordenada",
        "referencia",
    ) or _COORDINATES.search(normalized):
        return "Para consultar cobertura y tarifa de traslado, completá el formulario seguro de reserva."

    from services.ai import get_business_hours_prompt, get_services_prompt

    try:
        if _has_phrase(
            normalized,
            "servicio",
            "servicios",
            "precio",
            "precios",
            "cuanto cuesta",
            "cuanto sale",
            "costo",
            "valor",
        ):
            services = get_services_prompt(business_id)
            if _has_phrase(
                normalized, "precio", "precios", "cuanto cuesta", "cuanto sale", "costo", "valor"
            ):
                return "Estos son los servicios y sus precios actuales:\n" + services
            return "Estos son los servicios disponibles y sus precios:\n" + services

        if _has_phrase(normalized, "horario", "horarios", "abren", "abierto", "cerrado"):
            return "Estos son los horarios del comercio:\n" + get_business_hours_prompt(business_id)
    except Exception:
        return "No pude consultar esa información ahora. Probá nuevamente o abrí el formulario de reserva."

    if _has_phrase(normalized, "disponibilidad", "horario disponible", "turno disponible"):
        return "Elegí el servicio y la fecha en el selector para consultar horarios disponibles."
    if _has_phrase(normalized, "reservar", "reserva", "turno", "agendar"):
        return "Podés iniciar la reserva desde el selector de turnos del comercio."
    if _has_phrase(normalized, "cancelar", "reprogramar", "cambiar mi turno", "mis turnos"):
        return "Para cambiar o cancelar un turno, abrí Mis turnos e iniciá sesión con tu identidad verificada."
    if _has_phrase(normalized, "persona", "humana", "humano", "asesor"):
        return "Para hablar con el comercio, usá sus datos de contacto publicados en la página."
    if normalized in {"hola", "buenas", "buen dia", "buenas tardes", "buenas noches"}:
        return "¡Hola! Puedo ayudarte con servicios, precios, horarios y reservas."
    return (
        "Puedo ayudarte con servicios, precios, horarios y reservas. "
        "Para una consulta específica, elegí una opción del selector del comercio."
    )
