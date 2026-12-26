"""Provider boundary: appointment/availability results are for local rendering only."""

from typing import Any

# Only these tool responses contain no appointment/Calendar-derived information.
_MODEL_SAFE_TOOL_RESULTS = frozenset({"consultar_recursos", "solicitar_atencion_humana"})


def _field(value: Any, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def contains_local_agenda_data(contents: Any) -> bool:
    """Reject unknown and agenda tool results before choosing any provider.

    Supports SDK objects and their dictionary representation. Never log content.
    Text-only history is excluded at its source, in build_contents().
    """
    for content in contents or []:
        for part in _field(content, "parts") or []:
            result = _field(part, "function_response") or _field(part, "functionResponse")
            if result is not None and _field(result, "name") not in _MODEL_SAFE_TOOL_RESULTS:
                return True
    return False
