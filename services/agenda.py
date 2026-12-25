"""Servicios del módulo "Mi agenda y avisos".

Provee datos para el dashboard del comerciante, resumen de citas del día,
estado de canales de notificación y acceso rápido al asistente IA y descargas.

Todas las funciones están scoped por business_id (multi-tenant estricto).
Ninguna función modifica datos de producción salvo configuración propia del
comercio (canales, reportes, conexión Google Calendar, asistente IA).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from database.database import get_connection


def get_dashboard_summary(business_id: int) -> dict[str, Any]:
    """Devuelve el resumen del dashboard para un comercio.

    Incluye:
    - total_appointments_today
    - confirmed_today
    - pending_today
    - cancelled_today
    - next_appointment (próxima cita futura)
    - channels (estado de cada canal de notificación)
    - ai_assistant_enabled
    """
    business_id = _positive_business_id(business_id)
    today = date.today().isoformat()
    now_iso = datetime.now().isoformat(sep=" ", timespec="seconds")

    connection = get_connection()
    try:
        # Nombre del negocio
        business_row = connection.execute(
            """
            SELECT business_name FROM business_settings WHERE business_id = ?
            """,
            (business_id,),
        ).fetchone()
        business_name = business_row["business_name"] if business_row else "Mi negocio"

        # Citas de hoy
        today_rows = connection.execute(
            """
            SELECT id, customer_name, service, appointment_date, appointment_time,
                   status
            FROM appointments
            WHERE business_id = ? AND appointment_date = ?
            ORDER BY appointment_time ASC
            """,
            (business_id, today),
        ).fetchall()

        # Próxima cita futura (después de hoy o después de ahora hoy)
        next_row = connection.execute(
            """
            SELECT id, customer_name, service, appointment_date, appointment_time,
                   status
            FROM appointments
            WHERE business_id = ?
              AND (appointment_date > ? OR (appointment_date = ? AND appointment_time > ?))
            ORDER BY appointment_date ASC, appointment_time ASC
            LIMIT 1
            """,
            (business_id, today, today, now_iso[11:19]),
        ).fetchone()

        # Conteo por estado hoy
        confirmed = sum(1 for r in today_rows if r["status"] == "confirmed")
        pending = sum(1 for r in today_rows if r["status"] == "pending")
        cancelled = sum(1 for r in today_rows if r["status"] == "cancelled")

        # Estado de canales
        channels = _get_channel_statuses(connection, business_id)

        # Configuración del asistente IA
        ai_enabled = _is_ai_assistant_enabled(connection, business_id)

        return {
            "business_id": business_id,
            "business_name": business_name,
            "date": today,
            "total_appointments_today": len(today_rows),
            "confirmed_today": confirmed,
            "pending_today": pending,
            "cancelled_today": cancelled,
            "next_appointment": _row_to_appointment_dict(next_row) if next_row else None,
            "appointments_today": [_row_to_appointment_dict(r) for r in today_rows],
            "channels": channels,
            "ai_assistant_enabled": ai_enabled,
        }
    finally:
        connection.close()


def get_today_appointments(business_id: int) -> list[dict[str, Any]]:
    """Lista todas las citas de hoy para un comercio."""
    business_id = _positive_business_id(business_id)
    today = date.today().isoformat()

    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT id, customer_name, service, appointment_date, appointment_time,
                   status, phone, customer_email
            FROM appointments
            WHERE business_id = ? AND appointment_date = ?
            ORDER BY appointment_time ASC
            """,
            (business_id, today),
        ).fetchall()
        return [_row_to_appointment_dict(r) for r in rows]
    finally:
        connection.close()


