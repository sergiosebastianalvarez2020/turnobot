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
import os
import signal
import stat
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Thread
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
from services.google_calendar_hybrid import process_hybrid_calendar
from services.google_calendar_outbox import process_calendar_outbox
from services.notifications_queue import (
    MAX_QUEUE_ATTEMPTS,
    claim_next_queued_task,
    enqueue_notification_task,
    mark_task_error,
    mark_task_sent,
    requeue_errored_tasks,
)
from services.password_reset_queue import (
    process_one_password_reset,
    recover_abandoned_password_resets,
)
from services.whatsapp.crypto import decrypt_secret

logger = logging.getLogger("turnobot.queue_worker")

# Bloqueo advisory para evitar ejecución duplicada entre procesos.
_PG_ADVISORY_LOCK_KEY = 17290843  # clave arbitraria estable
_LOCK_FILE_NAME = "turnobot_queue_worker.lock"


def _resolve_runtime_dir() -> Path:
    """Resuelve un directorio privado de runtime para el lock file.

    Prioridad: TURNOBOT_RUNTIME_DIR, RUNTIME_DIRECTORY/STATE_DIRECTORY
    (systemd), XDG_RUNTIME_DIR/turnobot, y por último un directorio
    por usuario fuera de /tmp. No usa directorios públicos compartidos.
    """
    for key in ("TURNOBOT_RUNTIME_DIR", "RUNTIME_DIRECTORY", "STATE_DIRECTORY"):
        value = os.environ.get(key)
        if value:
            return Path(value.split(os.pathsep)[0].strip())

    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        return Path(xdg_runtime) / "turnobot"

    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "turnobot" / "run"

    return Path.home() / ".local" / "state" / "turnobot"


def _ensure_private_runtime_dir(path: Path) -> Path:
    """Crea/valida un directorio privado de runtime.

    Rechaza symlinks y directorios con permisos/pertenencia inseguros.
    """
    if os.path.lexists(path) and path.is_symlink():
        raise RuntimeError(f"Runtime dir inseguro (symlink): {path}")

    path.mkdir(parents=True, exist_ok=True)

    if path.is_symlink():
        raise RuntimeError(f"Runtime dir inseguro (symlink): {path}")
    if not path.is_dir():
        raise RuntimeError(f"Runtime dir inválido: {path}")

    if sys.platform != "win32":
        current_uid = os.getuid()
        dir_stat = path.lstat()
        if dir_stat.st_uid != current_uid:
            raise RuntimeError(f"Runtime dir con owner inesperado: {path}")
        mode = stat.S_IMODE(dir_stat.st_mode)
        if mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_IRWXO | stat.S_IXGRP):
            os.chmod(path, 0o700)
            dir_stat = path.lstat()
            mode = stat.S_IMODE(dir_stat.st_mode)
        if mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_IRWXO):
            raise RuntimeError(f"Runtime dir con permisos inseguros: {path} ({oct(mode)})")

    return path


def _lock_file_path() -> Path:
    configured = os.environ.get("TURNOBOT_QUEUE_WORKER_LOCK_FILE")
    if configured:
        return Path(configured)
    return _ensure_private_runtime_dir(_resolve_runtime_dir()) / _LOCK_FILE_NAME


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


