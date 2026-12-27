"""Customer Registry — identidad global de clientes (Fase 2B).

Gestiona la creación, consulta y resolución de identidades globales.
No expone endpoints ni verifica contactos: solo operaciones de datos.
"""

from __future__ import annotations

import secrets
import sqlite3
from datetime import UTC, datetime
from typing import Any

from database.customer_identity import (
    CustomerNotFoundError,  # noqa: F401 - re-exported in __init__.py
    get_active_personal_customer_id,
    resolve_customer_root,
)
from database.pg_pool import PgConnectionProxy


class IdentityError(Exception):
    """Error base del registro de identidades."""


class DuplicateIdentityError(IdentityError):
    """Intento de crear una identidad que ya existe."""


class AmbiguousIdentityError(IdentityError):
    """Múltiples identidades candidatas para un contacto."""


class UnverifiedChannelError(IdentityError):
    """El canal no está verificado o no tiene evidencia de control."""


def _is_sqlite(conn: Any) -> bool:
    return isinstance(conn, sqlite3.Connection)


def _row_to_dict(row: Any, cursor: Any = None) -> dict[str, Any]:
    """Convierte una fila de BD a dict, compatible con SQLite y PostgreSQL."""
    if hasattr(row, "keys"):
        return dict(row)
    if cursor is not None and cursor.description:
        keys = [d[0] for d in cursor.description]
        return dict(zip(keys, row))
    return {str(i): v for i, v in enumerate(row)}


def _is_postgres(conn: Any) -> bool:
    """True si la conexión es PostgreSQL (raw o proxy)."""
    return not _is_sqlite(conn)


def _placeholder(conn: Any) -> str:
    if _is_sqlite(conn) or isinstance(conn, PgConnectionProxy):
        return "?"
    return "%s"


def _now_ts() -> str:
    return datetime.now(UTC).isoformat()


def generate_public_id() -> str:
    """Genera un identificador público opaco (URL-safe, sin información semántica)."""
    return secrets.token_urlsafe(16)


def create_customer(conn: Any, *, display_name: str = "", status: str = "unverified") -> int:
    """Crea una nueva identidad global.

    Args:
        conn: Conexión a la base de datos (transacción abierta por el llamador).
        display_name: Nombre sugerido para la identidad.
        status: Estado inicial ('unverified', 'verified', 'blocked').

    Returns:
        El ID técnico del cliente creado.

    Raises:
        IdentityError: Si falla la inserción.
    """
    placeholder = _placeholder(conn)
    public_id = generate_public_id()
    now = _now_ts()

    if _is_postgres(conn):
        cur = conn.execute(
            f"INSERT INTO customers (public_id, display_name, status, created_at, updated_at) "
            f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}) "
            f"RETURNING id",
            (public_id, display_name, status, now, now),
        )
        row = cur.fetchone()
        if row is None:
            last_id = getattr(cur, "lastrowid", None)
            if last_id is None:
                raise IdentityError("No se pudo crear la identidad global")
            return int(last_id)
        return int(row[0])

    cursor = conn.execute(
        f"INSERT INTO customers (public_id, display_name, status, created_at, updated_at) "
        f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})",
        (public_id, display_name, status, now, now),
    )
    if cursor.lastrowid is None:
        raise IdentityError("No se pudo crear la identidad global")
    return int(cursor.lastrowid)


def get_customer_by_id(conn: Any, customer_id: int) -> dict[str, Any] | None:
    """Obtiene una identidad global por su ID técnico."""
    placeholder = _placeholder(conn)
    cur = conn.execute(
        f"SELECT id, public_id, display_name, status, merged_into_id, anonymized_at, "
        f"created_at, updated_at FROM customers WHERE id = {placeholder}",
        (int(customer_id),),
    )
    row = cur.fetchone()
    if row is None:
        return None
    return _row_to_dict(row, cur)


