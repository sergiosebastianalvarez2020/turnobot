"""Customer Consent — gestión de consentimientos (Fase 2B).

Implementa registro, consulta y revocación de consentimientos por finalidad y comercio.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from database.pg_pool import PgConnectionProxy
from services.identity.registry import IdentityError


class ConsentError(IdentityError):
    """Error base de consentimientos."""


class ConsentNotFoundError(ConsentError):
    """Consentimiento no encontrado."""


class ConsentRequiredError(ConsentError):
    """Se requiere consentimiento para la operación."""


def _is_sqlite(conn: Any) -> bool:
    return isinstance(conn, sqlite3.Connection)


def _placeholder(conn: Any) -> str:
    if _is_sqlite(conn) or isinstance(conn, PgConnectionProxy):
        return "?"
    return "%s"


def _now_ts() -> str:
    return datetime.utcnow().isoformat()


VALID_PURPOSES = frozenset(
    {
        "booking",
        "marketing",
        "analytics",
        "communications",
        "identity_verification",
        "data_processing",
    }
)


def validate_purpose(purpose: str) -> None:
    """Valida que el propósito sea válido."""
    if purpose not in VALID_PURPOSES:
        raise ConsentError(f"Propósito inválido: {purpose}. Válidos: {sorted(VALID_PURPOSES)}")


def grant_consent(
    conn: Any,
    customer_id: int,
    purpose: str,
    policy_version: str,
    *,
    business_id: int | None = None,
    source: str = "",
) -> int:
    """Otorga un consentimiento.

    Args:
        conn: Conexión a la BD (transacción abierta).
        customer_id: ID de la identidad global.
        purpose: Finalidad del consentimiento.
        policy_version: Versión de la política aceptada.
        business_id: Comercio específico (None = consentimiento global).
        source: Origen del consentimiento (ej. 'web', 'api', 'admin').

    Returns:
        ID del consentimiento creado.

    Raises:
        ConsentError: Si el propósito es inválido o el cliente no existe.
    """
    validate_purpose(purpose)

    placeholder = _placeholder(conn)
    now = _now_ts()

    # Verificar que el cliente existe
    from services.identity.registry import get_customer_by_id

    if get_customer_by_id(conn, customer_id) is None:
        raise ConsentError("Cliente no encontrado")

    # Verificar si ya existe un consentimiento vigente para esta combinación
    existing = get_active_consent(conn, customer_id, purpose, business_id)
    if existing is not None:
        # Revocar el anterior antes de crear uno nuevo
        revoke_consent(conn, existing["id"], reason="superseded")

    cursor = conn.execute(
        f"INSERT INTO customer_consents "
        f"(customer_id, business_id, purpose, policy_version, granted_at, source) "
        f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})",
        (int(customer_id), business_id, purpose, policy_version, now, source),
    )
    if cursor.lastrowid is None:
        raise ConsentError("No se pudo crear el consentimiento")
    return int(cursor.lastrowid)


def get_active_consent(
    conn: Any, customer_id: int, purpose: str, business_id: int | None = None
) -> dict[str, Any] | None:
    """Obtiene el consentimiento vigente (no revocado) para una finalidad."""
    placeholder = _placeholder(conn)
    if business_id is not None:
        row = conn.execute(
            f"SELECT id, customer_id, business_id, purpose, policy_version, "
            f"granted_at, revoked_at, source FROM customer_consents "
            f"WHERE customer_id = {placeholder} AND purpose = {placeholder} "
            f"AND business_id = {placeholder} AND revoked_at IS NULL",
            (int(customer_id), purpose, int(business_id)),
        ).fetchone()
    else:
        row = conn.execute(
            f"SELECT id, customer_id, business_id, purpose, policy_version, "
            f"granted_at, revoked_at, source FROM customer_consents "
            f"WHERE customer_id = {placeholder} AND purpose = {placeholder} "
            f"AND business_id IS NULL AND revoked_at IS NULL",
            (int(customer_id), purpose),
        ).fetchone()
    return dict(row) if row else None


def has_consent(conn: Any, customer_id: int, purpose: str, business_id: int | None = None) -> bool:
    """Verifica si existe un consentimiento vigente para la finalidad."""
    return get_active_consent(conn, customer_id, purpose, business_id) is not None


def require_consent(
    conn: Any, customer_id: int, purpose: str, business_id: int | None = None
) -> dict[str, Any]:
    """Exige un consentimiento vigente; lanza excepción si no existe."""
    consent = get_active_consent(conn, customer_id, purpose, business_id)
    if consent is None:
        raise ConsentRequiredError(
            f"Consentimiento requerido para '{purpose}' "
            f"{'en comercio ' + str(business_id) if business_id else 'global'}"
        )
    return consent


def revoke_consent(
    conn: Any, consent_id: int, *, reason: str = "", revoked_at: str | None = None
) -> bool:
    """Revoca un consentimiento."""
    placeholder = _placeholder(conn)
    rt = revoked_at or _now_ts()

    cursor = conn.execute(
        f"UPDATE customer_consents SET revoked_at = {placeholder} "
        f"WHERE id = {placeholder} AND revoked_at IS NULL",
        (rt, int(consent_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def revoke_consent_by_purpose(
    conn: Any, customer_id: int, purpose: str, business_id: int | None = None, *, reason: str = ""
) -> int:
    """Revoca todos los consentimientos vigentes para una finalidad."""
    placeholder = _placeholder(conn)
    rt = _now_ts()

    if business_id is not None:
        cursor = conn.execute(
            f"UPDATE customer_consents SET revoked_at = {placeholder} "
            f"WHERE customer_id = {placeholder} AND purpose = {placeholder} "
            f"AND business_id = {placeholder} AND revoked_at IS NULL",
            (rt, int(customer_id), purpose, int(business_id)),
        )
    else:
        cursor = conn.execute(
            f"UPDATE customer_consents SET revoked_at = {placeholder} "
            f"WHERE customer_id = {placeholder} AND purpose = {placeholder} "
            f"AND business_id IS NULL AND revoked_at IS NULL",
            (rt, int(customer_id), purpose),
        )
    return getattr(cursor, "rowcount", 0)


def list_customer_consents(
    conn: Any, customer_id: int, *, include_revoked: bool = False
) -> list[dict[str, Any]]:
    """Lista todos los consentimientos de un cliente."""
    placeholder = _placeholder(conn)
    revoked_clause = "" if include_revoked else "AND revoked_at IS NULL"
    rows = conn.execute(
        f"SELECT id, customer_id, business_id, purpose, policy_version, "
        f"granted_at, revoked_at, source FROM customer_consents "
        f"WHERE customer_id = {placeholder} {revoked_clause} "
        f"ORDER BY granted_at DESC",
        (int(customer_id),),
    ).fetchall()
    return [dict(row) for row in rows]


def get_consent_history(
    conn: Any, customer_id: int, purpose: str, business_id: int | None = None
) -> list[dict[str, Any]]:
    """Obtiene el historial completo (incluyendo revocados) para una finalidad."""
    placeholder = _placeholder(conn)
    if business_id is not None:
        rows = conn.execute(
            f"SELECT id, customer_id, business_id, purpose, policy_version, "
            f"granted_at, revoked_at, source FROM customer_consents "
            f"WHERE customer_id = {placeholder} AND purpose = {placeholder} "
            f"AND business_id = {placeholder} ORDER BY granted_at DESC",
            (int(customer_id), purpose, int(business_id)),
        ).fetchall()
    else:
        rows = conn.execute(
            f"SELECT id, customer_id, business_id, purpose, policy_version, "
            f"granted_at, revoked_at, source FROM customer_consents "
            f"WHERE customer_id = {placeholder} AND purpose = {placeholder} "
            f"AND business_id IS NULL ORDER BY granted_at DESC",
            (int(customer_id), purpose),
        ).fetchall()
    return [dict(row) for row in rows]


def get_business_consents_for_customer(
    conn: Any, business_id: int, customer_id: int
) -> list[dict[str, Any]]:
    """Obtiene todos los consentimientos vigentes de un cliente para un comercio."""
    placeholder = _placeholder(conn)
    rows = conn.execute(
        f"SELECT id, customer_id, business_id, purpose, policy_version, "
        f"granted_at, revoked_at, source FROM customer_consents "
        f"WHERE customer_id = {placeholder} AND business_id = {placeholder} "
        f"AND revoked_at IS NULL ORDER BY granted_at DESC",
        (int(customer_id), int(business_id)),
    ).fetchall()
    return [dict(row) for row in rows]
