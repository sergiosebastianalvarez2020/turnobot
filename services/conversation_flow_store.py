"""Database-only scheduling memory; never a source of model context."""

from dataclasses import dataclass

from database.database import get_connection


@dataclass
class FlowState:
    business_id: int
    session_id: int
    intent: str
    pending: str = "service"
    service_id: int | None = None
    resource_id: int | None = None
    local_date: str | None = None
    local_time: str | None = None
    revision: int = 0
    expires_at: int = 0


def load_state(business_id: int, visitor_token: str | None) -> FlowState | None:
    if not visitor_token:
        return None
    connection = get_connection()
    try:
        row = connection.execute(
            """SELECT f.* FROM conversation_flow_state f
               JOIN conversation_sessions s ON s.business_id = f.business_id AND s.id = f.session_id
               WHERE f.business_id = ? AND s.public_token = ?""",
            (business_id, visitor_token),
        ).fetchone()
        return FlowState(**dict(row)) if row else None
    finally:
        connection.close()


def save_state(state: FlowState) -> bool:
    """Compare-and-swap prevents concurrent requests from overwriting newer choices."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """INSERT INTO conversation_flow_state
               (business_id, session_id, intent, pending, service_id, resource_id,
                local_date, local_time, revision, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (business_id, session_id) DO UPDATE SET
                   intent = excluded.intent, pending = excluded.pending,
                   service_id = excluded.service_id, resource_id = excluded.resource_id,
                   local_date = excluded.local_date, local_time = excluded.local_time,
                   revision = excluded.revision, expires_at = excluded.expires_at
               WHERE conversation_flow_state.revision = ? RETURNING revision""",
            (
                state.business_id,
                state.session_id,
                state.intent,
                state.pending,
                state.service_id,
                state.resource_id,
                state.local_date,
                state.local_time,
                state.revision + 1,
                state.expires_at,
                state.revision,
            ),
        )
        cursor.fetchall()
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()
