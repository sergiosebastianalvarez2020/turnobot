"""Panel de métricas del negocio (scoped por business_id).

Agregaciones SQL para el panel `/admin/metricas`:

- Resumen operativo por estado (`confirmed`, `cancelled`, `completed`, `no_show`)
  con comparación contra el período anterior de igual duración.
- Ranking de servicios (estados `confirmed` + `completed`, nombre persistido en
  `appointments.service`).
- Demanda efectiva por día de semana y hora (NO es ocupación).
- Clientes nuevos / recurrentes sobre turnos `completed` con teléfono
  normalizado (ver `services.appointments.normalize_phone`).
- Chat: sesiones nuevas y activas (por actividad real en
  `conversation_messages`), mensajes por rol, derivaciones y resoluciones.
- Fidelización: puntos otorgados, canjes, cuentas e inactivos.

Decisiones documentadas (sin especulación):

- Sin importes monetarios: no hay precio histórico fiable por turno.
- Sin % de ocupación: el modelo no permite calcular capacidad disponible.
- Sin atribución de origen (chat/wizard/admin): no hay relación verificable.
- `conversation_analytics` son contadores acumulados sin segmentación temporal
  fiable: se omiten del panel (ver `OMITTED_METRICS`).
- Una sesión atendida por IA NO se considera resuelta por no pedir humano.

Todas las consultas filtran por `business_id`. Los turnos se filtran por
`appointment_date` (fecha local de la cita). Los eventos con marca temporal
(`conversation_*`, `points_ledger`, `redemptions`, `retention_actions`) usan
intervalos semiabiertos `[inicio, fin)` en UTC derivados de la zona horaria del
negocio (`get_business_timezone`).
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database.database import get_backend, get_connection, get_metrics_business_connection
from services.appointments import DEFAULT_TIMEZONE, get_business_timezone, normalize_phone

logger = logging.getLogger("turnobot.metrics")

MAX_RANGE_DAYS = 365

VALID_PERIODS = ("today", "last7", "last30", "month", "custom")

# Estados reales del sistema usados en el resumen operativo.
KNOWN_STATUSES = ("confirmed", "cancelled", "completed", "no_show")

# Estados que representan demanda efectiva (ranking de servicios y demanda
# por día/horario). Los cancelados y ausencias no representan demanda atendida
# ni por atender.
DEMAND_STATUSES = ("confirmed", "completed")

# Métricas evaluadas y omitidas deliberadamente, con su motivo.
OMITTED_METRICS = (
    "Preguntas frecuentes del período: `conversation_analytics` guarda "
    "contadores acumulados sin segmentación temporal fiable.",
    "Sesiones 'resueltas por IA': no existe un estado que lo respalde; solo se "
    "informan resoluciones humanas con `resolved_at`.",
    "Ingresos / facturación: los turnos no guardan precio histórico fiable.",
    "Porcentaje de ocupación: el modelo no permite calcular la capacidad real.",
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_WEEKDAY_NAMES = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")


# ============================================================
# Utilidades de normalización (SQLite TEXT vs PostgreSQL DATE/TIME/TZ)
# ============================================================


def _as_date_str(value) -> str | None:
    """Normaliza DATE a 'YYYY-MM-DD' (str SQLite o date/datetime PG)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if len(text) >= 10 and _ISO_DATE_RE.match(text[:10]):
        return text[:10]
    return None


def _as_time_str(value) -> str | None:
    """Normaliza TIME a 'HH:MM' (str SQLite o time PG)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%H:%M")
    text = str(value).strip()
    match = re.match(r"^(\d{1,2}):(\d{2})", text)
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}"
    return None


def _parse_timestamp_text(text: str) -> datetime | None:
    """Parsea 'YYYY-MM-DD [HH:MM:SS[.ffffff]]' a datetime naive (None si falla)."""
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _as_naive_utc(value) -> datetime | None:
    """Normaliza un timestamp a datetime naive en UTC.

    SQLite guarda 'YYYY-MM-DD HH:MM:SS' (UTC); PostgreSQL devuelve datetimes
    aware (TIMESTAMPTZ, sesión en UTC). Ambos se comparan como UTC naive.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        result: datetime = value
    else:
        parsed = _parse_timestamp_text(str(value).strip().replace("T", " "))
        if parsed is None:
            return None
        result = parsed
    if result.tzinfo is not None:
        result = result.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return result


