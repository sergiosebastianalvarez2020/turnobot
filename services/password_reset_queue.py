"""Durable, anonymous password-reset mail queue.

The HTTP path always writes the same encrypted shape, whether or not the
address exists. A separate worker resolves the account and sends the mail.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
from datetime import UTC, datetime, timedelta

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from database.database import get_backend, get_connection

logger = logging.getLogger("turnobot.password_reset_queue")
_KEY_ENV = "PASSWORD_RESET_ENCRYPTION_KEY"
_AAD = b"turnobot-password-reset-queue-v1"
_MAX_ATTEMPTS = 4
_LEASE_MINUTES = 2


def _now() -> datetime:
    return datetime.now(UTC)


def _stamp(value: datetime) -> str:
    if get_backend() == "sqlite":
        return value.strftime("%Y-%m-%d %H:%M:%S.%f")
    return value.isoformat(sep=" ", timespec="microseconds")


def _expired(value: str | datetime) -> bool:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value <= _now()


def _key(purpose: bytes) -> bytes:
    raw = os.environ.get(_KEY_ENV)
    if not raw or len(raw) < 32:
        raise RuntimeError("Clave de cola de recuperación no configurada")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_AAD + purpose).derive(
        raw.encode("utf-8")
    )


def _email_digest(email: str) -> str:
    return hmac.new(_key(b":index"), email.encode("utf-8"), hashlib.sha256).hexdigest()


def _encrypt(payload: dict[str, str]) -> str:
    nonce = os.urandom(12)
    ciphertext = AESGCM(_key(b":payload")).encrypt(
        nonce, json.dumps(payload, separators=(",", ":")).encode("utf-8"), _AAD
    )
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def _decrypt(value: str) -> dict[str, str]:
    try:
        data = base64.b64decode(value, validate=True)
        if len(data) < 29:
            raise ValueError("ciphertext length")
        plaintext = AESGCM(_key(b":payload")).decrypt(data[:12], data[12:], _AAD)
        payload = json.loads(plaintext)
        if not all(isinstance(payload.get(k), str) for k in ("email", "token", "prefix")):
            raise ValueError("payload shape")
        return payload
    except (ValueError, InvalidTag) as exc:
        raise RuntimeError("Payload de recuperación inválido") from exc


def enqueue_password_reset(email: str, prefix: str) -> None:
    """Persist an identical encrypted job for active, inactive and unknown mailboxes."""
    from services.platform import PASSWORD_RESET_LIFETIME_HOURS

    normalized = email.strip().lower()
    token = secrets.token_urlsafe(32)
    payload = _encrypt({"email": normalized, "token": token, "prefix": prefix})
    digest = _email_digest(normalized)
    now = _now()
    connection = get_connection()
    try:
        connection.execute(
            """INSERT INTO password_reset_queue
               (email_digest, payload_encrypted, status, expires_at, created_at, updated_at)
               VALUES (?, ?, 'queued', ?, ?, ?)""",
            (
                digest,
                payload,
                _stamp(now + timedelta(hours=PASSWORD_RESET_LIFETIME_HOURS)),
                _stamp(now),
                _stamp(now),
            ),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _begin(connection) -> None:
    if get_backend() == "sqlite":
        connection.execute("BEGIN IMMEDIATE")


def _discard(
    connection, task_id: int, status: str = "discarded", *, attempts: int | None = None
) -> None:
    sql = """UPDATE password_reset_queue
             SET status = ?, payload_encrypted = NULL, next_retry_at = NULL,
                 claimed_at = NULL, updated_at = ?
             WHERE id = ?"""
    params: list[object] = [status, _stamp(_now()), task_id]
    if attempts is not None:
        # Un finisher tardío no debe pisar la fila que otro worker ya reclamó.
        sql += " AND status = 'processing' AND attempts = ?"
        params.append(attempts)
    connection.execute(sql, params)


def recover_abandoned_password_resets() -> int:
    """Requeue interrupted deliveries; erase expired or exhausted payloads."""
    connection = get_connection()
    now = _now()
    try:
        _begin(connection)
        connection.execute(
            """UPDATE password_reset_queue SET status = 'discarded',
               payload_encrypted = NULL, next_retry_at = NULL, claimed_at = NULL,
               updated_at = ?
               WHERE status IN ('queued', 'processing') AND expires_at <= ?""",
            (_stamp(now), _stamp(now)),
        )
        connection.execute(
            """UPDATE password_reset_queue SET status = 'failed',
               payload_encrypted = NULL, next_retry_at = NULL, claimed_at = NULL,
               updated_at = ?
               WHERE status = 'processing' AND attempts >= ?
                 AND claimed_at <= ?""",
            (_stamp(now), _MAX_ATTEMPTS, _stamp(now - timedelta(minutes=_LEASE_MINUTES))),
        )
        cursor = connection.execute(
            """UPDATE password_reset_queue SET status = 'queued',
               next_retry_at = NULL, claimed_at = NULL, updated_at = ?
               WHERE status = 'processing' AND attempts < ?
                 AND claimed_at <= ?""",
            (_stamp(now), _MAX_ATTEMPTS, _stamp(now - timedelta(minutes=_LEASE_MINUTES))),
        )
        connection.commit()
        return cursor.rowcount
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _claim() -> dict | None:
    connection = get_connection()
    now = _stamp(_now())
    try:
        _begin(connection)
        connection.execute(
            """UPDATE password_reset_queue SET status = 'discarded',
               payload_encrypted = NULL, next_retry_at = NULL, updated_at = ?
               WHERE status = 'queued' AND expires_at <= ?""",
            (now, now),
        )
        sql = """SELECT * FROM password_reset_queue
                 WHERE status = 'queued' AND expires_at > ?
                   AND (next_retry_at IS NULL OR next_retry_at <= ?)
                 ORDER BY id LIMIT 1"""
        if get_backend() == "postgresql":
            sql += " FOR UPDATE SKIP LOCKED"
        row = connection.execute(sql, (now, now)).fetchone()
        if row is None:
            connection.commit()
            return None
        task = dict(row)
        cursor = connection.execute(
            """UPDATE password_reset_queue SET status = 'processing',
               attempts = attempts + 1, claimed_at = ?, updated_at = ?
               WHERE id = ? AND status = 'queued'""",
            (now, now, task["id"]),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            return None
        connection.commit()
        task["attempts"] += 1
        return task
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _issue_token(connection, task: dict, payload: dict[str, str]) -> bool:
    """Reuse the token already issued for this claim, or issue the first one.

    Runs inside the caller's transaction. Returns False when the request must be
    discarded: another worker owns it now, it expired, a later request prevails,
    the account is gone, or its token was already consumed.
    """
    sql = (
        "SELECT * FROM password_reset_queue WHERE id = ? AND status = 'processing' AND attempts = ?"
    )
    if get_backend() == "postgresql":
        sql += " FOR UPDATE"
    row = connection.execute(sql, (task["id"], task["attempts"])).fetchone()
    if row is None:
        return False
    now = _stamp(_now())
    if (
        _expired(row["expires_at"])
        or connection.execute(
            "SELECT 1 FROM password_reset_queue WHERE email_digest = ? AND id > ? LIMIT 1",
            (task["email_digest"], task["id"]),
        ).fetchone()
    ):
        return False
    if row["token_hash"]:
        return bool(
            connection.execute(
                """SELECT 1 FROM password_reset_tokens prt
                   JOIN users u ON u.id = prt.user_id
                   WHERE prt.token_hash = ? AND prt.used_at IS NULL
                     AND prt.expires_at > ? AND u.active = TRUE""",
                (row["token_hash"], now),
            ).fetchone()
        )
    user_sql = "SELECT id, active FROM users WHERE email = ?"
    if get_backend() == "postgresql":
        user_sql += " FOR UPDATE"
    user = connection.execute(user_sql, (payload["email"],)).fetchone()
    if user is None or not user["active"]:
        return False
    # A delayed request may never invalidate a token issued for a later one.
    if connection.execute(
        """SELECT 1 FROM password_reset_tokens
           WHERE user_id = ? AND created_at >= ? LIMIT 1""",
        (user["id"], row["created_at"]),
    ).fetchone():
        return False
    token_hash = hashlib.sha256(payload["token"].encode("utf-8")).hexdigest()
    connection.execute(
        """UPDATE password_reset_tokens SET used_at = ?
           WHERE user_id = ? AND used_at IS NULL""",
        (now, user["id"]),
    )
    connection.execute(
        """INSERT INTO password_reset_tokens
           (user_id, token_hash, expires_at, used_at, created_at)
           VALUES (?, ?, ?, NULL, ?)""",
        (user["id"], token_hash, row["expires_at"], row["created_at"]),
    )
    connection.execute(
        "UPDATE password_reset_queue SET token_hash = ?, user_id = ?, updated_at = ? WHERE id = ?",
        (token_hash, user["id"], now, task["id"]),
    )
    return True


def _prepare(task: dict) -> tuple[str, str] | None:
    """Issue and persist a token in one transaction, or reuse an issued token."""
    connection = get_connection()
    try:
        payload = _decrypt(task["payload_encrypted"])
        _begin(connection)
        if not _issue_token(connection, task, payload):
            _discard(connection, task["id"], attempts=task["attempts"])
            connection.commit()
            return None
        connection.commit()
        return payload["email"], payload["prefix"] + payload["token"]
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _finish(task: dict, success: bool) -> None:
    connection = get_connection()
    attempts = task["attempts"]
    try:
        _begin(connection)
        if success:
            _discard(connection, task["id"], "sent", attempts=attempts)
        elif attempts >= _MAX_ATTEMPTS or _expired(task["expires_at"]):
            _discard(connection, task["id"], "failed", attempts=attempts)
        else:
            retry = _stamp(_now() + timedelta(seconds=min(60 * 2 ** (attempts - 1), 600)))
            connection.execute(
                """UPDATE password_reset_queue SET status = 'queued',
                   next_retry_at = ?, claimed_at = NULL, updated_at = ?
                   WHERE id = ? AND status = 'processing' AND attempts = ?""",
                (retry, _stamp(_now()), task["id"], attempts),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def process_one_password_reset() -> bool:
    """Process one durable request without exposing account state or SMTP details."""
    from services.notifications import send_password_reset_email

    task = _claim()
    if task is None:
        return False
    try:
        prepared = _prepare(task)
        if prepared is None:
            return True
        sent, _ = send_password_reset_email(*prepared)
        _finish(task, sent)
    except Exception:
        logger.error("No se pudo procesar una solicitud de recuperación")
        _finish(task, False)
    return True
