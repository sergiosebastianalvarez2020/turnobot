"""Customer Channels — gestión de canales de contacto (Fase 2B).

Gestiona teléfonos, emails y BSUIDs de WhatsApp con verificación,
compartición y revocación.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

import phonenumbers

from database.pg_pool import PgConnectionProxy
from services.identity.registry import IdentityError


class ChannelError(IdentityError):
    """Error base de canales de contacto."""


class InvalidPhoneError(ChannelError):
    """Número de teléfono inválido o no normalizable."""


class ChannelNotFoundError(ChannelError):
    """Canal no encontrado."""


class ChannelAlreadyExistsError(ChannelError):
    """El canal ya existe para este cliente u otro."""


class SharedChannelError(ChannelError):
    """Operación no permitida en canal compartido."""


class ChannelRevokedError(ChannelError):
    """El canal ha sido revocado."""


def _is_sqlite(conn: Any) -> bool:
    return isinstance(conn, sqlite3.Connection)


def _placeholder(conn: Any) -> str:
    if _is_sqlite(conn) or isinstance(conn, PgConnectionProxy):
        return "?"
    return "%s"


def _now_ts() -> str:
    return datetime.utcnow().isoformat()


def normalize_phone_e164(phone: str, region: str | None = None) -> str:
    """Normaliza un teléfono a formato E.164.

    Args:
        phone: Teléfono en cualquier formato.
        region: Código de región ISO-3166-1 alpha-2 (ej. 'AR', 'US').
                Si es None, intenta parsear como internacional.

    Returns:
        Teléfono en formato E.164 (ej. '+5491123456789').

    Raises:
        InvalidPhoneError: Si no se puede normalizar.
    """
    if not phone or not phone.strip():
        raise InvalidPhoneError("Teléfono vacío")

    try:
        parsed = phonenumbers.parse(phone.strip(), region)
    except phonenumbers.NumberParseException as e:
        raise InvalidPhoneError(f"Teléfono inválido: {e}") from e

    if not phonenumbers.is_valid_number(parsed):
        raise InvalidPhoneError("Teléfono no válido según libphonenumber")

    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def normalize_email(email: str) -> str:
    """Normaliza un email a minúsculas y sin espacios."""
    if not email or not email.strip():
        raise ChannelError("Email vacío")
    return email.strip().lower()


def add_channel(
    conn: Any,
    customer_id: int,
    channel: str,
    normalized_value: str,
    *,
    verification_method: str | None = None,
    verified_at: str | None = None,
    is_shared: bool = False,
) -> int:
    """Añade un canal de contacto a una identidad global.

    Args:
        conn: Conexión a la BD (transacción abierta por el llamador).
        customer_id: ID de la identidad global.
        channel: 'phone' | 'email' | 'whatsapp_bsuid'.
        normalized_value: Valor normalizado (E.164 para phone, lowercase para email).
        verification_method: Método de verificación usado.
        verified_at: Timestamp de verificación (si ya está verificado).
        is_shared: Si el canal es compartido (no identifica unívocamente).

    Returns:
        ID del canal creado.

    Raises:
        ChannelAlreadyExistsError: Si ya existe un canal activo no compartido
                                   con el mismo valor (único parcial).
        IdentityError: Si el cliente no existe.
    """
    valid_channels = {"phone", "email", "whatsapp_bsuid"}
    if channel not in valid_channels:
        raise ChannelError(f"Canal inválido: {channel}")

    placeholder = _placeholder(conn)
    now = _now_ts()
    # El esquema solo permite 'active' o 'revoked' para status.
    # La verificación real se trackea via verified_at (None = no verificado).
    status = "active"

    # Verificar que el cliente existe
    row = conn.execute(
        f"SELECT id FROM customers WHERE id = {placeholder} AND status <> 'merged'",
        (int(customer_id),),
    ).fetchone()
    if row is None:
        raise IdentityError("Cliente no encontrado o fusionado")

    try:
        cursor = conn.execute(
            f"INSERT INTO customer_channels "
            f"(customer_id, channel, normalized_value, status, is_shared, "
            f"verification_method, verified_at, created_at) "
            f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, "
            f"{placeholder}, {placeholder}, {placeholder}, {placeholder})",
            (
                int(customer_id),
                channel,
                normalized_value,
                status,
                1 if is_shared else 0,
                verification_method,
                verified_at,
                now,
            ),
        )
    except sqlite3.IntegrityError as e:
        if "UNIQUE constraint failed" in str(e) or "uq_customer_channels_active" in str(e):
            raise ChannelAlreadyExistsError(
                f"Canal activo no compartido ya existe: {channel}:{normalized_value}"
            ) from e
        raise ChannelError(f"Error de integridad: {e}") from e

    if cursor.lastrowid is None:
        raise ChannelError("No se pudo crear el canal")
    return int(cursor.lastrowid)


def verify_channel(
    conn: Any, channel_id: int, *, verification_method: str, verified_at: str | None = None
) -> bool:
    """Marca un canal como verificado.

    Args:
        conn: Conexión a la BD.
        channel_id: ID del canal a verificar.
        verification_method: Método usado ('whatsapp', 'sms', 'email', 'import').
        verified_at: Timestamp de verificación (default: ahora).

    Returns:
        True si se actualizó, False si no se encontró.
    """
    valid_methods = {"whatsapp", "sms", "email", "import"}
    if verification_method not in valid_methods:
        raise ChannelError(f"Método de verificación inválido: {verification_method}")

    placeholder = _placeholder(conn)
    vt = verified_at or _now_ts()

    cursor = conn.execute(
        f"UPDATE customer_channels SET status = 'active', verified_at = {placeholder}, "
        f"verification_method = {placeholder} WHERE id = {placeholder} "
        f"AND status <> 'revoked'",
        (vt, verification_method, int(channel_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def revoke_channel(
    conn: Any, channel_id: int, *, reason: str = "", revoked_at: str | None = None
) -> bool:
    """Revoca un canal de contacto.

    Args:
        conn: Conexión a la BD.
        channel_id: ID del canal a revocar.
        reason: Motivo de la revocación.
        revoked_at: Timestamp de revocación (default: ahora).

    Returns:
        True si se revocó, False si no se encontró.
    """
    placeholder = _placeholder(conn)
    rt = revoked_at or _now_ts()

    cursor = conn.execute(
        f"UPDATE customer_channels SET status = 'revoked', revoked_at = {placeholder}, "
        f"revocation_reason = {placeholder} WHERE id = {placeholder} "
        f"AND status = 'active'",
        (rt, reason, int(channel_id)),
    )
    return getattr(cursor, "rowcount", 0) == 1


def reassign_channel(
    conn: Any,
    from_customer_id: int,
    to_customer_id: int,
    channel: str,
    normalized_value: str,
    *,
    verification_method: str = "import",
    verified_at: str | None = None,
) -> tuple[int, int]:
    """Reasigna un canal de un cliente a otro (teléfono reasignado).

    Revoca el canal en el cliente origen y lo crea/activa en el destino.
    No fusiona identidades ni mueve histórico (A-03, D3).

    Returns:
        Tupla (revoked_channel_id, new_channel_id).
    """
    placeholder = _placeholder(conn)
    rt = _now_ts()
    vt = verified_at or rt

    # 1. Revocar en origen
    cursor = conn.execute(
        f"UPDATE customer_channels SET status = 'revoked', revoked_at = {placeholder}, "
        f"revocation_reason = 'reassigned' WHERE customer_id = {placeholder} "
        f"AND channel = {placeholder} AND normalized_value = {placeholder} "
        f"AND status = 'active'",
        (rt, int(from_customer_id), channel, normalized_value),
    )
    if getattr(cursor, "rowcount", 0) == 0:
        raise ChannelError("Canal no encontrado en cliente origen")

    # 2. Crear/activar en destino
    new_id = add_channel(
        conn,
        to_customer_id,
        channel,
        normalized_value,
        verification_method=verification_method,
        verified_at=vt,
        is_shared=False,
    )

    return (0, new_id)  # El canal revocado no tiene ID devuelto por UPDATE


def get_channel_by_value(
    conn: Any, channel: str, normalized_value: str, *, active_only: bool = True
) -> dict[str, Any] | None:
    """Busca un canal por su valor normalizado."""
    placeholder = _placeholder(conn)
    status_clause = "AND status = 'active'" if active_only else ""
    row = conn.execute(
        f"SELECT id, customer_id, channel, normalized_value, status, is_shared, "
        f"verification_method, verified_at, revoked_at, revocation_reason, created_at "
        f"FROM customer_channels "
        f"WHERE channel = {placeholder} AND normalized_value = {placeholder} {status_clause} "
        f"ORDER BY is_shared ASC, created_at DESC LIMIT 1",
        (channel, normalized_value),
    ).fetchone()
    return dict(row) if row else None


def get_shared_channels_for_value(
    conn: Any, channel: str, normalized_value: str
) -> list[dict[str, Any]]:
    """Lista todos los canales compartidos para un valor (para resolución ambigua)."""
    placeholder = _placeholder(conn)
    rows = conn.execute(
        f"SELECT id, customer_id, channel, normalized_value, status, is_shared, "
        f"verification_method, verified_at, revoked_at, revocation_reason, created_at "
        f"FROM customer_channels "
        f"WHERE channel = {placeholder} AND normalized_value = {placeholder} "
        f"AND is_shared = 1 AND status = 'active' ORDER BY created_at",
        (channel, normalized_value),
    ).fetchall()
    return [dict(row) for row in rows]


def list_customer_channels(conn: Any, customer_id: int) -> list[dict[str, Any]]:
    """Lista todos los canales de un cliente (delegado a registry para consistencia)."""
    from services.identity.registry import get_customer_channels

    return get_customer_channels(conn, customer_id)