def _open_private_lock_file(lock_path: Path, flags: int, nofollow: int):
    fd = os.open(str(lock_path), flags, 0o600)
    try:
        if not nofollow and os.path.islink(lock_path):
            raise RuntimeError("Lock file inseguro (symlink)")
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode):
            raise RuntimeError("Lock file no es un archivo regular")
        if sys.platform != "win32":
            if file_stat.st_uid != os.getuid():
                raise RuntimeError("Lock file con owner inesperado")
            mode = stat.S_IMODE(file_stat.st_mode)
            if mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_IRWXO):
                os.fchmod(fd, 0o600)
        return os.fdopen(fd, "r+", encoding="utf-8")
    except Exception:
        os.close(fd)
        raise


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
            if sys.platform != "win32" and fcntl is not None:
                try:
                    fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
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
        except Exception:
            logger.exception("Error adquiriendo bloqueo advisory PG")
            return False
        finally:
            connection.close()

    def _release_pg(self) -> None:
        connection = get_connection()
        try:
            connection.execute("SELECT pg_advisory_unlock(%s)", (_PG_ADVISORY_LOCK_KEY,))
            connection.commit()
        except Exception:
            logger.exception("Error liberando bloqueo advisory PG")
        finally:
            connection.close()

    # -- SQLite -------------------------------------------------------

    def _acquire_sqlite(self) -> bool:
        if sys.platform == "win32" or fcntl is None:
            # Windows: sin fcntl, mantener compatibilidad sin lock de archivo.
            return True
        try:
            lock_path = _lock_file_path()
            parent = lock_path.parent
            _ensure_private_runtime_dir(parent)

            if os.path.lexists(lock_path) and lock_path.is_symlink():
                logger.error("Lock file inseguro (symlink): %s", lock_path)
                return False

            flags = os.O_RDWR | os.O_CREAT
            nofollow = getattr(os, "O_NOFOLLOW", 0)
            if nofollow:
                flags |= nofollow

            self._lock_fd = _open_private_lock_file(lock_path, flags, nofollow)

            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._lock_fd.seek(0)
            self._lock_fd.truncate()
            self._lock_fd.write(str(os.getpid()))
            self._lock_fd.flush()
            os.fsync(self._lock_fd.fileno())
            return True
        except (OSError, RuntimeError):
            logger.exception("No se pudo adquirir lock de archivo")
            if self._lock_fd is not None:
                try:
                    self._lock_fd.close()
                except OSError:
                    pass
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
    if task["notification_type"] == "domicilio_confirmation":
        from services.domicilio_confirmation_notices import (
            account_url,
            preparation_instructions_for_appointment,
            validate_email_task,
        )
        from services.domicilio_confirmation_notices import message as confirmation_message
        from services.notifications import _send_email

        appointment, error = validate_email_task(connection, task)
        if error or appointment is None:
            return False, error or "confirmation_notice_invalid"
        from html import escape

        url = account_url(connection, task["business_id"])
        instructions = preparation_instructions_for_appointment(
            connection, task["business_id"], appointment
        )
        text = confirmation_message(url, instructions)
        body = (
            "<p>"
            + escape(confirmation_message(instructions=instructions)).replace("\n", "<br>")
            + "</p>"
        )
        if url:
            body += (
                '<p><a href="' + escape(url, quote=True) + '">Abrir mi cuenta verificada</a></p>'
            )
        ok, reason = _send_email(task["destination"], "Confirmación previa de visita", body, text)
        return (True, None) if ok else (False, reason or "send_failed")
    if task["notification_type"] in {"domicilio_en_route", "domicilio_arrived"}:
        from services.domicilio_confirmation_notices import preparation_instructions_for_appointment
        from services.domicilio_visits import validate_email_task
        from services.notifications import _send_email

        appointment, error = validate_email_task(connection, task)
        if error or appointment is None:
            return False, error or "invalid_visit_payload"
        import html

        customer = html.escape(str(appointment["customer_name"] or "Cliente"))
        business = connection.execute(
            "SELECT name FROM businesses WHERE id=?", (task["business_id"],)
        ).fetchone()
        business_name = html.escape(str(business["name"]))
        if task["notification_type"] == "domicilio_en_route":
            message = f"Tu profesional de {business_name} está en camino."
        else:
            message = f"Tu profesional de {business_name} llegó al domicilio."
        instructions = preparation_instructions_for_appointment(
            connection, task["business_id"], appointment
        )
        extra_text = ""
        extra_html = ""
        if instructions:
            extra_text = "\nPreparación para la visita:\n" + "\n".join(instructions)
            extra_html = (
                "<p>Preparación para la visita:<br>"
                + "<br>".join(html.escape(value) for value in instructions)
                + "</p>"
            )
        ok, reason = _send_email(
            task["destination"],
            "Aviso de tu visita",
            f"<p>Hola, {customer}.</p><p>{message}</p>{extra_html}",
            f"Hola, {appointment['customer_name']}. {html.unescape(message)}{extra_text}",
        )
        return (True, None) if ok else (False, reason or "send_failed")

    if task["notification_type"] in {"appointment_cancelled", "appointment_rescheduled"}:
        from services.appointment_changes import dispatch_change

        return dispatch_change(task)

    if task["notification_type"] == "human_handoff":
        import html
        import json

        try:
            payload = json.loads(decrypt_secret(task["payload_encrypted"]))
        except Exception:
            return False, "invalid_handoff_payload"
        business_name = html.escape(str(payload.get("business_name") or "Comercio"))
        customer_name = html.escape(str(payload.get("customer_name") or "No informado"))
        query = html.escape(str(payload.get("query") or "Consulta no disponible"))
        reason = html.escape(str(payload.get("reason") or "Solicitud de atención humana"))
        requested_at = html.escape(str(payload.get("requested_at") or ""))
        detail_url = str(payload.get("detail_url") or "")
        from urllib.parse import urlsplit

        parsed_url = urlsplit(detail_url)
        if parsed_url.scheme != "https" or not parsed_url.netloc or parsed_url.username:
            return False, "invalid_handoff_detail_url"
        safe_url = html.escape(detail_url, quote=True)
        subject = str(task.get("subject") or f"Solicitud de atención humana - {business_name}")
        text = (
            f"Nueva solicitud de atención humana en {payload.get('business_name') or 'Comercio'}.\n\n"
            f"Cliente: {payload.get('customer_name') or 'No informado'}\n"
            f"Consulta: {payload.get('query') or 'Consulta no disponible'}\n"
            f"Motivo: {payload.get('reason') or 'Solicitud de atención humana'}\n"
            f"Fecha: {payload.get('requested_at') or ''}\n\n"
            f"Ver detalle autenticado: {detail_url}"
        )
        body = (
            f"<h2>Nueva solicitud de atención humana</h2>"
            f"<p><strong>Comercio:</strong> {business_name}</p>"
            f"<p><strong>Cliente:</strong> {customer_name}</p>"
            f"<p><strong>Consulta:</strong><br>{query.replace(chr(10), '<br>')}</p>"
            f"<p><strong>Motivo:</strong> {reason}</p>"
            f"<p><strong>Fecha y hora:</strong> {requested_at}</p>"
            f'<p><a href="{safe_url}">Abrir detalle en el panel</a></p>'
            "<p>El panel requiere iniciar sesión y autorizar el comercio.</p>"
        )
        from services.notifications import _send_email

        ok, detail = _send_email(task["destination"], subject, body, text)
        return (True, None) if ok else (False, detail or "send_failed")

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