def _local_day_bounds_utc(day: date, tz_name: str) -> tuple[str, str]:
    """Límites UTC (strings SQLite/PG) del día local [00:00, 24:00)."""
    try:
        tz = ZoneInfo(tz_name)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        tz = ZoneInfo(DEFAULT_TIMEZONE)
    start_utc = datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(ZoneInfo("UTC"))
    end_utc = start_utc + timedelta(days=1)
    fmt = "%Y-%m-%d %H:%M:%S"
    return start_utc.strftime(fmt), end_utc.strftime(fmt)


def _resolve_timezone(business_id) -> str:
    try:
        return get_business_timezone(business_id)
    except Exception:
        logger.exception("No se pudo resolver la zona horaria del negocio %s", business_id)
        return DEFAULT_TIMEZONE


# ============================================================
# Períodos y filtros de fecha
# ============================================================


def _resolve_tz(tz_name):
    try:
        return ZoneInfo(tz_name)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def _preset_period_bounds(period, today):
    if period == "today":
        return today, today
    if period == "last7":
        return today - timedelta(days=6), today
    if period == "last30":
        return today - timedelta(days=29), today
    if period == "month":
        return today.replace(day=1), today
    return None


def _parse_custom_range(start_raw, end_raw):
    """Devuelve (start, end, error); start/end son None si hay error."""
    start_raw = (start_raw or "").strip()
    end_raw = (end_raw or "").strip()
    if not (_ISO_DATE_RE.match(start_raw) and _ISO_DATE_RE.match(end_raw)):
        return None, None, "Usá fechas con formato AAAA-MM-DD para el rango personalizado."
    try:
        start = date.fromisoformat(start_raw)
        end = date.fromisoformat(end_raw)
    except ValueError:
        return None, None, "Alguna de las fechas indicadas no existe en el calendario."
    if start > end:
        return None, None, "La fecha inicial no puede ser posterior a la final."
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        return None, None, f"El rango no puede superar los {MAX_RANGE_DAYS} días naturales."
    return start, end, None


def resolve_period(period, start_raw=None, end_raw=None, today=None, tz_name=None):
    """Valida el filtro de fecha y devuelve el período + su anterior equivalente.

    Returns dict con `start`, `end`, `prev_start`, `prev_end` (dates),
    `days`, `period` y `error` (None si es válido).
    """
    tz = _resolve_tz(tz_name or DEFAULT_TIMEZONE)
    today = today or datetime.now(tz).date()

    period = (period or "last7").strip().lower()
    if period not in VALID_PERIODS:
        return {"error": "El período indicado no es válido."}

    bounds = _preset_period_bounds(period, today)
    if bounds is None:  # custom
        start, end, error = _parse_custom_range(start_raw, end_raw)
        if error:
            return {"error": error}
        assert start is not None and end is not None
    else:
        start, end = bounds

    days = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    return {
        "error": None,
        "period": period,
        "start": start,
        "end": end,
        "days": days,
        "prev_start": prev_start,
        "prev_end": prev_end,
    }


def _variation(current, previous):
    """Variación absoluta y porcentual (None si no hay base de comparación)."""
    diff = current - previous
    if previous == 0:
        return {"diff": diff, "pct": None}
    return {"diff": diff, "pct": round(diff / previous * 100, 1)}


# ============================================================
# Consultas agregadas (SQL, siempre scoped por business_id)
# ============================================================


def _status_counts(business_id, start, end, connection=None) -> dict:
    """Conteo por estado en el rango (appointment_date local, inclusivo)."""
    own = connection is None
    connection = connection or get_connection()
    try:
        rows = connection.execute(
            """SELECT status, COUNT(*) AS n FROM appointments
               WHERE business_id = ? AND appointment_date >= ? AND appointment_date <= ?
               GROUP BY status""",
            (business_id, start.isoformat(), end.isoformat()),
        ).fetchall()
        return {str(row["status"]): int(row["n"]) for row in rows}
    finally:
        if own:
            connection.close()


