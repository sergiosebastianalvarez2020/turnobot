"""Bounded platform incident delivery using the existing SMTP transport/worker."""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from html import escape
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from services import ai_adaptive_store as store

logger = logging.getLogger(__name__)


def _claim_alert(now: float):
    with store.transaction() as db:
        # SMTP can accept before a process dies: do not blindly redeliver expired leases.
        db.execute(
            "UPDATE ai_router_alerts SET status='uncertain' WHERE status='processing' AND lease_until<?",
            (now,),
        )
        row = db.execute(
            "SELECT a.*,i.scope,i.reason,i.resolved FROM ai_router_alerts a JOIN ai_router_incidents i ON i.id=a.incident_id WHERE a.status='queued' AND a.available<=? ORDER BY a.available LIMIT 1",
            (now,),
        ).fetchone()
        if row is None:
            return None
        task = dict(row)
        db.execute(
            "UPDATE ai_router_alerts SET status='processing',attempts=attempts+1,lease_until=? WHERE id=?",
            (now + 120, task["id"]),
        )
        cfg = store.configuration(db)
        latest = db.execute(
            "SELECT provider,model FROM ai_router_samples WHERE scope=? ORDER BY started DESC LIMIT 1",
            (task["scope"],),
        ).fetchone()
        selection = store.state(db, "selection")
        runtime = store.state(db, task["scope"])
    latest_values = (latest[0], latest[1]) if latest else None
    return task, cfg, latest_values, selection, runtime


def _alert_text(task, cfg, latest, selection, runtime, now: float) -> tuple[str, str, str]:
    level = task["severity"]
    # Everything below is selected metadata, never exception text or conversation content.
    moment = datetime.fromtimestamp(now, ZoneInfo("America/Argentina/Buenos_Aires")).strftime(
        "%d/%m/%Y %H:%M %Z"
    )
    reason_labels = {
        "all_unavailable": "No hay proveedores elegibles disponibles",
        "daily_quota": "Cuota diaria agotada",
        "auth": "Credencial inválida",
        "permission": "Permisos insuficientes",
        "server": "Fallo transitorio recurrente",
        "timeout": "Tiempo de espera agotado",
        "rate_limit": "Límite de solicitudes",
        "invalid_response": "Respuesta incompatible",
        "tool_protocol": "Herramientas incompatibles",
        "tool_runtime": "Fallos internos recurrentes al ejecutar herramientas",
    }
    reason = reason_labels.get(task["reason"], "Incidencia interna del asistente")
    provider, model = latest if latest else ("Servicio general", "Todos")
    alternative = (
        selection.get("provider", "Ninguno")
        if task["reason"] != "all_unavailable" or level == "RECUPERACION"
        else "Ninguno"
    )
    origin = urlsplit(os.environ.get("PUBLIC_BASE_URL", ""))
    panel = (
        ("https://" + origin.netloc + "/superadmin/ia/monitoreo")
        if origin.scheme == "https" and origin.netloc and not origin.username
        else "/superadmin/ia/monitoreo"
    )
    check = (
        datetime.fromtimestamp(
            runtime["until"], ZoneInfo("America/Argentina/Buenos_Aires")
        ).strftime("%d/%m/%Y %H:%M %Z")
        if runtime.get("until", 0) > now
        else "Con el próximo tráfico normal elegible"
    )
    intervention = task["reason"] in {"auth", "permission"}
    text = (
        f"TurnoBot — {level}\nFecha argentina: {moment}\nProveedor: {provider}\nModelo: {model}\nMotivo: {reason}\n"
        f"Impacto: el asistente utiliza alternativas disponibles; la reserva web permanece operativa.\n"
        f"Acción automática: {'servicio recuperado' if level == 'RECUPERACION' else 'protección y fallback'}\n"
        f"Proveedor alternativo: {alternative}\nIntervención manual: {'requerida' if intervention else 'no requerida inicialmente'}\n"
        f"Próxima comprobación: {check}\nIncidente: {task['incident_id']}\nPanel: {panel} (requiere autenticación)\n"
    )
    return level, text, cfg["alert_email"]


def _finish_delivery(task, level: str, sent: bool) -> None:
    with store.transaction() as db:
        attempts = task["attempts"] + 1
        if sent:
            status = "sent"
        elif attempts >= 5:
            status = "failed"
        else:
            status = "queued"
        db.execute(
            "UPDATE ai_router_alerts SET status=?,available=?,lease_until=0 WHERE id=? AND status='processing'",
            (status, time.time() + min(3600, 60 * 2**attempts), task["id"]),
        )
        if not sent or level == "RECUPERACION":
            return
        # Resolve/delivery can race. Queue recovery only after successful delivery.
        current = db.execute(
            "SELECT resolved FROM ai_router_incidents WHERE id=?", (task["incident_id"],)
        ).fetchone()
        if current and current[0] is not None:
            import uuid

            db.execute(
                "INSERT INTO ai_router_alerts(id,incident_id,severity,available) VALUES (?,?,?,?) ON CONFLICT(incident_id,severity) DO NOTHING",
                (uuid.uuid4().hex, task["incident_id"], "RECUPERACION", time.time()),
            )


def _cancel_disabled_alert(task_id: str) -> None:
    with store.transaction() as db:
        db.execute("UPDATE ai_router_alerts SET status='cancelled' WHERE id=?", (task_id,))


def process_one() -> bool:
    """Durable claim; no SMTP inside the database transaction or public request."""
    now = time.time()
    store.maintain(now)
    snapshot = _claim_alert(now)
    if snapshot is None:
        return False
    task, cfg, latest, selection, runtime = snapshot
    level = task["severity"]
    if level not in cfg["alerts"]:
        _cancel_disabled_alert(task["id"])
        return True
    _, text, recipient = _alert_text(task, cfg, latest, selection, runtime, now)
    from services.notifications import _send_email

    try:
        sent, _reason = _send_email(
            recipient,
            f"[TurnoBot] {level} — Estado del servicio de IA",
            "<pre>" + escape(text) + "</pre>",
            text,
            sensitive=True,
        )
    except Exception:
        logger.warning("ai_alert_delivery_failed")
        sent = False
    _finish_delivery(task, level, sent)
    return True