def _build_report_contents(business_id: int, report_type: str) -> dict[str, bytes] | None:
    from services.reports import generate_appointment_report_excel, generate_appointment_report_pdf

    try:
        contents: dict[str, bytes] = {}
        if report_type in ("pdf", "both"):
            contents["pdf"] = generate_appointment_report_pdf(business_id)
        if report_type in ("excel", "both"):
            contents["excel"] = generate_appointment_report_excel(business_id)
        return contents
    except Exception:
        logger.exception("Error generando reporte para negocio %s", business_id)
        return None


def _encrypt_report_payload(content: bytes, business_id: int, label: str) -> str | None:
    from services.whatsapp.crypto import encrypt_secret

    try:
        return encrypt_secret(base64.b64encode(content).decode("ascii"))
    except Exception:
        logger.exception("Error cifrando payload de %s para negocio %s", label, business_id)
        return None


def _enqueue_report_delivery(
    *,
    business_id: int,
    channel: str,
    destination: str,
    report_type: str,
    date_str: str,
    content: bytes,
    id_prefix: str,
) -> bool:
    payload_encrypted = _encrypt_report_payload(content, business_id, channel)
    if payload_encrypted is None:
        return False

    try:
        enqueue_notification_task(
            business_id=business_id,
            channel=channel,
            notification_type="daily_report",
            destination=destination,
            subject="Reporte de agenda - TurnoBot",
            payload_encrypted=payload_encrypted,
            idempotency_key=f"{id_prefix}:{business_id}:{report_type}:{date_str}",
        )
        return True
    except Exception:
        logger.exception("Error encolando reporte por %s para negocio %s", channel, business_id)
        return False