def _top_services(business_id, start, end, limit=10, connection=None) -> list:
    """Ranking de servicios por turnos (confirmed + completed)."""
    own = connection is None
    connection = connection or get_connection()
    try:
        rows = connection.execute(
            """SELECT service, COUNT(*) AS n FROM appointments
               WHERE business_id = ? AND appointment_date >= ? AND appointment_date <= ?
                 AND status IN ('confirmed', 'completed')
               GROUP BY service ORDER BY n DESC, service ASC LIMIT ?""",
            (business_id, start.isoformat(), end.isoformat(), limit),
        ).fetchall()
        ranking = []
        for row in rows:
            raw = row["service"]
            name = str(raw).strip() if raw is not None else ""
            ranking.append(
                {"service": name if name else "(sin especificar)", "count": int(row["n"])}
            )
        return ranking
    finally:
        if own:
            connection.close()


def _demand_cells(business_id, start, end, connection=None) -> dict:
    """Demanda efectiva por (día de semana, hora): {(weekday, 'HH:MM'): n}.

    Incluye estados confirmed + completed. La hora se trunca a la hora exacta
    de inicio del turno ('HH:00'-style bucket por hora de `appointment_time`).
    """
    own = connection is None
    connection = connection or get_connection()
    try:
        rows = connection.execute(
            """SELECT appointment_date, appointment_time, COUNT(*) AS n FROM appointments
               WHERE business_id = ? AND appointment_date >= ? AND appointment_date <= ?
                 AND status IN ('confirmed', 'completed')
               GROUP BY appointment_date, appointment_time""",
            (business_id, start.isoformat(), end.isoformat()),
        ).fetchall()
        cells: dict[tuple[int, str], int] = {}
        for row in rows:
            day = _as_date_str(row["appointment_date"])
            hour = _as_time_str(row["appointment_time"])
            if day is None or hour is None:
                continue
            try:
                weekday = date.fromisoformat(day).weekday()
            except ValueError:
                continue
            bucket = f"{hour[:2]}:00"
            key = (weekday, bucket)
            cells[key] = cells.get(key, 0) + int(row["n"])
        return cells
    finally:
        if own:
            connection.close()


def _completed_by_phone(business_id, connection=None) -> list:
    """Agregado SQL por teléfono de turnos completed (todo el historial).

    Solo usado en SQLite (no hay control de privilegios a nivel de columna).
    En PostgreSQL se usa la función SECURITY DEFINER
    calcular_metricas_clientes_negocio en su lugar.

    Devuelve una lista de dicts con phone (normalizado), name, first_date,
    last_date y total por cada teléfono con turnos completed.
    """
    own = connection is None
    connection = connection or get_connection()
    try:
        rows = connection.execute(
            """SELECT phone, MAX(customer_name) AS customer_name,
                      MIN(appointment_date) AS first_date,
                      MAX(appointment_date) AS last_date,
                      COUNT(*) AS total
               FROM appointments
               WHERE business_id = ? AND status = 'completed'
                 AND phone IS NOT NULL AND phone != ''
               GROUP BY phone""",
            (business_id,),
        ).fetchall()
        result = []
        for row in rows:
            phone = normalize_phone(row["phone"] or "")
            if not phone:
                continue
            first = _as_date_str(row["first_date"])
            last = _as_date_str(row["last_date"])
            if first is None:
                continue
            result.append(
                {
                    "phone": phone,
                    "name": (row["customer_name"] or "").strip(),
                    "first_date": first,
                    "last_date": last,
                    "total": int(row["total"] or 0),
                }
            )
        return result
    finally:
        if own:
            connection.close()


