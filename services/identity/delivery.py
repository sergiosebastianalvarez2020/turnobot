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

    if channel == "phone":
        template_name = os.environ.get("TURNOBOT_WA_OTP_TEMPLATE", "").strip()
        if not template_name:
            raise DeliveryNotConfiguredError("Plantilla WhatsApp OTP no configurada")
        # La entrega real requiere cuenta WhatsApp Business activa y plantilla aprobada por Meta.
        raise DeliveryNotConfiguredError(
            "Entrega real Meta WhatsApp requiere cuenta activa en producción"
        )

    raise DeliveryNotConfiguredError(f"Proveedor de entrega no configurado para canal '{channel}'")
