"""Settings and conflict summary for the merchant's hybrid Calendar policy."""

from bisect import bisect_right
from datetime import UTC, datetime
from time import time
from zoneinfo import ZoneInfo

from database.database import get_connection
from database.pg_pool import PgConnectionProxy
from services.appointments import get_business_timezone

MANUAL_INTERVAL = 300


def configure_calendar_mode(business_id, mode, resource_id):
    db = get_connection()
    try:
        db.execute("BEGIN IMMEDIATE")
        if isinstance(db, PgConnectionProxy):
            db.execute("SELECT id FROM businesses WHERE id = ? FOR NO KEY UPDATE", (business_id,))
        if mode == "basic":
            db.execute("DELETE FROM google_calendar_hybrid WHERE business_id = ?", (business_id,))
            db.execute("DELETE FROM google_calendar_busy WHERE business_id = ?", (business_id,))
            db.commit()
            return True
        cursor = db.execute(
            """INSERT INTO google_calendar_hybrid (business_id, resource_id, connection_generation)
               SELECT r.business_id, r.id, c.generation FROM resources r
               JOIN google_calendar_connections c ON c.business_id = r.business_id
               WHERE r.business_id = ? AND r.id = ? AND r.active AND c.generation <> ''
               ON CONFLICT (business_id) DO UPDATE SET resource_id = excluded.resource_id,
                   connection_generation = excluded.connection_generation,
                   revision = google_calendar_hybrid.revision + 1, due_at = 0,
                   cached_generation = NULL, fresh_until = 0, last_success = NULL,
                   sync_error = NULL, attempts = 0
               WHERE google_calendar_hybrid.resource_id <> excluded.resource_id
                  OR google_calendar_hybrid.connection_generation <> excluded.connection_generation
               RETURNING business_id""",
            (business_id, resource_id),
        )
        cursor.fetchall()
        changed = cursor.rowcount > 0
        if changed:
            db.execute("DELETE FROM google_calendar_busy WHERE business_id = ?", (business_id,))
        current = db.execute(
            """SELECT 1 FROM google_calendar_hybrid h
               JOIN resources r ON r.id = h.resource_id AND r.business_id = h.business_id
               JOIN google_calendar_connections c ON c.business_id = h.business_id
               WHERE h.business_id = ? AND h.resource_id = ? AND r.active AND c.generation <> ''""",
            (business_id, resource_id),
        ).fetchone()
        db.commit()
        return bool(current)
    finally:
        db.close()


def schedule_calendar_refresh(business_id):
    now = int(time())
    db = get_connection()
    try:
        updated = db.execute(
            """UPDATE google_calendar_hybrid SET due_at = ?, manual_after = ?
               WHERE business_id = ? AND manual_after <= ?
                 AND (sync_error IS NULL OR due_at <= ?) AND EXISTS (
                    SELECT 1 FROM google_calendar_connections c
                    WHERE c.business_id = ? AND c.generation = google_calendar_hybrid.connection_generation
                      AND c.sync_enabled = 1
                 )""",
            (now, now + MANUAL_INTERVAL, business_id, now, now, business_id),
        ).rowcount
        db.commit()
        return bool(updated)
    finally:
        db.close()


def _count_conflicts(db, row, now, timezone):
    intervals = db.execute(
        """SELECT starts_at, ends_at FROM google_calendar_busy
           WHERE business_id = ? AND ends_at > ? ORDER BY starts_at""",
        (row["business_id"], now),
    ).fetchall()
    if not intervals:
        return 0
    ends = [interval["ends_at"] for interval in intervals]
    start_day = datetime.fromtimestamp(now, timezone).date().isoformat()
    end_day = datetime.fromtimestamp(row["window_end"], timezone).date().isoformat()
    appointments = db.execute(
        """SELECT appointment_date, appointment_time, appointment_end FROM appointments
           WHERE business_id = ? AND status = 'confirmed'
             AND (resource_id IS NULL OR resource_id = ?)
             AND appointment_date BETWEEN ? AND ?""",
        (row["business_id"], row["resource_id"], start_day, end_day),
    ).fetchall()
    count = 0
    for appointment in appointments:
        day = appointment["appointment_date"]
        start = datetime.fromisoformat(f"{day}T{appointment['appointment_time']}").replace(
            tzinfo=timezone
        )
        end = datetime.fromisoformat(f"{day}T{appointment['appointment_end']}").replace(
            tzinfo=timezone
        )
        position = bisect_right(ends, max(now, int(start.timestamp())))
        if position < len(ends) and intervals[position]["starts_at"] < int(end.timestamp()):
            count += 1
    return count


def calendar_mode_status(business_id):
    db = get_connection()
    try:
        row = db.execute(
            """SELECT h.*, r.name AS resource_name, r.active, c.sync_enabled, c.generation
               FROM google_calendar_hybrid h
               JOIN resources r ON r.id = h.resource_id AND r.business_id = h.business_id
               LEFT JOIN google_calendar_connections c ON c.business_id = h.business_id
               WHERE h.business_id = ?""",
            (business_id,),
        ).fetchone()
        if not row:
            return None
        now = int(time())
        timezone = ZoneInfo(get_business_timezone(business_id, db))
        fresh = bool(
            row["active"]
            and row["sync_enabled"]
            and row["cached_generation"] == row["generation"]
            and row["fresh_until"] > now
        )
        return {
            "resource_id": row["resource_id"],
            "resource_name": row["resource_name"],
            "resource_active": bool(row["active"]),
            "needs_mapping": bool(
                row["generation"] and row["connection_generation"] != row["generation"]
            ),
            "fresh": fresh,
            "error": row["sync_error"],
            "last_success": datetime.fromtimestamp(row["last_success"], UTC)
            .astimezone(timezone)
            .strftime("%d/%m/%Y %H:%M %Z")
            if row["last_success"]
            else None,
            "conflicts": _count_conflicts(db, row, now, timezone) if fresh else None,
        }
    finally:
        db.close()
