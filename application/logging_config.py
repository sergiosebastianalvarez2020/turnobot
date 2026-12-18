"""Configuración de logging de la aplicación.

Clases Formatter/Filter y configure_logging() extraídos de app.py (Bloque 5B).

USE_JSON_LOGS se mantiene como atributo de módulo; StructuredFormatter lo lee
directamente de este módulo (los tests que verifican la salida JSON deben
parchear application.logging_config.USE_JSON_LOGS).
"""

import datetime
import json
import logging
import os
import re
from logging.handlers import RotatingFileHandler

from flask import g, has_request_context, request

USE_JSON_LOGS = os.getenv("LOG_FORMAT", "plain").lower() == "json"


_REDACTED_TOKEN = r"\1[REDACTED]"


def redact_sensitive_path(path):
    """Hide bearer tokens embedded in public URL paths before logging them."""
    if not isinstance(path, str):
        return "-"
    patterns = (
        (r"(/reset/)[^/]+", _REDACTED_TOKEN),
        (r"(/b/[^/]+/invitacion(?:-staff)?/)[^/]+", _REDACTED_TOKEN),
        (r"(/b/[^/]+/turno/)[^/]+", _REDACTED_TOKEN),
        (r"(/api/conversations/)[^/]+(/messages)", r"\1[REDACTED]\2"),
    )
    for pattern, replacement in patterns:
        path = re.sub(pattern, replacement, path)
    return path


def _request_id_for(record):
    existing = getattr(record, "request_id", None)
    if existing and existing != "-":
        return existing
    return getattr(g, "request_id", None) or request.headers.get("X-Request-ID", "").strip() or "-"


def _business_id_for(record):
    existing = getattr(record, "business_id", None)
    if existing and existing != "-":
        return str(existing)
    business_id = getattr(g, "business_id", None)
    if business_id is None:
        current = getattr(g, "current_business", None)
        if isinstance(current, dict):
            business_id = current.get("id")
        elif current is not None:
            try:
                business_id = current["id"]
            except Exception:
                business_id = None
    return str(business_id) if business_id is not None else "-"


def _apply_request_context(record):
    try:
        record.request_id = _request_id_for(record)
    except Exception:
        record.request_id = "-"
    try:
        record.business_id = _business_id_for(record)
    except Exception:
        record.business_id = "-"
    try:
        record.endpoint = getattr(g, "endpoint", None) or request.endpoint or "-"
    except Exception:
        record.endpoint = "-"
    try:
        record.method = getattr(g, "method", None) or request.method or "-"
    except Exception:
        record.method = "-"
    try:
        record.path = redact_sensitive_path(getattr(g, "path", None) or request.path or "-")
    except Exception:
        record.path = "-"


def _ensure_default_context(record):
    for attribute in ("request_id", "business_id", "endpoint", "method", "path"):
        if getattr(record, attribute, None) is None:
            setattr(record, attribute, "-")


class RequestContextFilter(logging.Filter):
    """Inyecta contexto HTTP en cada registro de log (request_id, business_id, endpoint, method, path)."""

    def filter(self, record):
        if has_request_context():
            _apply_request_context(record)
        else:
            _ensure_default_context(record)
        return True


RequestIdFilter = RequestContextFilter


class StructuredFormatter(logging.Formatter):
    """Formatter que emite logs en JSON o texto consistente con contexto enriquecido."""

    def format(self, record):
        ts = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        req_id = getattr(record, "request_id", "-")
        biz_id = getattr(record, "business_id", "-")
        endpoint = getattr(record, "endpoint", "-")
        method = getattr(record, "method", "-")
        path = getattr(record, "path", "-")

        log_data = {
            "timestamp": ts,
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": req_id,
            "business_id": biz_id,
            "endpoint": endpoint,
            "method": method,
            "path": path,
        }
        for attr in ("status_code", "latency_ms"):
            val = getattr(record, attr, None)
            if val is not None:
                log_data[attr] = val

        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)

        # USE_JSON_LOGS se lee desde este módulo (sin lazy import de la fachada
        # `app`), de modo que application.create_app() sea standalone-safe.
        if USE_JSON_LOGS:
            return json.dumps(log_data)

        context_part = f"[{req_id}] [b:{biz_id}] [{method} {endpoint}]"
        extra_info = ""
        if hasattr(record, "status_code") or hasattr(record, "latency_ms"):
            status_val = getattr(record, "status_code", "-")
            lat_val = getattr(record, "latency_ms", "-")
            extra_info = f" (status={status_val} lat={lat_val}ms)"
        exc_part = f"\n{self.formatException(record.exc_info)}" if record.exc_info else ""
        return f"{ts} {record.levelname} {record.name} {context_part} {record.getMessage()}{extra_info}{exc_part}"


logger = logging.getLogger("el_corte.web")

_handler_configured = False


def configure_logging():
    """Configura el logging global de la aplicación (idempotente).

    Reproduce el wire-up que vivía en app.py. No duplica handlers si se
    invoca más de una vez.
    """
    global _handler_configured

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s",
    )

    if _handler_configured:
        return

    log_dir = os.getenv("LOG_DIR", "logs")
    os.makedirs(log_dir, exist_ok=True)
    file_handler = RotatingFileHandler(
        os.path.join(log_dir, "app.log"), maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(StructuredFormatter())

    for handler in logging.getLogger().handlers:
        handler.addFilter(RequestContextFilter())
        if USE_JSON_LOGS:
            handler.setFormatter(StructuredFormatter())
    file_handler.addFilter(RequestContextFilter())
    logging.getLogger().addHandler(file_handler)

    _handler_configured = True
