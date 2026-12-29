"""Read models for the platform business directory and its scoped detail."""

from __future__ import annotations

from contextlib import closing
from typing import Any

from database.database import get_connection

PAGE_SIZE = 20
CHECKS = (
    ("commercial", "Datos comerciales"),
    ("services", "Servicio activo"),
    ("hours", "Horario de atención"),
)
STATUS = {"active": "Activo", "inactive": "Inactivo", "pending": "Pendiente de aprobación"}
FILTERS = {
    **STATUS,
    "incomplete": "Configuración incompleta",
    "invited": "Con invitaciones pendientes",
}
ORDERS = {
    "name": "LOWER(name), id",
    "recent": "created_at DESC, id DESC",
    "progress": "completed, LOWER(name), id",
}

_DIRECTORY = """
WITH facts AS (
    SELECT b.id, b.name, b.slug, b.created_at, o.current_step, o.mode,
           CASE WHEN b.pending THEN 'pending' WHEN b.active THEN 'active' ELSE 'inactive' END AS status,
           CASE WHEN o.creation_key IS NOT NULL AND NOT o.commercial_reviewed THEN 0
                WHEN TRIM(COALESCE(s.business_name, '')) <> ''
                 AND TRIM(COALESCE(s.business_type, '')) <> ''
                 AND TRIM(COALESCE(s.timezone, '')) <> '' THEN 1 ELSE 0 END AS commercial,
           CASE WHEN EXISTS (SELECT 1 FROM services v WHERE v.business_id=b.id AND v.active)
                THEN 1 ELSE 0 END AS services,
           CASE WHEN o.creation_key IS NOT NULL AND NOT o.hours_reviewed THEN 0
                WHEN EXISTS (
                SELECT 1 FROM weekly_schedules w WHERE w.business_id=b.id AND w.is_open
                  AND (w.morning_start < w.morning_end OR w.afternoon_start < w.afternoon_end)
                ) THEN 1 ELSE 0 END AS hours,
           (SELECT COUNT(*) FROM invitations i WHERE i.business_id=b.id
            AND i.used_at IS NULL AND i.revoked_at IS NULL
            AND i.expires_at > CURRENT_TIMESTAMP) AS invitations
    FROM businesses b LEFT JOIN business_settings s ON s.business_id=b.id
    LEFT JOIN business_onboarding o ON o.business_id=b.id
), directory AS (
    SELECT facts.*, commercial + services + hours AS completed FROM facts
)
"""


def directory(query: str, state: str, sort: str, page: int) -> dict[str, Any]:
    state = state if state in FILTERS else ""
    sort = sort if sort in ORDERS else "name"
    query = query.strip()[:120]
    literal = query.lower().replace("!", "!!").replace("%", "!%").replace("_", "!_")
    search = f"%{literal}%"
    where = "WHERE (LOWER(name) LIKE ? ESCAPE '!' OR LOWER(slug) LIKE ? ESCAPE '!')"
    params: list[Any] = [search, search]
    if state in STATUS:
        where += " AND status = ?"
        params.append(state)
    elif state == "incomplete":
        where += " AND completed < 3"
    elif state == "invited":
        where += " AND invitations > 0"

    with closing(get_connection()) as conn:
        indicators = dict(
            conn.execute(
                _DIRECTORY
                + """
            SELECT COUNT(CASE WHEN status='active' THEN 1 END) AS active,
                   COUNT(CASE WHEN status='inactive' THEN 1 END) AS inactive,
                   COUNT(CASE WHEN status='pending' THEN 1 END) AS pending,
                   COUNT(CASE WHEN completed < 3 THEN 1 END) AS incomplete,
                   COALESCE(SUM(invitations), 0) AS invited
            FROM directory
        """
            ).fetchone()
        )
        count = conn.execute(
            _DIRECTORY + f"SELECT COUNT(*) FROM directory {where}", params
        ).fetchone()[0]
        pages = max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(page, 1), pages)
        rows = conn.execute(
            _DIRECTORY
            + f"SELECT * FROM directory {where} ORDER BY {ORDERS[sort]} LIMIT ? OFFSET ?",
            (*params, PAGE_SIZE, (page - 1) * PAGE_SIZE),
        ).fetchall()
    return {
        "businesses": [dict(row) for row in rows],
        "indicators": indicators,
        "filters": FILTERS,
        "statuses": STATUS,
        "query": query,
        "state": state,
        "sort": sort,
        "page": page,
        "pages": pages,
        "count": count,
        "total_steps": len(CHECKS),
    }


def detail(business_id: int) -> dict[str, Any]:
    with closing(get_connection()) as conn:
        facts = dict(
            conn.execute(
                _DIRECTORY + "SELECT * FROM directory WHERE id=?", (business_id,)
            ).fetchone()
        )
        activity = dict(
            conn.execute(
                """
            SELECT COUNT(*) AS appointments, MAX(created_at) AS latest
            FROM appointments WHERE business_id=?
        """,
                (business_id,),
            ).fetchone()
        )
        audit = conn.execute(
            """
            SELECT action, created_at,
                   CASE WHEN action IN ('visual_identity_updated', 'visual_identity_preset',
                                        'visual_identity_locks_updated') THEN detail END AS visual_detail
            FROM audit_log
            WHERE business_id=? ORDER BY id DESC LIMIT 20
        """,
            (business_id,),
        ).fetchall()
        invitations = conn.execute(
            """
            SELECT email, role_name, expires_at, CASE
                WHEN used_at IS NOT NULL THEN 'Usada'
                WHEN revoked_at IS NOT NULL THEN 'Revocada'
                WHEN expires_at <= CURRENT_TIMESTAMP THEN 'Vencida'
                ELSE 'Pendiente' END AS state
            FROM invitations WHERE business_id=? ORDER BY id DESC LIMIT 30
        """,
            (business_id,),
        ).fetchall()
    return {
        "setup": facts,
        "checks": [(label, bool(facts[key])) for key, label in CHECKS],
        "total_steps": len(CHECKS),
        "activity": activity,
        "business_audit": [dict(row) for row in audit],
        "invitations": [dict(row) for row in invitations],
    }
