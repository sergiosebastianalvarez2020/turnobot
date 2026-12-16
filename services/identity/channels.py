"""Customer Channels — gestión de canales de contacto (Fase 2B).

Gestiona los canales globales de identidad (teléfono y email) con verificación,
compartición y revocación. El BSUID de WhatsApp no es un canal global: pertenece
al modelo específico de la integración de WhatsApp (no implementado todavía).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

import phonenumbers
import psycopg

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

    Solo se admiten los canales globales de identidad ``phone`` y ``email``.
    Un BSUID de WhatsApp es específico de la cuenta de WhatsApp Business y no
    identifica por sí solo a un cliente global: su lugar es el modelo de la
    integración de WhatsApp (no implementado todavía), nunca ``customer_channels``.

    Args:
        conn: Conexión a la BD (transacción abierta por el llamador).
        customer_id: ID de la identidad global.
        channel: 'phone' | 'email'.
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
    valid_channels = {"phone", "email"}
    if channel not in valid_channels:
        raise ChannelError(f"Canal inválido: {channel}. Canales globales permitidos: phone, email")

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
        if _is_postgres(conn):
            cur = conn.execute(
                f"INSERT INTO customer_channels "
                f"(customer_id, channel, normalized_value, status, is_shared, "
                f"verification_method, verified_at, created_at) "
                f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, "
                f"{placeholder}, {placeholder}, {placeholder}, {placeholder}) "
                f"RETURNING id",
                (
                    int(customer_id),
                    channel,
                    normalized_value,
                    status,
                    is_shared,
                    verification_method,
                    verified_at,
                    now,
                ),
            )
            row = cur.fetchone()
            if row is None:
                last_id = getattr(cur, "lastrowid", None)
                if last_id is None:
                    raise ChannelError("No se pudo crear el canal")
                return int(last_id)
            return int(row[0])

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
    except psycopg.errors.UniqueViolation as e:
        raise ChannelAlreadyExistsError(
            f"Canal activo no compartido ya existe: {channel}:{normalized_value}"
        ) from e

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


def _fetch_channel(conn: Any, channel_id: int, placeholder: str) -> dict[str, Any] | None:
    """Canal por id como dict, o None si no existe."""
    cur = conn.execute(
        f"SELECT id, customer_id, channel, normalized_value, status, verified_at "
        f"FROM customer_channels WHERE id = {placeholder}",
        (int(channel_id),),
    )
    channel_row = cur.fetchone()
    return _row_to_dict(channel_row, cur) if channel_row is not None else None


def _validate_channel_matches_evidence(
    channel: dict[str, Any], *, evidence_customer_id: int, evidence_destination: str
) -> None:
    """Exige que el canal pertenezca al cliente/destino de la evidencia y no esté revocado."""
    if int(channel["customer_id"]) != int(evidence_customer_id):
        raise ChannelError("El canal no pertenece al cliente de la evidencia de verificación")
    if str(channel["normalized_value"]) != evidence_destination:
        raise ChannelError("El destino del canal no coincide con la evidencia de verificación")
    if str(channel["status"]) == "revoked":
        raise ChannelError("No se puede verificar un canal revocado")


def _evidence_query_filters(
    placeholder: str,
    *,
    channel_type: str,
    evidence_conversation_id: str,
    evidence_customer_id: int,
    evidence_destination: str,
    evidence_business_id: int | None,
    evidence_purpose: str | None,
    now: str,
) -> tuple[list[str], list[Any]]:
    """Filtros y parámetros de la evidencia pendiente buscada."""
    evidence_filters = [
        f"customer_id = {placeholder}",
        f"channel = {placeholder}",
        f"destination_normalized = {placeholder}",
        "status = 'pending'",
        f"expires_at > {placeholder}",
        "consumed_at IS NULL",
    ]
    evidence_params: list[Any] = [
        int(evidence_customer_id),
        channel_type,
        evidence_destination,
        now,
    ]
    # evidence_conversation_id: aceptar id numérico o evidence_ref
    if isinstance(evidence_conversation_id, int) or (
        isinstance(evidence_conversation_id, str) and evidence_conversation_id.isdigit()
    ):
        evidence_filters.append(f"id = {placeholder}")
        evidence_params.append(int(evidence_conversation_id))
    else:
        evidence_filters.append(f"evidence_ref = {placeholder}")
        evidence_params.append(str(evidence_conversation_id))
    if evidence_purpose is not None:
        evidence_filters.append(f"purpose = {placeholder}")
        evidence_params.append(evidence_purpose)
    if evidence_business_id is None:
        evidence_filters.append("business_id IS NULL")
    else:
        evidence_filters.append(f"business_id = {placeholder}")
        evidence_params.append(int(evidence_business_id))
    return evidence_filters, evidence_params


def _find_pending_evidence(conn: Any, filters: list[str], params: list[Any]) -> dict[str, Any]:
    """Evidencia pendiente válida; exige que exista al menos una."""
    evidence_cur = conn.execute(
        f"SELECT id, customer_id, channel, destination_normalized, business_id, purpose, "
        f"status, expires_at, consumed_at FROM contact_verifications "
        f"WHERE {' AND '.join(filters)} "
        f"LIMIT 1",
        tuple(params),
    )
    evidence_row = evidence_cur.fetchone()
    if evidence_row is None:
        raise ChannelError(
            "No hay evidencia de verificación válida (pendiente, no vencida, no consumida)"
        )
    return _row_to_dict(evidence_row, evidence_cur)


def _consume_pending_evidence(conn: Any, *, placeholder: str, evidence_id: int, now: str) -> None:
    """Consume la evidencia de forma atómica; exige ganar la carrera."""
    cursor = conn.execute(
        f"UPDATE contact_verifications SET status = 'consumed', consumed_at = {placeholder} "
        f"WHERE id = {placeholder} AND status = 'pending' AND consumed_at IS NULL",
        (now, int(evidence_id)),
    )
    if int(getattr(cursor, "rowcount", 0) or 0) == 0:
        raise ChannelError("La evidencia ya fue consumida por otra operación")


def _mark_channel_verified(
    conn: Any,
    *,
    placeholder: str,
    channel_id: int,
    channel_type: str,
    verification_method: str | None,
    verified_ts: str,
) -> bool:
    """Persiste la verificación del canal con el método real de control."""
    method = verification_method or ("email" if channel_type == "email" else "whatsapp")
    if method not in {"whatsapp", "sms", "email"}:
        raise ChannelError(f"Método de verificación inválido: {method}")
    cursor = conn.execute(
        f"UPDATE customer_channels SET status = 'active', verified_at = {placeholder}, "
        f"verification_method = {placeholder} WHERE id = {placeholder} "
        f"AND status <> 'revoked'",
        (verified_ts, method, int(channel_id)),
    )
    return int(getattr(cursor, "rowcount", 0) or 0) == 1


def verify_channel_with_evidence(
    conn: Any,
    channel_id: int,
    *,
    evidence_conversation_id: str,
    evidence_customer_id: int,
    evidence_destination: str,
    evidence_business_id: int | None = None,
    evidence_purpose: str | None = None,
    verification_method: str | None = None,
    verified_at: str | None = None,
) -> bool:
    """Verifica un canal requiriendo evidencia real de control del canal.

    La evidencia debe corresponder a una fila válida de
    ``contact_verifications`` que no esté vencida ni consumida.

    El método de verificación persistido refleja el canal probado
    (``email`` para email, ``whatsapp`` para teléfono) y nunca se usa
    ``import`` como sustituto de una prueba real de control.

    Args:
        conn: Conexión a la BD (transacción abierta por el llamador).
        channel_id: ID del canal a verificar.
        evidence_conversation_id: Identificador de la conversación/evidencia.
        evidence_customer_id: ID del cliente propietario de la evidencia.
        evidence_destination: Destino normalizado del canal (ej. teléfono E.164).
        evidence_business_id: Comercio esperado de la evidencia (None = global).
        evidence_purpose: Propósito esperado de la evidencia.
        verification_method: Método real de control (si se omite, se deriva del canal).
        verified_at: Timestamp de verificación (default: ahora).

    Returns:
        True si se verificó, False si no se encontró el canal.

    Raises:
        ChannelError: Si no hay evidencia válida, está vencida o ya consumida.
        IdentityError: Si el canal no pertenece al cliente de la evidencia.
    """
    placeholder = _placeholder(conn)
    now = _now_ts()
    vt = verified_at or now

    # 1. Obtener el canal y verificar que pertenece al cliente de la evidencia
    channel = _fetch_channel(conn, channel_id, placeholder)
    if channel is None:
        return False

    channel_type = str(channel["channel"])
    _validate_channel_matches_evidence(
        channel,
        evidence_customer_id=evidence_customer_id,
        evidence_destination=evidence_destination,
    )
    if channel["verified_at"] is not None:
        # Ya verificado
        return True

    # 2. Buscar evidencia válida en contact_verifications
    evidence_filters, evidence_params = _evidence_query_filters(
        placeholder,
        channel_type=channel_type,
        evidence_conversation_id=evidence_conversation_id,
        evidence_customer_id=evidence_customer_id,
        evidence_destination=evidence_destination,
        evidence_business_id=evidence_business_id,
        evidence_purpose=evidence_purpose,
        now=now,
    )
    evidence = _find_pending_evidence(conn, evidence_filters, evidence_params)

    # 3. Consumir la evidencia de forma atómica
    _consume_pending_evidence(
        conn, placeholder=placeholder, evidence_id=int(evidence["id"]), now=now
    )

    # 4. Marcar el canal como verificado con el método real de control.
    return _mark_channel_verified(
        conn,
        placeholder=placeholder,
        channel_id=channel_id,
        channel_type=channel_type,
        verification_method=verification_method,
        verified_ts=vt,
    )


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

    # 1. Obtener ID del canal a revocar antes de modificarlo
    cur = conn.execute(
        f"SELECT id FROM customer_channels WHERE customer_id = {placeholder} "
        f"AND channel = {placeholder} AND normalized_value = {placeholder} "
        f"AND status = 'active' LIMIT 1",
        (int(from_customer_id), channel, normalized_value),
    )
    row = cur.fetchone()
    if row is None:
        raise ChannelError("Canal no encontrado en cliente origen")
    revoked_channel_id = int(_row_to_dict(row, cur)["id"])

    # 2. Revocar en origen
    cursor = conn.execute(
        f"UPDATE customer_channels SET status = 'revoked', revoked_at = {placeholder}, "
        f"revocation_reason = 'reassigned' WHERE id = {placeholder}",
        (rt, revoked_channel_id),
    )
    if getattr(cursor, "rowcount", 0) == 0:
        raise ChannelError("No se pudo revocar el canal de origen")

    # 3. Crear/activar en destino (sin transferir verificación automáticamente - A-18)
    new_id = add_channel(conn, to_customer_id, channel, normalized_value, is_shared=False)

    return (revoked_channel_id, new_id)


def get_channel_by_value(
    conn: Any, channel: str, normalized_value: str, *, active_only: bool = True
) -> dict[str, Any] | None:
    """Busca un canal por su valor normalizado."""
    placeholder = _placeholder(conn)
    status_clause = "AND status = 'active'" if active_only else ""
    cur = conn.execute(
        f"SELECT id, customer_id, channel, normalized_value, status, is_shared, "
        f"verification_method, verified_at, revoked_at, revocation_reason, created_at "
        f"FROM customer_channels "
        f"WHERE channel = {placeholder} AND normalized_value = {placeholder} {status_clause} "
        f"ORDER BY is_shared ASC, created_at DESC LIMIT 1",
        (channel, normalized_value),
    )
    row = cur.fetchone()
    return _row_to_dict(row, cur) if row else None


def get_shared_channels_for_value(
    conn: Any, channel: str, normalized_value: str
) -> list[dict[str, Any]]:
    """Lista todos los canales compartidos para un valor (para resolución ambigua)."""
    placeholder = _placeholder(conn)
    # SQLite guarda is_shared como 0/1; PostgreSQL lo declara BOOLEAN. Se usa un
    # literal explícito por backend para no depender de adaptaciones globales.
    shared_true = "1" if _is_sqlite(conn) else "TRUE"
    cur = conn.execute(
        f"SELECT id, customer_id, channel, normalized_value, status, is_shared, "
        f"verification_method, verified_at, revoked_at, revocation_reason, created_at "
        f"FROM customer_channels "
        f"WHERE channel = {placeholder} AND normalized_value = {placeholder} "
        f"AND is_shared = {shared_true} AND status = 'active' ORDER BY created_at",
        (channel, normalized_value),
    )
    rows = cur.fetchall()
    return [_row_to_dict(row, cur) for row in rows]


def list_customer_channels(conn: Any, customer_id: int) -> list[dict[str, Any]]:
    """Lista todos los canales de un cliente (delegado a registry para consistencia)."""
    from services.identity.registry import get_customer_channels

    return get_customer_channels(conn, customer_id)