def _phones_in_period(business_id, start, end, connection) -> set:
    """Teléfonos (normalizados) con al menos un completed en el período."""
    own = connection is None
    connection = connection or get_connection()
    try:
        in_rows = connection.execute(
            """SELECT phone, COUNT(*) AS n FROM appointments
               WHERE business_id = ? AND status = 'completed'
                 AND appointment_date >= ? AND appointment_date <= ?
                 AND phone IS NOT NULL AND phone != ''
               GROUP BY phone""",
            (business_id, start.isoformat(), end.isoformat()),
        ).fetchall()
    finally:
        if own:
            connection.close()
    in_period = set()
    for row in in_rows:
        phone = normalize_phone(row["phone"] or "")
        if phone:
            in_period.add(phone)
    return in_period


def _merge_client_rows(rows) -> dict[str, dict]:
    # Fusionar variantes del mismo teléfono normalizado (ej. "549 3333333" y
    # "5493333333" son el mismo cliente).
    merged: dict[str, dict] = {}
    for item in rows:
        key = item["phone"]
        if key not in merged:
            merged[key] = {
                "phone": key,
                "name": item["name"],
                "first_date": item["first_date"],
                "last_date": item["last_date"],
                "total": 0,
            }
        m = merged[key]
        m["total"] += item["total"]
        if item["first_date"] < m["first_date"]:
            m["first_date"] = item["first_date"]
        if item["last_date"] and (not m["last_date"] or item["last_date"] > m["last_date"]):
            m["last_date"] = item["last_date"]
    return merged


def _summarize_clients(merged, in_period, start_iso, cutoff) -> dict:
    uniques = new = recurrent = 0
    inactive = []
    for item in merged.values():
        if item["phone"] in in_period:
            uniques += 1
            if item["first_date"] >= start_iso:
                new += 1
            else:
                recurrent += 1
        if item["total"] >= 2 and item["last_date"] and item["last_date"] < cutoff:
            inactive.append(item)
    inactive.sort(key=lambda item: item["last_date"] or "")
    return {
        "unique_completed": uniques,
        "new": new,
        "recurrent": recurrent,
        "inactive_count": len(inactive),
        "inactive_sample": [
            {
                "phone": item["phone"],
                "name": item["name"],
                "last_date": item["last_date"],
                "completed": item["total"],
            }
            for item in inactive[:20]
        ],
    }


def _clients_sqlite(business_id, start, end, today, connection) -> dict:
    """Lógica SQLite: lee phone directamente (no hay privilegios por columna)."""
    rows = _completed_by_phone(business_id, connection=connection)
    start_iso = start.isoformat()
    cutoff = (today - timedelta(days=60)).isoformat()
    in_period = _phones_in_period(business_id, start, end, connection)
    merged = _merge_client_rows(rows)
    return _summarize_clients(merged, in_period, start_iso, cutoff)


def _clients(business_id, start, end, today, connection=None) -> dict:
    """Clientes únicos y recurrencia sobre turnos completed (agregado sin PII).

    En PostgreSQL se ejecuta una función SECURITY DEFINER (propietario dedicado,
    NOLOGIN/NOBYPASSRLS) que usa internamente la columna phone para agrupar
    clientes y devuelve únicamente agregados numéricos. El rol de métricas
    comerciales no tiene SELECT directo sobre columnas PII ni BSUID.

    En SQLite no hay control de privilegios a nivel de columna, por tanto se
    usa la lógica Python original que lee phone directamente.
    """
    if get_backend() == "postgresql":
        return _clients_via_function(business_id, start, end, today, connection=connection)
    return _clients_sqlite(business_id, start, end, today, connection)


def _clients_via_function(business_id, start, end, today, connection=None) -> dict:
    """Llama a la función SECURITY DEFINER calcular_metricas_clientes_negocio
    en PostgreSQL y devuelve solo agregados (sin filas personales)."""
    own = connection is None
    connection = connection or get_connection()
    try:
        row = connection.execute(
            """SELECT * FROM metrica_agregada.calcular_metricas_clientes_negocio(%s, %s, %s, %s)""",
            (business_id, start, end, today),
        ).fetchone()
        if row is None:
            return {
                "unique_completed": 0,
                "new": 0,
                "recurrent": 0,
                "inactive_count": 0,
                "inactive_sample": [],
            }
        return {
            "unique_completed": row["unique_completed"],
            "new": row["new_clients"],
            "recurrent": row["recurrent_clients"],
            "inactive_count": row["inactive_count"],
            "inactive_sample": [],
        }
    finally:
        if own:
            connection.close()


