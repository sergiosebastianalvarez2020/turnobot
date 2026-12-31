"""Reconcile appointment changes against the connection that queued them."""

import json
import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from time import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from database.database import get_connection
from services.google_calendar import GOOGLE_CALENDAR_API, GOOGLE_TOKEN_URL
from services.whatsapp.crypto import WhatsAppEncryptionError, decrypt_secret, encrypt_secret

_GOOGLE_QUOTA_REASONS = {
    "rateLimitExceeded",
    "userRateLimitExceeded",
    "quotaExceeded",
    "dailyLimitExceeded",
}


def _request(url, method, *, token=None, body=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if isinstance(body, dict):
        body = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    elif body:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=10) as result:
            return result.status, json.loads(result.read() or b"{}")
    except HTTPError as exc:
        return _google_http_error(url, exc)
    except (URLError, TimeoutError, ValueError):
        return 503, {}


def _google_http_error(url, exc):
    with exc:
        if exc.code == 403 and url.startswith(GOOGLE_CALENDAR_API):
            try:
                errors = json.loads(exc.read()).get("error", {}).get("errors", ())
                if any(item.get("reason") in _GOOGLE_QUOTA_REASONS for item in errors):
                    return 429, {}
            except (ValueError, AttributeError, TypeError):
                pass
        if exc.code == 400 and url == GOOGLE_TOKEN_URL:
            try:
                return exc.code, {"error": json.loads(exc.read()).get("error")}
            except (ValueError, AttributeError):
                pass
    return exc.code, {}


def _access_token(db, row, *, force=False):
    encrypted = row["access_token_encrypted"]
    expires = row["token_expires_at"]
    if isinstance(expires, str):
        expires = datetime.fromisoformat(expires)
    if not force and encrypted and expires and expires > datetime.now(UTC) + timedelta(seconds=60):
        return decrypt_secret(encrypted), None
    if not row["refresh_token_encrypted"]:
        return None, "reconnect_required"
    status, payload = _request(
        GOOGLE_TOKEN_URL,
        "POST",
        body=urlencode(
            {
                "client_id": os.getenv("GOOGLE_CLIENT_ID", ""),
                "client_secret": os.getenv("GOOGLE_CLIENT_SECRET", ""),
                "grant_type": "refresh_token",
                "refresh_token": decrypt_secret(row["refresh_token_encrypted"]),
            }
        ).encode(),
    )
    if status == 400 and payload.get("error") == "invalid_grant":
        return None, "reconnect_required"
    if status != 200 or not payload.get("access_token"):
        return None, "provider_unavailable"
    token = payload["access_token"]
    refresh = payload.get("refresh_token")
    expires = datetime.now(UTC) + timedelta(seconds=int(payload.get("expires_in", 3600)))
    updated = db.execute(
        """UPDATE google_calendar_connections
        SET access_token_encrypted = ?, refresh_token_encrypted = ?, token_expires_at = ?
        WHERE business_id = ? AND generation = ? AND access_token_encrypted = ?""",
        (
            encrypt_secret(token),
            encrypt_secret(refresh) if refresh else row["refresh_token_encrypted"],
            expires.isoformat(),
            row["business_id"],
            row["generation"],
            encrypted,
        ),
    ).rowcount
    db.commit()
    if not updated:
        return None, "connection_changed"
    return token, None


def calendar_event_id(business_id, appointment_id):
    return sha256(f"turnobot:{business_id}:{appointment_id}".encode()).hexdigest()


def _event(row, token, calendar, event_id):
    base = f"{GOOGLE_CALENDAR_API}/calendars/{quote(calendar, safe='')}/events"
    item = f"{base}/{event_id}"
    if row["appointment_status"] != "confirmed":
        status, _ = _request(item, "DELETE", token=token)
        return 204 if status in (404, 410) else status
    date = str(row["appointment_date"])
    start = datetime.fromisoformat(f"{date}T{row['appointment_time']}")
    end = start + timedelta(minutes=int(row["duration"]))
    timezone = row["timezone"] or "America/Argentina/Buenos_Aires"
    summary = f"Turno: {row['service']}"
    if row["professional"]:
        summary += f" · {row['professional']}"
    body = {
        "summary": summary,
        "extendedProperties": {"private": {"turnobotAppointment": str(row["appointment_id"])}},
        "start": {"dateTime": start.isoformat(), "timeZone": timezone},
        "end": {"dateTime": end.isoformat(), "timeZone": timezone},
    }
    status, _ = _request(item, "PATCH", token=token, body=body)
    if status in (404, 410):
        status, _ = _request(base, "POST", token=token, body={"id": event_id, **body})
        if status == 409:
            status, _ = _request(item, "PATCH", token=token, body=body)
    return status


