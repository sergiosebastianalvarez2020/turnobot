"""Read the verified Google busy snapshot in the booking transaction."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import time
from zoneinfo import ZoneInfo

from database.pg_pool import PgConnectionProxy


def _local_epochs(value: datetime) -> set[int]:
    zone = value.tzinfo
    wall = value.replace(tzinfo=None)
    candidates = (value.replace(fold=0), value.replace(fold=1))
    return {
        int(candidate.timestamp())
        for candidate in candidates
        if candidate.astimezone(UTC).astimezone(zone).replace(tzinfo=None) == wall
    }


@dataclass(frozen=True)
class CalendarAvailability:
    start_of_day: datetime
    window_start: int
    window_end: int
    intervals: tuple[tuple[int, int], ...]

    def permits(self, start_minute: int, end_minute: int) -> bool:
        starts = _local_epochs(self.start_of_day + timedelta(minutes=start_minute))
        ends = _local_epochs(self.start_of_day + timedelta(minutes=end_minute))
        if not starts or not ends:
            return False
        start, end = min(starts), max(ends)
        if not self.window_start <= start < end <= self.window_end:
            return False
        return not any(start < upper and end > lower for lower, upper in self.intervals)


def calendar_availability(connection, business_id, resource_id, day, timezone, *, lock=False):
    """None means basic mode or a resource outside this calendar's scope."""
    midnight = datetime.fromisoformat(str(day)).replace(tzinfo=ZoneInfo(timezone))
    lower = int(midnight.timestamp())
    upper = int((midnight + timedelta(days=1)).replace(fold=1).timestamp())
    sql = """
        SELECT h.fresh_until, h.window_start, h.window_end, h.cached_generation,
               c.generation, c.sync_enabled, b.starts_at, b.ends_at,
               p.id AS professional_id, t.local_to_domicilio,
               t.domicilio_to_local, t.domicilio_to_domicilio
        FROM google_calendar_hybrid h
        LEFT JOIN google_calendar_connections c ON c.business_id = h.business_id
        LEFT JOIN domicilio_professionals p ON p.business_id = h.business_id
            AND p.resource_id = h.resource_id AND p.active = TRUE
        LEFT JOIN domicilio_travel_settings t ON t.business_id = h.business_id
        LEFT JOIN google_calendar_busy b ON b.business_id = h.business_id
            AND b.starts_at < ? AND b.ends_at > ?
        WHERE h.business_id = ? AND (CAST(? AS BIGINT) IS NULL OR h.resource_id = ?)
    """
    if lock and isinstance(connection, PgConnectionProxy):
        # Acquire locks before the snapshot statement. A locking join could
        # otherwise combine a freshly updated policy with intervals read
        # before it obtained the lock under PostgreSQL READ COMMITTED.
        connection.execute("SELECT id FROM businesses WHERE id = ? FOR SHARE", (business_id,))
        connection.execute(
            "SELECT business_id FROM google_calendar_hybrid WHERE business_id = ? FOR SHARE",
            (business_id,),
        )
    rows = connection.execute(sql, (upper, lower, business_id, resource_id, resource_id)).fetchall()
    if not rows:
        return None
    header = rows[0]
    if (
        not header["sync_enabled"]
        or header["cached_generation"] != header["generation"]
        or header["fresh_until"] <= int(time())
    ):
        return CalendarAvailability(midnight, 0, 0, ())
    travel_margin = 0
    if header["professional_id"] is not None:
        travel_margin = (
            max(
                int(header[field] or 0)
                for field in ("local_to_domicilio", "domicilio_to_local", "domicilio_to_domicilio")
            )
            * 60
        )
    intervals = tuple(
        (row["starts_at"] - travel_margin, row["ends_at"] + travel_margin)
        for row in rows
        if row["starts_at"] is not None
    )
    return CalendarAvailability(midnight, header["window_start"], header["window_end"], intervals)