def get_channel_statuses(business_id: int) -> list[dict[str, Any]]:
    """Devuelve el estado de todos los canales de notificación del comercio."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        return _get_channel_statuses(connection, business_id)
    finally:
        connection.close()


def _get_channel_statuses(connection, business_id: int) -> list[dict[str, Any]]:
    """Lectura interna de estados de canales (requiere conexión abierta)."""
    channels = ["email", "whatsapp", "google_calendar", "ai_assistant"]
    result = []
    for channel in channels:
        row = connection.execute(
            """
            SELECT enabled, config_encrypted, updated_at
            FROM notification_channels
            WHERE business_id = ? AND channel = ?
            """,
            (business_id, channel),
        ).fetchone()
        result.append(
            {
                "channel": channel,
                "enabled": bool(row["enabled"]) if row else False,
                "configured": bool(row and row["config_encrypted"]),
                "updated_at": row["updated_at"] if row else None,
            }
        )
    return result


def _is_ai_assistant_enabled(connection, business_id: int) -> bool:
    """Verifica si el asistente IA está habilitado para el comercio."""
    row = connection.execute(
        """
        SELECT enabled FROM ai_assistant_config WHERE business_id = ?
        """,
        (business_id,),
    ).fetchone()
    return bool(row["enabled"]) if row else False


def get_notification_history(
    business_id: int, *, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    """Devuelve el historial de notificaciones del comercio con paginación."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT id, channel, notification_type, destination, subject, status,
                   error_message, retry_count, sent_at, delivered_at, created_at
            FROM notification_history
            WHERE business_id = ?
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            """,
            (business_id, limit, offset),
        ).fetchall()
        total = connection.execute(
            """
            SELECT COUNT(*) AS c FROM notification_history WHERE business_id = ?
            """,
            (business_id,),
        ).fetchone()["c"]
        return {
            "items": [
                {
                    "id": r["id"],
                    "channel": r["channel"],
                    "notification_type": r["notification_type"],
                    "destination": r["destination"],
                    "subject": r["subject"],
                    "status": r["status"],
                    "error_message": r["error_message"],
                    "retry_count": r["retry_count"],
                    "sent_at": r["sent_at"],
                    "delivered_at": r["delivered_at"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        }
    finally:
        connection.close()


def get_scheduled_reports(business_id: int) -> dict[str, Any] | None:
    """Devuelve la configuración de reportes programados del comercio."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, report_type, frequency, delivery_time, timezone,
                   recipient_email, recipient_whatsapp, enabled,
                   last_sent_at, next_send_at, created_at, updated_at
            FROM scheduled_reports
            WHERE business_id = ?
            """,
            (business_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "report_type": row["report_type"],
            "frequency": row["frequency"],
            "delivery_time": str(row["delivery_time"]),
            "timezone": row["timezone"],
            "recipient_email": row["recipient_email"],
            "recipient_whatsapp": row["recipient_whatsapp"],
            "enabled": bool(row["enabled"]),
            "last_sent_at": row["last_sent_at"],
            "next_send_at": row["next_send_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    finally:
        connection.close()


def upsert_scheduled_reports(
    business_id: int,
    *,
    report_type: str,
    frequency: str,
    delivery_time: str,
    timezone: str,
    recipient_email: str | None,
    recipient_whatsapp: str | None,
    enabled: bool,
) -> dict[str, Any] | None:
    """Crea o actualiza la configuración de reportes programados."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        existing = connection.execute(
            "SELECT id FROM scheduled_reports WHERE business_id = ?", (business_id,)
        ).fetchone()
        now = datetime.now().isoformat(sep=" ", timespec="seconds")
        if existing:
            connection.execute(
                """
                UPDATE scheduled_reports
                SET report_type = ?, frequency = ?, delivery_time = ?, timezone = ?,
                    recipient_email = ?, recipient_whatsapp = ?, enabled = ?,
                    updated_at = ?
                WHERE business_id = ?
                """,
                (
                    report_type,
                    frequency,
                    delivery_time,
                    timezone,
                    recipient_email,
                    recipient_whatsapp,
                    1 if enabled else 0,
                    now,
                    business_id,
                ),
            )
        else:
            connection.execute(
                """
                INSERT INTO scheduled_reports
                    (business_id, report_type, frequency, delivery_time, timezone,
                     recipient_email, recipient_whatsapp, enabled, next_send_at,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    business_id,
                    report_type,
                    frequency,
                    delivery_time,
                    timezone,
                    recipient_email,
                    recipient_whatsapp,
                    1 if enabled else 0,
                    _compute_next_send(frequency, delivery_time, timezone),
                    now,
                    now,
                ),
            )
        connection.commit()
        return get_scheduled_reports(business_id)
    finally:
        connection.close()


def _compute_next_send(frequency: str, delivery_time: str, timezone: str) -> str:
    """Calcula la próxima fecha de envío de un reporte programado."""
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(timezone)
    now = datetime.now(tz)
    hour, minute = map(int, delivery_time.split(":"))
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        if frequency == "daily":
            candidate += timedelta(days=1)
        else:  # weekly
            candidate += timedelta(weeks=1)
    return candidate.isoformat(sep=" ", timespec="seconds")


def get_google_calendar_connection(business_id: int) -> dict[str, Any] | None:
    """Devuelve la conexión Google Calendar del comercio (sin tokens en texto)."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, google_calendar_id, token_expires_at, scope, sync_enabled, last_sync_at, sync_error,
                   created_at, updated_at
            FROM google_calendar_connections
            WHERE business_id = ?
            """,
            (business_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "google_calendar_id": row["google_calendar_id"],
            "sync_enabled": bool(row["sync_enabled"]),
            "last_sync_at": row["last_sync_at"],
            "sync_error": row["sync_error"],
            "token_expires_at": row["token_expires_at"],
            "scope": row["scope"],
            "connected": bool(row["google_calendar_id"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    finally:
        connection.close()


def get_ai_assistant_config(business_id: int) -> dict[str, Any] | None:
    """Devuelve la configuración del asistente IA del comercio."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, enabled, system_prompt_override, read_only_mode,
                   allowed_tools, created_at, updated_at
            FROM ai_assistant_config
            WHERE business_id = ?
            """,
            (business_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "enabled": bool(row["enabled"]),
            "system_prompt_override": row["system_prompt_override"],
            "read_only_mode": bool(row["read_only_mode"]),
            "allowed_tools": row["allowed_tools"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    finally:
        connection.close()


def _positive_business_id(business_id: int) -> int:
    try:
        bid = int(business_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("business_id debe ser entero positivo") from exc
    if bid <= 0:
        raise ValueError("business_id debe ser entero positivo")
    return bid


def _row_to_appointment_dict(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "customer_name": row["customer_name"],
        "service": row["service"],
        "appointment_date": row["appointment_date"],
        "appointment_time": row["appointment_time"],
        "appointment_end": row["appointment_end"] if "appointment_end" in row.keys() else None,
        "status": row["status"],
        "professional": row["professional"] if "professional" in row.keys() else None,
        "customer_phone": row["phone"] if "phone" in row.keys() else None,
        "customer_email": row["customer_email"] if "customer_email" in row.keys() else None,
    }
