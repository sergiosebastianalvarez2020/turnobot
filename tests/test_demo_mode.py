"""Security and behavior regressions for the isolated local demo app."""

import re
import secrets
from datetime import date, timedelta

import pytest

pytestmark = pytest.mark.no_pg


@pytest.fixture
def demo_app(monkeypatch):
    from pathlib import Path

    from application import create_app

    demo_root = Path(__file__).resolve().parents[1] / "var" / "demo"
    demo_root.mkdir(parents=True, exist_ok=True)
    database_path = demo_root / f"test-{secrets.token_hex(8)}.sqlite3"
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("DB_BACKEND", "sqlite")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DEMO_DATABASE_PATH", str(database_path))
    monkeypatch.setenv("SECRET_KEY", secrets.token_urlsafe(48))
    monkeypatch.setenv("COOKIE_SECURE", "1")
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    app = create_app()
    app.testing = True
    yield app
    for suffix in ("", "-wal", "-shm"):
        Path(str(database_path) + suffix).unlink(missing_ok=True)


def _csrf(response):
    return re.search(r'name="csrf_token" value="([^"]+)"', response.get_data(as_text=True)).group(1)


def _start(client, slug):
    token = _csrf(client.get("/demo"))
    return client.post(
        "/demo/sesion", data={"csrf_token": token, "rubro": slug}, follow_redirects=True
    )


def _book(client, slug="barberia", key=None, resource_index=0):
    page = client.get(f"/demo/{slug}")
    html = page.get_data(as_text=True)
    csrf = _csrf(page)
    service = re.search(
        r'<select id="demo-service".*?<option value="([^"]+)"[^>]*>', html, re.S
    ).group(1)
    resources = re.findall(r'<select id="demo-resource".*?</select>', html, re.S)[0]
    resource = re.findall(r'<option value="(\d+)">', resources)[resource_index]
    appointment_date = date.today() + timedelta(days=1)
    while appointment_date.weekday() == 6:
        appointment_date += timedelta(days=1)
    slots = client.get(
        f"/demo/{slug}/disponibilidad",
        query_string={"fecha": appointment_date.isoformat(), "servicio": service},
    ).get_json()["slots"]
    response = client.post(
        "/demo/reservar",
        data={
            "csrf_token": csrf,
            "rubro": slug,
            "servicio": service,
            "resource_id": resource,
            "fecha": appointment_date.isoformat(),
            "hora": slots[0]["time"],
            "idempotency_key": key or secrets.token_urlsafe(20),
        },
        follow_redirects=True,
    )
    return response, service


def test_demo_registers_only_public_limited_routes_and_separate_sqlite(demo_app):
    from database.database import DATABASE_PATH

    assert demo_app.config["DEMO_MODE"] is True
    assert demo_app.config["DB_BACKEND"] == "sqlite"
    assert demo_app.config["SQLITE_DATABASE_PATH"] != str(DATABASE_PATH)
    assert demo_app.config["SESSION_COOKIE_NAME"] == "turnobot_demo_session"
    client = demo_app.test_client()
    assert client.get("/demo").status_code == 200
    assert client.get("/admin").status_code == 404
    assert client.get("/superadmin").status_code == 404
    assert client.get("/b/demo-barberia").status_code == 404


def test_demo_booking_is_session_scoped_and_reset_does_not_remove_another_session(demo_app):
    from database.database import get_connection

    first = demo_app.test_client()
    second = demo_app.test_client()
    _start(first, "barberia")
    _start(second, "barberia")
    first_response, service = _book(first, key="first-demo-booking-key-123")
    second_response, _ = _book(second, key="second-demo-booking-key-456", resource_index=1)
    assert first_response.status_code == second_response.status_code == 200
    assert service in first_response.get_data(as_text=True)
    second_page = second.get("/demo/barberia").get_data(as_text=True)
    assert service in second_page
    with demo_app.app_context():
        connection = get_connection()
        assert connection.execute("SELECT COUNT(*) FROM demo_sessions").fetchone()[0] == 2
        assert (
            connection.execute("SELECT COUNT(*) FROM demo_session_appointments").fetchone()[0] == 2
        )
        connection.close()
    first_page = first.get("/demo/barberia")
    reset = first.post("/demo/restablecer", data={"csrf_token": _csrf(first_page)})
    assert reset.status_code == 302
    assert service in second.get("/demo/barberia").get_data(as_text=True)
    with demo_app.app_context():
        connection = get_connection()
        assert (
            connection.execute("SELECT COUNT(*) FROM demo_session_appointments").fetchone()[0] == 1
        )
        connection.close()