def _process_scheduled_report(connection, row, now_utc, date_str: str) -> int:
    enqueued_count = 0
    config = dict(row)
    if not _should_send_report(now_utc, config):
        return 0

    business_id = config["business_id"]
    report_type = config["report_type"]
    contents = _build_report_contents(business_id, report_type)
    if contents is None:
        return 0

    content = contents.get("pdf") or contents.get("excel")
    if content is None:
        return 0

    report_sent = False
    if config.get("recipient_email") and _enqueue_report_delivery(
        business_id=business_id,
        channel="email",
        destination=config["recipient_email"],
        report_type=report_type,
        date_str=date_str,
        content=content,
        id_prefix="report",
    ):
        enqueued_count += 1
        report_sent = True

    if config.get("recipient_whatsapp") and _enqueue_report_delivery(
        business_id=business_id,
        channel="whatsapp",
        destination=config["recipient_whatsapp"],
        report_type=report_type,
        date_str=date_str,
        content=content,
        id_prefix="report-whatsapp",
    ):
        enqueued_count += 1
        report_sent = True

    if report_sent:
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
    return enqueued_count


def _process_scheduled_reports(connection) -> int:
    """Procesa reportes programados cuyo turno ha llegado.

    Devuelve el número de reportes encolados para envío.

    Es transaccional: solo actualiza next_send_at si la tarea se encoló
    correctamente, evitando duplicaciones y reportes perdidos.
    """
    rows = connection.execute(
        """
        SELECT id, business_id, report_type, frequency, delivery_time,
               timezone, recipient_email, recipient_whatsapp, next_send_at,
               enabled
        FROM scheduled_reports
        WHERE enabled = 1
        """
    ).fetchall()

    now_utc = datetime.now(UTC)
    date_str = now_utc.strftime("%Y%m%d")
    enqueued_count = 0

    for row in rows:
        enqueued_count += _process_scheduled_report(connection, row, now_utc, date_str)

    connection.commit()
    return enqueued_count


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

        error: str | None
        try:
            if notification_type == "billing_notice":
                from services.billing_notice_delivery import dispatch

                ok, error = dispatch(task)
            elif channel == "google_calendar":
                ok, error = False, "legacy_calendar_task"
            else:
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
            terminal = notification_type in {"domicilio_en_route", "domicilio_arrived"} and (
                (error or "").startswith("visit_") or (error or "").startswith("invalid_visit_")
            )
            terminal = terminal or (
                notification_type == "domicilio_confirmation"
                and (error or "").startswith("confirmation_notice_")
            )
            new_status = mark_task_error(
                task_id, error or "send_failed", MAX_QUEUE_ATTEMPTS if terminal else attempts
            )
            _write_notification_history(
                connection,
                business_id,
                channel,
                notification_type,
                destination,
                subject,
                "error" if new_status == "failed" else new_status,
                error_message=error,
                retry_count=attempts,
            )

        connection.commit()
        return True

    finally:
        connection.close()


def _run_password_reset_queue() -> None:
    """Run reset mail independently of commercial notification dispatch."""
    next_recovery = time.monotonic() + 30
    while not _stop_requested:
        try:
            if time.monotonic() >= next_recovery:
                recover_abandoned_password_resets()
                next_recovery = time.monotonic() + 30
            if process_one_password_reset():
                continue
        except Exception:
            logger.exception("Error procesando cola de recuperación")
        time.sleep(2)


