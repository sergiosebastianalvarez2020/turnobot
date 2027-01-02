"""DOM-04: avisos de visita en SQLite descartable."""

from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from werkzeug.security import generate_password_hash

import app as application
from database import database as db
from database.seed_auth import provision_owner_from_bootstrap
from services import appointments, domicilio_booking, domicilio_visits, queue_worker
from services.queue_worker import _dispatch_email
from tests.test_domicilio import _configure_agenda, _future_day, setup  # noqa: F401

pytestmark = pytest.mark.no_pg


def _visit(monkeypatch):
    service, mappings, hours = _configure_agenda(monkeypatch)
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-test-key-only-0123456789abcdef")
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "synthetic-test-key-only-0123456789abcdef")
    day = next(day for day, row in hours.items() if row["is_open"])
    location = {"locality": "Catamarca", "zone": "Centro", "reference": "Portón azul"}
    with closing(db.get_connection()) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(1,'Catamarca','Centro',700)"
        )
        conn.commit()
        price = domicilio_booking.quote(conn, 1, service["name"], location)["total_cents"]
    result = appointments.create_appointment(
        "Cliente DOM",
        "3838439621",
        service["name"],
        _future_day(day),
        str(hours[day]["morning_start"])[:5],
        1,
        email="cliente@example.test",
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=location,
        accepted_total_cents=price,
    )
    assert result["success"]
    return result["appointment_id"]


def _task(conn, appointment_id):
    return dict(
        conn.execute(
            "SELECT * FROM notification_queue WHERE business_id=1 AND idempotency_key=?",
            (f"domicilio:{appointment_id}:1:en_route",),
        ).fetchone()
    )


def test_preferences_manual_link_and_email_worker(setup, monkeypatch):  # noqa: F811
    appointment_id = _visit(monkeypatch)
    domicilio_visits.configure(1, 1, "both", "none")
    assert domicilio_visits.transition(1, appointment_id, 1, "en_route")["changed"]
    assert not domicilio_visits.transition(1, appointment_id, 1, "en_route")["changed"]
    with closing(db.get_connection()) as conn:
        link = domicilio_visits.manual_whatsapp(conn, 1, appointment_id)
        assert link and link.startswith("https://wa.me/") and "text=" in link
        task = _task(conn, appointment_id)
        assert domicilio_visits.validate_email_task(conn, task)[1] is None
        assert (
            domicilio_visits.validate_email_task(
                conn, {**task, "destination": "otro@example.test"}
            )[1]
            == "visit_recipient_changed"
        )
        sent = []
        monkeypatch.setattr(
            "services.notifications._send_email", lambda *args: (sent.append(args) or True, None)
        )
        assert _dispatch_email(conn, task) == (True, None)
        assert len(sent) == 1
        domicilio_visits.configure(1, 1, "none", "none")
        assert domicilio_visits.validate_email_task(conn, task)[1] == "visit_notice_disabled"
        assert domicilio_visits.manual_whatsapp(conn, 1, appointment_id) is None
        assert domicilio_visits.transition(1, appointment_id, 1, "arrived")["changed"]
        assert domicilio_visits.validate_email_task(conn, task)[1] == "visit_state_changed"
        assert domicilio_visits.manual_whatsapp(conn, 1, appointment_id) is None
    monkeypatch.setattr(queue_worker, "claim_next_queued_task", lambda: task)
    assert queue_worker.process_one_task()
    with closing(db.get_connection()) as conn:
        failed = conn.execute(
            "SELECT status,error_message FROM notification_queue WHERE id=?", (task["id"],)
        ).fetchone()
        assert failed["status"] == "failed"
        assert failed["error_message"] == "visit_state_changed"


def test_expiry_reschedule_and_disabled_notice(setup, monkeypatch):  # noqa: F811
    appointment_id = _visit(monkeypatch)
    domicilio_visits.configure(1, 1, "email", "none")
    domicilio_visits.transition(1, appointment_id, 1, "en_route")
    with closing(db.get_connection()) as conn:
        task = _task(conn, appointment_id)
        conn.execute(
            "UPDATE appointments SET appointment_time='23:55' WHERE id=?", (appointment_id,)
        )
        conn.commit()
        assert domicilio_visits.validate_email_task(conn, task)[1] == "visit_rescheduled"
        conn.execute(
            "UPDATE appointments SET appointment_time='00:01',appointment_date='2020-01-01' WHERE id=?",
            (appointment_id,),
        )
        conn.commit()
    with pytest.raises(ValueError, match="caducó"):
        domicilio_visits.transition(1, appointment_id, 1, "arrived")
    with closing(db.get_connection()) as conn:
        assert domicilio_visits.validate_email_task(conn, task)[1] == "visit_rescheduled"
    domicilio_visits.configure(1, 1, "none", "none")
    with closing(db.get_connection()) as conn:
        assert domicilio_visits.validate_email_task(conn, task)[1] == "visit_rescheduled"