def test_pairing_code_is_single_use_and_links_the_same_demo_session(demo_app):
    owner = demo_app.test_client()
    guest = demo_app.test_client()
    _start(owner, "padel")
    owner_page = owner.get("/demo/padel")
    created = owner.post("/demo/emparejar", data={"csrf_token": _csrf(owner_page)})
    code = created.get_json()["code"]
    guest_page = guest.get("/demo")
    linked = guest.post(
        "/demo/emparejar/unir", data={"csrf_token": _csrf(guest_page), "code": code}
    )
    assert linked.status_code == 200
    assert "Pádel Demo" in guest.get("/demo/padel").get_data(as_text=True)
    replay_client = demo_app.test_client()
    replay = replay_client.post(
        "/demo/emparejar/unir", data={"csrf_token": _csrf(replay_client.get("/demo")), "code": code}
    )
    assert replay.status_code == 400


def test_demo_external_delivery_is_denied_before_network_or_outbox(demo_app, monkeypatch):
    import smtplib

    from services import notifications, whatsapp_dispatcher
    from services.google_calendar_outbox import process_calendar_outbox

    def forbidden_smtp(*_args, **_kwargs):
        raise AssertionError("SMTP should never be opened in demo mode")

    monkeypatch.setattr(smtplib, "SMTP", forbidden_smtp)
    with demo_app.app_context():
        sent, reason = notifications._send_email("demo@example.test", "demo", "<p/>", "demo")
        assert sent is False
        assert reason == "external_delivery_disabled_in_demo"
        sent, reason = whatsapp_dispatcher.send_whatsapp_notification(
            1, recipient_wa_id="0000000000", notification_type="demo", subject="demo"
        )
        assert sent is False
        assert reason == "external_delivery_disabled_in_demo"
        assert process_calendar_outbox() is False


def test_demo_registration_stays_pending_and_creates_no_delivery_queue(demo_app):
    from database.database import get_connection

    client = demo_app.test_client()
    page = client.get("/registro?origen=demo")
    html = page.get_data(as_text=True)
    csrf = _csrf(page)
    terms_version = re.search(r'name="terms_version" value="([^"]+)"', html).group(1)
    response = client.post(
        "/registro?origen=demo",
        data={
            "csrf_token": csrf,
            "business_name": "Solicitud Ficticia",
            "slug": "solicitud-ficticia",
            "owner_email": "owner@example.test",
            "terms_accepted": "1",
            "terms_version": terms_version,
        },
    )
    assert response.status_code == 302
    with demo_app.app_context():
        connection = get_connection()
        business = connection.execute(
            "SELECT active,pending FROM businesses WHERE slug='solicitud-ficticia'"
        ).fetchone()
        assert tuple(business) == (0, 1)
        assert connection.execute("SELECT COUNT(*) FROM notification_queue").fetchone()[0] == 0
        assert (
            connection.execute("SELECT COUNT(*) FROM whatsapp_outbox_messages").fetchone()[0] == 0
        )
        connection.close()


def test_demo_ids_cannot_manage_another_sessions_booking_and_csrf_is_required(demo_app):
    from database.database import get_connection

    owner = demo_app.test_client()
    other = demo_app.test_client()
    _start(owner, "estetica")
    _start(other, "estetica")
    response, _ = _book(owner, "estetica", key="owner-demo-booking-key-123")
    assert response.status_code == 200
    with demo_app.app_context():
        connection = get_connection()
        appointment_id = connection.execute(
            "SELECT appointment_id FROM demo_session_appointments ORDER BY rowid LIMIT 1"
        ).fetchone()[0]
        connection.close()
    other_page = other.get("/demo/estetica")
    forbidden = other.post(
        "/demo/cancelar",
        data={"csrf_token": _csrf(other_page), "appointment_id": str(appointment_id)},
    )
    assert forbidden.status_code == 404
    missing_csrf = owner.post("/demo/cancelar", data={"appointment_id": str(appointment_id)})
    assert missing_csrf.status_code == 400

    owner_page = owner.get("/demo/estetica")
    new_date = date.today() + timedelta(days=2)
    while new_date.weekday() == 6:
        new_date += timedelta(days=1)
    rescheduled = owner.post(
        "/demo/reprogramar",
        data={
            "csrf_token": _csrf(owner_page),
            "appointment_id": str(appointment_id),
            "fecha": new_date.isoformat(),
            "hora": "15:00",
        },
    )
    assert rescheduled.status_code == 302
