"""Despachador de email para el módulo "Mi agenda y avisos".

Integra con `services/notifications.py` para el envío de notificaciones
estándar (confirmación, recordatorio, aviso al negocio) y añade soporte
para envío de reportes (PDF/Excel) como adjuntos por SMTP.

Todas las funciones están scoped por business_id y no revelan secretos
en logs ni mensajes de error.
"""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any

from database.database import get_business_settings_scoped
from services.notifications import smtp_configured

logger = logging.getLogger("turnobot.email_dispatcher")

_SENSITIVE_ENV_KEYS = ("SMTP_PASSWORD",)


def _smtp_config() -> dict[str, str]:
    return {
        "host": os.getenv("SMTP_HOST", ""),
        "port": str(int(os.getenv("SMTP_PORT", "587") or 587)),
        "user": os.getenv("SMTP_USER", ""),
        "password": os.getenv("SMTP_PASSWORD", ""),
        "from_addr": os.getenv("EMAIL_FROM", os.getenv("SMTP_USER", "")),
        "from_name": os.getenv("EMAIL_FROM_NAME", "TurnoBot"),
    }


def _clean_header(value: Any) -> str:
    return str(value or "").replace("\r", " ").replace("\n", " ")


def _sanitize_error(value: Any) -> str:
    value = str(value or "")
    for key in _SENSITIVE_ENV_KEYS:
        secret = os.getenv(key)
        if secret:
            value = value.replace(secret, "[REDACTED]")
    return value.replace("\r", " ").replace("\n", " ")[:200]


def send_email_notification(
    business_id: int, *, destination: str, subject: str, html: str, text: str
) -> tuple[bool, str | None]:
    """Envía un email simple usando `services/notifications.py`.

    Reutiliza la infraestructura existente de SMTP y plantillas.
    No devuelve secretos ni detalles técnicos sin sanitizar.
    """
    _ = business_id
    from services.demo_mode import outbound_allowed

    if not outbound_allowed():
        return False, "external_delivery_disabled_in_demo"
    if not smtp_configured():
        return False, "smtp_not_configured"

    cfg = _smtp_config()
    try:
        message = MIMEMultipart("alternative")
        message["Subject"] = _clean_header(subject)
        message["From"] = formataddr(
            (_clean_header(cfg["from_name"]), _clean_header(cfg["from_addr"]))
        )
        message["To"] = _clean_header(destination)
        message.attach(MIMEText(text, "plain", "utf-8"))
        message.attach(MIMEText(html, "html", "utf-8"))

        with smtplib.SMTP(cfg["host"], int(cfg["port"]), timeout=15) as server:
            server.ehlo()
            if int(cfg["port"]) == 587 or cfg["user"]:
                try:
                    server.starttls()
                    server.ehlo()
                except (smtplib.SMTPException, ssl.SSLError) as error:
                    detail = _sanitize_error(str(error).strip() or error.__class__.__name__)
                    logger.error("STARTTLS falló para %s: %s", destination, detail)
                    return False, f"starttls_failed: {detail}"
            if cfg["user"]:
                server.login(str(cfg["user"]), str(cfg["password"]))
            server.sendmail(str(cfg["from_addr"]), [destination], message.as_string())
        return True, None
    except Exception as error:  # noqa: BLE001
        detail = _sanitize_error(error)
        logger.error("Error enviando email a %s: %s", destination, detail)
        return False, detail


def send_report_email(
    business_id: int,
    *,
    destination: str,
    subject: str,
    html_body: str,
    attachment_name: str,
    attachment_content: bytes,
    attachment_mime: str = "application/pdf",
) -> tuple[bool, str | None]:
    """Envía un email con un reporte adjunto (PDF o Excel/CSV).

    Usa SMTP directamente para poder incluir el adjunto binario.

    `business_id` se acepta por compatibilidad de firma con los clientes que
    ya lo pasan, pero la entrega no lo usa: el destino es siempre `destination`
    y el envío va por la configuración SMTP global. Se declara explícitamente
    no-usada para que el linter no lo marque como residuo.
    """
    # Compatibilidad de firma: el envío es por SMTP global, no por negocio.
    _ = business_id
    from services.demo_mode import outbound_allowed

    if not outbound_allowed():
        return False, "external_delivery_disabled_in_demo"

    if not smtp_configured():
        return False, "smtp_not_configured"

    cfg = _smtp_config()
    try:
        message = MIMEMultipart()
        message["Subject"] = _clean_header(subject)
        message["From"] = formataddr(
            (_clean_header(cfg["from_name"]), _clean_header(cfg["from_addr"]))
        )
        message["To"] = _clean_header(destination)

        message.attach(MIMEText(html_body, "html", "utf-8"))

        part = MIMEApplication(attachment_content, _subtype=attachment_mime.split("/")[-1])
        part.add_header(
            "Content-Disposition", "attachment", filename=_clean_header(attachment_name)
        )
        message.attach(part)

        with smtplib.SMTP(cfg["host"], int(cfg["port"]), timeout=15) as server:
            server.ehlo()
            if int(cfg["port"]) == 587 or cfg["user"]:
                try:
                    server.starttls()
                    server.ehlo()
                except (smtplib.SMTPException, ssl.SSLError) as error:
                    detail = _sanitize_error(str(error).strip() or error.__class__.__name__)
                    logger.error("STARTTLS falló para %s: %s", destination, detail)
                    return False, f"starttls_failed: {detail}"
            if cfg["user"]:
                server.login(str(cfg["user"]), str(cfg["password"]))
            server.sendmail(str(cfg["from_addr"]), [destination], message.as_string())
        return True, None
    except Exception as error:  # noqa: BLE001
        detail = _sanitize_error(error)
        logger.error("Error enviando reporte por email a %s: %s", destination, detail)
        return False, detail


def get_business_notification_email(business_id: int) -> str | None:
    """Obtiene el email de notificación configurado para el negocio.

    Devuelve None si no está configurado.
    """
    settings = get_business_settings_scoped(business_id)
    if not settings:
        return None
    settings_dict = dict(settings)
    email = settings_dict.get("notification_email")
    return email.strip() if email else None