def _reconcile(db, row):
    if not row["connection_calendar_id"] or not row["sync_enabled"]:
        return None, None, None
    calendar = row["connection_calendar_id"]
    event_id = calendar_event_id(row["business_id"], row["appointment_id"])
    token, error = _access_token(db, row)
    if error or not token:
        return error, calendar, event_id
    status = _event(row, token, calendar, event_id)
    if status == 401:
        identity = db.execute(
            """SELECT business_id, generation, access_token_encrypted,
                      refresh_token_encrypted, token_expires_at, sync_enabled
               FROM google_calendar_connections
               WHERE business_id = ? AND generation = ?""",
            (row["business_id"], row["generation"]),
        ).fetchone()
        db.commit()
        if not identity:
            return None, None, None
        if not identity["sync_enabled"]:
            return "paused", None, None
        token, error = _access_token(db, identity, force=True)
        if error or not token:
            return error, calendar, event_id
        status = _event(row, token, calendar, event_id)
    if 200 <= status < 300:
        return None, calendar, event_id
    return (
        ("reconnect_required" if status in (401, 403) else "provider_unavailable"),
        calendar,
        event_id,
    )


def process_calendar_outbox():
    """The queue worker holds its existing singleton lock across dispatch."""
    from services.demo_mode import outbound_allowed

    if not outbound_allowed():
        return False
    db = get_connection()
    try:
        row = db.execute(
            """SELECT o.*, c.google_calendar_id AS connection_calendar_id, c.sync_enabled,
                      c.access_token_encrypted, c.refresh_token_encrypted, c.token_expires_at,
                      a.status AS appointment_status, a.appointment_date, a.appointment_time,
                      a.duration, a.service, r.name AS professional, b.timezone
               FROM google_calendar_outbox o
               LEFT JOIN google_calendar_connections c
                    ON c.business_id = o.business_id AND c.generation = o.generation
               LEFT JOIN appointments a ON a.id = o.appointment_id AND a.business_id = o.business_id
               LEFT JOIN resources r ON r.id = a.resource_id AND r.business_id = o.business_id
               LEFT JOIN business_settings b ON b.business_id = o.business_id
               WHERE o.status = 'queued' AND o.due_at <= ?
                 AND (c.business_id IS NULL OR c.sync_enabled = 1)
               ORDER BY o.due_at, o.business_id, o.appointment_id LIMIT 1""",
            (int(time()),),
        ).fetchone()
        db.commit()
        if not row:
            return False
        try:
            error, calendar, event_id = _reconcile(db, row)
        except (ValueError, TypeError, KeyError, WhatsAppEncryptionError):
            error, calendar, event_id = "invalid_event", None, None
        if error == "paused":
            return True
        attempts = row["attempts"] + 1
        status = "sent"
        if error:
            status = (
                "failed"
                if attempts >= 6 or error in ("reconnect_required", "invalid_event")
                else "queued"
            )
        db.execute(
            """UPDATE google_calendar_outbox SET status = ?, attempts = ?, due_at = ?,
                      calendar_id = COALESCE(?, calendar_id), event_id = COALESCE(?, event_id)
               WHERE business_id = ? AND appointment_id = ? AND generation = ? AND revision = ?""",
            (
                status,
                attempts,
                int(time()) + min(3600, 15 * 2**attempts),
                calendar,
                event_id,
                row["business_id"],
                row["appointment_id"],
                row["generation"],
                row["revision"],
            ),
        )
        if calendar:
            db.execute(
                """UPDATE google_calendar_connections
                   SET sync_error = ?, last_sync_at = COALESCE(?, last_sync_at)
                   WHERE business_id = ? AND generation = ?""",
                (
                    error,
                    None if error else datetime.now(UTC).isoformat(),
                    row["business_id"],
                    row["generation"],
                ),
            )
        db.commit()
        return True
    finally:
        db.close()
