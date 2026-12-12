"""Operaciones transaccionales mínimas de identidad de clientes (Fase 2A).

Este módulo NO crea endpoints ni verifica contactos. Ofrece primitivas seguras
para que la aplicación (Fase 2B) resuelva identidades y ejecute fusiones sin
introducir ciclos ni mezclar comercios.

Contrato transaccional:
- ``merge_customer`` espera que el llamador ya haya abierto una transacción de
  escritura. En SQLite debe ser ``BEGIN IMMEDIATE``; en PostgreSQL la función
  bloquea ambas filas con ``SELECT ... FOR UPDATE``.
- Las funciones no hacen commit ni rollback.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from database.pg_pool import PgConnectionProxy

MAX_MERGE_DEPTH = 100


class IdentityError(Exception):
    """Error base de identidad de clientes."""


class CustomerNotFoundError(IdentityError):
    """El cliente solicitado no existe."""


class MergeCycleError(IdentityError):
    """La cadena de fusiones contiene un ciclo o excede la profundidad máxima."""


class MergeStateError(IdentityError):
    """La fusión solicitada viola una precondición de estado."""


def _is_sqlite(conn: Any) -> bool:
    return isinstance(conn, sqlite3.Connection)


def _placeholder(conn: Any) -> str:
    if _is_sqlite(conn) or isinstance(conn, PgConnectionProxy):
        return "?"
    return "%s"


def resolve_customer_root(conn: Any, customer_id: int) -> int:
    """Sigue ``merged_into_id`` hasta el cliente raíz, con límite de seguridad."""
    placeholder = _placeholder(conn)
    current = int(customer_id)
    seen: set[int] = set()

    for _ in range(MAX_MERGE_DEPTH):
        row = conn.execute(
            f"SELECT id, merged_into_id FROM customers WHERE id = {placeholder}", (current,)
        ).fetchone()
        if row is None:
            raise CustomerNotFoundError(f"Cliente no encontrado: {current}")
        if row[1] is None:
            return int(row[0])
        if int(row[0]) in seen:
            raise MergeCycleError("Ciclo de fusiones detectado")
        seen.add(int(row[0]))
        current = int(row[1])

    raise MergeCycleError("Cadena de fusiones demasiado profunda")


def merge_customer(conn: Any, source_id: int, target_id: int) -> int:
    """Marca ``source_id`` como fusionado en la raíz de ``target_id``.

    Devuelve el id raíz del destino. No mueve canales, turnos ni consentimientos:
    la fusión automática de datos históricos está prohibida en Fase 2A.
    """
    source = int(source_id)
    target = int(target_id)
    if source == target:
        raise MergeStateError("No se puede fusionar un cliente consigo mismo")

    placeholder = _placeholder(conn)
    ids = tuple(sorted((source, target)))
    lock_clause = "" if _is_sqlite(conn) else " FOR UPDATE"
    rows = conn.execute(
        f"SELECT id, status, merged_into_id FROM customers "
        f"WHERE id IN ({placeholder}, {placeholder}) ORDER BY id{lock_clause}",
        ids,
    ).fetchall()
    by_id = {int(row[0]): row for row in rows}
    if source not in by_id or target not in by_id:
        raise CustomerNotFoundError("Cliente origen o destino inexistente")

    source_row = by_id[source]
    if source_row[1] == "merged":
        raise MergeStateError("El cliente origen ya está fusionado")

    target_root = resolve_customer_root(conn, target)
    if target_root == source:
        raise MergeCycleError("La fusion produciria un ciclo")

    cursor = conn.execute(
        "UPDATE customers SET status = 'merged', merged_into_id = "
        f"{placeholder}, updated_at = CURRENT_TIMESTAMP WHERE id = {placeholder} "
        "AND status <> 'merged'",
        (target_root, source),
    )
    if getattr(cursor, "rowcount", 1) != 1:
        raise MergeStateError("No se pudo actualizar el cliente origen")

    return target_root


def get_active_personal_customer_id(conn: Any, channel: str, normalized_value: str) -> int | None:
    """Resuelve solo canales activos NO compartidos (A-09).

    Un canal compartido nunca identifica automáticamente a un cliente único.
    """
    placeholder = _placeholder(conn)
    shared_false = "0" if _is_sqlite(conn) else "FALSE"
    row = conn.execute(
        "SELECT customer_id FROM customer_channels "
        f"WHERE channel = {placeholder} AND normalized_value = {placeholder} "
        f"AND status = 'active' AND is_shared = {shared_false}",
        (channel, normalized_value),
    ).fetchone()
    return int(row[0]) if row is not None else None


def get_business_customer(conn: Any, business_id: int, customer_id: int) -> Any | None:
    """Acceso multi-tenant explícito: siempre exige ``business_id`` (A-10)."""
    placeholder = _placeholder(conn)
    return conn.execute(
        "SELECT id, business_id, customer_id, link_status, security_level_override "
        "FROM business_customers "
        f"WHERE business_id = {placeholder} AND customer_id = {placeholder}",
        (int(business_id), int(customer_id)),
    ).fetchone()


def is_identity_enabled(conn: Any, business_id: int) -> bool:
    """Verifica si Identidad TurnoBot está habilitada para un comercio.

    Returns:
        True si customer_identity_enabled = 1/TRUE, False en caso contrario.
        Por defecto es FALSE (comercios existentes y nuevos empiezan desactivados).
    """
    placeholder = _placeholder(conn)
    row = conn.execute(
        f"SELECT customer_identity_enabled FROM business_settings "
        f"WHERE business_id = {placeholder}",
        (int(business_id),),
    ).fetchone()
    if row is None:
        return False
    val = row[0]
    if isinstance(val, bool):
        return val
    return int(val) == 1


def get_security_level(conn: Any, business_id: int) -> int:
    """Obtiene el nivel de seguridad configurado para un comercio.

    Returns:
        1 (Básico), 2 (Verificación - default), o 3 (Estricto).
        Solo tiene efecto cuando is_identity_enabled() es True.
    """
    placeholder = _placeholder(conn)
    row = conn.execute(
        f"SELECT customer_security_level FROM business_settings WHERE business_id = {placeholder}",
        (int(business_id),),
    ).fetchone()
    if row is None or row[0] is None:
        return 2
    return int(row[0])


def get_unverified_fallback(conn: Any, business_id: int) -> str:
    """Obtiene la política de fallback cuando no hay canal verificado.

    Returns:
        'block_until_verified' (default) o 'allow_unverified_booking'.
        Solo se consulta cuando is_identity_enabled() es True y el nivel >= 2.
    """
    placeholder = _placeholder(conn)
    row = conn.execute(
        f"SELECT unverified_fallback FROM business_settings WHERE business_id = {placeholder}",
        (int(business_id),),
    ).fetchone()
    if row is None or row[0] is None:
        return "block_until_verified"
    return str(row[0])


def get_pending_hold_minutes(conn: Any, business_id: int) -> int:
    """Obtiene los minutos de retención de franja para pending_verification.

    Returns:
        Entero entre 1 y 60 (default 5).
        Solo se usa cuando is_identity_enabled() es True y el nivel >= 2.
    """
    placeholder = _placeholder(conn)
    row = conn.execute(
        f"SELECT pending_hold_minutes FROM business_settings WHERE business_id = {placeholder}",
        (int(business_id),),
    ).fetchone()
    if row is None or row[0] is None:
        return 5
    return int(row[0])