def _chat(business_id, start_utc, end_utc, connection=None) -> dict:
    """Indicadores de chat respaldados por datos reales del período."""
    own = connection is None
    connection = connection or get_connection()
    try:
        new_sessions = connection.execute(
            """SELECT COUNT(*) AS n FROM conversation_sessions
               WHERE business_id = ? AND created_at >= ? AND created_at < ?""",
            (business_id, start_utc, end_utc),
        ).fetchone()["n"]
        active = connection.execute(
            """SELECT COUNT(DISTINCT cm.session_id) AS n
               FROM conversation_messages cm
               JOIN conversation_sessions cs ON cs.id = cm.session_id
               WHERE cs.business_id = ? AND cm.created_at >= ? AND cm.created_at < ?""",
            (business_id, start_utc, end_utc),
        ).fetchone()["n"]
        msg_rows = connection.execute(
            """SELECT cm.role AS role, COUNT(*) AS n
               FROM conversation_messages cm
               JOIN conversation_sessions cs ON cs.id = cm.session_id
               WHERE cs.business_id = ? AND cm.created_at >= ? AND cm.created_at < ?
               GROUP BY cm.role""",
            (business_id, start_utc, end_utc),
        ).fetchall()
        by_role = {str(row["role"]): int(row["n"]) for row in msg_rows}
        handoffs = connection.execute(
            """SELECT COUNT(*) AS n FROM conversation_sessions
               WHERE business_id = ? AND human_requested_at IS NOT NULL
                 AND human_requested_at >= ? AND human_requested_at < ?""",
            (business_id, start_utc, end_utc),
        ).fetchone()["n"]
        res_rows = connection.execute(
            """SELECT human_requested_at, resolved_at FROM conversation_sessions
               WHERE business_id = ? AND resolved_at IS NOT NULL
                 AND resolved_at >= ? AND resolved_at < ?
                 AND human_requested_at IS NOT NULL""",
            (business_id, start_utc, end_utc),
        ).fetchall()
        durations = []
        for row in res_rows:
            requested = _as_naive_utc(row["human_requested_at"])
            resolved = _as_naive_utc(row["resolved_at"])
            if requested and resolved and resolved >= requested:
                durations.append((resolved - requested).total_seconds())
        avg_resolution = round(sum(durations) / len(durations), 1) if durations else None
        return {
            "new_sessions": int(new_sessions),
            "active_sessions": int(active),
            "messages_total": sum(by_role.values()),
            "messages_by_role": by_role,
            "handoffs": int(handoffs),
            "human_resolved": len(res_rows),
            "avg_resolution_seconds": avg_resolution,
        }
    finally:
        if own:
            connection.close()


def _loyalty(business_id, start_utc, end_utc, connection=None) -> dict:
    """Fidelización: puntos otorgados, canjes, cuentas y acciones de retención."""
    own = connection is None
    connection = connection or get_connection()
    try:
        earned = connection.execute(
            """SELECT COALESCE(SUM(delta), 0) AS pts, COUNT(*) AS n FROM points_ledger
               WHERE business_id = ? AND type = 'earn'
                 AND created_at >= ? AND created_at < ?""",
            (business_id, start_utc, end_utc),
        ).fetchone()
        redeemed = connection.execute(
            """SELECT COUNT(*) AS n, COALESCE(SUM(points_used), 0) AS pts FROM redemptions
               WHERE business_id = ? AND status = 'redeemed'
                 AND created_at >= ? AND created_at < ?""",
            (business_id, start_utc, end_utc),
        ).fetchone()
        accounts = connection.execute(
            "SELECT COUNT(*) AS n FROM loyalty_accounts WHERE business_id = ?", (business_id,)
        ).fetchone()["n"]
        act_rows = connection.execute(
            """SELECT action_type, COUNT(*) AS n FROM retention_actions
               WHERE business_id = ? AND created_at >= ? AND created_at < ?
               GROUP BY action_type""",
            (business_id, start_utc, end_utc),
        ).fetchall()
        return {
            "points_earned": int(earned["pts"]),
            "earn_events": int(earned["n"]),
            "redemptions": int(redeemed["n"]),
            "points_redeemed": int(redeemed["pts"]),
            "accounts": int(accounts),
            "retention_actions": {str(row["action_type"]): int(row["n"]) for row in act_rows},
        }
    finally:
        if own:
            connection.close()


