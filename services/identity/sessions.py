"""Opaque customer sessions and explicitly revocable devices, independent of admin auth."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from services.identity import config

SESSION_COOKIE = "tb_customer_session"
DEVICE_COOKIE = "tb_customer_device"
CSRF_COOKIE = "tb_customer_csrf"


def now() -> datetime:
    return datetime.now(UTC)


def stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def parse(value: Any) -> datetime:
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    return result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class Credentials:
    token: str
    device: str
    csrf: str
    expires: datetime
    remembered: bool


@dataclass(frozen=True)
class Principal:
    session_id: int
    customer_id: int
    device_id: int
    absolute_expires_at: datetime
    authenticated_at: datetime
    created_at: datetime
    display_name: str


def audit(conn: Any, customer_id: int, action: str) -> None:
    conn.execute(
        "INSERT INTO audit_log(action,detail,actor_type,actor_id) VALUES (?,?,'customer',?)",
        ("customer_identity_" + action, "Cambio de seguridad de identidad", customer_id),
    )


def _insert_session(
    conn: Any,
    customer_id: int,
    device_id: int,
    expires: datetime,
    idle: datetime,
    authenticated: datetime,
    rotated: int | None = None,
) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO customer_sessions(customer_id,token_hash,csrf_hash,absolute_expires_at,idle_expires_at,created_at,last_seen_at,device_id,authenticated_at,rotated_from_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            customer_id,
            digest(token),
            digest(csrf),
            stamp(expires),
            stamp(idle),
            stamp(now()),
            stamp(now()),
            device_id,
            stamp(authenticated),
            rotated,
        ),
    )
    return token, csrf


def issue(
    conn: Any,
    customer_id: int,
    *,
    remember: bool = False,
    label: str = "Dispositivo",
    old_token: str = "",
    old_device: str = "",
) -> Credentials:
    cfg = config.lock(conn)
    if not cfg["enabled"]:
        raise ValueError("Sesiones persistentes no habilitadas")
    conn.execute("UPDATE customers SET updated_at=updated_at WHERE id=?", (customer_id,))
    row = conn.execute(
        "SELECT id FROM customers WHERE id=? AND status='verified' AND anonymized_at IS NULL AND merged_into_id IS NULL",
        (customer_id,),
    ).fetchone()
    if row is None:
        raise ValueError("Identidad no disponible")
    current = now()
    expiry = (
        current + timedelta(days=cfg["absolute_days"])
        if remember
        else current + timedelta(hours=cfg["shared_hours"])
    )
    idle = min(expiry, current + timedelta(days=cfg["idle_days"]))
    device = secrets.token_urlsafe(32)
    cursor = conn.execute(
        "INSERT INTO trusted_devices(customer_id,device_token_hash,label,is_shared_context,expires_at,last_seen_at,created_at) VALUES (?,?,?,?,?,?,?)",
        (
            customer_id,
            digest(device),
            label.strip()[:80] or "Dispositivo",
            not remember,
            stamp(expiry),
            stamp(current),
            stamp(current),
        ),
    )
    device_id = int(cursor.lastrowid)
    old = resolve(conn, old_token, old_device) if old_token and old_device else None
    if old:
        revoke_device(conn, old.customer_id, old.device_id)
    token, csrf = _insert_session(conn, customer_id, device_id, expiry, idle, current)
    audit(conn, customer_id, "login")
    return Credentials(token, device, csrf, expiry, remember)


def resolve(conn: Any, token: str, device: str, *, touch: bool = False) -> Principal | None:
    if (
        not token
        or not device
        or len(token) > 128
        or len(device) > 128
        or not config.load(conn)["enabled"]
    ):
        return None
    current = now()
    at = stamp(current)
    row = conn.execute(
        """SELECT s.id,s.customer_id,s.device_id,s.absolute_expires_at,s.authenticated_at,s.created_at,c.display_name,s.last_seen_at,s.idle_expires_at,d.expires_at
        FROM customer_sessions s JOIN customers c ON c.id=s.customer_id JOIN trusted_devices d ON d.id=s.device_id AND d.customer_id=s.customer_id
        WHERE s.token_hash=? AND d.device_token_hash=? AND s.revoked_at IS NULL AND d.revoked_at IS NULL
        AND s.absolute_expires_at>? AND s.idle_expires_at>? AND d.expires_at>?
        AND c.status='verified' AND c.anonymized_at IS NULL AND c.merged_into_id IS NULL""",
        (digest(token), digest(device), at, at, at),
    ).fetchone()
    if row is None:
        return None
    principal = Principal(
        int(row[0]), int(row[1]), int(row[2]), parse(row[3]), parse(row[4]), parse(row[5]), row[6]
    )
    cfg = config.load(conn)
    if current >= min(principal.absolute_expires_at, parse(row[8]), parse(row[9])):
        return None
    if current >= principal.authenticated_at + timedelta(
        days=cfg["absolute_days"]
    ) or current >= parse(row[7]) + timedelta(days=cfg["idle_days"]):
        return None
    if not conn.execute(
        "SELECT 1 FROM customer_channels WHERE customer_id=? AND status='active' AND verified_at IS NOT NULL AND is_shared=FALSE LIMIT 1",
        (principal.customer_id,),
    ).fetchone():
        return None
    if touch:
        idle = min(
            principal.absolute_expires_at, current + timedelta(days=config.load(conn)["idle_days"])
        )
        conn.execute(
            "UPDATE customer_sessions SET last_seen_at=?,idle_expires_at=? WHERE id=? AND revoked_at IS NULL",
            (at, stamp(idle), principal.session_id),
        )
        conn.execute(
            "UPDATE trusted_devices SET last_seen_at=? WHERE id=?", (at, principal.device_id)
        )
    return principal


def check_csrf(conn: Any, principal: Principal, csrf: str) -> bool:
    if not isinstance(csrf, str) or len(csrf) > 128:
        return False
    row = conn.execute(
        "SELECT csrf_hash FROM customer_sessions WHERE id=? AND revoked_at IS NULL",
        (principal.session_id,),
    ).fetchone()
    return row is not None and secrets.compare_digest(row[0], digest(csrf))


def rotate(conn: Any, token: str, device: str, csrf: str) -> Credentials:
    config.lock(conn)
    owner = conn.execute(
        "SELECT customer_id FROM customer_sessions WHERE token_hash=?", (digest(token),)
    ).fetchone()
    if owner:
        conn.execute("UPDATE customers SET updated_at=updated_at WHERE id=?", (owner[0],))
    principal = resolve(conn, token, device)
    if principal is None or not check_csrf(conn, principal, csrf):
        raise ValueError("Sesión inválida")
    cfg = config.load(conn)
    changed = conn.execute(
        "UPDATE customer_sessions SET revoked_at=? WHERE id=? AND revoked_at IS NULL",
        (stamp(now()), principal.session_id),
    ).rowcount
    if changed != 1:
        raise ValueError("Sesión revocada")
    fresh, nonce = _insert_session(
        conn,
        principal.customer_id,
        principal.device_id,
        principal.absolute_expires_at,
        min(principal.absolute_expires_at, now() + timedelta(days=cfg["idle_days"])),
        principal.authenticated_at,
        principal.session_id,
    )
    remembered = not bool(
        conn.execute(
            "SELECT is_shared_context FROM trusted_devices WHERE id=?", (principal.device_id,)
        ).fetchone()[0]
    )
    audit(conn, principal.customer_id, "rotate")
    return Credentials(fresh, device, nonce, principal.absolute_expires_at, remembered)


def revoke_token(conn: Any, token: str) -> None:
    conn.execute(
        "UPDATE customer_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
        (stamp(now()), digest(token)),
    )


def revoke_device(conn: Any, customer_id: int, device_id: int) -> None:
    conn.execute("UPDATE customers SET updated_at=updated_at WHERE id=?", (customer_id,))
    conn.execute(
        "UPDATE trusted_devices SET revoked_at=? WHERE id=? AND customer_id=?",
        (stamp(now()), device_id, customer_id),
    )
    conn.execute(
        "UPDATE customer_sessions SET revoked_at=? WHERE device_id=? AND customer_id=? AND revoked_at IS NULL",
        (stamp(now()), device_id, customer_id),
    )
    audit(conn, customer_id, "revoke_device")


def revoke_all(conn: Any, customer_id: int, *, except_device: int | None = None) -> None:
    conn.execute("UPDATE customers SET updated_at=updated_at WHERE id=?", (customer_id,))
    for row in conn.execute(
        "SELECT id FROM trusted_devices WHERE customer_id=? AND revoked_at IS NULL", (customer_id,)
    ).fetchall():
        if row[0] != except_device:
            revoke_device(conn, customer_id, row[0])

    if except_device is None:
        conn.execute(
            "UPDATE customer_sessions SET revoked_at=? WHERE customer_id=? AND revoked_at IS NULL",
            (stamp(now()), customer_id),
        )
    else:
        conn.execute(
            "UPDATE customer_sessions SET revoked_at=? WHERE customer_id=? AND revoked_at IS NULL AND (device_id IS NULL OR device_id<>?)",
            (stamp(now()), customer_id, except_device),
        )


def cleanup(conn: Any) -> int:
    cutoff = stamp(now() - timedelta(days=config.load(conn)["retention_days"]))
    removed = conn.execute(
        "DELETE FROM customer_sessions WHERE id IN (SELECT id FROM customer_sessions WHERE absolute_expires_at<? OR idle_expires_at<? OR revoked_at<? LIMIT 500)",
        (cutoff, cutoff, cutoff),
    ).rowcount
    conn.execute(
        "DELETE FROM trusted_devices WHERE id IN (SELECT id FROM trusted_devices WHERE (expires_at<? OR revoked_at<?) AND NOT EXISTS(SELECT 1 FROM customer_sessions s WHERE s.device_id=trusted_devices.id) LIMIT 500)",
        (cutoff, cutoff),
    )
    return removed
