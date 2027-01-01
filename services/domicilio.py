"""Configuración de Domicilio. No habilita reservas domiciliarias."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from database.database import acquire_business_write_lock, get_connection

MODES = {
    "local": frozenset({"local"}),
    "domicilio": frozenset({"domicilio"}),
    "ambas": frozenset({"local", "domicilio"}),
}


class DomicilioError(ValueError):
    """Configuración o dependencia inválida."""


def globally_enabled() -> bool:
    return os.getenv("TURNOBOT_DOMICILIO_ENABLED", "0") == "1"


def _load(conn: Any, business_id: int) -> dict[str, Any]:
    if not conn.execute("SELECT id FROM businesses WHERE id=?", (business_id,)).fetchone():
        raise DomicilioError("Comercio inexistente.")
    row = conn.execute(
        "SELECT authorized,module_active AS enabled,mode FROM domicilio_settings WHERE business_id=?",
        (business_id,),
    ).fetchone()
    settings: dict[str, Any] = (
        dict(row) if row else {"authorized": 0, "enabled": 0, "mode": "local"}
    )
    services = conn.execute(
        "SELECT s.id,s.name,s.active,m.mode FROM services s LEFT JOIN domicilio_service_modes m "
        "ON m.business_id=s.business_id AND m.service_id=s.id WHERE s.business_id=? ORDER BY s.id",
        (business_id,),
    ).fetchall()
    settings["services"] = [
        {**dict(service), "mode": service["mode"] or "local"} for service in services
    ]
    settings["global_enabled"] = globally_enabled()
    settings["effective"] = bool(
        settings["global_enabled"]
        and settings["authorized"]
        and settings["enabled"]
        and all(
            MODES[service["mode"]] <= MODES[settings["mode"]] for service in settings["services"]
        )
    )
    return settings


def get_settings(business_id: int) -> dict[str, Any]:
    conn = get_connection()
    try:
        return _load(conn, business_id)
    finally:
        conn.close()


def _time_minutes(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise DomicilioError("La hora debe tener formato HH:MM.")
    hour, minute = (int(part) for part in value.split(":"))
    return hour * 60 + minute


def parse_schedule_intervals(value: str) -> list[tuple[str, str]]:
    """Parsea franjas HH:MM-HH:MM separadas por coma y rechaza solapamientos."""
    intervals: list[tuple[str, str]] = []
    if not value.strip():
        return intervals
    for raw_interval in value.split(","):
        parts = raw_interval.strip().split("-")
        if len(parts) != 2:
            raise DomicilioError("Usá franjas HH:MM-HH:MM separadas por coma.")
        start, end = (part.strip() for part in parts)
        if _time_minutes(start) >= _time_minutes(end):
            raise DomicilioError("Cada franja debe terminar después de comenzar.")
        intervals.append((start, end))
    intervals.sort()
    if any(
        _time_minutes(next_start) < _time_minutes(end)
        for (_, end), (next_start, _) in zip(intervals, intervals[1:])
    ):
        raise DomicilioError("Las franjas de una modalidad no pueden superponerse.")
    return intervals


def get_agenda_settings(business_id: int) -> dict[str, Any]:
    """Devuelve recursos, membresías, horarios y márgenes del comercio actual."""
    conn = get_connection()
    try:
        resources = [
            dict(row)
            for row in conn.execute(
                "SELECT id,name FROM resources WHERE business_id=? AND active ORDER BY name,id",
                (business_id,),
            ).fetchall()
        ]
        members = [
            dict(row)
            for row in conn.execute(
                "SELECT u.id AS user_id,u.email,r.name AS role FROM business_users bu "
                "JOIN users u ON u.id=bu.user_id JOIN roles r ON r.id=bu.role_id "
                "WHERE bu.business_id=? AND u.active AND r.name IN ('owner','admin','staff') "
                "ORDER BY u.email",
                (business_id,),
            ).fetchall()
        ]
        professionals = [
            dict(row)
            for row in conn.execute(
                "SELECT p.user_id,p.resource_id,u.email,r.name AS resource_name "
                "FROM domicilio_professionals p JOIN users u ON u.id=p.user_id "
                "JOIN resources r ON r.id=p.resource_id AND r.business_id=p.business_id "
                "WHERE p.business_id=? AND p.active ORDER BY r.name",
                (business_id,),
            ).fetchall()
        ]
        schedules: dict[tuple[int, str, int], list[str]] = {}
        rows = conn.execute(
            "SELECT p.resource_id,s.modality,s.day_of_week,s.is_open,b.start_time,b.end_time "
            "FROM domicilio_weekly_schedules s "
            "JOIN domicilio_professionals p ON p.id=s.professional_id "
            "AND p.business_id=s.business_id "
            "LEFT JOIN domicilio_schedule_blocks b ON b.schedule_id=s.id "
            "AND b.business_id=s.business_id WHERE s.business_id=? "
            "ORDER BY p.resource_id,s.modality,s.day_of_week,b.start_time",
            (business_id,),
        ).fetchall()
        for row in rows:
            key = (row["resource_id"], row["modality"], row["day_of_week"])
            schedules.setdefault(key, [])
            if row["is_open"] and row["start_time"]:
                schedules[key].append(f"{str(row['start_time'])[:5]}-{str(row['end_time'])[:5]}")
        travel_row = conn.execute(
            "SELECT local_to_domicilio,domicilio_to_local,domicilio_to_domicilio "
            "FROM domicilio_travel_settings WHERE business_id=?",
            (business_id,),
        ).fetchone()
        travel = (
            dict(travel_row)
            if travel_row
            else {"local_to_domicilio": 0, "domicilio_to_local": 0, "domicilio_to_domicilio": 0}
        )
        return {
            "resources": resources,
            "members": members,
            "professionals": professionals,
            "schedules": {key: ", ".join(value) for key, value in schedules.items()},
            "travel": travel,
        }
    finally:
        conn.close()


def _validate_agenda_payload(conn, business_id, professional_mappings, schedules, travel):
    member_ids = {
        row["user_id"]
        for row in conn.execute(
            "SELECT bu.user_id FROM business_users bu JOIN users u ON u.id=bu.user_id "
            "JOIN roles r ON r.id=bu.role_id WHERE bu.business_id=? AND u.active "
            "AND r.name IN ('owner','admin','staff')",
            (business_id,),
        ).fetchall()
    }
    resource_ids = {
        row["id"]
        for row in conn.execute(
            "SELECT id FROM resources WHERE business_id=? AND active", (business_id,)
        ).fetchall()
    }
    users_seen = set()
    resources_seen = set()
    normalized = []
    for mapping in professional_mappings:
        try:
            user_id = int(mapping["user_id"])
            resource_id = int(mapping["resource_id"])
        except (KeyError, TypeError, ValueError):
            raise DomicilioError("Profesional o recurso inválido.") from None
        if user_id not in member_ids or resource_id not in resource_ids:
            raise DomicilioError(
                "Cada profesional debe ser miembro activo y usar un recurso activo del comercio."
            )
        if user_id in users_seen or resource_id in resources_seen:
            raise DomicilioError("Cada persona y cada recurso solo pueden aparecer una vez.")
        users_seen.add(user_id)
        resources_seen.add(resource_id)
        normalized.append({"user_id": user_id, "resource_id": resource_id})

    weekly: dict[tuple[int, int, str, int], list[tuple[str, str]]] = {}
    for user_id, resource_id, modality, day_of_week in schedules:
        if user_id not in users_seen or resource_id not in resources_seen:
            raise DomicilioError("Los horarios deben pertenecer a un profesional configurado.")
        if modality not in {"local", "domicilio"} or not 0 <= int(day_of_week) <= 6:
            raise DomicilioError("Modalidad o día de la semana inválido.")
        key = (user_id, resource_id, modality, int(day_of_week))
        intervals = schedules[(user_id, resource_id, modality, int(day_of_week))]
        if key in weekly:
            raise DomicilioError(
                "Hay horarios repetidos para el mismo profesional, modalidad y día."
            )
        parsed = sorted(intervals)
        previous_end = -1
        for start, end in parsed:
            start_minutes, end_minutes = _time_minutes(start), _time_minutes(end)
            if start_minutes >= end_minutes or start_minutes < previous_end:
                raise DomicilioError("Las franjas deben ser válidas y no superponerse.")
            previous_end = end_minutes
        weekly[key] = parsed

    if set(weekly) != {
        (mapping["user_id"], mapping["resource_id"], modality, day)
        for mapping in normalized
        for modality in ("local", "domicilio")
        for day in range(7)
    }:
        raise DomicilioError("Completá los siete días para cada profesional y modalidad.")

    business_hours = {
        row["day_of_week"]: row
        for row in conn.execute(
            "SELECT day_of_week,is_open,morning_start,morning_end,afternoon_start,afternoon_end "
            "FROM weekly_schedules WHERE business_id=?",
            (business_id,),
        ).fetchall()
    }
    for (_, _, _, day), intervals in weekly.items():
        schedule = business_hours.get(day)
        allowed = []
        if schedule and schedule["is_open"]:
            for start_key, end_key in (
                ("morning_start", "morning_end"),
                ("afternoon_start", "afternoon_end"),
            ):
                start, end = schedule[start_key], schedule[end_key]
                if start and end:
                    allowed.append((_time_minutes(str(start)[:5]), _time_minutes(str(end)[:5])))
        for start, end in intervals:
            start_minutes, end_minutes = _time_minutes(start), _time_minutes(end)
            if not any(lower <= start_minutes < end_minutes <= upper for lower, upper in allowed):
                raise DomicilioError(
                    "Las franjas deben quedar dentro del horario general del comercio."
                )

    travel_values = {}
    for field in ("local_to_domicilio", "domicilio_to_local", "domicilio_to_domicilio"):
        try:
            value = int(travel.get(field, 0))
        except (TypeError, ValueError):
            raise DomicilioError("Los márgenes deben ser minutos enteros.") from None
        if not 0 <= value <= 360:
            raise DomicilioError("Cada margen debe estar entre 0 y 360 minutos.")
        travel_values[field] = value
    return normalized, weekly, travel_values


def _save_agenda(conn, business_id, actor_id, professional_mappings, schedules, travel):
    normalized, weekly, travel_values = _validate_agenda_payload(
        conn, business_id, professional_mappings, schedules, travel
    )
    old_rows = conn.execute(
        "SELECT user_id,resource_id FROM domicilio_professionals WHERE business_id=?",
        (business_id,),
    ).fetchall()
    old_mapping = {(row["user_id"], row["resource_id"]) for row in old_rows}
    new_mapping = {(row["user_id"], row["resource_id"]) for row in normalized}
    if old_mapping != new_mapping and old_rows:
        existing = conn.execute(
            "SELECT 1 FROM appointments WHERE business_id=? AND status='confirmed' "
            "AND resource_id IN (SELECT resource_id FROM domicilio_professionals "
            "WHERE business_id=?) LIMIT 1",
            (business_id, business_id),
        ).fetchone()
        if existing:
            raise DomicilioError(
                "No se pueden reasignar profesionales mientras haya turnos confirmados en esos recursos."
            )
    conn.execute("DELETE FROM domicilio_weekly_schedules WHERE business_id=?", (business_id,))
    conn.execute("DELETE FROM domicilio_professionals WHERE business_id=?", (business_id,))
    professional_ids = {}
    for mapping in normalized:
        cursor = conn.execute(
            "INSERT INTO domicilio_professionals(business_id,user_id,resource_id) VALUES(?,?,?)",
            (business_id, mapping["user_id"], mapping["resource_id"]),
        )
        professional_ids[(mapping["user_id"], mapping["resource_id"])] = cursor.lastrowid
    for (user_id, resource_id, modality, day), intervals in weekly.items():
        professional_id = professional_ids[(user_id, resource_id)]
        cursor = conn.execute(
            "INSERT INTO domicilio_weekly_schedules "
            "(business_id,professional_id,modality,day_of_week,is_open) VALUES(?,?,?,?,?)",
            (business_id, professional_id, modality, day, int(bool(intervals))),
        )
        schedule_id = cursor.lastrowid
        for start, end in intervals:
            conn.execute(
                "INSERT INTO domicilio_schedule_blocks "
                "(business_id,schedule_id,start_time,end_time) VALUES(?,?,?,?)",
                (business_id, schedule_id, start, end),
            )
    conn.execute(
        "INSERT INTO domicilio_travel_settings "
        "(business_id,local_to_domicilio,domicilio_to_local,domicilio_to_domicilio) "
        "VALUES(?,?,?,?) ON CONFLICT (business_id) DO UPDATE SET "
        "local_to_domicilio=excluded.local_to_domicilio,"
        "domicilio_to_local=excluded.domicilio_to_local,"
        "domicilio_to_domicilio=excluded.domicilio_to_domicilio",
        (
            business_id,
            travel_values["local_to_domicilio"],
            travel_values["domicilio_to_local"],
            travel_values["domicilio_to_domicilio"],
        ),
    )
    _audit(
        conn,
        business_id,
        "business",
        actor_id,
        "agenda_configuration",
        {"professionals": normalized, "travel": travel_values},
    )


def feature_active(conn, business_id: int) -> bool:
    row = conn.execute(
        "SELECT authorized,module_active FROM domicilio_settings WHERE business_id=?",
        (business_id,),
    ).fetchone()
    return bool(row and row["authorized"] and row["module_active"] and globally_enabled())


def is_active(business_id: int | None) -> bool:
    """True only for an authorized, active business with the global flag enabled."""
    if not business_id or not globally_enabled():
        return False
    connection = get_connection()
    try:
        return feature_active(connection, business_id)
    finally:
        connection.close()


def mode_permitted(conn, business_id: int, service_id: int, modality: str) -> bool:
    if modality not in {"local", "domicilio"}:
        return False
    if modality == "local" and not feature_active(conn, business_id):
        return True
    if not feature_active(conn, business_id):
        return False
    settings = conn.execute(
        "SELECT mode FROM domicilio_settings WHERE business_id=?", (business_id,)
    ).fetchone()
    service = conn.execute(
        "SELECT mode FROM domicilio_service_modes WHERE business_id=? AND service_id=?",
        (business_id, service_id),
    ).fetchone()
    business_mode = settings["mode"] if settings else "local"
    service_mode = service["mode"] if service else "local"
    return modality in MODES.get(business_mode, ()) and modality in MODES.get(service_mode, ())


def professional_for_resource(conn, business_id: int, resource_id: int):
    if not feature_active(conn, business_id):
        return None
    return conn.execute(
        "SELECT p.id,p.user_id,p.resource_id FROM domicilio_professionals p "
        "JOIN users u ON u.id=p.user_id AND u.active "
        "JOIN business_users bu ON bu.user_id=p.user_id AND bu.business_id=p.business_id "
        "JOIN roles ro ON ro.id=bu.role_id AND ro.name IN ('owner','admin','staff') "
        "JOIN resources r ON r.id=p.resource_id AND r.business_id=p.business_id AND r.active "
        "WHERE p.business_id=? AND p.resource_id=? AND p.active",
        (business_id, resource_id),
    ).fetchone()


def schedule_for_booking(conn, business_id, service_id, resource_id, modality, day_of_week):
    """Return None for legacy local schedule, [] for closed/denied, blocks otherwise."""
    if not mode_permitted(conn, business_id, service_id, modality):
        return []
    if resource_id is None:
        return [] if modality == "domicilio" else None
    professional = professional_for_resource(conn, business_id, resource_id)
    if professional is None:
        return [] if modality == "domicilio" else None
    schedule = conn.execute(
        "SELECT id,is_open FROM domicilio_weekly_schedules WHERE business_id=? "
        "AND professional_id=? AND modality=? AND day_of_week=?",
        (business_id, professional["id"], modality, day_of_week),
    ).fetchone()
    if schedule is None or not schedule["is_open"]:
        return []
    rows = conn.execute(
        "SELECT start_time,end_time FROM domicilio_schedule_blocks "
        "WHERE business_id=? AND schedule_id=? ORDER BY start_time",
        (business_id, schedule["id"]),
    ).fetchall()
    return [(str(row["start_time"])[:5], str(row["end_time"])[:5]) for row in rows]


def schedule_for_existing_home(conn, business_id, resource_id, day_of_week):
    """Conserva la agenda de turnos ya confirmados tras una revocación."""
    if resource_id is None:
        return []
    row = conn.execute(
        "SELECT s.id,s.is_open FROM domicilio_weekly_schedules s "
        "JOIN domicilio_professionals p ON p.id=s.professional_id AND p.business_id=s.business_id "
        "WHERE s.business_id=? AND p.resource_id=? AND s.modality='domicilio' "
        "AND s.day_of_week=? AND p.active=TRUE",
        (business_id, resource_id, day_of_week),
    ).fetchone()
    if not row or not row["is_open"]:
        return []
    blocks = conn.execute(
        "SELECT start_time,end_time FROM domicilio_schedule_blocks "
        "WHERE business_id=? AND schedule_id=? ORDER BY start_time",
        (business_id, row["id"]),
    ).fetchall()
    return [(str(block["start_time"])[:5], str(block["end_time"])[:5]) for block in blocks]


def travel_minutes(conn, business_id: int, previous_modality: str, next_modality: str) -> int:
    if previous_modality == "local" and next_modality == "local":
        return 0
    row = conn.execute(
        "SELECT local_to_domicilio,domicilio_to_local,domicilio_to_domicilio "
        "FROM domicilio_travel_settings WHERE business_id=?",
        (business_id,),
    ).fetchone()
    if row is None:
        return 0
    field = {
        ("local", "domicilio"): "local_to_domicilio",
        ("domicilio", "local"): "domicilio_to_local",
        ("domicilio", "domicilio"): "domicilio_to_domicilio",
    }.get((previous_modality, next_modality))
    return int(row[field]) if field else 0


def travel_conflict(
    conn,
    business_id: int,
    resource_id: int | None,
    appointment_date: str,
    start_time: str,
    end_time: str,
    modality: str,
    exclude_appointment_id: int | None = None,
    allow_existing_home: bool = False,
    candidate_location: dict | None = None,
) -> bool:
    if resource_id is None:
        return modality == "domicilio"
    if (
        modality == "domicilio"
        and professional_for_resource(conn, business_id, resource_id) is None
    ):
        historical = (
            conn.execute(
                "SELECT 1 FROM domicilio_professionals WHERE business_id=? "
                "AND resource_id=? AND active=TRUE",
                (business_id, resource_id),
            ).fetchone()
            if allow_existing_home
            else None
        )
        if historical is None:
            return True
    try:
        day = datetime.strptime(str(appointment_date)[:10], "%Y-%m-%d").date()
        candidate_start = datetime.combine(day, datetime.strptime(start_time[:5], "%H:%M").time())
        candidate_end = datetime.combine(day, datetime.strptime(end_time[:5], "%H:%M").time())
    except (TypeError, ValueError):
        return True
    rows = conn.execute(
        "SELECT id,appointment_date,appointment_time,appointment_end,modality FROM appointments "
        "WHERE business_id=? AND resource_id=? AND status='confirmed' "
        "AND appointment_date BETWEEN ? AND ? AND id<>COALESCE(?,0)",
        (
            business_id,
            resource_id,
            (day - timedelta(days=1)).isoformat(),
            (day + timedelta(days=1)).isoformat(),
            exclude_appointment_id,
        ),
    ).fetchall()
    for row in rows:
        row_day = datetime.strptime(str(row["appointment_date"])[:10], "%Y-%m-%d").date()
        other_start = datetime.combine(
            row_day, datetime.strptime(str(row["appointment_time"])[:5], "%H:%M").time()
        )
        other_end = datetime.combine(
            row_day, datetime.strptime(str(row["appointment_end"])[:5], "%H:%M").time()
        )
        other_modality = row["modality"] or "local"
        if candidate_start < other_end and candidate_end > other_start:
            return True
        if other_end <= candidate_start:
            margin = travel_minutes(conn, business_id, other_modality, modality)
            if other_modality == modality == "domicilio":
                margin = max(
                    margin,
                    _estimated_route_minutes(
                        conn,
                        business_id,
                        int(row["id"]),
                        candidate_location,
                        True,
                        exclude_appointment_id,
                    ),
                )
            if candidate_start < other_end + timedelta(minutes=margin):
                return True
        elif candidate_end <= other_start:
            margin = travel_minutes(conn, business_id, modality, other_modality)
            if other_modality == modality == "domicilio":
                margin = max(
                    margin,
                    _estimated_route_minutes(
                        conn,
                        business_id,
                        int(row["id"]),
                        candidate_location,
                        False,
                        exclude_appointment_id,
                    ),
                )
            if candidate_end + timedelta(minutes=margin) > other_start:
                return True
    return False


def _estimated_route_minutes(
    conn,
    business_id,
    appointment_id,
    candidate_location,
    existing_is_origin,
    candidate_appointment_id,
):
    from services import domicilio_booking, domicilio_route_estimator

    detail = domicilio_booking.private_detail(conn, business_id, appointment_id)
    existing_location = detail.get("location") if detail else None
    if candidate_location is None and candidate_appointment_id is not None:
        candidate = domicilio_booking.private_detail(conn, business_id, candidate_appointment_id)
        candidate_location = candidate.get("location") if candidate else None
    origin, destination = (
        (existing_location, candidate_location)
        if existing_is_origin
        else (candidate_location, existing_location)
    )
    return domicilio_route_estimator.estimate_minutes(conn, business_id, origin, destination) or 0


def _audit(
    conn: Any, business_id: int, actor_type: str, actor_id: int, action: str, detail: dict[str, Any]
) -> None:
    conn.execute(
        "INSERT INTO domicilio_audit (business_id,actor_type,actor_id,action,detail,created_at) "
        "VALUES (?,?,?,?,?,?)",
        (
            business_id,
            actor_type,
            actor_id,
            action,
            json.dumps(detail, sort_keys=True),
            datetime.now(UTC).isoformat(),
        ),
    )


def _lock(conn: Any, business_id: int) -> None:
    conn.execute("BEGIN IMMEDIATE")
    acquire_business_write_lock(conn, business_id, 0)


def set_authorization(business_id: int, authorized: bool, actor_id: int) -> None:
    conn = get_connection()
    try:
        _lock(conn, business_id)
        current = _load(conn, business_id)
        if authorized and not globally_enabled():
            raise DomicilioError("El módulo global está desactivado.")
        if bool(current["authorized"]) == authorized:
            conn.rollback()
            return
        conn.execute(
            "INSERT INTO domicilio_settings (business_id,authorized,module_active,mode) VALUES (?,?,0,?) "
            "ON CONFLICT (business_id) DO UPDATE SET authorized=excluded.authorized,module_active=0",
            (business_id, int(authorized), current["mode"]),
        )
        _audit(conn, business_id, "platform", actor_id, "authorization", {"authorized": authorized})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_settings(
    business_id: int,
    enabled: bool,
    mode: str,
    service_modes: dict[int, str],
    actor_id: int,
    *,
    agenda_professionals=None,
    weekly_schedules=None,
    travel=None,
) -> None:
    if mode not in MODES:
        raise DomicilioError("Modalidad del comercio inválida.")
    conn = get_connection()
    try:
        _lock(conn, business_id)
        current = _load(conn, business_id)
        if not globally_enabled() or not current["authorized"]:
            raise DomicilioError("Se requiere habilitación global y autorización de superadmin.")
        known = {s["id"] for s in current["services"]}
        if set(service_modes) != known:
            raise DomicilioError("La lista de servicios cambió o contiene otro comercio.")
        if any(
            value not in MODES or not MODES[value] <= MODES[mode]
            for value in service_modes.values()
        ):
            raise DomicilioError(
                "La modalidad del servicio debe estar incluida en la del comercio."
            )
        conn.execute(
            "INSERT INTO domicilio_settings (business_id,authorized,module_active,mode) VALUES (?,1,?,?) "
            "ON CONFLICT (business_id) DO UPDATE SET module_active=excluded.module_active,mode=excluded.mode",
            (business_id, int(enabled), mode),
        )
        for service_id, value in service_modes.items():
            conn.execute(
                "INSERT INTO domicilio_service_modes (business_id,service_id,mode) VALUES (?,?,?) "
                "ON CONFLICT (business_id,service_id) DO UPDATE SET mode=excluded.mode",
                (business_id, service_id, value),
            )
        if agenda_professionals is not None:
            _save_agenda(
                conn,
                business_id,
                actor_id,
                agenda_professionals,
                weekly_schedules or {},
                travel or {},
            )
        _audit(
            conn,
            business_id,
            "business",
            actor_id,
            "configuration",
            {"enabled": enabled, "mode": mode, "services": service_modes},
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def audit_entries(business_id: int) -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT actor_type,actor_id,action,detail,created_at FROM domicilio_audit "
                "WHERE business_id=? ORDER BY id DESC LIMIT 50",
                (business_id,),
            ).fetchall()
        ]
    finally:
        conn.close()
