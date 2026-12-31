import json

import pytest

import services.queue_worker as qw

pytestmark = pytest.mark.no_pg


def _task(**overrides):
    t = {
        "id": 7,
        "business_id": 1,
        "channel": "email",
        "notification_type": "appointment_created",
        "destination": "dest@example.com",
        "subject": "Sub",
        "attempts": 1,
        "idempotency_key": "k1",
        "payload_encrypted": "enc",
    }
    t.update(overrides)
    return t


class FakeConn:
    def __init__(self):
        self.executed = []
        self.committed = False
        self.closed = False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

        class C:
            rowcount = 1

            def fetchall(self_inner):
                return []

            def fetchone(self_inner):
                return None

        return C()

    def commit(self):
        self.committed = True

    def close(self):
        self.closed = True


def test_dispatch_ai_assistant_returns_true():
    ok, err = qw._dispatch_ai_assistant(object(), _task(channel="ai_assistant"))
    assert ok is True
    assert err is None


def test_dispatch_email_success(monkeypatch):
    payload = {
        "appointment_id": 5,
        "customer_name": "Ana",
        "service": "Corte",
        "appointment_date": "2026-01-01",
        "appointment_time": "10:00",
    }
    monkeypatch.setattr(qw, "decrypt_secret", lambda x: json.dumps(payload))
    monkeypatch.setattr(
        "services.notifications.send_appointment_notification", lambda *a, **k: (True, None)
    )
    ok, err = qw._dispatch_email(FakeConn(), _task())
    assert ok is True
    assert err is None


def test_dispatch_email_failure_reason(monkeypatch):
    payload = {"appointment_id": 5}
    monkeypatch.setattr(qw, "decrypt_secret", lambda x: json.dumps(payload))
    monkeypatch.setattr(
        "services.notifications.send_appointment_notification", lambda *a, **k: (False, "bad")
    )
    ok, err = qw._dispatch_email(FakeConn(), _task())
    assert ok is False
    assert err == "bad"


def test_dispatch_email_bad_payload(monkeypatch):
    monkeypatch.setattr(qw, "decrypt_secret", lambda x: "{bad")
    monkeypatch.setattr(
        "services.notifications.send_appointment_notification", lambda *a, **k: (True, None)
    )
    ok, err = qw._dispatch_email(FakeConn(), _task())
    assert ok is True


def test_human_handoff_email_escapes_customer_content_and_uses_existing_smtp(monkeypatch):
    captured = {}
    payload = {
        "business_name": "Comercio ficticio",
        "customer_name": "Ana <script>alert(1)</script>",
        "query": "<img src=x onerror=alert(1)> necesito ayuda",
        "reason": "Confirmó <b>atención humana</b>",
        "requested_at": "2026-12-31 12:00:00",
        "detail_url": "https://turnobot.example/b/demo/admin/conversaciones/4",
    }
    monkeypatch.setattr(qw, "decrypt_secret", lambda _: json.dumps(payload))
    monkeypatch.setattr(
        "services.notifications._send_email",
        lambda destination, subject, html, text: (
            captured.update(destination=destination, subject=subject, html=html, text=text)
            or (True, "")
        ),
    )
    ok, error = qw._dispatch_email(
        FakeConn(), _task(notification_type="human_handoff", subject="Aviso")
    )
    assert ok is True
    assert error is None
    assert captured["destination"] == "dest@example.com"
    assert "<script>" not in captured["html"]
    assert "<img" not in captured["html"]
    assert "&lt;script&gt;" in captured["html"]
    assert "&lt;img" in captured["html"]
    assert "https://turnobot.example/b/demo/admin/conversaciones/4" in captured["text"]


def test_human_handoff_smtp_failure_is_retryable(monkeypatch):
    monkeypatch.setattr(
        qw,
        "decrypt_secret",
        lambda _: json.dumps(
            {
                "detail_url": "https://turnobot.example/admin/conversaciones/4",
                "query": "consulta ficticia",
            }
        ),
    )
    monkeypatch.setattr(
        "services.notifications._send_email", lambda *args: (False, "simulated smtp failure")
    )
    ok, error = qw._dispatch_email(FakeConn(), _task(notification_type="human_handoff"))
    assert ok is False
    assert error == "simulated smtp failure"


def test_dispatch_google_calendar_not_connected(monkeypatch):
    monkeypatch.setattr(qw, "is_google_calendar_connected", lambda business_id: False)
    ok, err = qw._dispatch_google_calendar(FakeConn(), _task())
    assert ok is False
    assert err == "google_calendar_not_connected"


def test_dispatch_google_calendar_success(monkeypatch):
    monkeypatch.setattr(qw, "is_google_calendar_connected", lambda business_id: True)
    monkeypatch.setattr(
        qw,
        "decrypt_secret",
        lambda x: json.dumps(
            {
                "appointment_id": 3,
                "customer_name": "Ana",
                "service": "Corte",
                "appointment_date": "2026-01-01",
                "appointment_time": "10:00",
            }
        ),
    )
    monkeypatch.setattr(
        qw, "sync_appointment_to_google_calendar", lambda *a, **k: {"success": True}
    )
    ok, err = qw._dispatch_google_calendar(
        FakeConn(), _task(channel="google_calendar", notification_type="appointment_created")
    )
    assert ok is True
    assert err is None


def test_dispatch_google_calendar_failure(monkeypatch):
    monkeypatch.setattr(qw, "is_google_calendar_connected", lambda business_id: True)
    monkeypatch.setattr(qw, "decrypt_secret", lambda x: json.dumps({"appointment_id": 3}))
    monkeypatch.setattr(
        qw,
        "sync_appointment_to_google_calendar",
        lambda *a, **k: {"success": False, "reason": "boom"},
    )
    ok, err = qw._dispatch_google_calendar(
        FakeConn(), _task(channel="google_calendar", notification_type="appointment_updated")
    )
    assert ok is False
    assert err == "boom"


def test_dispatch_whatsapp_success(monkeypatch):
    monkeypatch.setattr(
        qw,
        "decrypt_secret",
        lambda x: json.dumps(
            {
                "customer_name": "Ana",
                "service": "Corte",
                "appointment_date": "2026-01-01",
                "appointment_time": "10:00",
            }
        ),
    )
    monkeypatch.setattr("services.whatsapp.messaging.record_whatsapp_message", lambda *a, **k: None)
    monkeypatch.setattr("services.whatsapp.outbox.enqueue_outbox_message", lambda **k: (1, True))
    ok, err = qw._dispatch_whatsapp(FakeConn(), _task(channel="whatsapp"))
    assert ok is True
    assert err is None


def test_dispatch_whatsapp_tolerates_failures(monkeypatch):
    monkeypatch.setattr(qw, "decrypt_secret", lambda x: "{bad")

    def bad_record(*a, **k):
        raise RuntimeError("x")

    def bad_enqueue(**k):
        raise RuntimeError("y")

    monkeypatch.setattr("services.whatsapp.messaging.record_whatsapp_message", bad_record)
    monkeypatch.setattr("services.whatsapp.outbox.enqueue_outbox_message", bad_enqueue)
    ok, err = qw._dispatch_whatsapp(FakeConn(), _task(channel="whatsapp"))
    assert ok is True
    assert err is None
