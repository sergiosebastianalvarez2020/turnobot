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
from services.identity.channels import normalize_phone_e164


class VerificationError(Exception):
    """Error al crear o validar un desafío de verificación."""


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
        return normalize_phone_e164(destination, region)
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


def verify_challenge_code(
    conn: Any, verification_id: int, code: str, *, business_id: int, purpose: str = "booking"
) -> dict[str, Any]:
    """Valida y consume atómicamente un desafío de ``contact_verifications``."""
    if not is_identity_enabled(conn, business_id):
        raise IdentityNotEnabledError(f"Identidad deshabilitada para comercio {business_id}")

    row = conn.execute(
        "SELECT id, customer_id, channel, destination_normalized, business_id, purpose, "
        "code_hash, attempts, max_attempts, status, expires_at, consumed_at "
        "FROM contact_verifications WHERE id = ?",
        (verification_id,),
    ).fetchone()
    if row is None:
        raise VerificationError("Desafío de verificación no encontrado")

    if row["business_id"] != business_id or row["purpose"] != purpose:
        raise VerificationError("Contexto de verificación inválido")

    if row["status"] != "pending":
        raise VerificationError(f"Desafío en estado '{row['status']}'")

    now = datetime.now(UTC)
    expires_raw = row["expires_at"]
    expires_dt = (
        datetime.fromisoformat(expires_raw) if isinstance(expires_raw, str) else expires_raw
    )
    if expires_dt.tzinfo is None:
        expires_dt = expires_dt.replace(tzinfo=UTC)
    if expires_dt <= now:
        conn.execute(
            "UPDATE contact_verifications SET status = 'expired' WHERE id = ?", (verification_id,)
        )
        raise VerificationError("Desafío vencido")

    if row["attempts"] >= row["max_attempts"]:
        conn.execute(
            "UPDATE contact_verifications SET status = 'locked' WHERE id = ?", (verification_id,)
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
            (new_attempts, new_status, verification_id),
        )
        raise VerificationError("Código de verificación incorrecto")

    cur = conn.execute(
        "UPDATE contact_verifications SET status = 'consumed', consumed_at = ? "
        "WHERE id = ? AND status = 'pending'",
        (now.isoformat(), verification_id),
    )
    if cur.rowcount == 0:
        raise VerificationError("El desafío ya fue consumido")

    return dict(row)
