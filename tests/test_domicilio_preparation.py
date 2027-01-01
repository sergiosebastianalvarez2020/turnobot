"""DOM-07.3 preparation list service and notice opt-in tests (SQLite)."""

from contextlib import closing

import pytest

from database.database import get_connection
from services import domicilio_preparation as preparation

pytestmark = pytest.mark.no_pg


@pytest.fixture
def prep_setup(sqlite_temp_db, monkeypatch):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    with closing(get_connection()) as conn:
        conn.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES('Otro comercio','prep-otro',1,0)"
        )
        other = int(conn.execute("SELECT id FROM businesses WHERE slug='prep-otro'").fetchone()[0])
        service = conn.execute(
            "SELECT id,name FROM services WHERE business_id=1 ORDER BY id LIMIT 1"
        ).fetchone()
        other_service = conn.execute(
            "INSERT INTO services(business_id,name,duration) VALUES(?,'Otro servicio',30)", (other,)
        ).lastrowid
        conn.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) VALUES(1,1,1,'domicilio')"
        )
        conn.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) VALUES(?,?,1,'domicilio')",
            (other, 1),
        )
        conn.execute(
            "INSERT INTO domicilio_service_modes(business_id,service_id,mode) VALUES(1,?,'domicilio')",
            (service["id"],),
        )
        conn.execute(
            "INSERT INTO domicilio_service_modes(business_id,service_id,mode) VALUES(?,?,'domicilio')",
            (other, other_service),
        )
        conn.commit()
    return int(service["id"]), str(service["name"]), other, int(other_service)


def test_activation_crud_order_and_tenant_isolation(prep_setup):
    service_id, _name, other, other_service = prep_setup
    with closing(get_connection()) as conn:
        assert preparation.settings(conn, 1) == {"enabled": 0, "include_in_notices": 0}
        assert preparation.list_for_service(conn, 1, service_id) == []
    preparation.configure(1, 10, True, False)
    preparation.configure(other, 11, True, False)
    preparation.save_item(1, None, service_id, "  Tener una silla disponible. ", 0)
    preparation.save_item(1, None, service_id, "Permitir acceso al domicilio", 0)
    with closing(get_connection()) as conn:
        rows = preparation.list_for_service(conn, 1, service_id)
        assert [row["instruction"] for row in rows] == [
            "Permitir acceso al domicilio",
            "Tener una silla disponible.",
        ]
        first_id = rows[0]["id"]
    preparation.save_item(1, first_id, service_id, "Dejar libre el acceso", 1)
    with closing(get_connection()) as conn:
        reordered = preparation.list_for_service(conn, 1, service_id)
        assert [row["instruction"] for row in reordered] == [
            "Tener una silla disponible.",
            "Dejar libre el acceso",
        ]
        assert preparation.list_for_service(conn, other, other_service) == []
        with pytest.raises(ValueError, match="Servicio domiciliario"):
            preparation.save_item(1, None, other_service, "Texto ajeno", 0)
    preparation.delete_item(1, first_id)
    with closing(get_connection()) as conn:
        assert [x["instruction"] for x in preparation.list_for_service(conn, 1, service_id)] == [
            "Tener una silla disponible."
        ]
    preparation.configure(1, 10, False, False)
    with closing(get_connection()) as conn:
        assert preparation.list_for_service(conn, 1, service_id) == []


def test_notice_instructions_are_explicit_opt_in_and_old_reservations_are_safe(prep_setup):
    service_id, service_name, _other, _other_service = prep_setup
    preparation.configure(1, 10, True, False)
    preparation.save_item(1, None, service_id, "Preparar el equipo para revisión", 0)
    with closing(get_connection()) as conn:
        assert preparation.public_for_service_name(conn, 1, service_name) == [
            "Preparar el equipo para revisión"
        ]
        assert preparation.included_in_notices(conn, 1, service_name) == []
    preparation.configure(1, 10, True, True)
    with closing(get_connection()) as conn:
        assert preparation.included_in_notices(conn, 1, service_name) == [
            "Preparar el equipo para revisión"
        ]
        assert preparation.public_for_service_name(conn, 1, "Servicio inexistente") == []


