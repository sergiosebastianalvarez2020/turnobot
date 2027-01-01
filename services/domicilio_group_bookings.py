"""Home group booking configuration, server quotes and participant details."""

from __future__ import annotations

from datetime import datetime, timedelta

from database.database import acquire_business_write_lock, get_connection
from services import domicilio, domicilio_booking


def settings(conn, business_id: int) -> dict:
    row = conn.execute(
        "SELECT enabled,max_participants FROM domicilio_group_settings WHERE business_id=?",
        (business_id,),
    ).fetchone()
    return dict(row) if row else {"enabled": 0, "max_participants": 5}


def configure(business_id: int, actor_id: int, enabled: bool, max_participants: int) -> None:
    if (
        type(enabled) is not bool
        or type(max_participants) is not int
        or not 2 <= max_participants <= 10
    ):
        raise ValueError("Configuración grupal inválida")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        if enabled and not domicilio.feature_active(conn, business_id):
            raise ValueError("Se requiere Domicilio autorizado y activo")
        conn.execute(
            "INSERT INTO domicilio_group_settings(business_id,enabled,max_participants,updated_by) "
            "VALUES(?,?,?,?) ON CONFLICT(business_id) DO UPDATE SET enabled=excluded.enabled,"
            "max_participants=excluded.max_participants,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP "
            "RETURNING business_id",
            (business_id, enabled, max_participants, actor_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def quote_group(conn, business_id: int, service_names: list[str], location: dict) -> dict:
    pref = settings(conn, business_id)
    if not domicilio.feature_active(conn, business_id) or not pref["enabled"]:
        raise ValueError("Las reservas grupales no están habilitadas")
    if not isinstance(service_names, list) or not 2 <= len(service_names) <= int(
        pref["max_participants"]
    ):
        raise ValueError("Cantidad de participantes fuera del límite del comercio")
    if any(not isinstance(name, str) or not name.strip() for name in service_names):
        raise ValueError("Servicio grupal inválido")
    participants = []
    for position, name in enumerate(service_names):
        row = conn.execute(
            "SELECT s.id,s.name,s.duration,s.price FROM services s JOIN domicilio_service_modes m "
            "ON m.business_id=s.business_id AND m.service_id=s.id "
            "WHERE s.business_id=? AND s.name=? AND s.active=TRUE AND m.mode IN ('domicilio','ambas')",
            (business_id, name.strip()),
        ).fetchone()
        if row is None or row["duration"] is None or int(row["duration"]) <= 0:
            raise ValueError("Servicio grupal no disponible a domicilio")
        cents = domicilio_booking._cents(row["price"])
        participants.append(
            {
                "position": position,
                "service_id": int(row["id"]),
                "service": row["name"],
                "duration": int(row["duration"]),
                "service_cents": cents,
            }
        )
    first = participants[0]["service"]
    snapshot = domicilio_booking.quote(conn, business_id, first, location)
    service_cents = sum(item["service_cents"] for item in participants)
    snapshot["service_cents"] = service_cents
    snapshot["total_cents"] = service_cents + int(snapshot["travel_cents"])
    snapshot["duration_minutes"] = sum(item["duration"] for item in participants)
    return {
        "participants": participants,
        "duration": snapshot["duration_minutes"],
        "service_cents": service_cents,
        "travel_cents": int(snapshot["travel_cents"]),
        "total_cents": int(snapshot["total_cents"]),
        "currency": snapshot["currency"],
        "snapshot": snapshot,
    }


def insert_group(
    conn, business_id: int, appointment_id: int, summary: dict, start_time: str
) -> int:
    cursor = conn.execute(
        "INSERT INTO domicilio_group_bookings(business_id,appointment_id,participant_count,"
        "service_total_cents,travel_cents,currency) VALUES(?,?,?,?,?,?) RETURNING id",
        (
            business_id,
            appointment_id,
            len(summary["participants"]),
            summary["service_cents"],
            summary["travel_cents"],
            summary["currency"],
        ),
    )
    row = cursor.fetchone()
    returned_id = row["id"] if row is not None else getattr(cursor, "lastrowid", None)
    if returned_id is None:
        raise RuntimeError("No se pudo recuperar el identificador de la reserva grupal")
    group_id = int(returned_id)
    current = datetime.strptime(str(start_time)[:5], "%H:%M")
    for item in summary["participants"]:
        end = current + timedelta(minutes=item["duration"])
        conn.execute(
            "INSERT INTO domicilio_group_participants(group_id,business_id,position,service_id,"
            "service_name,duration,service_cents,start_time,end_time) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                group_id,
                business_id,
                item["position"],
                item["service_id"],
                item["service"],
                item["duration"],
                item["service_cents"],
                current.strftime("%H:%M"),
                end.strftime("%H:%M"),
            ),
        )
        current = end
    return group_id


def service_intervals_fit(
    conn, business_id: int, appointment_date: str, start_time: str, resource_id: int, summary: dict
) -> bool:
    """Require each consecutive service segment to fit its own service schedule."""
    from datetime import datetime

    from services.appointments import _fits_closing, _to_hhmm, _to_minutes

    current = _to_minutes(start_time)
    day = datetime.strptime(str(appointment_date)[:10], "%Y-%m-%d").date().weekday()
    for participant in summary["participants"]:
        service = conn.execute(
            "SELECT id FROM services WHERE business_id=? AND name=? AND active=TRUE",
            (business_id, participant["service"]),
        ).fetchone()
        if not service:
            return False
        blocks = domicilio.schedule_for_booking(
            conn, business_id, service["id"], resource_id, "domicilio", day
        )
        end = current + int(participant["duration"])
        if blocks is None or not any(
            _to_minutes(start) <= current and end <= _to_minutes(finish) for start, finish in blocks
        ):
            return False
        if not _fits_closing(
            appointment_date, _to_hhmm(current), end, business_id, connection=conn
        ):
            return False
        current += participant["duration"]
    return True


def group_for_customer(
    conn, business_id: int, appointment_id: int, customer_id: int
) -> dict | None:
    group = conn.execute(
        "SELECT g.* FROM domicilio_group_bookings g JOIN appointments a "
        "ON a.id=g.appointment_id AND a.business_id=g.business_id "
        "WHERE g.business_id=? AND g.appointment_id=? AND a.customer_id=?",
        (business_id, appointment_id, customer_id),
    ).fetchone()
    if not group:
        return None
    return _load_group(conn, business_id, group)


def _load_group(conn, business_id: int, group) -> dict:
    result = dict(group)
    result["participants"] = [
        {
            **dict(row),
            "start_time": row["start_time"].isoformat()[:5]
            if hasattr(row["start_time"], "isoformat")
            else str(row["start_time"])[:5],
            "end_time": row["end_time"].isoformat()[:5]
            if hasattr(row["end_time"], "isoformat")
            else str(row["end_time"])[:5],
        }
        for row in conn.execute(
            "SELECT position,service_name,duration,service_cents,start_time,end_time "
            "FROM domicilio_group_participants WHERE group_id=? AND business_id=? ORDER BY position",
            (group["id"], business_id),
        ).fetchall()
    ]
    return result


def group_for_admin(conn, business_id: int, appointment_id: int) -> dict | None:
    group = conn.execute(
        "SELECT g.* FROM domicilio_group_bookings g JOIN appointments a "
        "ON a.id=g.appointment_id AND a.business_id=g.business_id "
        "WHERE g.business_id=? AND g.appointment_id=?",
        (business_id, appointment_id),
    ).fetchone()
    return _load_group(conn, business_id, group) if group else None
