"""Servicio de generación y validación de desafíos de verificación (contact_verifications)."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from database.customer_identity import is_identity_enabled
from services.identity.business_customers import IdentityNotEnabledError
from services.identity.channels import ChannelError, normalize_phone_e164


class VerificationError(Exception):
    """Error al crear o validar un desafío de verificación."""


# Marca en ``evidence_ref`` que un código OTP fue validado. El esquema real solo
# admite los estados pending/consumed/expired/locked/revoked, así que la
# confirmación se conserva como evidencia pendiente marcada y el consumo real
# ocurre recién en la transacción que crea la reserva.
CONFIRMED_EVIDENCE_PREFIX = "otp-confirmed:"


def _get_otp_secret() -> bytes:
    secret = os.environ.get("TURNOBOT_OTP_SECRET", "").strip()
    if not secret:
        raise VerificationError("TURNOBOT_OTP_SECRET no configurada")
    return secret.encode("utf-8")


def _hash_code(
    code: str, *, business_id: int, channel: str, destination_normalized: str, purpose: str
) -> str:
    secret = _get_otp_secret()
    payload = f"{business_id}:{channel}:{destination_normalized}:{purpose}:{code}".encode()
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


def _normalize_destination(channel: str, destination: str, region: str = "AR") -> str:
    if channel == "phone":
        try:
            return normalize_phone_e164(destination, region)
        except ChannelError as exc:
            raise VerificationError("Teléfono inválido") from exc
    if channel == "email":
        clean = destination.strip().lower()
        if "@" not in clean or "." not in clean.split("@", 1)[-1]:
            raise VerificationError("Email inválido")
        return clean
    raise VerificationError(f"Canal no soportado: {channel}")


def create_verification_challenge(
    conn: Any,
    business_id: int,
    channel: str,
    destination: str,
    *,
    purpose: str = "booking",
    customer_id: int | None = None,
    region: str = "AR",
    ttl_minutes: int = 10,
    max_attempts: int = 5,
) -> tuple[int, str]:
    """Crea un desafío OTP de un solo uso en ``contact_verifications``."""
    if not is_identity_enabled(conn, business_id):
        raise IdentityNotEnabledError(f"Identidad deshabilitada para comercio {business_id}")

    dest_norm = _normalize_destination(channel, destination, region)
    if purpose != "booking" and customer_id is None:
        raise VerificationError(f"purpose '{purpose}' requiere customer_id")

    from database.pg_pool import PgConnectionProxy

    if isinstance(conn, PgConnectionProxy):
        conn.execute("SET LOCAL lock_timeout = '2s'")
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(?,17))", (channel + ":" + dest_norm,)
        )
    else:
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled=customer_identity_enabled WHERE business_id=?",
            (business_id,),
        )
    now = datetime.now(UTC)
    recent = conn.execute(
        "SELECT created_at FROM contact_verifications WHERE business_id=? AND channel=? AND destination_normalized=? ORDER BY created_at DESC LIMIT 5",
        (business_id, channel, dest_norm),
    ).fetchall()
    if recent and (now - _parse_expiry(recent[0][0])).total_seconds() < 60:
        raise VerificationError("Esperá un minuto antes de reenviar el código")
    if len(recent) == 5 and (now - _parse_expiry(recent[-1][0])).total_seconds() < 600:
        raise VerificationError("Esperá antes de solicitar más códigos")

    # Revocar desafíos pendientes previos para el mismo destino/comercio/finalidad
    conn.execute(
        "UPDATE contact_verifications SET status = 'revoked' "
        "WHERE business_id = ? AND channel = ? AND destination_normalized = ? "
        "AND purpose = ? AND status = 'pending'",
        (business_id, channel, dest_norm, purpose),
    )

    code = f"{secrets.randbelow(1_000_000):06d}"
    code_hash = _hash_code(
        code,
        business_id=business_id,
        channel=channel,
        destination_normalized=dest_norm,
        purpose=purpose,
    )
    now = datetime.now(UTC)
    expires_at = (now + timedelta(minutes=ttl_minutes)).isoformat()
    created_at = now.isoformat()

    cur = conn.execute(
        "INSERT INTO contact_verifications "
        "(customer_id, channel, destination_normalized, business_id, purpose, "
        " code_hash, attempts, max_attempts, status, created_at, expires_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 0, ?, 'pending', ?, ?)",
        (
            customer_id,
            channel,
            dest_norm,
            business_id,
            purpose,
            code_hash,
            max_attempts,
            created_at,
            expires_at,
        ),
    )
    return int(cur.lastrowid), code


def _parse_expiry(value: Any) -> datetime:
    expires_dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if expires_dt.tzinfo is None:
        expires_dt = expires_dt.replace(tzinfo=UTC)
    return expires_dt


def _load_and_validate_challenge(
    conn: Any, verification_id: int, code: str, *, business_id: int, purpose: str
) -> Any:
    """Carga y valida el código sin consumir la evidencia."""
    if not is_identity_enabled(conn, business_id):
        raise IdentityNotEnabledError(f"Identidad deshabilitada para comercio {business_id}")

    conn.execute(
        "UPDATE contact_verifications SET attempts=attempts WHERE id=?", (int(verification_id),)
    )
    row = conn.execute(
        "SELECT id, customer_id, channel, destination_normalized, business_id, purpose, "
        "code_hash, attempts, max_attempts, status, expires_at, consumed_at, evidence_ref, session_issued_at "
        "FROM contact_verifications WHERE id = ?",
        (int(verification_id),),
    ).fetchone()
    if row is None:
        raise VerificationError("Desafío de verificación no encontrado")

    if row["business_id"] != business_id or row["purpose"] != purpose:
        raise VerificationError("Contexto de verificación inválido")

    if row["session_issued_at"] is not None:
        raise VerificationError("Código ya utilizado")

    if row["status"] != "pending":
        raise VerificationError(f"Desafío en estado '{row['status']}'")

    now = datetime.now(UTC)
    if _parse_expiry(row["expires_at"]) <= now:
        conn.execute(
            "UPDATE contact_verifications SET status = 'expired' WHERE id = ?",
            (int(verification_id),),
        )
        raise VerificationError("Desafío vencido")

    if row["attempts"] >= row["max_attempts"]:
        conn.execute(
            "UPDATE contact_verifications SET status = 'locked' WHERE id = ?",
            (int(verification_id),),
        )
        raise VerificationError("Máximo de intentos alcanzado")

    candidate_hash = _hash_code(
        code.strip(),
        business_id=business_id,
        channel=row["channel"],
        destination_normalized=row["destination_normalized"],
        purpose=purpose,
    )
    if not hmac.compare_digest(row["code_hash"], candidate_hash):
        new_attempts = int(row["attempts"]) + 1
        new_status = "locked" if new_attempts >= int(row["max_attempts"]) else "pending"
        conn.execute(
            "UPDATE contact_verifications SET attempts = ?, status = ? WHERE id = ?",
            (new_attempts, new_status, int(verification_id)),
        )
        raise VerificationError("Código de verificación incorrecto")

    return row


def validate_challenge_code(
    conn: Any, verification_id: int, code: str, *, business_id: int, purpose: str = "booking"
) -> dict[str, Any]:
    """Valida un código OTP sin consumir la evidencia.

    La evidencia queda pendiente y marcada como confirmada para que la creación
    de la reserva la consuma exactamente una vez dentro de su transacción.
    """
    row = _load_and_validate_challenge(
        conn, verification_id, code, business_id=business_id, purpose=purpose
    )
    return dict(row)


def verify_challenge_code(
    conn: Any, verification_id: int, code: str, *, business_id: int, purpose: str = "booking"
) -> dict[str, Any]:
    """Valida y consume atómicamente un desafío de ``contact_verifications``."""
    row = _load_and_validate_challenge(
        conn, verification_id, code, business_id=business_id, purpose=purpose
    )

    now = datetime.now(UTC)
    cur = conn.execute(
        "UPDATE contact_verifications SET status = 'consumed', consumed_at = ? "
        "WHERE id = ? AND status = 'pending' AND consumed_at IS NULL",
        (now.isoformat(), int(verification_id)),
    )
    if cur.rowcount == 0:
        raise VerificationError("El desafío ya fue consumido")

    return dict(row)


def mark_challenge_confirmed(
    conn: Any, verification_id: int, *, business_id: int, customer_id: int, purpose: str = "booking"
) -> None:
    """Persiste la identidad resuelta y marca la evidencia como confirmada.

    No consume la evidencia: eso ocurre en ``consume_verification_for_booking``
    dentro de la transacción que crea la reserva.
    """
    marker = f"{CONFIRMED_EVIDENCE_PREFIX}{datetime.now(UTC).isoformat()}"
    cur = conn.execute(
        "UPDATE contact_verifications SET customer_id = ?, evidence_ref = ?, session_issued_at = ? "
        "WHERE id = ? AND business_id = ? AND purpose = ? "
        "AND status = 'pending' AND consumed_at IS NULL AND session_issued_at IS NULL",
        (
            int(customer_id),
            marker,
            datetime.now(UTC).isoformat(),
            int(verification_id),
            int(business_id),
            purpose,
        ),
    )
    if cur.rowcount == 0:
        raise VerificationError("No se pudo conservar la evidencia verificada")


def _load_pending_verification(
    conn: Any, verification_id: int, business_id: int, purpose: str
) -> Any:
    row = conn.execute(
        "SELECT id, customer_id, channel, destination_normalized, business_id, purpose, "
        "status, expires_at, consumed_at, evidence_ref "
        "FROM contact_verifications WHERE id = ?",
        (int(verification_id),),
    ).fetchone()
    if row is None:
        raise VerificationError("Desafío de verificación no encontrado")
    if row["business_id"] != business_id:
        raise VerificationError("La verificación pertenece a otro comercio")
    if row["purpose"] != purpose:
        raise VerificationError("Finalidad de verificación inválida")
    if row["status"] != "pending" or row["consumed_at"] is not None:
        raise VerificationError("La verificación ya fue utilizada")
    if _parse_expiry(row["expires_at"]) <= datetime.now(UTC):
        raise VerificationError("Desafío vencido")
    if not str(row["evidence_ref"] or "").startswith(CONFIRMED_EVIDENCE_PREFIX):
        raise VerificationError("La verificación no fue confirmada")
    return row


def _assert_phone_matches(destination: str, phone: str | None, region: str) -> None:
    if not phone:
        raise VerificationError("La reserva no incluye el teléfono verificado")
    try:
        normalized_phone = normalize_phone_e164(phone, region)
    except ChannelError as exc:
        raise VerificationError("El teléfono no coincide con la verificación") from exc
    if normalized_phone != destination:
        raise VerificationError("El teléfono no coincide con la verificación")


def _assert_email_matches(destination: str, email: str | None) -> None:
    if not email:
        raise VerificationError("La reserva no incluye el email verificado")
    if email.strip().lower() != destination:
        raise VerificationError("El email no coincide con la verificación")


def _assert_channel_matches(
    channel: str, destination: str, phone: str | None, email: str | None, region: str
) -> None:
    if channel == "phone":
        _assert_phone_matches(destination, phone, region)
    elif channel == "email":
        _assert_email_matches(destination, email)
    else:
        raise VerificationError("Canal de verificación no soportado")


def consume_verification_for_booking(
    conn: Any,
    verification_id: int,
    *,
    business_id: int,
    phone: str | None = None,
    email: str | None = None,
    purpose: str = "booking",
    region: str = "AR",
) -> int:
    """Valida y consume la evidencia OTP dentro de la transacción de la reserva.

    Devuelve el ``customer_id`` verificado por OTP. La evidencia debe haber sido
    confirmada previamente, pertenecer al comercio/finalidad indicados, no estar
    vencida ni consumida y coincidir con el canal/destino de la reserva.
    """
    row = _load_pending_verification(conn, verification_id, business_id, purpose)

    customer_id = row["customer_id"]
    if customer_id is None:
        raise VerificationError("La verificación no tiene identidad asociada")

    _assert_channel_matches(row["channel"], row["destination_normalized"], phone, email, region)

    now = datetime.now(UTC)
    cur = conn.execute(
        "UPDATE contact_verifications SET status = 'consumed', consumed_at = ? "
        "WHERE id = ? AND status = 'pending' AND consumed_at IS NULL",
        (now.isoformat(), int(verification_id)),
    )
    if cur.rowcount == 0:
        raise VerificationError("La verificación ya fue utilizada")

    return int(customer_id)
