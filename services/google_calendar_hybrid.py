"""Refresh a bounded, privacy-preserving snapshot of a connected Google Calendar."""

from datetime import UTC, datetime
from time import time
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database.database import get_connection
from services.google_calendar import GOOGLE_CALENDAR_API
from services.google_calendar_outbox import _access_token, _request, calendar_event_id
from services.whatsapp.crypto import WhatsAppEncryptionError

HORIZON_DAYS = 90
REFRESH_SECONDS = 300
FRESH_SECONDS = 900
MAX_PAGES = 8
_FIELDS = (
    "timeZone,nextPageToken,items(id,status,transparency,start,end,extendedProperties/private)"
)


class CalendarReadError(Exception):
    """Use only controlled, non-sensitive error codes."""


def _boundary(data, timezone):
    value = data.get("dateTime") or data["date"]
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(data.get("timeZone") or timezone))
    return int(parsed.timestamp())


def _merge(intervals):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _own_ids(db, row, events):
    event_ids = [event["id"] for event in events if event.get("id")]
    if not event_ids:
        return set()
    parameters = ", ".join("?" for _ in event_ids)
    jobs = db.execute(
        f"""SELECT event_id FROM google_calendar_outbox
           WHERE business_id = ? AND calendar_id = ? AND event_id IN ({parameters})""",
        (row["business_id"], row["google_calendar_id"], *event_ids),
    ).fetchall()
    db.commit()
    return {job["event_id"] for job in jobs}


def _is_own(event, known_ids, business_id):
    if event.get("id") in known_ids:
        return True
    marker = (event.get("extendedProperties") or {}).get("private", {}).get("turnobotAppointment")
    if (
        not isinstance(marker, str)
        or not marker.isascii()
        or not marker.isdecimal()
        or len(marker) > 20
    ):
        return False
    expected_id = calendar_event_id(business_id, int(marker))
    return event.get("id") == expected_id


def _busy_intervals(events, known_ids, business_id, timezone, lower, upper):
    intervals = []
    for event in events:
        if event.get("status") == "cancelled" or event.get("transparency") == "transparent":
            continue
        if _is_own(event, known_ids, business_id):
            continue
        start = max(lower, _boundary(event["start"], timezone))
        end = min(upper, _boundary(event["end"], timezone))
        if start < end:
            intervals.append((start, end))
    return intervals


def _error_code(status):
    if status in (401, 403):
        return "reconnect_required"
    if status == 429:
        return "quota"
    return "provider_unavailable"


def _snapshot(db, row, token, lower, upper):
    calendar = quote(row["google_calendar_id"], safe="")
    url = f"{GOOGLE_CALENDAR_API}/calendars/{calendar}/events"
    params = {
        "singleEvents": "true",
        "showDeleted": "false",
        "maxResults": 250,
        "timeMin": datetime.fromtimestamp(lower, UTC).isoformat(),
        "timeMax": datetime.fromtimestamp(upper, UTC).isoformat(),
        "fields": _FIELDS,
    }
    intervals = []
    for _ in range(MAX_PAGES):
        status, payload = _request(f"{url}?{urlencode(params)}", "GET", token=token)
        if status != 200:
            raise CalendarReadError(_error_code(status))
        timezone = payload.get("timeZone")
        if not timezone:
            raise CalendarReadError("incomplete_snapshot")
        events = payload.get("items", [])
        if len(events) > 250:
            raise CalendarReadError("calendar_too_large")
        known_ids = _own_ids(db, row, events)
        intervals.extend(
            _busy_intervals(events, known_ids, row["business_id"], timezone, lower, upper)
        )
        if not payload.get("nextPageToken"):
            return _merge(intervals)
        params["pageToken"] = payload["nextPageToken"]
    raise CalendarReadError("calendar_too_large")


def _fetch_snapshot(db, row, lower, upper):
    token, error = _access_token(db, row)
    if error or not token:
        raise CalendarReadError(error or "reconnect_required")
    try:
        return _snapshot(db, row, token, lower, upper)
    except CalendarReadError as exc:
        if str(exc) != "reconnect_required":
            raise
    current = db.execute(
        """SELECT * FROM google_calendar_connections
           WHERE business_id = ? AND generation = ? AND sync_enabled = 1""",
        (row["business_id"], row["generation"]),
    ).fetchone()
    db.commit()
    if not current:
        raise CalendarReadError("connection_changed")
    token, error = _access_token(db, current, force=True)
    if error or not token:
        raise CalendarReadError(error or "reconnect_required")
    return _snapshot(db, row, token, lower, upper)


def _publish(db, row, lower, upper, intervals, now):
    updated = db.execute(
        """UPDATE google_calendar_hybrid
           SET cached_generation = ?, window_start = ?, window_end = ?, fresh_until = ?,
               last_success = ?, due_at = ?, attempts = 0, sync_error = NULL
           WHERE business_id = ? AND revision = ? AND EXISTS (
               SELECT 1 FROM google_calendar_connections c
               WHERE c.business_id = ? AND c.generation = ? AND c.sync_enabled = 1
           )""",
        (
            row["generation"],
            lower,
            upper,
            now + FRESH_SECONDS,
            now,
            now + REFRESH_SECONDS,
            row["business_id"],
            row["revision"],
            row["business_id"],
            row["generation"],
        ),
    ).rowcount
    if updated:
        db.execute("DELETE FROM google_calendar_busy WHERE business_id = ?", (row["business_id"],))
        if intervals:
            db.cursor().executemany(
                "INSERT INTO google_calendar_busy (business_id, starts_at, ends_at) VALUES (?, ?, ?)",
                [(row["business_id"], lower, upper) for lower, upper in intervals],
            )
    db.commit()


def _retry(db, row, error, now):
    attempts = min(row["attempts"] + 1, 8)
    delay = min(7200, (300 if error == "quota" else 60) * 2**attempts)
    invalidates = error == "reconnect_required"
    db.execute(
        """UPDATE google_calendar_hybrid SET attempts = ?, due_at = ?, sync_error = ?,
               fresh_until = CASE WHEN ? = 1 THEN 0 ELSE fresh_until END
           WHERE business_id = ? AND revision = ?""",
        (attempts, now + delay, error, int(invalidates), row["business_id"], row["revision"]),
    )
    db.commit()


def process_hybrid_calendar():
    """Run once inside the Calendar worker's existing singleton lock."""
    db = get_connection()
    try:
        row = db.execute(
            """SELECT c.*, h.revision, h.attempts FROM google_calendar_hybrid h
               JOIN google_calendar_connections c ON c.business_id = h.business_id
               JOIN resources r ON r.id = h.resource_id AND r.business_id = h.business_id
               WHERE h.due_at <= ? AND c.sync_enabled = 1 AND c.generation <> '' AND r.active
                 AND c.generation = h.connection_generation
               ORDER BY h.due_at, h.business_id LIMIT 1""",
            (int(time()),),
        ).fetchone()
        db.commit()
        if not row:
            return False
        now = int(time())
        lower = now - 172800
        upper = now + HORIZON_DAYS * 86400
        try:
            intervals = _fetch_snapshot(db, row, lower, upper)
        except CalendarReadError as exc:
            _retry(db, row, str(exc), int(time()))
        except (
            ValueError,
            TypeError,
            AttributeError,
            KeyError,
            ZoneInfoNotFoundError,
            WhatsAppEncryptionError,
        ):
            _retry(db, row, "invalid_snapshot", int(time()))
        else:
            _publish(db, row, lower, upper, intervals, int(time()))
        return True
    finally:
        db.close()