def test_email_task_expires_without_delivery(setup, monkeypatch):  # noqa: F811
    appointment_id = _visit(monkeypatch)
    domicilio_visits.configure(1, 1, "email", "none")
    domicilio_visits.transition(1, appointment_id, 1, "en_route")
    with closing(db.get_connection()) as conn:
        task = _task(conn, appointment_id)
        assert domicilio_visits.validate_email_task(conn, task)[1] is None

    future = datetime.now(UTC) + timedelta(days=30)

    class FutureDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return future.astimezone(tz) if tz else future.replace(tzinfo=None)

    monkeypatch.setattr(domicilio_visits, "datetime", FutureDateTime)
    with closing(db.get_connection()) as conn:
        assert domicilio_visits.validate_email_task(conn, task)[1] == "visit_notice_expired"
    with pytest.raises(ValueError, match="caducó"):
        domicilio_visits.transition(1, appointment_id, 1, "arrived")


def test_visit_routes_require_membership_csrf_and_show_manual_link(setup, monkeypatch):  # noqa: F811
    appointment_id = _visit(monkeypatch)
    provision_owner_from_bootstrap(
        1, "dom04-owner@example.test", generate_password_hash("local-test-password")
    )
    client = application.app.test_client()
    assert client.get(f"/admin/domicilio/turno/{appointment_id}").status_code in {302, 403}
    client.get("/login")
    with client.session_transaction() as session:
        token = session["csrf_token"]
    assert (
        client.post(
            "/login",
            data={
                "email": "dom04-owner@example.test",
                "password": "local-test-password",
                "csrf_token": token,
            },
        ).status_code
        == 302
    )
    assert (
        client.post(
            "/admin/domicilio/avisos",
            data={"en_route_channel": "whatsapp_manual", "arrived_channel": "none"},
        ).status_code
        == 400
    )
    client.get("/admin/domicilio")
    with client.session_transaction() as session:
        token = session["csrf_token"]
    assert (
        client.post(
            "/admin/domicilio/avisos",
            data={
                "csrf_token": token,
                "en_route_channel": "whatsapp_manual",
                "arrived_channel": "none",
            },
        ).status_code
        == 302
    )
    assert (
        client.post(
            f"/admin/domicilio/turno/{appointment_id}/visita",
            data={"csrf_token": token, "state": "en_route"},
        ).status_code
        == 302
    )
    page = client.get(f"/admin/domicilio/turno/{appointment_id}")
    assert page.status_code == 200
    assert b"https://wa.me/" in page.data
    assert b"Abrir WhatsApp manual" in page.data
    assert client.post(
        f"/b/otro-dom/admin/domicilio/turno/{appointment_id}/visita",
        data={"csrf_token": token, "state": "arrived"},
    ).status_code in {302, 403, 404}
    with closing(db.get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT state FROM domicilio_visit_state WHERE appointment_id=?", (appointment_id,)
            ).fetchone()["state"]
            == "en_route"
        )


def test_visit_page_forms_preserve_business_slug(setup, monkeypatch):  # noqa: F811
    appointment_id = _visit(monkeypatch)
    provision_owner_from_bootstrap(
        1, "dom04-slug-owner@example.test", generate_password_hash("local-test-password")
    )
    with closing(db.get_connection()) as conn:
        slug = conn.execute("SELECT slug FROM businesses WHERE id=1").fetchone()["slug"]
    client = application.app.test_client()
    client.get(f"/b/{slug}/login")
    with client.session_transaction() as session:
        token = session["csrf_token"]
    assert (
        client.post(
            f"/b/{slug}/login",
            data={
                "email": "dom04-slug-owner@example.test",
                "password": "local-test-password",
                "csrf_token": token,
            },
        ).status_code
        == 302
    )
    page = client.get(f"/b/{slug}/admin/domicilio/turno/{appointment_id}")
    assert page.status_code == 200
    expected = f'action="/b/{slug}/admin/domicilio/turno/{appointment_id}/visita"'
    assert expected.encode() in page.data
    with client.session_transaction() as session:
        token = session["csrf_token"]
    assert (
        client.post(
            f"/b/{slug}/admin/domicilio/turno/{appointment_id}/visita",
            data={"csrf_token": token, "state": "arrived"},
        ).status_code
        == 302
    )
    with closing(db.get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT state FROM domicilio_visit_state WHERE appointment_id=?", (appointment_id,)
            ).fetchone()["state"]
            == "arrived"
        )
