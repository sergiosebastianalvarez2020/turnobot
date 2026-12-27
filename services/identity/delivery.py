"""Adaptador de entrega de códigos OTP sin acoplar lógica de verificación."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any


class DeliveryError(Exception):
    """Error al entregar un código OTP."""


class DeliveryNotConfiguredError(DeliveryError):
    """Falta configuración o plantilla aprobada del proveedor."""


def deliver_otp(
    business_id: int,
    channel: str,
    destination: str,
    code: str,
    *,
    sender: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Entrega un código OTP mediante el proveedor configurado o mock de pruebas."""
    if sender is not None:
        return dict(
            sender(business_id=business_id, channel=channel, destination=destination, code=code)
            or {"ok": True, "provider": "mock"}
        )

    if channel == "email":
        from email_validation import is_valid_email
        from services.notifications import _send_email

        if (
            not is_valid_email(destination)
            or len(code) != 6
            or not code.isascii()
            or not code.isdigit()
        ):
            raise DeliveryError("Datos de entrega inválidos")
        body = (
            "Tu código de verificación de TurnoBot es "
            + code
            + ". Vence en 10 minutos. No lo compartas. Si no lo solicitaste, ignorá este mensaje."
        )
        accepted, _ = _send_email(
            destination,
            "Tu código de verificación de TurnoBot",
            "<p>" + body + "</p>",
            body,
            sensitive=True,
        )
        if not accepted:
            raise DeliveryError("No se pudo entregar el código. Intentá nuevamente más tarde.")
        return {"ok": True, "provider": "email"}
    if channel == "phone":
        template_name = os.environ.get("TURNOBOT_WA_OTP_TEMPLATE", "").strip()
        if not template_name:
            raise DeliveryNotConfiguredError("Plantilla WhatsApp OTP no configurada")
        # La entrega real requiere cuenta WhatsApp Business activa y plantilla aprobada por Meta.
        raise DeliveryNotConfiguredError(
            "Entrega real Meta WhatsApp requiere cuenta activa en producción"
        )

    raise DeliveryNotConfiguredError(f"Proveedor de entrega no configurado para canal '{channel}'")
