"""Cola centralizada y persistente de tareas de notificación para el módulo
"Mi agenda y avisos".

Implementa un patrón durable outbox/inbox idéntico al usado por WhatsApp
(claim → process → mark processed/retry/failed), pero genérico para todos los
canales: email, WhatsApp, Google Calendar y asistente IA.

Garantías:
- Procesamiento idempotente: misma tarea no se ejecuta dos veces (idempotency_key).
- Reintentos con backoff exponencial acotado.
- Aislamiento multi-tenant estricto (business_id en cada fila).
- No hay programación por-worker: una sola fuente de verdad en la base de datos.
- Estados: queued → processing → sent/delivered/error/failed
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from database.database import get_connection

MAX_QUEUE_ATTEMPTS = 5
_RETRY_BASE_SECONDS = 60
_RETRY_MAX_SECONDS = 4 * 60 * 60

_VALID_STATUSES = frozenset({"queued", "processing", "sent", "delivered", "error", "failed"})
_VALID_CHANNELS = frozenset({"email", "whatsapp", "google_calendar", "ai_assistant"})


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _retry_iso(attempts: int) -> str:
    delay = min(_RETRY_MAX_SECONDS, _RETRY_BASE_SECONDS * (2 ** max(0, attempts - 1)))
    return (datetime.now(UTC) + timedelta(seconds=delay)).strftime("%Y-%m-%d %H:%M:%S")


def enqueue_notification_task(
    *,
    business_id: int,
    channel: str,
    notification_type: str,
    destination: str,
    subject: str | None,
    payload_encrypted: str,
    idempotency_key: str | None = None,
    scheduled_at: str | None = None,
) -> tuple[int, bool]:
    """Encola una tarea de notificación de forma idempotente.

    Devuelve (task_id, created). Si idempotency_key se proporciona y ya existe
    una tarea con esa clave para el mismo negocio, no se duplica.
    """
    business_id = _positive_business_id(business_id)
    if channel not in _VALID_CHANNELS:
        raise ValueError(f"Canal inválido: {channel}")
    if not destination or not isinstance(destination, str):
        raise ValueError("destination es obligatorio")
    if not payload_encrypted or not isinstance(payload_encrypted, str):
        raise ValueError("payload_encrypted es obligatorio")

    scheduled = scheduled_at or _now_iso()
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            INSERT INTO notification_queue
                (business_id, channel, notification_type, destination, subject,
                 payload_encrypted, idempotency_key, status, scheduled_at,
                 created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)
            ON CONFLICT (business_id, idempotency_key) DO NOTHING
            """,
            (
                business_id,
                channel,
                notification_type[:64],
                destination[:255],
                subject[:255] if subject else None,
                payload_encrypted,
                idempotency_key[:128] if idempotency_key else None,
                scheduled,
                _now_iso(),
                _now_iso(),
            ),
        )
        created = cursor.rowcount == 1
        connection.commit()
        row = connection.execute(
            """
            SELECT id FROM notification_queue
            WHERE business_id = ? AND idempotency_key = ?
            ORDER BY id DESC LIMIT 1
            """,
            (business_id, idempotency_key[:128] if idempotency_key else ""),
        ).fetchone()
        if row is None:
            # Sin idempotency_key o conflict: recuperar por los datos exactos
            row = connection.execute(
                """
                SELECT id FROM notification_queue
                WHERE business_id = ? AND channel = ? AND notification_type = ?
                  AND destination = ? AND created_at = ?
                ORDER BY id DESC LIMIT 1
                """,
                (business_id, channel, notification_type[:64], destination[:255], _now_iso()),
            ).fetchone()
        if row is None:
            raise RuntimeError("No se pudo recuperar la tarea encolada")
        return int(row["id"]), created
    finally:
        connection.close()