# ============================================================
# Entrada principal
# ============================================================


def get_metrics(business_id, start, end, prev_start, prev_end, today=None) -> dict:
    """Calcula todas las métricas del panel para el rango [start, end].

    No filtra por origen de reserva ni calcula dinero u ocupación.
    """
    tz_name = _resolve_timezone(business_id)
    tz = ZoneInfo(tz_name)
    today = today or datetime.now(tz).date()

    connection = get_metrics_business_connection()
    try:
        counts = _status_counts(business_id, start, end, connection)
        prev_counts = _status_counts(business_id, prev_start, prev_end, connection)
        total = sum(counts.values())
        prev_total = sum(prev_counts.values())

        by_status = {status: counts.get(status, 0) for status in KNOWN_STATUSES}
        unknown = total - sum(by_status.values())
        prev_by_status = {status: prev_counts.get(status, 0) for status in KNOWN_STATUSES}

        cancel_rate = round(by_status["cancelled"] / total * 100, 1) if total else None
        no_show_base = by_status["completed"] + by_status["no_show"]
        absence_rate = round(by_status["no_show"] / no_show_base * 100, 1) if no_show_base else None

        start_utc, _ = _local_day_bounds_utc(start, tz_name)
        _, next_utc = _local_day_bounds_utc(end, tz_name)
        end_bound = next_utc

        services = _top_services(business_id, start, end, connection=connection)
        cells = _demand_cells(business_id, start, end, connection=connection)
        clients = _clients(business_id, start, end, today, connection=connection)
        chat = _chat(business_id, start_utc, end_bound, connection=connection)
        loyalty = _loyalty(business_id, start_utc, end_bound, connection=connection)
    finally:
        connection.close()

    # Demanda agregada para la plantilla (sin cargar turnos individuales).
    by_weekday = [0] * 7
    by_hour: dict[str, int] = {}
    for (weekday, bucket), count in cells.items():
        by_weekday[weekday] += count
        by_hour[bucket] = by_hour.get(bucket, 0) + count
    peak = max(cells.items(), key=lambda kv: kv[1], default=None)
    hours = sorted(by_hour)

    return {
        "summary": {
            "total": total,
            "by_status": by_status,
            "unknown": unknown,
            "cancel_rate": cancel_rate,
            "absence_rate": absence_rate,
        },
        "previous": {"total": prev_total, "by_status": prev_by_status},
        "variations": {
            "total": _variation(total, prev_total),
            **{
                status: _variation(by_status[status], prev_by_status[status])
                for status in KNOWN_STATUSES
            },
        },
        "services": services,
        "demand": {
            "cells": [
                {"weekday": weekday, "hour": bucket, "count": count}
                for (weekday, bucket), count in sorted(cells.items())
            ],
            "by_weekday": [
                {"weekday": index, "name": _WEEKDAY_NAMES[index], "count": by_weekday[index]}
                for index in range(7)
            ],
            "by_hour": [{"hour": hour, "count": by_hour[hour]} for hour in hours],
            "peak": (
                {
                    "weekday": peak[0][0],
                    "weekday_name": _WEEKDAY_NAMES[peak[0][0]],
                    "hour": peak[0][1],
                    "count": peak[1],
                }
                if peak
                else None
            ),
            "statuses": list(DEMAND_STATUSES),
        },
        "clients": clients,
        "chat": chat,
        "loyalty": loyalty,
        "omitted": list(OMITTED_METRICS),
    }
