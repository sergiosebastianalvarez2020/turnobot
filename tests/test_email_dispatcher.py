"""Tests de comportamiento de services/email_dispatcher.py (SMTP y adjuntos)."""

import smtplib

import pytest

import services.email_dispatcher as ed

pytestmark = pytest.mark.no_pg

SMTP_ENV = {
    "SMTP_HOST": "smtp.test",
    "SMTP_PORT": "587",
    "SMTP_USER": "user@test",
    "SMTP_PASSWORD": "super-secret-pass",
    "EMAIL_FROM": "from@test",
    "EMAIL_FROM_NAME": "TurnoBot Test",
}


def _set_smtp_env(monkeypatch):
    for name, value in SMTP_ENV.items():
        monkeypatch.setenv(name, value)


class _FakeSMTP:
    instances = []
    starttls_error = None
    sendmail_error = None

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.calls = []
        type(self).instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self):
        self.calls.append("starttls")
        if type(self).starttls_error is not None:
            raise type(self).starttls_error

    def login(self, user, password):
        self.calls.append("login")

    def sendmail(self, sender, recipients, message):
        if type(self).sendmail_error is not None:
            raise type(self).sendmail_error
        self.calls.append(("sendmail", sender, recipients, message))


@pytest.fixture(autouse=True)
def _reset_fake_smtp():
    _FakeSMTP.instances = []
    _FakeSMTP.starttls_error = None
    _FakeSMTP.sendmail_error = None
    yield
    _FakeSMTP.instances = []
    _FakeSMTP.starttls_error = None
    _FakeSMTP.sendmail_error = None


def _patch_smtp(monkeypatch):
    monkeypatch.setattr(ed, "smtp_configured", lambda: True)
    monkeypatch.setattr(ed.smtplib, "SMTP", _FakeSMTP)


# ---------------------------------------------------------------------------
# send_email_notification
# ---------------------------------------------------------------------------


def test_send_email_not_configured(monkeypatch):
    monkeypatch.setattr(ed, "smtp_configured", lambda: False)
    ok, err = ed.send_email_notification(
        1, destination="a@b.com", subject="Hola", html="<p>h</p>", text="h"
    )
    assert ok is False
    assert err == "smtp_not_configured"


def test_send_email_success(monkeypatch):
    _set_smtp_env(monkeypatch)
    _patch_smtp(monkeypatch)

    ok, err = ed.send_email_notification(
        1, destination="a@b.com", subject="Turno confirmado", html="<p>ok</p>", text="ok"
    )

    assert ok is True
    assert err is None
    smtp = _FakeSMTP.instances[0]
    assert smtp.host == "smtp.test"
    assert smtp.port == 587
    assert "starttls" in smtp.calls
    assert "login" in smtp.calls
    send = [c for c in smtp.calls if isinstance(c, tuple)][0]
    assert send[0] == "sendmail"
    assert send[1] == "from@test"
    assert send[2] == ["a@b.com"]
    assert "Turno confirmado" in send[3]


def test_send_email_starttls_failure(monkeypatch):
    _set_smtp_env(monkeypatch)
    _patch_smtp(monkeypatch)
    monkeypatch.setattr(_FakeSMTP, "starttls_error", smtplib.SMTPException("tls roto"))

    ok, err = ed.send_email_notification(
        1, destination="a@b.com", subject="S", html="<p>x</p>", text="x"
    )

    assert ok is False
    assert err.startswith("starttls_failed:")
    assert "tls roto" in err
    assert not [c for c in _FakeSMTP.instances[0].calls if isinstance(c, tuple)]


def test_send_email_error_redacts_secret(monkeypatch):
    _set_smtp_env(monkeypatch)
    _patch_smtp(monkeypatch)
    monkeypatch.setattr(
        _FakeSMTP,
        "sendmail_error",
        RuntimeError(f"auth falló con {SMTP_ENV['SMTP_PASSWORD']}\r\ndetalle"),
    )

    ok, err = ed.send_email_notification(
        1, destination="a@b.com", subject="S", html="<p>x</p>", text="x"
    )

    assert ok is False
    assert SMTP_ENV["SMTP_PASSWORD"] not in err
    assert "[REDACTED]" in err
    assert "\r" not in err
    assert "\n" not in err


def test_send_email_sanitizes_headers(monkeypatch):
    _set_smtp_env(monkeypatch)
    _patch_smtp(monkeypatch)

    ok, _ = ed.send_email_notification(
        1, destination="a@b.com", subject="Asunto\r\nBcc: evil@test", html="<p>x</p>", text="x"
    )

    assert ok is True
    message = [c for c in _FakeSMTP.instances[0].calls if isinstance(c, tuple)][0][3]
    header_lines = [
        line for line in message.splitlines() if line and not line.startswith((" ", "\t"))
    ]
    assert not any(line.startswith("Bcc:") for line in header_lines)


# ---------------------------------------------------------------------------
# send_report_email
# ---------------------------------------------------------------------------


def test_send_report_email_not_configured(monkeypatch):
    monkeypatch.setattr(ed, "smtp_configured", lambda: False)
    ok, err = ed.send_report_email(
        1,
        destination="a@b.com",
        subject="Reporte",
        html_body="<p>r</p>",
        attachment_name="reporte.pdf",
        attachment_content=b"%PDF-1.4",
    )
    assert ok is False
    assert err == "smtp_not_configured"


def test_send_report_email_success_with_attachment(monkeypatch):
    _set_smtp_env(monkeypatch)
    _patch_smtp(monkeypatch)

    ok, err = ed.send_report_email(
        1,
        destination="ops@test",
        subject="Reporte diario",
        html_body="<p>adjunto</p>",
        attachment_name="reporte.pdf",
        attachment_content=b"%PDF-1.4 contenido",
        attachment_mime="application/pdf",
    )

    assert ok is True
    assert err is None
    smtp = _FakeSMTP.instances[0]
    assert "starttls" in smtp.calls
    assert "login" in smtp.calls
    message = [c for c in smtp.calls if isinstance(c, tuple)][0][3]
    assert "Reporte diario" in message
    assert "reporte.pdf" in message
    assert "attachment" in message


def test_send_report_email_starttls_failure(monkeypatch):
    _set_smtp_env(monkeypatch)
    _patch_smtp(monkeypatch)
    monkeypatch.setattr(_FakeSMTP, "starttls_error", smtplib.SMTPServerDisconnected("desconectado"))

    ok, err = ed.send_report_email(
        1,
        destination="ops@test",
        subject="Reporte",
        html_body="<p>x</p>",
        attachment_name="r.xlsx",
        attachment_content=b"PK",
        attachment_mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    assert ok is False
    assert err.startswith("starttls_failed:")


def test_send_report_email_error_redacts_secret(monkeypatch):
    _set_smtp_env(monkeypatch)
    _patch_smtp(monkeypatch)
    monkeypatch.setattr(
        _FakeSMTP, "sendmail_error", RuntimeError(f"causa {SMTP_ENV['SMTP_PASSWORD']} cruda")
    )

    ok, err = ed.send_report_email(
        1,
        destination="ops@test",
        subject="Reporte",
        html_body="<p>x</p>",
        attachment_name="r.pdf",
        attachment_content=b"%PDF",
    )

    assert ok is False
    assert SMTP_ENV["SMTP_PASSWORD"] not in err
    assert "[REDACTED]" in err
