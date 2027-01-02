"""Deterministic, provider-wide allowlist for outbound assistant data."""

from __future__ import annotations

import unicodedata
from typing import Any

SAFE_SYSTEM_INSTRUCTION = (
    "Respondé brevemente en español. Recibís solo una intención pública estructurada. "
    "No solicites ni inventes datos del comercio, clientes, ubicaciones, precios u horarios."
)
SAFE_PROVIDER_PROBE = "Responde solamente OK."

_MESSAGE_ALIASES = {
    "reservar turno": "reservar turno",
    "quiero reservar": "reservar turno",
    "quiero un turno": "reservar turno",
    "quiero reservar un turno": "reservar turno",
    "a domicilio": "a domicilio",
    "domicilio": "a domicilio",
    "en el local": "en el local",
    "local": "en el local",
    "consultar disponibilidad": "consultar disponibilidad",
    "hay disponibilidad": "consultar disponibilidad",
    "consultar horarios": "consultar horarios",
    "horarios": "consultar horarios",
    "que horarios tienen": "consultar horarios",
    "consultar servicios": "consultar servicios",
    "servicios": "consultar servicios",
    "que servicios ofrecen": "consultar servicios",
    "consultar precios": "consultar precios",
    "precios": "consultar precios",
    "que precios tienen": "consultar precios",
    "quiero cancelar": "quiero cancelar",
    "cancelar turno": "quiero cancelar",
    "quiero reprogramar": "quiero reprogramar",
    "reprogramar turno": "quiero reprogramar",
    "estado de mi visita": "estado de mi visita",
    "hablar con una persona": "hablar con una persona",
    "si": "si",
    "no": "no",
}
_SAFE_MESSAGES = frozenset(_MESSAGE_ALIASES.values())


def _field(value: Any, name: str, alias: str | None = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, value.get(alias) if alias else None)
    result = getattr(value, name, None)
    if result is None and alias:
        result = getattr(value, alias, None)
    return result


def _normalize(message: str) -> str:
    ascii_text = "".join(
        char
        for char in unicodedata.normalize("NFD", message.casefold())
        if not unicodedata.combining(char)
    )
    return " ".join(ascii_text.split()).strip(" ¿?¡!.,;:")


def safe_message(message: Any) -> str | None:
    """Map exact public choices to canonical intent text; never retain free text."""
    if not isinstance(message, str) or len(message) > 120:
        return None
    return _MESSAGE_ALIASES.get(_normalize(message))


def _model_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            result = dump(exclude_none=True, by_alias=True)
        except (TypeError, ValueError):
            return None
        return result if isinstance(result, dict) else None
    return None


def _content_text(contents: Any) -> tuple[str | None, bool]:
    """Return the sole user text and whether the content shape is allowlisted."""
    if not isinstance(contents, (list, tuple)) or len(contents) != 1:
        return None, False
    content = contents[0]
    content_fields = _model_dict(content)
    if content_fields is None or set(content_fields) != {"role", "parts"}:
        return None, False
    role = _field(content, "role")
    parts = _field(content, "parts")
    if role != "user" or not isinstance(parts, (list, tuple)) or len(parts) != 1:
        return None, False
    part = parts[0]
    part_fields = _model_dict(part)
    if part_fields is None or set(part_fields) != {"text"}:
        return None, False
    text = _field(part, "text")
    if not isinstance(text, str):
        return None, False
    return text, True


def _valid_config(config: Any) -> bool:
    raw = _model_dict(config)
    if raw is None:
        return False
    system_instruction = raw.get("systemInstruction", raw.get("system_instruction"))
    if system_instruction != SAFE_SYSTEM_INSTRUCTION:
        # The only other permitted provider request is the fixed admin health probe.
        return False
    allowed = {
        "systemInstruction",
        "system_instruction",
        "temperature",
        "maxOutputTokens",
        "max_output_tokens",
        "automaticFunctionCalling",
        "automatic_function_calling",
    }
    if set(raw) - allowed:
        return False
    temperature = raw.get("temperature", 0.2)
    max_tokens = raw.get("maxOutputTokens", raw.get("max_output_tokens", 128))
    if not isinstance(temperature, (int, float)) or not 0 <= temperature <= 1:
        return False
    if type(max_tokens) is not int or not 1 <= max_tokens <= 1024:
        return False
    automatic = raw.get("automaticFunctionCalling", raw.get("automatic_function_calling"))
    if automatic is not None:
        automatic_dict = _model_dict(automatic)
        if automatic_dict is None or automatic_dict.get("disable") is not True:
            return False
        if set(automatic_dict) - {"disable", "maximumRemoteCalls"}:
            return False
        calls = automatic_dict.get("maximumRemoteCalls", 10)
        if type(calls) is not int or not 0 <= calls <= 10:
            return False
    return True


def _valid_probe_config(config: Any) -> bool:
    if config is None:
        return True
    raw = _model_dict(config)
    if raw is None or set(raw) - {
        "maxOutputTokens",
        "max_output_tokens",
        "automaticFunctionCalling",
        "automatic_function_calling",
    }:
        return False
    tokens = raw.get("maxOutputTokens", raw.get("max_output_tokens", 64))
    if type(tokens) is not int or not 1 <= tokens <= 64:
        return False
    automatic = raw.get("automaticFunctionCalling", raw.get("automatic_function_calling"))
    if automatic is None:
        return True
    automatic_dict = _model_dict(automatic)
    return bool(
        automatic_dict
        and automatic_dict.get("disable") is True
        and not (set(automatic_dict) - {"disable", "maximumRemoteCalls"})
    )


def is_safe_provider_request(contents: Any, config: Any) -> bool:
    """Allow only an exact canonical intent plus a fixed, data-free system prompt.

    Empty payloads are retained for provider-router health/unit probes. Tool
    follow-ups, histories, arbitrary text, and dynamic prompt/config fields fail
    closed before adaptive selection, retry, or fallback.
    """
    if contents in (None, [], ()) and config is None:
        return True
    text, shape_ok = _content_text(contents)
    if shape_ok and text == SAFE_PROVIDER_PROBE:
        return _valid_probe_config(config)
    return bool(
        shape_ok and text in _SAFE_MESSAGES and safe_message(text) == text and _valid_config(config)
    )


def contains_local_agenda_data(contents: Any) -> bool:
    """Keep the existing defense against locally produced agenda tool results."""
    for content in contents or []:
        for part in _field(content, "parts") or []:
            result = _field(part, "function_response") or _field(part, "functionResponse")
            if result is not None and _field(result, "name") not in {
                "consultar_recursos",
                "solicitar_atencion_humana",
            }:
                return True
    return False
