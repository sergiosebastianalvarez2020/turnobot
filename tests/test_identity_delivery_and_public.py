"""Pruebas focalizadas A-11.71: adaptador de entrega OTP y contexto de sesión Web."""

from __future__ import annotations

import pytest

from services.identity.delivery import DeliveryError, DeliveryNotConfiguredError, deliver_otp

pytestmark = pytest.mark.no_pg


def test_deliver_otp_mock_sender():
    sent = []

    def _mock_sender(**kwargs):
        sent.append(kwargs)
        return {"ok": True, "message_id": "wamid.test"}

    res = deliver_otp(101, "phone", "+5491122223333", "123456", sender=_mock_sender)
    assert res["ok"] is True
    assert len(sent) == 1
    assert sent[0]["destination"] == "+5491122223333"
    assert sent[0]["code"] == "123456"


def test_deliver_otp_missing_template_raises(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("TURNOBOT_WA_OTP_TEMPLATE", raising=False)
    with pytest.raises(DeliveryNotConfiguredError):
        deliver_otp(101, "phone", "+5491122223333", "123456")


def test_deliver_otp_email_sensitive_transport(monkeypatch):
    from unittest.mock import Mock

    sender = Mock(return_value=(True, None))
    monkeypatch.setattr("services.notifications._send_email", sender)
    assert deliver_otp(101, "email", "ana@example.com", "123456")["ok"]
    assert sender.call_args.kwargs["sensitive"] is True
    sender.return_value = (False, "synthetic delivery failure")
    with pytest.raises(DeliveryError):
        deliver_otp(101, "email", "ana@example.com", "123456")


def test_deliver_otp_unsupported_channel_raises():
    with pytest.raises(DeliveryNotConfiguredError, match="Proveedor de entrega no configurado"):
        deliver_otp(101, "sms", "+5491122223333", "123456")


def test_deliver_otp_phone_no_template_raises(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("TURNOBOT_WA_OTP_TEMPLATE", raising=False)
    with pytest.raises(DeliveryNotConfiguredError, match="Plantilla WhatsApp OTP no configurada"):
        deliver_otp(101, "phone", "+5491122223333", "123456")


def test_deliver_otp_phone_with_template_requires_production(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TURNOBOT_WA_OTP_TEMPLATE", "mi-plantilla")
    with pytest.raises(DeliveryNotConfiguredError, match="cuenta activa en producción"):
        deliver_otp(101, "phone", "+5491122223333", "123456")
