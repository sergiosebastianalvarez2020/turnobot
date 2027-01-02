"""Prior confirmation reminders use disposable SQLite and simulated delivery."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import pytest
from werkzeug.security import generate_password_hash

import app as application
from database.database import get_connection
from database.seed_auth import provision_owner_from_bootstrap
from services import domicilio_confirmation_notices as notices
from services.appointment_changes import enqueue_change
from services.domicilio_visits import NOTICE_LIFETIME, _expires_at
from services.identity import config
from services.queue_worker import _dispatch_email
from tests.test_domicilio_visits import _visit

pytestmark = pytest.mark.no_pg


@pytest.fixture
def visit(sqlite_temp_db, monkeypatch):
    aid = _visit(monkeypatch)
    config.save({"enabled": True})
    with closing(get_connection()) as conn:
        cid = conn.execute(
            "INSERT INTO customers(public_id,status) VALUES('notice-test','verified')"
        ).lastrowid
        conn.execute("UPDATE appointments SET customer_id=? WHERE id=?", (cid, aid))
        conn.execute("UPDATE business_settings SET customer_identity_enabled=1 WHERE business_id=1")
        conn.commit()
        row = conn.execute("SELECT * FROM appointments WHERE id=?", (aid,)).fetchone()
        start = _expires_at(conn, 1, row) - NOTICE_LIFETIME
    clock = {"now": start - timedelta(minutes=30)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"].astimezone(tz or UTC)

    monkeypatch.setattr(notices, "datetime", Clock)
    return aid, clock, start


def task(conn):
    return dict(
        conn.execute(
            "SELECT * FROM notification_queue WHERE notification_type='domicilio_confirmation' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    )


def test_default_configuration_validation_and_delivery(visit, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://turnobot.test")
    aid, _, _ = visit
    with closing(get_connection()) as conn:
        assert not notices.preferences(conn, 1)["enabled"]
    assert not notices.generate_for_visit(1, aid)
    for invalid in (0, 14, 10081, True, "60"):
        with pytest.raises(ValueError):
            notices.configure(1, 1, True, invalid, "email")
    notices.configure(1, 1, True, 60, "both")
    notices.generate_due()
    notices.generate_due()
    with closing(get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM notification_queue WHERE notification_type='domicilio_confirmation'"
            ).fetchone()[0]
            == 1
        )
        queued = task(conn)
        assert notices.validate_email_task(conn, queued)[1] is None
        link = unquote(notices.manual_whatsapp(conn, 1, aid))
        assert "Portón azul" not in link and "Catamarca" not in link
        assert "latitude" not in link and "longitude" not in link
        assert "/cliente" in link and "https://turnobot.test/b/" in link
        sent = []
        monkeypatch.setattr(
            "services.notifications._send_email", lambda *args: (sent.append(args) or True, None)
        )
        assert _dispatch_email(conn, queued) == (True, None)
        assert len(sent) == 1
        assert "/cliente" in str(sent) and "https://turnobot.test/b/" in str(sent)
        assert "Portón azul" not in str(sent) and "Catamarca" not in str(sent)
        assert notices.manual_whatsapp(conn, 999, aid) is None


@pytest.mark.parametrize(
    "change",
    ["expired", "rescheduled", "cancelled", "disabled", "confirmed", "recipient", "authorization"],
)
def test_obsolete_tasks_are_never_delivered(visit, monkeypatch, change):
    aid, clock, start = visit
    notices.configure(1, 1, True, 60, "both")
    assert notices.generate_for_visit(1, aid)
    with closing(get_connection()) as conn:
        queued = task(conn)
        if change == "expired":
            clock["now"] = start
        elif change == "rescheduled":
            conn.execute(
                "UPDATE appointments SET appointment_time='16:00',appointment_end='16:30' WHERE id=?",
                (aid,),
            )
            enqueue_change(conn, 1, aid, "appointment_rescheduled", ("2031-01-01", "09:00"))
        elif change == "cancelled":
            conn.execute("UPDATE appointments SET status='cancelled' WHERE id=?", (aid,))
            enqueue_change(conn, 1, aid, "appointment_cancelled")
        elif change == "confirmed":
            conn.execute(
                "UPDATE domicilio_visit_confirmations SET status='confirmed' WHERE appointment_id=?",
                (aid,),
            )
        elif change == "recipient":
            conn.execute(
                "UPDATE appointments SET customer_email='other@example.test' WHERE id=?", (aid,)
            )
        elif change == "authorization":
            conn.execute(
                "UPDATE domicilio_settings SET authorized=0,module_active=0 WHERE business_id=1"
            )
        conn.commit()
        if change == "disabled":
            notices.configure(1, 1, False, 60, "both")
        sent = []
        monkeypatch.setattr(
            "services.notifications._send_email", lambda *args: (sent.append(args) or True, None)
        )
        assert _dispatch_email(conn, queued)[0] is False
        assert sent == []
        # Changing an email invalidates that delivery, but the current phone
        # remains a valid destination for the independently reviewed manual link.
        if change != "recipient":
            assert notices.manual_whatsapp(conn, 1, aid) is None
        if change == "expired":
            assert (
                conn.execute("SELECT status FROM appointments WHERE id=?", (aid,)).fetchone()[0]
                == "confirmed"
            )


def test_window_reprogram_new_notice_and_old_key(visit):
    aid, clock, start = visit
    notices.configure(1, 1, True, 60, "email")
    clock["now"] = start - timedelta(minutes=61)
    assert not notices.generate_for_visit(1, aid)
    clock["now"] = start - timedelta(minutes=30)
    assert notices.generate_for_visit(1, aid)
    with closing(get_connection()) as conn:
        old = task(conn)
        conn.execute("UPDATE appointments SET appointment_date='2035-01-01' WHERE id=?", (aid,))
        enqueue_change(conn, 1, aid, "appointment_rescheduled", ("2031-01-01", "09:00"))
        conn.commit()
        row = conn.execute("SELECT * FROM appointments WHERE id=?", (aid,)).fetchone()
        clock["now"] = _expires_at(conn, 1, row) - NOTICE_LIFETIME - timedelta(minutes=30)
    assert notices.generate_for_visit(1, aid)
    with closing(get_connection()) as conn:
        assert task(conn)["idempotency_key"] != old["idempotency_key"]
        assert notices.validate_email_task(conn, old)[1]
        assert notices.validate_email_task(conn, task(conn))[1] is None


def test_configuration_http_permissions_csrf_and_isolation(visit):
    provision_owner_from_bootstrap(
        1, "notice-owner@example.test", generate_password_hash("test-password")
    )
    client = application.app.test_client()
    path = "/admin/domicilio/confirmacion-previa"
    assert client.post(path).status_code in {302, 403}
    client.get("/login")
    with client.session_transaction() as state:
        csrf = state["csrf_token"]
    assert (
        client.post(
            "/login",
            data={
                "email": "notice-owner@example.test",
                "password": "test-password",
                "csrf_token": csrf,
            },
        ).status_code
        == 302
    )
    client.get("/admin/domicilio")
    with client.session_transaction() as state:
        csrf = state["csrf_token"]
    data = {"enabled": "1", "advance_minutes": "60", "channel": "both"}
    assert client.post(path, data=data).status_code == 400
    assert (
        client.post(path, data={**data, "csrf_token": csrf, "advance_minutes": "-1"}).status_code
        == 400
    )
    assert client.post(path, data={**data, "csrf_token": csrf}).status_code == 302
    with closing(get_connection()) as conn:
        assert notices.preferences(conn, 1)["enabled"]
        own_slug = conn.execute("SELECT slug FROM businesses WHERE id=1").fetchone()[0]
        conn.execute("INSERT INTO businesses(name,slug) VALUES('Otro','other-notice')")
        conn.commit()
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE domicilio_settings SET authorized=0,module_active=0 WHERE business_id=1"
        )
        conn.commit()
    assert (
        client.post(
            f"/b/{own_slug}/admin/domicilio/confirmacion-previa", data={**data, "csrf_token": csrf}
        ).status_code
        == 400
    )
    assert client.post(
        "/b/other-notice/admin/domicilio/confirmacion-previa", data={**data, "csrf_token": csrf}
    ).status_code in {302, 403, 404}
