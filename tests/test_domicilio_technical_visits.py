"""DOM-07.5 diagnostic visits, estimates, and accepted execution booking."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from werkzeug.security import generate_password_hash

from database.database import get_connection
from database.seed_auth import provision_owner_from_bootstrap
from services import appointments, domicilio_booking
from services import domicilio_technical_visits as technical

pytestmark = pytest.mark.no_pg


@pytest.fixture
def technical_setup(sqlite_temp_db, monkeypatch):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "technical-test-location-key-0123456789ab")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    from tests.test_domicilio import _configure_agenda, _future_day

    service, mappings, _hours = _configure_agenda(monkeypatch)
    with closing(get_connection()) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(1,'Catamarca','Centro',500,'ARS')"
        )
        customer_id = int(
            conn.execute(
                "INSERT INTO customers(public_id,display_name,status) "
                "VALUES('dom075-customer','Responsable tÃ©cnico','verified') RETURNING id"
            ).fetchone()["id"]
        )
        conn.commit()
    technical.configure_service(1, int(service["id"]), mappings[0]["user_id"], True, 2500, 60)
    monkeypatch.setattr(appointments, "_consume_otp", lambda *_args: (customer_id, None))
    location = {
        "locality": "Catamarca",
        "zone": "Centro",
        "street": "Calle de prueba 15",
        "reference": "PortÃ³n de prueba",
    }
    day = _future_day(0)
    with closing(get_connection()) as conn:
        base_quote = domicilio_booking.quote(conn, 1, service["name"], location)
    accepted_visit_total = 2500 + base_quote["travel_cents"]
    visit = appointments.create_appointment(
        "Responsable tÃ©cnico",
        "3838439000",
        service["name"],
        day,
        "11:00",
        1,
        email="responsable-tecnico@example.test",
        resource_id=mappings[0]["resource_id"],
        idempotency_key="dom075-diagnostic-key",
        modality="domicilio",
        domicilio_location=location,
        accepted_total_cents=accepted_visit_total,
        verification_id=777,
        authenticated_customer_id=customer_id,
        technical_visit_description="El tablero elÃ©ctrico pierde energÃ­a al usar el horno.",
    )
    assert visit["success"], visit
    return {
        "service": service["name"],
        "service_id": int(service["id"]),
        "customer_id": customer_id,
        "resource_id": mappings[0]["resource_id"],
        "day": day,
        "location": location,
        "appointment_id": visit["appointment_id"],
    }


def _future_expiry():
    return (datetime.now(UTC) + timedelta(days=3)).isoformat()


def test_technical_visit_settings_default_is_disabled(sqlite_temp_db):
    with closing(get_connection()) as conn:
        service_id = conn.execute(
            "SELECT id FROM services WHERE business_id=1 AND active=TRUE ORDER BY id LIMIT 1"
        ).fetchone()[0]
        assert technical.settings(conn, 1, service_id)["enabled"] == 0


def test_technical_visit_settings_validation_and_tenant_scope(technical_setup):
    setup = technical_setup
    with closing(get_connection()) as conn:
        assert technical.settings(conn, 1, setup["service_id"])["enabled"] == 1
        assert technical.configuration_for_booking(conn, 2, setup["service"]) is None
    with pytest.raises(ValueError):
        technical.configure_service(1, setup["service_id"], 1, True, -1, 60)
    with pytest.raises(ValueError):
        technical.configure_service(2, setup["service_id"], 1, True, 2500, 60)


def test_estimate_expiry_and_accepted_version_is_immutable(technical_setup):
    setup = technical_setup
    expired = technical.create_estimate(
        1,
        setup["appointment_id"],
        1,
        "Revisar la instalación y localizar la falla.",
        [{"type": "labor", "description": "Diagnóstico", "quantity": 1, "unit_amount": "100"}],
        _future_expiry(),
        60,
    )
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE domicilio_technical_estimates SET valid_until=? WHERE id=?",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), expired["id"]),
        )
        conn.commit()
    with pytest.raises(ValueError, match="presupuesto"):
        technical.respond_to_estimate(
            1, setup["appointment_id"], setup["customer_id"], expired["id"], "accept"
        )
    with closing(get_connection()) as conn:
        status = conn.execute(
            "SELECT status FROM domicilio_technical_estimates WHERE id=?", (expired["id"],)
        ).fetchone()[0]
    assert status == "expired"

    accepted = technical.create_estimate(
        1,
        setup["appointment_id"],
        1,
        "Reemplazar el térmico principal.",
        [{"type": "labor", "description": "Mano de obra", "quantity": 1, "unit_amount": "175"}],
        _future_expiry(),
        60,
    )
    technical.respond_to_estimate(
        1, setup["appointment_id"], setup["customer_id"], accepted["id"], "accept"
    )
    newer = technical.create_estimate(
        1,
        setup["appointment_id"],
        1,
        "Reemplazar térmico y revisar tablero.",
        [{"type": "labor", "description": "Trabajo", "quantity": 1, "unit_amount": "210"}],
        _future_expiry(),
        75,
    )
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT id,status,total_cents FROM domicilio_technical_estimates "
            "WHERE business_id=1 AND visit_id=(SELECT id FROM domicilio_technical_visits "
            "WHERE diagnostic_appointment_id=?) ORDER BY version",
            (setup["appointment_id"],),
        ).fetchall()
    accepted_row = next(row for row in rows if row["id"] == accepted["id"])
    assert accepted_row["status"] == "accepted" and accepted_row["total_cents"] == 17500
    assert rows[-1]["id"] == newer["id"] and rows[-1]["status"] == "pending"


def test_concurrent_estimate_versions_and_failed_insert_roll_back(technical_setup):
    setup = technical_setup
    create_args = (
        1,
        setup["appointment_id"],
        1,
        "Inspeccionar el circuito y comprobar el tablero.",
        [{"type": "labor", "description": "Diagnóstico", "quantity": 1, "unit_amount": "90"}],
        _future_expiry(),
        60,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        concurrent = list(
            pool.map(lambda _index: technical.create_estimate(*create_args), range(2))
        )
    assert {row["version"] for row in concurrent} == {1, 2}
    latest = max(concurrent, key=lambda row: row["version"])
    with closing(get_connection()) as conn:
        conn.execute(
            "CREATE TRIGGER dom075_test_fail_estimate BEFORE INSERT ON domicilio_technical_estimates "
            "BEGIN SELECT RAISE(ABORT,'injected estimate failure'); END"
        )
        conn.commit()
    with pytest.raises(sqlite3.IntegrityError, match="injected estimate failure"):
        technical.create_estimate(*create_args)
    with closing(get_connection()) as conn:
        current = conn.execute(
            "SELECT status FROM domicilio_technical_estimates WHERE id=?", (latest["id"],)
        ).fetchone()[0]
        conn.execute("DROP TRIGGER dom075_test_fail_estimate")
        conn.commit()
    assert current == "pending"


def test_admin_technical_visit_configuration_requires_login_csrf_and_valid_values(technical_setup):
    import app as application
    from tests.test_domicilio import _csrf

    setup = technical_setup
    provision_owner_from_bootstrap(
        1, "dom075-owner@example.test", generate_password_hash("local-test-password")
    )
    client = application.app.test_client()
    path = "/admin/domicilio/visitas-tecnicas"
    assert client.post(path, data={"service_id": setup["service_id"]}).status_code == 302
    token = _csrf(client, "/login")
    assert (
        client.post(
            "/login",
            data={
                "email": "dom075-owner@example.test",
                "password": "local-test-password",
                "csrf_token": token,
            },
        ).status_code
        == 302
    )
    assert client.post(path, data={"service_id": setup["service_id"]}).status_code == 400
    csrf = _csrf(client, "/admin/domicilio")
    response = client.post(
        path,
        data={
            "csrf_token": csrf,
            "service_id": str(setup["service_id"]),
            "enabled": "1",
            "visit_fee": "35.50",
            "duration_minutes": "45",
        },
    )
    assert response.status_code == 302
    with closing(get_connection()) as conn:
        configured = technical.settings(conn, 1, setup["service_id"])
    assert configured["visit_fee_cents"] == 3550 and configured["duration_minutes"] == 45


def test_diagnostic_visit_versioned_estimates_and_execution(technical_setup):
    setup = technical_setup
    first = technical.create_estimate(
        1,
        setup["appointment_id"],
        1,
        "Reemplazar el interruptor y revisar el cableado.",
        [
            {"type": "labor", "description": "Mano de obra", "quantity": 2, "unit_amount": "120"},
            {
                "type": "material",
                "description": "Interruptor",
                "quantity": "1.5",
                "unit_amount": "30",
            },
        ],
        _future_expiry(),
        90,
        "Material sujeto a disponibilidad.",
    )
    assert (
        first["version"],
        first["labor_cents"],
        first["materials_cents"],
        first["total_cents"],
    ) == (1, 24000, 4500, 28500)
    clarification = technical.respond_to_estimate(
        1,
        setup["appointment_id"],
        setup["customer_id"],
        first["id"],
        "clarify",
        "Â¿Incluye revisar la tÃ©rmica?",
    )
    assert clarification["status"] == "clarification"
    second = technical.create_estimate(
        1,
        setup["appointment_id"],
        1,
        "Revisar cableado, tÃ©rmica y reemplazar el interruptor.",
        [{"type": "labor", "description": "Trabajo completo", "quantity": 1, "unit_amount": "310"}],
        _future_expiry(),
        90,
    )
    assert second["version"] == 2 and second["total_cents"] == 31000
    with pytest.raises(ValueError):
        technical.respond_to_estimate(
            1, setup["appointment_id"], setup["customer_id"], first["id"], "accept"
        )
    accepted = technical.respond_to_estimate(
        1, setup["appointment_id"], setup["customer_id"], second["id"], "accept"
    )
    assert accepted["status"] == "accepted" and accepted["total_cents"] == 31000
    replay = technical.respond_to_estimate(
        1, setup["appointment_id"], setup["customer_id"], second["id"], "accept"
    )
    assert replay["idempotent_replay"] is True
    with closing(get_connection()) as conn:
        detail = technical.visit_for_customer(
            conn, 1, setup["appointment_id"], setup["customer_id"]
        )
        assert detail and detail["estimates"][0]["status"] == "accepted"
        assert detail["estimates"][0]["total_cents"] == 31000
        assert (
            technical.visit_for_customer(conn, 2, setup["appointment_id"], setup["customer_id"])
            is None
        )
        execution = technical.execution_for_booking(conn, 1, second["id"], setup["customer_id"])
        assert execution and execution["execution_duration_minutes"] == 90

    execution_values = {
        "customer_name": "Responsable tÃ©cnico",
        "phone": "3838439000",
        "service": setup["service"],
        "appointment_date": setup["day"],
        "appointment_time": "23:00",
        "business_id": 1,
        "email": "responsable-tecnico@example.test",
        "resource_id": setup["resource_id"],
        "enforce_contact_limit": False,
        "modality": "domicilio",
        "accepted_total_cents": second["total_cents"],
        "authenticated_customer_id": setup["customer_id"],
        "technical_execution_estimate_id": second["id"],
        "idempotency_key": "dom075-execution-key",
    }
    with closing(get_connection()) as conn:
        available_execution_slots = appointments.get_available_slots(
            setup["day"],
            1,
            setup["service"],
            duration=90,
            connection=conn,
            resource_id=setup["resource_id"],
            modality="domicilio",
        )
    rejected = appointments.create_appointment(**execution_values)
    assert not rejected["success"]
    with closing(get_connection()) as conn:
        assert (
            conn.execute("SELECT count(*) FROM domicilio_technical_executions").fetchone()[0] == 0
        )
    execution_values["appointment_time"] = available_execution_slots[0]
    booked = appointments.create_appointment(**execution_values)
    assert booked["success"] and booked["duration"] == 90, booked
    replay_booking = appointments.create_appointment(**execution_values)
    assert replay_booking["success"] and replay_booking.get("idempotent_replay") is True
    with closing(get_connection()) as conn:
        saved = conn.execute(
            "SELECT accepted_total_cents FROM domicilio_technical_executions WHERE estimate_id=?",
            (second["id"],),
        ).fetchone()
        assert saved[0] == 31000
        assert (
            conn.execute("SELECT count(*) FROM domicilio_technical_executions").fetchone()[0] == 1
        )
