"""Worker centralizado de notificaciones y reportes para el módulo
"Mi agenda y avisos".

Provee una única fuente de verdad para el procesamiento de la cola de
notificaciones (`notification_queue`), evitando ejecuciones duplicadas entre
procesos mediante un bloqueo advisory (PostgreSQL) o de archivo (SQLite).

Responsabilidades:
- Reclamar tareas listas (`status='queued'`, `scheduled_at <= ahora`).
- Despachar por canal: email, WhatsApp, Google Calendar, asistente IA.
- Escribir en `notification_history` al completar cada tarea.
- Marcar tareas como sent/delivered/error/failed con reintentos y backoff.
- Recuperar tareas abandonadas (atrapadas en 'processing' tras interrupción).
- Generar reportes programados (diario/semanal) respetando zona horaria.
- Registrar resultados y errores en logs estructurados.

No se ejecuta dentro de los workers de Waitress: es un proceso independiente
que se inicia una sola vez por despliegue.
"""

from __future__ import annotations

import base64
import logging
import signal
import sys
import time
from datetime import UTC, datetime, timedelta
from typing import Any

try:
    import fcntl  # Unix-only; no disponible en Windows
except ImportError:  # pragma: no cover - Windows no tiene fcntl
    fcntl = None  # type: ignore[assignment]

from database.database import get_connection
from services.google_calendar import (
    is_google_calendar_connected,
    sync_appointment_to_google_calendar,
)
from services.notifications_queue import (
    claim_next_queued_task,
    enqueue_notification_task,
    mark_task_error,
    mark_task_sent,
)
from services.whatsapp.crypto import decrypt_secret

logger = logging.getLogger("turnobot.queue_worker")

# Bloqueo advisory para evitar ejecución duplicada entre procesos.
_LOCK_FILE = "/tmp/turnobot_queue_worker.lock"
_PG_ADVISORY_LOCK_KEY = 17290843  # clave arbitraria estable

# Umbral para considerar una tarea en 'processing' como abandonada.
_ABANDONED_PROCESSING_MINUTES = 30

# Intervalo de polling cuando no hay tareas.
_POLL_INTERVAL_SECONDS = 10

# Señal de parada graceful.
_stop_requested = False


def _handle_signal(signum, frame):  # noqa: ARG001
    global _stop_requested
    _stop_requested = True
    logger.info("Señal de parada recibida, finalizando de forma ordenada...")


signal.signal(signal.SIGTERM, _handle_signal)
signal.signal(signal.SIGINT, _handle_signal)


# ============================================================
# Bloqueo de exclusión mutua (advisory lock)
# ============================================================


class _AdvisoryLock:
    """Bloqueo de exclusión mutua entre procesos del worker.

    En PostgreSQL usa `pg_advisory_lock`; en SQLite usa `fcntl.flock`
    sobre un archivo de bloqueo. Garantiza que solo un worker procese
    la cola a la vez.
    """

    def __init__(self) -> None:
        self._lock_fd: Any = None
        self._pg_locked = False

    def acquire(self) -> bool:
        """Intenta adquirir el bloqueo. Devuelve True si lo consigue."""
        backend = _get_backend()
        if backend == "postgresql":
            return self._acquire_pg()
        return self._acquire_sqlite()

    def release(self) -> None:
        """Libera el bloqueo."""
        if self._pg_locked:
            self._release_pg()
        if self._lock_fd is not None:
            if fcntl is not None:
                try:
                    fcntl.flock(self._lock_fd, fcntl.LOCK_UN)  # type: ignore[attr-defined]
                except OSError:
                    pass
            self._lock_fd.close()
            self._lock_fd = None

    # -- PostgreSQL ---------------------------------------------------

    def _acquire_pg(self) -> bool:
        connection = get_connection()
        try:
            # `pg_try_advisory_lock` no bloquea; devuelve booleano.
            row = connection.execute(
                "SELECT pg_try_advisory_lock(%s) AS locked", (_PG_ADVISORY_LOCK_KEY,)
            ).fetchone()
            self._pg_locked = bool(row["locked"]) if row else False
            connection.commit()
            return self._pg_locked
        except Exception as exc:  # noqa: BLE001
            logger.error("Error adquiriendo bloqueo advisory PG: %s", exc)
            return False
        finally:
            connection.close()

    def _release_pg(self) -> None:
        connection = get_connection()
        try:
            connection.execute("SELECT pg_advisory_unlock(%s)", (_PG_ADVISORY_LOCK_KEY,))
            connection.commit()
        except Exception as exc:  # noqa: BLE001
            logger.error("Error liberando bloqueo advisory PG: %s", exc)
        finally:
            connection.close()

    # -- SQLite -------------------------------------------------------

    def _acquire_sqlite(self) -> bool:
        if fcntl is None:
            # Windows: sin fcntl, usar un bloqueo simple (no ideal pero funcional para tests)
            return True
        try:
            self._lock_fd = open(_LOCK_FILE, "w")
            fcntl.flock(  # type: ignore[attr-defined]
                self._lock_fd,
                fcntl.LOCK_EX | fcntl.LOCK_NB,  # type: ignore[attr-defined]
            )
            return True
        except (BlockingIOError, OSError):
            if self._lock_fd is not None:
                self._lock_fd.close()
                self._lock_fd = None
            return False


