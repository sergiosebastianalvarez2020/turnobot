"""Short-lived, revocable platform access to approved tenant configuration."""

from __future__ import annotations

import hashlib
import secrets
from contextlib import closing
from datetime import UTC, datetime, timedelta
from typing import Any

from database import database

LIFETIME = timedelta(minutes=30)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _expired(value: Any) -> bool:
    expires_at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return expires_at <= datetime.now(UTC)


def _audit(conn: Any, user: dict[str, Any], business_id: int, action: str, detail: str) -> None:
    conn.execute(
        """INSERT INTO audit_log(platform_user_id,actor_email,business_id,action,detail,ip_address)
           VALUES (?,?,?,?,?,'')""",
        (user["id"], user["email"], business_id, action, detail),
    )


def begin(user: dict[str, Any], platform_token: str, business_id: int) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    expires_at = (datetime.now(UTC) + LIFETIME).isoformat()
    with closing(database.get_connection()) as conn:
        try:
            business = conn.execute(
                "SELECT slug FROM businesses WHERE id=?", (business_id,)
            ).fetchone()
            if business is None:
                raise ValueError("Comercio no encontrado")
            conn.execute(
                """INSERT INTO platform_delegations
                   (platform_user_id,business_id,token_hash,platform_session_hash,expires_at)
                   VALUES (?,?,?,?,?)""",
                (user["id"], business_id, _digest(token), _digest(platform_token), expires_at),
            )
            _audit(conn, user, business_id, "delegation_started", "Gestión asistida iniciada")
            conn.commit()
            return token, business["slug"]
        except Exception:
            conn.rollback()
            raise


def current(
    user: dict[str, Any] | None, platform_token: str | None, token: str | None
) -> dict[str, Any] | None:
    if not user or not platform_token or not token:
        return None
    with closing(database.get_connection()) as conn:
        row = conn.execute(
            """SELECT d.id,d.business_id,d.expires_at,b.name,b.slug
               FROM platform_delegations d JOIN businesses b ON b.id=d.business_id
               WHERE d.platform_user_id=? AND d.platform_session_hash=? AND d.token_hash=?
                 AND d.revoked_at IS NULL""",
            (user["id"], _digest(platform_token), _digest(token)),
        ).fetchone()
    if row is None or _expired(row["expires_at"]):
        return None
    return dict(row)


def end(user: dict[str, Any], delegation: dict[str, Any]) -> None:
    with closing(database.get_connection()) as conn:
        try:
            conn.execute(
                "UPDATE platform_delegations SET revoked_at=CURRENT_TIMESTAMP WHERE id=? AND revoked_at IS NULL",
                (delegation["id"],),
            )
            _audit(
                conn,
                user,
                delegation["business_id"],
                "delegation_ended",
                "Gestión asistida finalizada",
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def record(
    user: dict[str, Any], business_id: int, action: str, endpoint: str, status: int | None = None
) -> None:
    detail = endpoint if status is None else f"{endpoint} · HTTP {status}"
    with closing(database.get_connection()) as conn:
        try:
            _audit(conn, user, business_id, action, detail)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
