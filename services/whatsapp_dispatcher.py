"""Despachador de WhatsApp para el módulo "Mi agenda y avisos".

Integra con los servicios existentes de WhatsApp:
- `services/whatsapp/messaging.py` para persistencia idempotente de mensajes.
- `services/whatsapp/outbox.py` para envío real vía Meta Cloud API.

No crea una segunda integración independiente. Si no hay credenciales de
WhatsApp configuradas, el mensaje se persiste en `whatsapp_messages` y
`whatsapp_outbox_messages` para ser enviado por el worker existente de
WhatsApp cuando las credenciales estén disponibles.
"""

from __future__ import annotations

import json
import logging
import uuid

from database.database import get_connection
from services.whatsapp.messaging import record_whatsapp_message
from services.whatsapp.outbox import build_text_confirmation_payload, enqueue_outbox_message

logger = logging.getLogger("turnobot.whatsapp_dispatcher")


def send_whatsapp_notification(
    business_id: int,
    *,
    recipient_wa_id: str,
    notification_type: str,
    subject: str | None,
    payload_encrypted: str | None = None,
    idempotency_key: str | None = None,
    account_id: int = 1,
) -> tuple[bool, str | None]:
    """Envía una notificación por WhatsApp.

    Persiste el mensaje en `whatsapp_messages` y `whatsapp_outbox_messages`
    de forma idempotente. Intenta el envío real vía `send_outbox_message`
    si las credenciales están configuradas.

    Devuelve (ok, error_message).
    """
    business_id = int(business_id)
    from services.demo_mode import outbound_allowed

    if not outbound_allowed():
        return False, "external_delivery_disabled_in_demo"

    if idempotency_key is None:
        idempotency_key = (
            f"wa:{business_id}:{recipient_wa_id}:{notification_type}:{uuid.uuid4().hex[:12]}"
        )

    # Construir el cuerpo del mensaje a partir del payload cifrado o del subject.
    message_body = _build_message_body(notification_type, subject, payload_encrypted)

    # Persistir mensaje outbound en whatsapp_messages.
    try:
        record_whatsapp_message(
            business_id,
            account_id=account_id,
            direction="outbound",
            message_type="text",
            status="queued",
            recipient_wa_id=recipient_wa_id,
            idempotency_key=idempotency_key,
            payload={
                "type": "text",
                "text": {"body": message_body},
                "notification_type": notification_type,
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("No se pudo persistir mensaje WhatsApp: %s", exc)

    # Construir payload para el outbox de WhatsApp.
    try:
        payload = build_text_confirmation_payload(
            recipient_bsuid=None, recipient_phone=recipient_wa_id, body_text=message_body
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("No se pudo construir payload de WhatsApp: %s", exc)
        return False, f"payload_error: {exc}"

    # Encolar en whatsapp_outbox_messages para envío real.
    try:
        outbox_id, created = enqueue_outbox_message(
            business_id=business_id,
            account_id=account_id,
            recipient_bsuid=None,
            recipient_phone=recipient_wa_id,
            message_type="text",
            idempotency_key=idempotency_key
            or f"wa:{business_id}:{recipient_wa_id}:{notification_type}",
            payload=payload,
        )
        logger.info(
            "Mensaje WhatsApp encolado en outbox id=%s creado=%s negocio=%s",
            outbox_id,
            created,
            business_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("No se pudo encolar mensaje WhatsApp en outbox: %s", exc)
        return False, f"outbox_error: {exc}"

    return True, None


def _build_message_body(
    notification_type: str, subject: str | None, payload_encrypted: str | None
) -> str:
    """Construye el cuerpo del mensaje de WhatsApp."""
    import base64

    if payload_encrypted:
        try:
            decoded = base64.b64decode(payload_encrypted).decode("utf-8")
            data = json.loads(decoded)
            customer_name = data.get("customer_name", "Cliente")
            service = data.get("service", "")
            appointment_date = data.get("appointment_date", "")
            appointment_time = data.get("appointment_time", "")
            return (
                f"TurnoBot: {notification_type}\n"
                f"Cliente: {customer_name}\n"
                f"Servicio: {service}\n"
                f"Fecha: {appointment_date}\n"
                f"Hora: {appointment_time}\n"
            )
        except Exception:
            pass

    if subject:
        return f"TurnoBot: {subject}\n"

    return f"TurnoBot: {notification_type}\n"


def is_whatsapp_configured(business_id: int) -> bool:
    """Verifica si el negocio tiene una cuenta WhatsApp conectada."""
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT COUNT(*) AS c FROM business_whatsapp_accounts
            WHERE business_id = ? AND status = 'connected'
            """,
            (business_id,),
        ).fetchone()
        return bool(row and row["c"] > 0)
    finally:
        connection.close()