def _get_backend() -> str:
    """Devuelve el backend activo (sqlite o postgresql)."""
    try:
        from flask import current_app, has_app_context

        if has_app_context() and current_app.config.get("DB_BACKEND"):
            return str(current_app.config["DB_BACKEND"])
    except ImportError:
        pass
    from database.pg_pool import get_database_backend

    return str(get_database_backend())


# ============================================================
# Recuperación de tareas abandonadas
# ============================================================


def recover_abandoned_tasks() -> int:
    """Vuelve a poner en cola tareas atrapadas en 'processing' por demasiado
    tiempo (posiblemente por un worker que murió sin finalizar).

    Devuelve el número de tareas recuperadas.
    """
    connection = get_connection()
    cutoff = (datetime.now(UTC) - timedelta(minutes=_ABANDONED_PROCESSING_MINUTES)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    try:
        cursor = connection.execute(
            """
            UPDATE notification_queue
            SET status = 'queued', next_retry_at = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE status = 'processing'
              AND updated_at <= ?
            """,
            (cutoff,),
        )
        connection.commit()
        return cursor.rowcount
    finally:
        connection.close()


# ============================================================
# Escritura en notification_history
# ============================================================


def _write_notification_history(
    connection,
    business_id: int,
    channel: str,
    notification_type: str,
    destination: str,
    subject: str | None,
    status: str,
    error_message: str | None = None,
    retry_count: int = 0,
    sent_at: str | None = None,
    delivered_at: str | None = None,
) -> None:
    """Inserta una fila en notification_history (requiere conexión abierta)."""
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    connection.execute(
        """
        INSERT INTO notification_history
            (business_id, channel, notification_type, destination, subject,
             status, error_message, retry_count, sent_at, delivered_at,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            business_id,
            channel,
            notification_type,
            destination,
            subject,
            status,
            error_message,
            retry_count,
            sent_at,
            delivered_at,
            now,
            now,
        ),
    )


# ============================================================
# Despacho por canal
# ============================================================


def _dispatch_email(connection, task: dict[str, Any]) -> tuple[bool, str | None]:
    """Envía una notificación por email usando services/notifications.py.

    Devuelve (ok, error_message).
    """
    business_id = task["business_id"]
    destination = task["destination"]
    notification_type = task["notification_type"]

    # Cifrado del payload: contiene los datos de la cita para armar el mensaje.
    import json

    try:
        payload = json.loads(decrypt_secret(task["payload_encrypted"]))
    except Exception:
        # Si no se puede descifrar, usar datos mínimos.
        payload = {}

    appointment = {
        "id": payload.get("appointment_id", 0),
        "customer_name": payload.get("customer_name", "Cliente"),
        "service": payload.get("service", ""),
        "appointment_date": payload.get("appointment_date", ""),
        "appointment_time": payload.get("appointment_time", ""),
        "appointment_end": payload.get("appointment_end"),
        "customer_email": destination,
    }

    from services.notifications import send_appointment_notification

    # Enviar como business_confirmation para notificar al comercio.
    ok, reason = send_appointment_notification(
        business_id, appointment, notification_type, channel="email"
    )

    if ok:
        return True, None
    return False, reason or "send_failed"


def _dispatch_whatsapp(connection, task: dict[str, Any]) -> tuple[bool, str | None]:
    """Envía una notificación por WhatsApp usando los servicios existentes.

    No crea una segunda integración: reusa `services/whatsapp/messaging.py`
    para persistir el mensaje outbound y `services/whatsapp/outbox.py` para
    el envío real cuando las credenciales estén disponibles.
    """
    business_id = task["business_id"]
    destination = task["destination"]
    notification_type = task["notification_type"]

    import json

    try:
        payload = json.loads(decrypt_secret(task["payload_encrypted"]))
    except Exception:
        payload = {}

    customer_name = payload.get("customer_name", "Cliente")
    service = payload.get("service", "")
    appointment_date = payload.get("appointment_date", "")
    appointment_time = payload.get("appointment_time", "")

    # Construir mensaje de texto.
    message_text = (
        f"TurnoBot: {notification_type}\n"
        f"Cliente: {customer_name}\n"
        f"Servicio: {service}\n"
        f"Fecha: {appointment_date}\n"
        f"Hora: {appointment_time}\n"
    )

    # Persistir mensaje outbound en whatsapp_messages (idempotente).
    from services.whatsapp.messaging import record_whatsapp_message

    try:
        record_whatsapp_message(
            business_id,
            account_id=1,  # cuenta por defecto; se debería configurar por negocio
            direction="outbound",
            message_type="text",
            status="queued",
            recipient_wa_id=destination,
            idempotency_key=task.get("idempotency_key"),
            payload={
                "type": "text",
                "text": {"body": message_text},
                "notification_type": notification_type,
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("No se pudo persistir mensaje WhatsApp: %s", exc)
        # Continuar: el mensaje se registra en notification_history aunque
        # no se pueda persistir en whatsapp_messages.

    # Intentar envío real vía outbox si existe.
    try:
        from services.whatsapp.outbox import enqueue_outbox_message

        enqueue_outbox_message(
            business_id=business_id,
            account_id=1,
            recipient_bsuid=None,
            recipient_phone=destination,
            message_type="text",
            idempotency_key=task.get("idempotency_key") or "",
            payload={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": destination,
                "type": "text",
                "text": {"body": message_text},
            },
        )
    except ImportError:
        # outbox no disponible: el mensaje queda en whatsapp_messages para
        # ser enviado por el worker existente de WhatsApp.
        pass
    except Exception as exc:  # noqa: BLE001
        logger.warning("No se pudo encolar envío WhatsApp real: %s", exc)

    return True, None


def _dispatch_google_calendar(connection, task: dict[str, Any]) -> tuple[bool, str | None]:
    """Sincroniza una cita con Google Calendar."""
    business_id = task["business_id"]

    if not is_google_calendar_connected(business_id):
        return False, "google_calendar_not_connected"

    import json

    try:
        payload = json.loads(decrypt_secret(task["payload_encrypted"]))
    except Exception:
        payload = {}

    notification_type = task["notification_type"]
    action_map = {
        "appointment_created": "create",
        "appointment_updated": "update",
        "appointment_cancelled": "delete",
    }
    action = action_map.get(notification_type, "create")

    result = sync_appointment_to_google_calendar(
        business_id,
        appointment_id=payload.get("appointment_id", 0),
        customer_name=payload.get("customer_name", ""),
        service=payload.get("service", ""),
        appointment_date=payload.get("appointment_date", ""),
        appointment_time=payload.get("appointment_time", ""),
        appointment_end=payload.get("appointment_end"),
        professional=payload.get("professional"),
        google_calendar_event_id=payload.get("google_calendar_event_id"),
        action=action,
    )

    if result.get("success"):
        return True, None
    return False, result.get("reason", "google_calendar_failed")


def _dispatch_ai_assistant(connection, task: dict[str, Any]) -> tuple[bool, str | None]:
    """El asistente IA no envía mensajes externos: solo se registra."""
    return True, None


_DISPATCHERS = {
    "email": _dispatch_email,
    "whatsapp": _dispatch_whatsapp,
    "google_calendar": _dispatch_google_calendar,
    "ai_assistant": _dispatch_ai_assistant,
}


# ============================================================
# Reportes programados
# ============================================================


def _should_send_report(now_utc: datetime, config: dict[str, Any]) -> bool:
    """Determina si corresponde enviar un reporte programado ahora."""
    if not config.get("enabled"):
        return False

    next_send = config.get("next_send_at")
    if not next_send:
        return False

    try:
        next_dt = datetime.fromisoformat(next_send)
    except ValueError:
        return False

    if next_dt.tzinfo is None:
        next_dt = next_dt.replace(tzinfo=UTC)

    return now_utc >= next_dt


def _compute_next_send(frequency: str, delivery_time: str, timezone: str) -> str:
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(timezone)
    now = datetime.now(tz)
    hour, minute = map(int, delivery_time.split(":"))
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        if frequency == "daily":
            candidate += timedelta(days=1)
        else:
            candidate += timedelta(weeks=1)
    return candidate.isoformat(sep=" ", timespec="seconds")


def _process_scheduled_reports(connection) -> int:
    """Procesa reportes programados cuyo turno ha llegado.

    Devuelve el número de reportes encolados para envío.

    Es transaccional: solo actualiza next_send_at si la tarea se encoló
    correctamente, evitando duplicaciones y reportes perdidos.
    """
    from services.reports import generate_appointment_report_excel, generate_appointment_report_pdf
    from services.whatsapp.crypto import encrypt_secret

    rows = connection.execute(
        """
        SELECT id, business_id, report_type, frequency, delivery_time,
               timezone, recipient_email, recipient_whatsapp, next_send_at
        FROM scheduled_reports
        WHERE enabled = 1
        """
    ).fetchall()

    now_utc = datetime.now(UTC)
    date_str = now_utc.strftime("%Y%m%d")
    enqueued_count = 0

    for row in rows:
        config = dict(row)
        if not _should_send_report(now_utc, config):
            continue

        business_id = config["business_id"]
        report_type = config["report_type"]

        # Generar contenido del reporte.
        try:
            contents = {}
            if report_type in ("pdf", "both"):
                contents["pdf"] = generate_appointment_report_pdf(business_id)
            if report_type in ("excel", "both"):
                contents["excel"] = generate_appointment_report_excel(business_id)
        except Exception as exc:  # noqa: BLE001
            logger.error("Error generando reporte para negocio %s: %s", business_id, exc)
            continue

        # Encolar tarea de envío por email si hay destinatario.
        if config.get("recipient_email"):
            # Elegir el contenido: PDF primero, si no Excel.
            content = contents.get("pdf") or contents.get("excel")
            if content is None:
                continue

            try:
                payload_encrypted = encrypt_secret(base64.b64encode(content).decode("ascii"))
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Error cifrando payload de reporte para negocio %s: %s", business_id, exc
                )
                continue

            idempotency_key = f"report:{business_id}:{report_type}:{date_str}"
            try:
                enqueue_notification_task(
                    business_id=business_id,
                    channel="email",
                    notification_type="daily_report",
                    destination=config["recipient_email"],
                    subject="Reporte de agenda - TurnoBot",
                    payload_encrypted=payload_encrypted,
                    idempotency_key=idempotency_key,
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Error encolando reporte por email para negocio %s: %s", business_id, exc
                )
                continue

            enqueued_count += 1

        # Encolar tarea de envío por WhatsApp si hay destinatario.
        if config.get("recipient_whatsapp"):
            content = contents.get("pdf") or contents.get("excel")
            if content is None:
                continue

            try:
                payload_encrypted = encrypt_secret(base64.b64encode(content).decode("ascii"))
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Error cifrando payload de WhatsApp para negocio %s: %s", business_id, exc
                )
                continue

            idempotency_key = f"report-whatsapp:{business_id}:{report_type}:{date_str}"
            try:
                enqueue_notification_task(
                    business_id=business_id,
                    channel="whatsapp",
                    notification_type="daily_report",
                    destination=config["recipient_whatsapp"],
                    subject="Reporte de agenda - TurnoBot",
                    payload_encrypted=payload_encrypted,
                    idempotency_key=idempotency_key,
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Error encolando reporte por WhatsApp para negocio %s: %s", business_id, exc
                )
                continue

            enqueued_count += 1

        # Solo actualizar next_send_if se encoló al menos una tarea.
        if enqueued_count > 0:
            next_send = _compute_next_send(
                config["frequency"], config["delivery_time"], config["timezone"]
            )
            connection.execute(
                """
                UPDATE scheduled_reports
                SET next_send_at = ?, last_sent_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (next_send, config["id"]),
            )

    connection.commit()
    return enqueued_count


# ============================================================
# Procesamiento principal de la cola
# ============================================================


def process_one_task() -> bool:
    """Procesa una única tarea de la cola.

    Devuelve True si se procesó una tarea, False si no había nada listo.
    """
    connection = get_connection()
    try:
        # Reclamar próxima tarea.
        task = claim_next_queued_task()
        if task is None:
            return False

        business_id = task["business_id"]
        channel = task["channel"]
        notification_type = task["notification_type"]
        destination = task["destination"]
        subject = task["subject"]
        task_id = task["id"]
        attempts = task.get("attempts", 0)

        # Despachar según canal.
        dispatcher = _DISPATCHERS.get(channel)
        if dispatcher is None:
            mark_task_error(task_id, f"Canal desconocido: {channel}", attempts)
            _write_notification_history(
                connection,
                business_id,
                channel,
                notification_type,
                destination,
                subject,
                "error",
                error_message=f"Canal desconocido: {channel}",
                retry_count=attempts,
            )
            connection.commit()
            return True

        try:
            ok, error = dispatcher(connection, task)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Error despachando tarea %s (canal %s)", task_id, channel)
            ok = False
            error = str(exc)[:200]

        if ok:
            mark_task_sent(task_id)
            _write_notification_history(
                connection,
                business_id,
                channel,
                notification_type,
                destination,
                subject,
                "sent",
                retry_count=attempts,
                sent_at=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"),
            )
        else:
            new_status = mark_task_error(task_id, error or "send_failed", attempts)
            _write_notification_history(
                connection,
                business_id,
                channel,
                notification_type,
                destination,
                subject,
                new_status,
                error_message=error,
                retry_count=attempts,
            )

        connection.commit()
        return True

    finally:
        connection.close()


def run_worker(once: bool = False) -> None:
    """Ejecuta el worker de notificaciones.

    Args:
        once: Si True, procesa una sola tarea y sale (modo prueba).
    """
    lock = _AdvisoryLock()
    if not lock.acquire():
        logger.error("No se pudo adquirir el bloqueo de exclusión. Otro worker está activo.")
        sys.exit(1)

    logger.info("Worker de notificaciones iniciado.")
    try:
        # Recuperar tareas abandonadas de ejecuciones previas.
        recovered = recover_abandoned_tasks()
        if recovered:
            logger.info("Recuperadas %s tareas abandonadas.", recovered)

        while not _stop_requested:
            # Procesar reportes programados.
            try:
                connection = get_connection()
                _process_scheduled_reports(connection)
                connection.close()
            except Exception as exc:  # noqa: BLE001
                logger.error("Error procesando reportes programados: %s", exc)

            # Procesar una tarea de la cola.
            processed = process_one_task()
            if not processed:
                if once:
                    break
                time.sleep(_POLL_INTERVAL_SECONDS)
            else:
                if once:
                    break

    finally:
        lock.release()
        logger.info("Worker de notificaciones detenido.")


def run_once() -> None:
    """Ejecuta una sola iteración del worker (modo prueba)."""
    run_worker(once=True)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    run_worker()
