"""DOM-07.4 grouped home visits on disposable SQLite."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta

import pytest

from database.database import get_connection
from services import appointments
from services import domicilio_group_bookings as groups

pytestmark = pytest.mark.no_pg


@pytest.fixture
def group_setup(sqlite_temp_db, monkeypatch):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-test-location-key-0123456789")
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE business_settings SET slot_duration=30,break_between_slots=0 WHERE business_id=1"
        )
        conn.execute(
            "UPDATE weekly_schedules SET is_open=1,morning_start='09:00',morning_end='18:00',"
            "afternoon_start=NULL,afternoon_end=NULL WHERE business_id=1"
        )
        services = conn.execute(
            "SELECT id,name FROM services WHERE business_id=1 ORDER BY id LIMIT 3"
        ).fetchall()
        assert len(services) == 3
        for index, service in enumerate(services):
            conn.execute(
                "UPDATE services SET price=?,duration=? WHERE id=? AND business_id=1",
                (100 + index * 50, (30, 20, 30)[index], service["id"]),
            )
        conn.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) VALUES(1,1,1,'ambas')"
        )
        for service in services:
            conn.execute(
                "INSERT INTO domicilio_service_modes(business_id,service_id,mode) VALUES(1,?,'ambas')",
                (service["id"],),
            )
        resource_id = int(
            conn.execute(
                "INSERT INTO resources(business_id,name,active) VALUES(1,'Grupo pro',1) RETURNING id"
            ).fetchone()["id"]
        )
        user_id = int(
            conn.execute(
                "INSERT INTO users(email,password_hash,active) VALUES('dom-group-pro@example.test','hash',1) RETURNING id"
            ).fetchone()["id"]
        )
        role_id = int(conn.execute("SELECT id FROM roles WHERE name='staff'").fetchone()["id"])
        conn.execute(
            "INSERT INTO business_users(user_id,business_id,role_id) VALUES(?,?,?)",
            (user_id, 1, role_id),
        )
        professional_id = int(
            conn.execute(
                "INSERT INTO domicilio_professionals(business_id,user_id,resource_id,active) VALUES(1,?,?,1) RETURNING id",
                (user_id, resource_id),
            ).fetchone()["id"]
        )
        for day in range(7):
            for modality in ("local", "domicilio"):
                schedule_id = int(
                    conn.execute(
                        "INSERT INTO domicilio_weekly_schedules(business_id,professional_id,modality,day_of_week,is_open) "
                        "VALUES(1,?,?,?,1) RETURNING id",
                        (professional_id, modality, day),
                    ).fetchone()["id"]
                )
                conn.execute(
                    "INSERT INTO domicilio_schedule_blocks(business_id,schedule_id,start_time,end_time) VALUES(1,?,'09:00','18:00')",
                    (schedule_id,),
                )
        conn.execute(
            "INSERT INTO domicilio_travel_settings(business_id,local_to_domicilio,domicilio_to_local,domicilio_to_domicilio) "
            "VALUES(1,10,12,15)"
        )
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency,active) "
            "VALUES(1,'Córdoba','Centro',250,'ARS',1)"
        )
        conn.commit()
    groups.configure(1, user_id, True, 4)
    monkeypatch.setattr(appointments, "_consume_otp", lambda *_args: (None, None))
    day = date.today() + timedelta(days=2)
    while day.weekday() == 6:
        day += timedelta(days=1)
    location = {"locality": "Córdoba", "zone": "Centro", "street": "Calle 1", "reference": "Portón"}
    services_names = [item["name"] for item in services]
    return {
        "resource": resource_id,
        "services": services_names,
        "date": day.isoformat(),
        "location": location,
    }


def _book(setup, key="dom-group-key-01", services=None, at="10:00"):
    from services.domicilio_group_bookings import quote_group

    participant_services = services or setup["services"]
    with closing(get_connection()) as conn:
        quote = quote_group(conn, 1, participant_services, setup["location"])
    return appointments.create_appointment(
        "Responsable de prueba",
        "3838439000",
        participant_services[0],
        setup["date"],
        at,
        1,
        email="responsable@example.test",
        resource_id=setup["resource"],
        idempotency_key=key,
        modality="domicilio",
        domicilio_location=setup["location"],
        accepted_total_cents=quote["total_cents"],
        group_services=participant_services,
        verification_id=777,
    )


def test_group_quote_booking_idempotency_schedule_and_management(group_setup):
    setup = group_setup
    result = _book(setup)
    assert result["success"], result
    assert (result["duration"], result["group_participant_count"]) == (80, 3)
    assert result["service_total_cents"] == 45000
    assert result["travel_cents"] == 250
    assert result["total_cents"] == 45250
    replay = _book(setup)
    assert replay["success"] and replay.get("idempotent_replay") is True
    occupied = _book(setup, key="dom-group-key-02")
    assert not occupied["success"] and occupied["reason"] == "occupied"
    with closing(get_connection()) as conn:
        group = groups.group_for_admin(conn, 1, result["appointment_id"])
        assert group and [item["duration"] for item in group["participants"]] == [30, 20, 30]
        assert conn.execute("SELECT count(*) FROM domicilio_group_bookings").fetchone()[0] == 1
        appointment = conn.execute(
            "SELECT appointment_end,duration FROM appointments WHERE id=? AND business_id=1",
            (result["appointment_id"],),
        ).fetchone()
        assert (str(appointment["appointment_end"])[:5], appointment["duration"]) == ("11:20", 80)
    failed_move = appointments.reschedule_appointment(
        result["appointment_id"],
        setup["date"],
        "17:00",
        None,
        1,
        management_token=result["management_token"],
    )
    assert not failed_move["success"]
    with closing(get_connection()) as conn:
        before = conn.execute(
            "SELECT appointment_time FROM appointments WHERE id=?", (result["appointment_id"],)
        ).fetchone()[0]
    assert str(before)[:5] == "10:00"
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE services SET price=999 WHERE business_id=1 AND name=?", (setup["services"][0],)
        )
        conn.commit()
    price_change = appointments.reschedule_appointment(
        result["appointment_id"],
        setup["date"],
        "12:00",
        None,
        1,
        management_token=result["management_token"],
    )
    assert not price_change["success"] and price_change["reason"] == "price_changed"
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE services SET price=100 WHERE business_id=1 AND name=?", (setup["services"][0],)
        )
        conn.commit()
    moved = appointments.reschedule_appointment(
        result["appointment_id"],
        setup["date"],
        "12:00",
        None,
        1,
        management_token=result["management_token"],
    )
    assert moved["success"], moved
    assert appointments.cancel_appointment(
        result["appointment_id"], None, 1, management_token=result["management_token"]
    )
    with closing(get_connection()) as conn:
        status = conn.execute(
            "SELECT status FROM appointments WHERE id=?", (result["appointment_id"],)
        ).fetchone()[0]
        assert status == "cancelled"


def test_group_activation_limit_isolation_and_individual_booking_compatibility(group_setup):
    setup = group_setup
    groups.configure(1, 1, False, 3)
    with closing(get_connection()) as conn, pytest.raises(ValueError, match="no están habilitadas"):
        groups.quote_group(conn, 1, setup["services"], setup["location"])
    with pytest.raises(ValueError, match="Configuración"):
        groups.configure(1, 1, True, 11)
    groups.configure(1, 1, True, 2)
    with closing(get_connection()) as conn:
        with pytest.raises(ValueError, match="límite"):
            groups.quote_group(conn, 1, setup["services"], setup["location"])
        conn.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES('Ajeno','grupo-ajeno',1,0)"
        )
        foreign_id = int(
            conn.execute("SELECT id FROM businesses WHERE slug='grupo-ajeno'").fetchone()[0]
        )
        conn.commit()
        with pytest.raises(ValueError, match="no están habilitadas"):
            groups.quote_group(conn, foreign_id, setup["services"][:2], setup["location"])
    no_proof = appointments.create_appointment(
        "Responsable",
        "3838439001",
        setup["services"][0],
        setup["date"],
        "10:00",
        1,
        email="sin-prueba@example.test",
        resource_id=setup["resource"],
        modality="domicilio",
        domicilio_location=setup["location"],
        accepted_total_cents=1,
        group_services=setup["services"][:2],
        idempotency_key="dom-group-no-proof",
    )
    assert no_proof["reason"] == "verification_required"
    individual = appointments.create_appointment(
        "Cliente individual",
        "3838439111",
        setup["services"][0],
        setup["date"],
        "13:00",
        1,
        resource_id=setup["resource"],
        idempotency_key="dom-individual-key",
        modality="local",
    )
    assert individual["success"], individual
    with closing(get_connection()) as conn:
        assert conn.execute("SELECT count(*) FROM domicilio_group_bookings").fetchone()[0] == 0


def test_concurrent_retries_create_one_group(group_setup):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: _book(group_setup, key="dom-group-race"), range(2)))
    assert all(result["success"] for result in results), results
    assert len({result["appointment_id"] for result in results}) == 1
    with closing(get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM appointments WHERE idempotency_key='dom-group-race'"
            ).fetchone()[0]
            == 1
        )
        assert conn.execute("SELECT count(*) FROM domicilio_group_bookings").fetchone()[0] == 1


def test_group_and_individual_reservations_cannot_overlap(group_setup):
    setup = group_setup
    group = _book(setup, key="dom076-group-overlap-a")
    assert group["success"], group
    individual_overlap = appointments.create_appointment(
        "Cliente individual",
        "3838439117",
        setup["services"][0],
        setup["date"],
        "10:30",
        1,
        resource_id=setup["resource"],
        idempotency_key="dom076-individual-overlap-a",
        modality="local",
    )
    assert not individual_overlap["success"]
    assert appointments.cancel_appointment(
        group["appointment_id"], None, 1, management_token=group["management_token"]
    )

    individual = appointments.create_appointment(
        "Cliente individual",
        "3838439118",
        setup["services"][0],
        setup["date"],
        "13:00",
        1,
        resource_id=setup["resource"],
        idempotency_key="dom076-individual-overlap-b",
        modality="local",
    )
    assert individual["success"], individual
    group_overlap = _book(setup, key="dom076-group-overlap-b", at="13:00")
    assert not group_overlap["success"]
    with closing(get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM domicilio_group_bookings g JOIN appointments a "
                "ON a.id=g.appointment_id AND a.business_id=g.business_id "
                "WHERE a.idempotency_key='dom076-group-overlap-b'"
            ).fetchone()[0]
            == 0
        )


def test_group_settings_route_requires_owner_admin_and_csrf(group_setup, monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    from werkzeug.security import generate_password_hash

    import app as application
    from database.seed_auth import provision_owner_from_bootstrap

    provision_owner_from_bootstrap(
        1, "dom-group-owner@example.test", generate_password_hash("local-test-password")
    )
    client = application.app.test_client()
    assert client.post("/admin/domicilio/grupal", data={"enabled": "1"}).status_code == 302
    client.get("/login")
    with client.session_transaction() as session:
        csrf_token = session["csrf_token"]
    response = client.post(
        "/login",
        data={
            "email": "dom-group-owner@example.test",
            "password": "local-test-password",
            "csrf_token": csrf_token,
        },
    )
    assert response.status_code == 302
    client.get("/admin/domicilio")
    with client.session_transaction() as session:
        csrf_token = session["csrf_token"]
    assert (
        client.post(
            "/admin/domicilio/grupal", data={"enabled": "1", "max_participants": "4"}
        ).status_code
        == 400
    )
    response = client.post(
        "/admin/domicilio/grupal",
        data={"csrf_token": csrf_token, "enabled": "1", "max_participants": "4"},
    )
    assert response.status_code == 302


def test_opted_in_notice_instructions_cover_every_group_service(group_setup):
    from services import domicilio_confirmation_notices as notices
    from services import domicilio_preparation

    setup = group_setup
    result = _book(setup, key="dom-group-notice-key")
    assert result["success"]
    domicilio_preparation.configure(1, 1, True, True)
    with closing(get_connection()) as conn:
        service_ids = {
            row["name"]: row["id"]
            for row in conn.execute(
                "SELECT id,name FROM services WHERE business_id=1 AND name IN (?,?,?)",
                setup["services"],
            ).fetchall()
        }
    expected = []
    for position, service_name in enumerate(setup["services"]):
        instruction = f"Preparación {position + 1}"
        domicilio_preparation.save_item(1, None, service_ids[service_name], instruction, 0)
        expected.append(instruction)
    with closing(get_connection()) as conn:
        appointment = conn.execute(
            "SELECT id,service FROM appointments WHERE id=? AND business_id=1",
            (result["appointment_id"],),
        ).fetchone()
        assert notices.preparation_instructions_for_appointment(conn, 1, appointment) == expected