def get_customer_by_public_id(conn: Any, public_id: str) -> dict[str, Any] | None:
    """Obtiene una identidad global por su public_id."""
    placeholder = _placeholder(conn)
    cur = conn.execute(
        f"SELECT id, public_id, display_name, status, merged_into_id, anonymized_at, "
        f"created_at, updated_at FROM customers WHERE public_id = {placeholder}",
        (public_id,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    return _row_to_dict(row, cur)


def update_customer_display_name(conn: Any, customer_id: int, display_name: str) -> bool:
    """Actualiza el display_name de una identidad global."""
    placeholder = _placeholder(conn)
    now = _now_ts()
    cursor = conn.execute(
        f"UPDATE customers SET display_name = {placeholder}, updated_at = {placeholder} "
        f"WHERE id = {placeholder} AND status <> 'merged'",
        (display_name, now, int(customer_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def set_customer_status(conn: Any, customer_id: int, status: str) -> bool:
    """Cambia el estado de una identidad global.

    Estados válidos: 'unverified', 'verified', 'blocked', 'merged'.
    """
    valid_statuses = {"unverified", "verified", "blocked", "merged"}
    if status not in valid_statuses:
        raise IdentityError(f"Estado inválido: {status}")

    placeholder = _placeholder(conn)
    now = _now_ts()
    cursor = conn.execute(
        f"UPDATE customers SET status = {placeholder}, updated_at = {placeholder} "
        f"WHERE id = {placeholder}",
        (status, now, int(customer_id)),
    )
    if status in {"blocked", "merged"}:
        for table in ("customer_sessions", "trusted_devices"):
            conn.execute(
                f"UPDATE {table} SET revoked_at = {placeholder} WHERE customer_id = {placeholder} AND revoked_at IS NULL",
                (now, int(customer_id)),
            )
    return getattr(cursor, "rowcount", 0) == 1


def find_customer_by_verified_channel(conn: Any, channel: str, normalized_value: str) -> int | None:
    """Busca una identidad global por canal verificado (NO compartido).

    Solo resuelve canales activos NO compartidos (A-09).
    """
    return get_active_personal_customer_id(conn, channel, normalized_value)


def get_customer_channels(conn: Any, customer_id: int) -> list[dict[str, Any]]:
    """Lista todos los canales asociados a una identidad global."""
    placeholder = _placeholder(conn)
    cur = conn.execute(
        f"SELECT id, channel, normalized_value, status, is_shared, verification_method, "
        f"verified_at, revoked_at, revocation_reason, created_at "
        f"FROM customer_channels WHERE customer_id = {placeholder} ORDER BY created_at",
        (int(customer_id),),
    )
    rows = cur.fetchall()
    return [_row_to_dict(row, cur) for row in rows]


def get_verified_channels(conn: Any, customer_id: int) -> list[dict[str, Any]]:
    """Lista solo los canales verificados (activos con verified_at)."""
    placeholder = _placeholder(conn)
    cur = conn.execute(
        f"SELECT id, channel, normalized_value, is_shared, verification_method, verified_at "
        f"FROM customer_channels WHERE customer_id = {placeholder} "
        f"AND status = 'active' AND verified_at IS NOT NULL ORDER BY verified_at",
        (int(customer_id),),
    )
    rows = cur.fetchall()
    return [_row_to_dict(row, cur) for row in rows]


def has_verified_channel(conn: Any, customer_id: int, channel: str) -> bool:
    """Verifica si el cliente tiene al menos un canal verificado del tipo dado."""
    placeholder = _placeholder(conn)
    row = conn.execute(
        f"SELECT 1 FROM customer_channels WHERE customer_id = {placeholder} "
        f"AND channel = {placeholder} AND status = 'active' AND verified_at IS NOT NULL "
        f"LIMIT 1",
        (int(customer_id), channel),
    ).fetchone()
    return row is not None


def get_customer_root(conn: Any, customer_id: int) -> int:
    """Resuelve la raíz de una identidad (siguiendo merged_into_id)."""
    return resolve_customer_root(conn, customer_id)
