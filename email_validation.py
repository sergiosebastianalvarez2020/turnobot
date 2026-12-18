"""Validación de email compartida por los flujos de alta y de reservas.

Módulo deliberadamente liviano: solo depende de ``re``, de modo que pueda
importarse desde ``database``, ``routes`` y ``services`` sin arrastrar Flask ni
una conexión a la base de datos.
"""

from __future__ import annotations

import re

# Límite de la dirección completa según RFC 5321 (el path máximo es 254).
MAX_EMAIL_LENGTH = 254

# Separadores de dominio explícitos: cada etiqueta excluye el punto que la
# separa, así que la expresión no tiene dos formas de consumir los mismos
# caracteres y no puede retroceder de forma superlineal.
EMAIL_PATTERN = r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+"

_EMAIL_RE = re.compile(EMAIL_PATTERN)


def is_valid_email(value: object) -> bool:
    """Valida una dirección de email completa (no una coincidencia parcial).

    La longitud se comprueba ANTES de ejecutar la expresión regular, para que
    una entrada arbitrariamente larga nunca llegue al motor de regex.
    """
    if not isinstance(value, str):
        return False
    if len(value) > MAX_EMAIL_LENGTH:
        return False
    return _EMAIL_RE.fullmatch(value) is not None