def claim_next_queued_task() -> dict[str, Any] | None:
    """Toma de forma segura la próxima tarea lista para procesar.

    Devuelve un dict con los datos de la tarea o None si no hay nada listo.
    La tarea pasa a estado 'processing' de forma atómica.
    """
    connection = get_connection()
    now = _now_iso()
    try:
        row = connection.execute(
            """
            SELECT id, business_id, channel, notification_type, destination,
                   subject, payload_encrypted, idempotency_key, status, attempts,
                   scheduled_at, created_at
            FROM notification_queue
            WHERE status = 'queued'
              AND (scheduled_at IS NULL OR scheduled_at <= ?)
            ORDER BY scheduled_at ASC, id ASC
            LIMIT 1
            """,
            (now,),
        ).fetchone()
        if row is None:
            return None
        cursor = connection.execute(
            """
            UPDATE notification_queue
            SET status = 'processing', attempts = attempts + 1, updated_at = ?
            WHERE id = ? AND status = 'queued'
            """,
            (now, row["id"]),
        )
        connection.commit()
        if cursor.rowcount != 1:
            return None
        updated = connection.execute(
            """
            SELECT id, business_id, channel, notification_type, destination,
                   subject, payload_encrypted, idempotency_key, status, attempts,
                   scheduled_at, created_at, updated_at
            FROM notification_queue
            WHERE id = ?
            """,
            (row["id"],),
        ).fetchone()
        if updated is None:
            return None
        return dict(updated)
    finally:
        connection.close()


def mark_task_sent(task_id: int, delivered_at: str | None = None) -> bool:
    """Marca una tarea como enviada (opcionalmente entregada)."""
    return _finalize_task(task_id, "sent", delivered_at)


def mark_task_delivered(task_id: int) -> bool:
    """Marca una tarea como entregada."""
    return _finalize_task(task_id, "delivered")


def mark_task_error(task_id: int, error_message: str, attempts: int) -> str:
    """Marca una tarea como error (reintentable) o fallida definitiva.

    Devuelve el nuevo estado: 'error' o 'failed'.
    """
    new_status = "failed" if attempts >= MAX_QUEUE_ATTEMPTS else "error"
    next_retry = None if new_status == "failed" else _retry_iso(attempts)
    connection = get_connection()
    try:
        connection.execute(
            """
            UPDATE notification_queue
            SET status = ?, error_message = ?, next_retry_at = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (new_status, error_message[:500], next_retry, task_id),
        )
        connection.commit()
        return new_status
    finally:
        connection.close()


def requeue_errored_tasks(business_id: int | None = None) -> int:
    """Vuelve a poner en cola las tareas en estado 'error' cuyo retry ya venció.

    Devuelve el número de tareas reencoladas. Útil para ejecutar periódicamente.
    """
    connection = get_connection()
    now = _now_iso()
    try:
        cursor = connection.execute(
            """
            UPDATE notification_queue
            SET status = 'queued', next_retry_at = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE status = 'error'
              AND next_retry_at IS NOT NULL
              AND next_retry_at <= ?
              AND business_id = COALESCE(?, business_id)
            """,
            (now, business_id),
        )
        connection.commit()
        return cursor.rowcount
    finally:
        connection.close()


def get_queue_stats(business_id: int) -> dict[str, Any]:
    """Devuelve estadísticas de la cola para un comercio."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT status, COUNT(*) AS c
            FROM notification_queue
            WHERE business_id = ?
            GROUP BY status
            """,
            (business_id,),
        ).fetchall()
        stats = {r["status"]: r["c"] for r in rows}
        return {
            "business_id": business_id,
            "queued": stats.get("queued", 0),
            "processing": stats.get("processing", 0),
            "sent": stats.get("sent", 0),
            "delivered": stats.get("delivered", 0),
            "error": stats.get("error", 0),
            "failed": stats.get("failed", 0),
            "total": sum(stats.values()),
        }
    finally:
        connection.close()


def _finalize_task(task_id: int, status: str, delivered_at: str | None = None) -> bool:
    if status not in ("sent", "delivered"):
        raise ValueError(f"Estado final inválido: {status}")
    connection = get_connection()
    try:
        connection.execute(
            """
            UPDATE notification_queue
            SET status = ?, updated_at = CURRENT_TIMESTAMP,
                delivered_at = COALESCE(?, delivered_at)
            WHERE id = ? AND status = 'processing'
            """,
            (status, delivered_at, task_id),
        )
        connection.commit()
        return True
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
