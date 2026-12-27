"""Business Customers — relación identidad global ↔ comercio (Fase 2B).

Gestiona vínculos provisionales, verificados y bloqueados por comercio.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

from database.customer_identity import get_business_customer as db_get_business_customer
from services.identity.registry import IdentityError


class BusinessCustomerError(IdentityError):
    """Error base de relaciones cliente-comercio."""


class LinkNotFoundError(BusinessCustomerError):
    """Vínculo no encontrado."""


class LinkAlreadyExistsError(BusinessCustomerError):
    """El vínculo ya existe."""


class LinkStateError(BusinessCustomerError):
    """Transición de estado inválida."""


class IdentityNotEnabledError(BusinessCustomerError):
    """Identidad TurnoBot deshabilitada para este comercio."""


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


def _placeholder(conn: Any) -> str:
    if _is_sqlite(conn):
        return "?"
    return "%s"


def _is_postgres(conn: Any) -> bool:
    """True si la conexión es PostgreSQL (raw o proxy)."""
    return not _is_sqlite(conn)


def _now_ts() -> str:
    return datetime.now(UTC).isoformat()


def require_identity_enabled(conn: Any, business_id: int) -> None:
    """Verifica que la identidad esté habilitada para el comercio."""
    from database.customer_identity import is_identity_enabled

    if not is_identity_enabled(conn, business_id):
        raise IdentityNotEnabledError(
            f"Identidad TurnoBot deshabilitada para comercio {business_id}"
        )


def create_provisional_link(
    conn: Any, business_id: int, provisional_phone_e164: str, *, display_name: str = ""
) -> int:
    """Crea un vínculo provisional (sin customer_id) por teléfono.

    Args:
        conn: Conexión a la BD (transacción abierta).
        business_id: ID del comercio.
        provisional_phone_e164: Teléfono normalizado E.164.
        display_name: Nombre operativo para este comercio.

    Returns:
        ID del vínculo provisional creado.

    Raises:
        IdentityNotEnabledError: Si identidad deshabilitada para el comercio.
        LinkAlreadyExistsError: Si ya existe un provisional para ese teléfono/comercio.
    """
    from database.customer_identity import is_identity_enabled

    if not is_identity_enabled(conn, business_id):
        raise IdentityNotEnabledError(
            f"Identidad TurnoBot deshabilitada para comercio {business_id}"
        )

    placeholder = _placeholder(conn)
    now = _now_ts()

    # Verificar unicidad provisional
    row = conn.execute(
        f"SELECT id FROM business_customers WHERE business_id = {placeholder} "
        f"AND provisional_phone_e164 = {placeholder} AND customer_id IS NULL",
        (int(business_id), provisional_phone_e164),
    ).fetchone()
    if row is not None:
        raise LinkAlreadyExistsError(
            f"Vínculo provisional ya existe para {provisional_phone_e164} en comercio {business_id}"
        )

    if _is_postgres(conn):
        cur = conn.execute(
            f"INSERT INTO business_customers "
            f"(business_id, provisional_phone_e164, display_name, link_status, "
            f"first_seen_at, last_seen_at) "
            f"VALUES ({placeholder}, {placeholder}, {placeholder}, 'provisional', "
            f"{placeholder}, {placeholder}) "
            f"RETURNING id",
            (int(business_id), provisional_phone_e164, display_name, now, now),
        )
        row = cur.fetchone()
        if row is None:
            last_id = getattr(cur, "lastrowid", None)
            if last_id is None:
                raise BusinessCustomerError("No se pudo crear el vínculo provisional")
            return int(last_id)
        return int(row[0])

    cursor = conn.execute(
        f"INSERT INTO business_customers "
        f"(business_id, provisional_phone_e164, display_name, link_status, "
        f"first_seen_at, last_seen_at) "
        f"VALUES ({placeholder}, {placeholder}, {placeholder}, 'provisional', "
        f"{placeholder}, {placeholder})",
        (int(business_id), provisional_phone_e164, display_name, now, now),
    )
    if cursor.lastrowid is None:
        raise BusinessCustomerError("No se pudo crear el vínculo provisional")
    return int(cursor.lastrowid)


def get_provisional_link(
    conn: Any, business_id: int, provisional_phone_e164: str
) -> dict[str, Any] | None:
    """Obtiene un vínculo provisional por teléfono."""
    placeholder = _placeholder(conn)
    cur = conn.execute(
        f"SELECT id, business_id, customer_id, provisional_phone_e164, display_name, "
        f"link_status, security_level_override, first_seen_at, last_seen_at, "
        f"verified_at, bookings_count, no_shows_count "
        f"FROM business_customers "
        f"WHERE business_id = {placeholder} AND provisional_phone_e164 = {placeholder} "
        f"AND customer_id IS NULL AND link_status = 'provisional'",
        (int(business_id), provisional_phone_e164),
    )
    row = cur.fetchone()
    return _row_to_dict(row, cur) if row else None


def _require_linkable_customer(conn: Any, customer_id: int) -> None:
    """Exige que el cliente exista y no esté fusionado."""
    from services.identity.registry import get_customer_by_id

    customer = get_customer_by_id(conn, customer_id)
    if customer is None:
        raise IdentityError("Cliente no encontrado")
    if customer["status"] == "merged":
        raise IdentityError("Cliente fusionado, usar raíz")


def _verified_booking_channel(conn: Any, customer_id: int) -> dict[str, Any]:
    """Canal personal verificado; un email no autentica el teléfono declarado."""
    from services.identity.registry import get_verified_channels

    verified_channels = get_verified_channels(conn, customer_id)
    personal = [
        c for c in verified_channels if not c["is_shared"] and c["channel"] in {"phone", "email"}
    ]
    if not personal:
        raise BusinessCustomerError("Cliente sin canal personal verificado")
    return next((c for c in personal if c["channel"] == "phone"), personal[0])


def _find_provisional_link_id(
    conn: Any, business_id: int, phone_e164: str, placeholder: str
) -> int | None:
    """ID del vínculo provisional pendiente para el teléfono, si existe."""
    row = conn.execute(
        f"SELECT id FROM business_customers WHERE business_id = {placeholder} "
        f"AND provisional_phone_e164 = {placeholder} AND customer_id IS NULL "
        f"AND link_status = 'provisional'",
        (int(business_id), phone_e164),
    ).fetchone()
    return int(row[0]) if row is not None else None


def _activate_provisional_link(
    conn: Any,
    *,
    placeholder: str,
    link_id: int,
    customer_id: int,
    verified_ts: str,
    display_name: str,
    now: str,
) -> int:
    """Convierte el vínculo provisional en verificado."""
    cursor = conn.execute(
        f"UPDATE business_customers SET customer_id = {placeholder}, "
        f"provisional_phone_e164 = NULL, link_status = 'verified', "
        f"verified_at = {placeholder}, display_name = COALESCE({placeholder}, display_name), "
        f"last_seen_at = {placeholder} WHERE id = {placeholder}",
        (int(customer_id), verified_ts, display_name, now, link_id),
    )
    if getattr(cursor, "rowcount", 0) == 0:
        raise LinkStateError("No se pudo actualizar el vínculo provisional")
    return link_id


def _require_no_existing_verified_link(
    conn: Any, *, placeholder: str, business_id: int, customer_id: int
) -> None:
    """Exige que no exista ya un vínculo verificado/bloqueado para el cliente."""
    existing = conn.execute(
        f"SELECT id FROM business_customers WHERE business_id = {placeholder} "
        f"AND customer_id = {placeholder} AND link_status IN ('verified', 'blocked')",
        (int(business_id), int(customer_id)),
    ).fetchone()
    if existing is not None:
        raise LinkAlreadyExistsError(
            f"Vínculo verificado ya existe para cliente {customer_id} en comercio {business_id}"
        )


def _insert_verified_link(
    conn: Any,
    *,
    placeholder: str,
    business_id: int,
    customer_id: int,
    display_name: str,
    verified_ts: str,
    now: str,
) -> int:
    """Crea un nuevo vínculo verificado sin provisional previo."""
    if _is_postgres(conn):
        cur = conn.execute(
            f"INSERT INTO business_customers "
            f"(business_id, customer_id, display_name, link_status, verified_at, "
            f"first_seen_at, last_seen_at) "
            f"VALUES ({placeholder}, {placeholder}, {placeholder}, 'verified', "
            f"{placeholder}, {placeholder}, {placeholder}) "
            f"RETURNING id",
            (int(business_id), int(customer_id), display_name, verified_ts, now, now),
        )
        row = cur.fetchone()
        if row is None:
            last_id = getattr(cur, "lastrowid", None)
            if last_id is None:
                raise BusinessCustomerError("No se pudo crear el vínculo verificado")
            return int(last_id)
        return int(row[0])

    cursor = conn.execute(
        f"INSERT INTO business_customers "
        f"(business_id, customer_id, display_name, link_status, verified_at, "
        f"first_seen_at, last_seen_at) "
        f"VALUES ({placeholder}, {placeholder}, {placeholder}, 'verified', "
        f"{placeholder}, {placeholder}, {placeholder})",
        (int(business_id), int(customer_id), display_name, verified_ts, now, now),
    )
    if cursor.lastrowid is None:
        raise BusinessCustomerError("No se pudo crear el vínculo verificado")
    return int(cursor.lastrowid)


def verify_link(
    conn: Any,
    business_id: int,
    customer_id: int,
    *,
    display_name: str | None = None,
    verified_at: str | None = None,
) -> int:
    """Convierte un vínculo provisional en verificado asociando un customer_id.

    Args:
        conn: Conexión a la BD (transacción abierta).
        business_id: ID del comercio.
        customer_id: ID de la identidad global verificada.
        display_name: Nombre operativo opcional (sobrescribe si se proporciona).
        verified_at: Timestamp de verificación (default: ahora).

    Returns:
        ID del vínculo actualizado/creado.

    Raises:
        IdentityNotEnabledError: Si identidad deshabilitada para el comercio.
        LinkStateError: Si no hay provisional para este cliente/comercio.
        IdentityError: Si el cliente no existe o está fusionado.
    """
    from database.customer_identity import is_identity_enabled

    if not is_identity_enabled(conn, business_id):
        raise IdentityNotEnabledError(
            f"Identidad TurnoBot deshabilitada para comercio {business_id}"
        )

    placeholder = _placeholder(conn)

    # Verificar que el cliente existe y no está fusionado
    _require_linkable_customer(conn, customer_id)

    # Obtener el teléfono del canal verificado del cliente
    phone_channel = _verified_booking_channel(conn, customer_id)
    phone_e164 = phone_channel["normalized_value"] if phone_channel["channel"] == "phone" else None

    # Buscar provisional existente para este teléfono en este comercio
    provisional_id = (
        _find_provisional_link_id(conn, business_id, phone_e164, placeholder)
        if phone_e164
        else None
    )

    now = _now_ts()
    vt = verified_at or now
    dn = display_name or phone_channel.get("display_name", "")

    if provisional_id is not None:
        return _activate_provisional_link(
            conn,
            placeholder=placeholder,
            link_id=provisional_id,
            customer_id=customer_id,
            verified_ts=vt,
            display_name=dn,
            now=now,
        )

    # Sin provisional previo: exigir que no exista ya un vínculo verificado
    _require_no_existing_verified_link(
        conn, placeholder=placeholder, business_id=business_id, customer_id=customer_id
    )
    return _insert_verified_link(
        conn,
        placeholder=placeholder,
        business_id=business_id,
        customer_id=customer_id,
        display_name=dn,
        verified_ts=vt,
        now=now,
    )


def get_business_customer(conn: Any, business_id: int, customer_id: int) -> dict[str, Any] | None:
    """Obtiene el vínculo cliente-comercio (delegado a database.customer_identity)."""
    row = db_get_business_customer(conn, business_id, customer_id)
    if row is None:
        return None
    return _row_to_dict(row)


def list_business_customers(
    conn: Any, business_id: int, *, link_status: str | None = None
) -> list[dict[str, Any]]:
    """Lista todos los vínculos de un comercio."""
    placeholder = _placeholder(conn)
    if link_status:
        cur = conn.execute(
            f"SELECT id, business_id, customer_id, provisional_phone_e164, display_name, "
            f"link_status, security_level_override, first_seen_at, last_seen_at, "
            f"verified_at, bookings_count, no_shows_count "
            f"FROM business_customers WHERE business_id = {placeholder} "
            f"AND link_status = {placeholder} ORDER BY last_seen_at DESC",
            (int(business_id), link_status),
        )
    else:
        cur = conn.execute(
            f"SELECT id, business_id, customer_id, provisional_phone_e164, display_name, "
            f"link_status, security_level_override, first_seen_at, last_seen_at, "
            f"verified_at, bookings_count, no_shows_count "
            f"FROM business_customers WHERE business_id = {placeholder} "
            f"ORDER BY last_seen_at DESC",
            (int(business_id),),
        )
    rows = cur.fetchall()
    return [_row_to_dict(row, cur) for row in rows]


def update_business_customer_display_name(
    conn: Any, business_id: int, customer_id: int, display_name: str
) -> bool:
    """Actualiza el nombre operativo del cliente en el comercio."""
    placeholder = _placeholder(conn)
    now = _now_ts()
    cursor = conn.execute(
        f"UPDATE business_customers SET display_name = {placeholder}, "
        f"last_seen_at = {placeholder} WHERE business_id = {placeholder} "
        f"AND customer_id = {placeholder} AND link_status = 'verified'",
        (display_name, now, int(business_id), int(customer_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def update_last_seen(conn: Any, business_id: int, customer_id: int) -> bool:
    """Actualiza la última actividad del cliente en el comercio."""
    placeholder = _placeholder(conn)
    now = _now_ts()
    cursor = conn.execute(
        f"UPDATE business_customers SET last_seen_at = {placeholder} "
        f"WHERE business_id = {placeholder} AND customer_id = {placeholder} "
        f"AND link_status = 'verified'",
        (now, int(business_id), int(customer_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def increment_booking_count(conn: Any, business_id: int, customer_id: int) -> bool:
    """Incrementa el contador de reservas del cliente en el comercio."""
    placeholder = _placeholder(conn)
    now = _now_ts()
    cursor = conn.execute(
        f"UPDATE business_customers SET bookings_count = bookings_count + 1, "
        f"last_seen_at = {placeholder} WHERE business_id = {placeholder} "
        f"AND customer_id = {placeholder} AND link_status = 'verified'",
        (now, int(business_id), int(customer_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def increment_no_show_count(conn: Any, business_id: int, customer_id: int) -> bool:
    """Incrementa el contador de no-shows del cliente en el comercio."""
    placeholder = _placeholder(conn)
    now = _now_ts()
    cursor = conn.execute(
        f"UPDATE business_customers SET no_shows_count = no_shows_count + 1, "
        f"last_seen_at = {placeholder} WHERE business_id = {placeholder} "
        f"AND customer_id = {placeholder} AND link_status = 'verified'",
        (now, int(business_id), int(customer_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def block_link(conn: Any, business_id: int, customer_id: int) -> bool:
    """Bloquea un vínculo verificado en el comercio."""
    placeholder = _placeholder(conn)
    now = _now_ts()
    cursor = conn.execute(
        f"UPDATE business_customers SET link_status = 'blocked', "
        f"last_seen_at = {placeholder} WHERE business_id = {placeholder} "
        f"AND customer_id = {placeholder} AND link_status = 'verified'",
        (now, int(business_id), int(customer_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def unblock_link(conn: Any, business_id: int, customer_id: int) -> bool:
    """Desbloquea un vínculo en el comercio."""
    placeholder = _placeholder(conn)
    now = _now_ts()
    cursor = conn.execute(
        f"UPDATE business_customers SET link_status = 'verified', "
        f"last_seen_at = {placeholder} WHERE business_id = {placeholder} "
        f"AND customer_id = {placeholder} AND link_status = 'blocked'",
        (now, int(business_id), int(customer_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def unlink_customer(conn: Any, business_id: int, customer_id: int) -> bool:
    """Desvincula un cliente del comercio (borra el vínculo).

    No elimina la identidad global ni los canales.
    """
    placeholder = _placeholder(conn)
    cursor = conn.execute(
        f"DELETE FROM business_customers WHERE business_id = {placeholder} "
        f"AND customer_id = {placeholder}",
        (int(business_id), int(customer_id)),
    )
    return getattr(cursor, "rowcount", 0) > 0


def get_security_level_override(conn: Any, business_id: int, customer_id: int) -> int | None:
    """Obtiene el override de nivel de seguridad para un cliente en el comercio."""
    row = get_business_customer(conn, business_id, customer_id)
    if row is None:
        return None
    return row.get("security_level_override")


def set_security_level_override(
    conn: Any, business_id: int, customer_id: int, level: int | None
) -> bool:
    """Establece o elimina el override de nivel de seguridad."""
    if level is not None and level not in (1, 2, 3):
        raise BusinessCustomerError(f"Nivel de seguridad inválido: {level}")

    placeholder = _placeholder(conn)
    cursor = conn.execute(
        f"UPDATE business_customers SET security_level_override = {placeholder} "
        f"WHERE business_id = {placeholder} AND customer_id = {placeholder} "
        f"AND link_status = 'verified'",
        (level, int(business_id), int(customer_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def get_customer_businesses(conn: Any, customer_id: int) -> list[dict[str, Any]]:
    """Lista todos los comercios donde un cliente tiene vínculo verificado."""
    placeholder = _placeholder(conn)
    cur = conn.execute(
        f"SELECT bc.id, bc.business_id, bc.customer_id, bc.display_name, bc.link_status, "
        f"bc.verified_at, bc.last_seen_at, bc.bookings_count, bc.no_shows_count, "
        f"b.name as business_name, b.slug as business_slug "
        f"FROM business_customers bc "
        f"JOIN businesses b ON b.id = bc.business_id "
        f"WHERE bc.customer_id = {placeholder} AND bc.link_status = 'verified' "
        f"ORDER BY bc.last_seen_at DESC",
        (int(customer_id),),
    )
    rows = cur.fetchall()
    return [_row_to_dict(row, cur) for row in rows]


# Alias para compatibilidad con __init__.py
get_business_customers = list_business_customers