def test_admin_routes_require_owner_role_and_csrf(prep_setup, monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    from werkzeug.security import generate_password_hash

    import app as application
    from database.database import create_membership_scoped, create_user_scoped

    service_id, _name, _other, _other_service = prep_setup
    owner_id = create_user_scoped(
        "dom-preparation-owner@example.test",
        generate_password_hash("test-only-password"),
        active=True,
    )
    create_membership_scoped(owner_id, 1, "owner")
    client = application.app.test_client()
    client.get("/login")
    with client.session_transaction() as session:
        login_csrf = session["csrf_token"]
    login = client.post(
        "/login",
        data={
            "email": "dom-preparation-owner@example.test",
            "password": "test-only-password",
            "csrf_token": login_csrf,
        },
    )
    assert login.status_code == 302
    with client.session_transaction() as session:
        csrf_token = session["csrf_token"]
    path = "/b/el-corte/admin/domicilio/preparacion"
    assert client.post(path, data={"enabled": "1", "csrf_token": "wrong"}).status_code == 400
    response = client.post(path, data={"enabled": "1", "csrf_token": csrf_token})
    assert response.status_code == 302
    response = client.post(
        "/b/el-corte/admin/domicilio/preparacion/instruccion",
        data={
            "csrf_token": csrf_token,
            "service_id": str(service_id),
            "instruction": "Dejar espacio de acceso",
            "position": "0",
        },
    )
    assert response.status_code == 302
    with closing(get_connection()) as conn:
        assert [
            item["instruction"] for item in preparation.list_for_service(conn, 1, service_id)
        ] == ["Dejar espacio de acceso"]


def test_existing_email_notice_adds_only_opted_in_instructions(prep_setup, monkeypatch):
    from services import domicilio_confirmation_notices, notifications, queue_worker

    service_id, service_name, _other, _other_service = prep_setup
    preparation.configure(1, 10, True, False)
    preparation.save_item(1, None, service_id, "Preparar equipo", 0)
    monkeypatch.setattr(
        domicilio_confirmation_notices,
        "validate_email_task",
        lambda _conn, _task: ({"service": service_name}, None),
    )
    monkeypatch.setattr(domicilio_confirmation_notices, "account_url", lambda *_args: None)
    sent = []
    monkeypatch.setattr(
        notifications, "_send_email", lambda *args: sent.append(args) or (True, None)
    )
    task = {
        "notification_type": "domicilio_confirmation",
        "business_id": 1,
        "destination": "synthetic@example.test",
    }
    with closing(get_connection()) as conn:
        assert queue_worker._dispatch_email(conn, task) == (True, None)
    assert "Preparar equipo" not in sent[-1][2] + sent[-1][3]
    preparation.configure(1, 10, True, True)
    with closing(get_connection()) as conn:
        assert queue_worker._dispatch_email(conn, task) == (True, None)
    assert "Preparar equipo" in sent[-1][2] + sent[-1][3]


def test_existing_reschedule_notice_uses_explicit_instructions_opt_in(prep_setup, monkeypatch):
    import json

    from services import appointment_changes, notifications
    from services.whatsapp.crypto import encrypt_secret

    service_id, service_name, _other, _other_service = prep_setup
    preparation.configure(1, 10, True, True)
    preparation.save_item(1, None, service_id, "Dejar espacio para el equipo", 0)
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "synthetic-test-key-only-0123456789abcdef")
    monkeypatch.setattr(notifications, "notifications_enabled", lambda _business_id: True)
    sent = []
    monkeypatch.setattr(
        notifications, "_send_and_log_notification", lambda *args: sent.append(args) or (True, None)
    )
    payload = encrypt_secret(
        json.dumps(
            {
                "appointment_id": 101,
                "service": service_name,
                "date": "2027-02-03",
                "time": "10:00",
                "status": "confirmed",
                "previous": ("2027-02-02", "09:00"),
                "modality": "domicilio",
            }
        )
    )
    assert appointment_changes.dispatch_change(
        {
            "id": 42,
            "business_id": 1,
            "notification_type": "appointment_rescheduled",
            "payload_encrypted": payload,
            "destination": "synthetic@example.test",
        }
    ) == (True, None)
    assert "Dejar espacio para el equipo" in sent[0][6] + sent[0][7]