def _open_owned_pg_pool() -> Any:
    """Crea el pool PostgreSQL cuando el worker corre sin una app Flask."""
    if _get_backend() != "postgresql":
        return None
    from database.pg_pool import get_pg_pool, init_pg_pool

    if get_pg_pool() is not None:
        return None
    return init_pg_pool(conninfo=os.getenv("DATABASE_URL"))


def _close_owned_pg_pool(pool: Any) -> None:
    if pool is None:
        return
    from database.pg_pool import close_pg_pool

    close_pg_pool(pool)


def _start_password_reset_threads(once: bool) -> list[Thread]:
    if once:
        return []
    threads = [
        Thread(target=_run_password_reset_queue, name=f"password-reset-{index}", daemon=True)
        for index in range(2)
    ]
    for thread in threads:
        thread.start()
    return threads


def _join_password_reset_threads(threads: list[Thread]) -> None:
    for thread in threads:
        thread.join(timeout=20)


def _process_reports() -> None:
    try:
        connection = get_connection()
        _process_scheduled_reports(connection)
        connection.close()
    except Exception:
        logger.exception("Error procesando reportes programados")


_billing_notice_cursor = 0
_billing_notice_next_run = 0.0


def _process_billing_notices() -> None:
    global _billing_notice_cursor, _billing_notice_next_run
    if time.monotonic() < _billing_notice_next_run:
        return
    _billing_notice_next_run = time.monotonic() + 60
    try:
        from services.billing_notice_delivery import process_batch

        _billing_notice_cursor = process_batch(_billing_notice_cursor)
    except Exception:
        logger.exception("No se pudieron planificar los avisos financieros")


def _process_iteration(once: bool) -> bool:
    """Procesa una iteración; devuelve True si el worker debe terminar."""
    try:
        from services.ai_adaptive_alerts import process_one

        process_one()
    except Exception:
        logger.warning("AI incident queue unavailable")
    try:
        from services.identity.sessions import cleanup

        connection = get_connection()
        try:
            cleanup(connection)
            connection.commit()
        finally:
            connection.close()
    except Exception:
        logger.exception("Customer session cleanup unavailable")
    _process_reports()
    _process_billing_notices()
    try:
        from services.domicilio_confirmation_notices import generate_due

        generate_due()
    except Exception:
        logger.exception("No se pudieron planificar confirmaciones de visitas")
    requeue_errored_tasks()
    processed_calendar = process_calendar_outbox()
    processed_hybrid = process_hybrid_calendar()
    processed = process_one_task() or processed_calendar or processed_hybrid
    if once:
        try:
            process_one_password_reset()
        except Exception:
            logger.exception("Error procesando cola de recuperación")
        return True
    if not processed:
        time.sleep(_POLL_INTERVAL_SECONDS)
    return False


def run_worker(once: bool = False) -> None:
    """Ejecuta el worker de notificaciones.

    Args:
        once: Si True, procesa una sola tarea y sale (modo prueba).
    """
    owned_pool = _open_owned_pg_pool()
    lock = _AdvisoryLock()
    if not lock.acquire():
        _close_owned_pg_pool(owned_pool)
        logger.error("No se pudo adquirir el bloqueo de exclusión. Otro worker está activo.")
        sys.exit(1)

    logger.info("Worker de notificaciones iniciado.")
    reset_threads: list[Thread] = []
    try:
        # Recuperar tareas abandonadas de ejecuciones previas.
        recovered = recover_abandoned_tasks()
        if recovered:
            logger.info("Recuperadas %s tareas abandonadas.", recovered)
        recover_abandoned_password_resets()
        reset_threads = _start_password_reset_threads(once)

        while not _stop_requested:
            if _process_iteration(once):
                break
    finally:
        _join_password_reset_threads(reset_threads)
        lock.release()
        _close_owned_pg_pool(owned_pool)
        logger.info("Worker de notificaciones detenido.")


def run_once() -> None:
    """Ejecuta una sola iteración del worker (modo prueba)."""
    run_worker(once=True)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    run_worker()
