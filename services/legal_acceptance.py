"""Versioned, auditable acceptance of Terms and Conditions."""

from __future__ import annotations

from typing import Any

import database.database as database

TERMS_VERSION = "2026-12-26"
TERMS_EFFECTIVE_DATE = "26/12/2026"
PRIVACY_VERSION = "2026-12-26"
PRIVACY_EFFECTIVE_DATE = "26/12/2026"

_TRUTHY_STRINGS = frozenset({"1", "true", "on", "yes", "si", "sí"})


def is_terms_accepted(raw_value: Any) -> bool:
    """Return True only for explicit affirmative acceptance."""
    if isinstance(raw_value, bool):
        return raw_value
    if isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool):
        return raw_value == 1
    if isinstance(raw_value, str):
        return raw_value.strip().lower() in _TRUTHY_STRINGS
    return False


def validate_terms_acceptance(data: Any) -> tuple[bool, str | None]:
    """Validate explicit acceptance and a current terms version."""
    if not hasattr(data, "get"):
        return False, "Debés aceptar los Términos y Condiciones vigentes para continuar."
    if not is_terms_accepted(data.get("terms_accepted")):
        return False, "Debés aceptar los Términos y Condiciones vigentes para continuar."
    raw_version = data.get("terms_version")
    if not isinstance(raw_version, str) or not raw_version.strip():
        return (
            False,
            "La versión de los Términos y Condiciones es obligatoria. "
            "Recargá la página e intentá nuevamente.",
        )
    if raw_version.strip() != TERMS_VERSION:
        return (
            False,
            "La versión de los Términos y Condiciones no coincide con la vigente. "
            "Recargá la página e intentá nuevamente.",
        )
    return True, None


def optional_terms_acceptance(
    data: Any,
    *,
    subject_type: str,
    subject_id: str,
    channel: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Build acceptance data when the channel sends terms fields, else skip it."""
    if not hasattr(data, "get") or not ("terms_accepted" in data or "terms_version" in data):
        return None, None
    ok, error = validate_terms_acceptance(data)
    if not ok:
        return None, error
    return (
        {
            "subject_type": subject_type,
            "subject_id": subject_id,
            "channel": channel,
            "terms_version": data.get("terms_version").strip(),
            "ip_address": ip_address,
            "user_agent": user_agent,
        },
        None,
    )


def _clean_acceptance_values(
    subject_type,
    subject_id,
    business_id,
    appointment_id,
    channel,
    terms_version,
    privacy_version,
    ip_address,
    user_agent,
):
    if not isinstance(terms_version, str) or terms_version.strip() != TERMS_VERSION:
        raise ValueError("La versión de los Términos y Condiciones no es la vigente.")
    return (
        subject_type,
        (subject_id or "").strip()[:255] or "unknown",
        business_id,
        appointment_id,
        terms_version,
        privacy_version,
        channel,
        (ip_address or "").strip()[:64] or None,
        (user_agent or "").strip()[:255] or None,
    )


def _insert_acceptance(connection, values):
    cursor = connection.execute(
        """INSERT INTO terms_acceptances
           (subject_type, subject_id, business_id, appointment_id,
            terms_version, privacy_version, channel, ip_address, user_agent)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           RETURNING id""",
        values,
    )
    row = cursor.fetchone()
    acceptance_id = row["id"] if row is not None else getattr(cursor, "lastrowid", None)
    if acceptance_id is None:
        raise RuntimeError("No se pudo registrar la aceptación de términos.")
    return int(acceptance_id)


def record_terms_acceptance(
    subject_type: str,
    subject_id: str,
    *,
    business_id: int | None = None,
    appointment_id: int | None = None,
    channel: str,
    terms_version: str = TERMS_VERSION,
    privacy_version: str = PRIVACY_VERSION,
    ip_address: str | None = None,
    user_agent: str | None = None,
    connection: Any = None,
) -> int:
    """Persist an auditable acceptance record and return its primary key.

    When `connection` is provided the caller owns the transaction: this helper
    neither commits nor closes it, so the acceptance can roll back atomically
    with the business, invitation or appointment it belongs to.
    """
    values = _clean_acceptance_values(
        subject_type,
        subject_id,
        business_id,
        appointment_id,
        channel,
        terms_version,
        privacy_version,
        ip_address,
        user_agent,
    )
    owns_connection = connection is None
    if owns_connection:
        connection = database.get_connection()
    try:
        acceptance_id = _insert_acceptance(connection, values)
        if owns_connection:
            connection.commit()
        return acceptance_id
    except Exception:
        if owns_connection:
            connection.rollback()
        raise
    finally:
        if owns_connection:
            connection.close()
