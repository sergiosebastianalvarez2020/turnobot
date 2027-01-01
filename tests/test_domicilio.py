"""Fundaciones Domicilio sobre SQLite descartable."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from werkzeug.security import generate_password_hash

import app as application
from database import database as db
from database.seed_auth import provision_owner_from_bootstrap
from services import appointments, domicilio, domicilio_booking, platform

pytestmark = pytest.mark.no_pg


def _csrf(client, path):
    client.get(path)
    with client.session_transaction() as session:
        return session["csrf_token"]


@pytest.fixture
def setup(sqlite_temp_db, monkeypatch):
    monkeypatch.delenv("TURNOBOT_DOMICILIO_ENABLED", raising=False)
    with closing(db.get_connection()) as conn:
        other = conn.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES ('Otro','otro-dom',1,0)"
        ).lastrowid
        service = conn.execute(
            "INSERT INTO services(business_id,name,duration) VALUES (?,'Ajeno',30)", (other,)
        ).lastrowid
        conn.commit()
    return other, service


def _configure_agenda(monkeypatch, professional_count=1, travel=None, schedule_overrides=None):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    with closing(db.get_connection()) as conn:
        services = conn.execute(
            "SELECT id,name,duration FROM services WHERE business_id=1 AND active ORDER BY id"
        ).fetchall()
        conn.execute(
            "UPDATE business_settings SET slot_duration=5,break_between_slots=0 WHERE business_id=1"
        )
        business_hours = {
            row["day_of_week"]: row
            for row in conn.execute(
                "SELECT day_of_week,is_open,morning_start,morning_end,afternoon_start,afternoon_end "
                "FROM weekly_schedules WHERE business_id=1"
            ).fetchall()
        }
        mappings = []
        for index in range(professional_count):
            resource_id = conn.execute(
                "INSERT INTO resources(business_id,name,active) VALUES(1,?,1) RETURNING id",
                (f"DOM profesional {index}",),
            ).fetchone()["id"]
            user_id = conn.execute(
                "INSERT INTO users(email,password_hash) VALUES(?,?) RETURNING id",
                (f"dom-professional-{index}@example.test", "test-hash"),
            ).fetchone()["id"]
            role_id = conn.execute("SELECT id FROM roles WHERE name='staff'").fetchone()["id"]
            conn.execute(
                "INSERT INTO business_users(user_id,business_id,role_id) VALUES(?,1,?)",
                (user_id, role_id),
            )
            mappings.append({"user_id": user_id, "resource_id": resource_id})
        conn.commit()

    schedules = {}
    for mapping in mappings:
        for modality in ("local", "domicilio"):
            for day in range(7):
                row = business_hours.get(day)
                blocks = []
                if row and row["is_open"]:
                    for start_key, end_key in (
                        ("morning_start", "morning_end"),
                        ("afternoon_start", "afternoon_end"),
                    ):
                        start, end = row[start_key], row[end_key]
                        if start and end:
                            blocks.append((str(start)[:5], str(end)[:5]))
                if schedule_overrides is not None:
                    blocks = schedule_overrides.get((modality, day), [])
                schedules[(mapping["user_id"], mapping["resource_id"], modality, day)] = blocks

    domicilio.set_authorization(1, True, 1)
    domicilio.save_settings(
        1,
        True,
        "ambas",
        {service["id"]: "ambas" for service in services},
        1,
        agenda_professionals=mappings,
        weekly_schedules=schedules,
        travel=travel or {},
    )
    return services[0], mappings, business_hours


def _future_day(day_of_week):
    day = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date() + timedelta(days=7)
    while day.weekday() != day_of_week:
        day += timedelta(days=1)
    return day.isoformat()


def _travel_conflict(resource_id, appointment_date, start, end, modality):
    with closing(db.get_connection()) as conn:
        return domicilio.travel_conflict(
            conn, 1, resource_id, appointment_date, start, end, modality
        )


def _service_modes():
    with closing(db.get_connection()) as conn:
        return {
            row["id"]: "ambas"
            for row in conn.execute(
                "SELECT id FROM services WHERE business_id=1 ORDER BY id"
            ).fetchall()
        }


def test_defaults_and_global(setup):
    config = domicilio.get_settings(1)
    assert (config["mode"], config["authorized"], config["enabled"], config["effective"]) == (
        "local",
        0,
        0,
        False,
    )
    with pytest.raises(domicilio.DomicilioError):
        domicilio.set_authorization(1, True, 1)
    with pytest.raises(domicilio.DomicilioError):
        domicilio.save_settings(1, True, "ambas", {}, 1)


def test_authorization_validation_and_audit(setup, monkeypatch):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    ids = [s["id"] for s in domicilio.get_settings(1)["services"]]
    with pytest.raises(domicilio.DomicilioError):
        domicilio.save_settings(1, True, "local", dict.fromkeys(ids, "local"), 2)
    domicilio.set_authorization(1, True, 9)
    with pytest.raises(domicilio.DomicilioError):
        domicilio.save_settings(1, True, "invalid", dict.fromkeys(ids, "local"), 2)
    with pytest.raises(domicilio.DomicilioError):
        domicilio.save_settings(1, True, "local", dict.fromkeys(ids, "domicilio"), 2)
    with pytest.raises(domicilio.DomicilioError):
        domicilio.save_settings(1, True, "ambas", {setup[1]: "local"}, 2)
    domicilio.save_settings(1, True, "ambas", dict.fromkeys(ids, "ambas"), 2)
    assert domicilio.get_settings(1)["effective"]
    assert not domicilio.get_settings(setup[0])["effective"]
    domicilio.set_authorization(1, False, 9)
    assert not domicilio.get_settings(1)["effective"]
    assert [e["action"] for e in domicilio.audit_entries(1)] == [
        "authorization",
        "configuration",
        "authorization",
    ]
    assert all(e["created_at"] for e in domicilio.audit_entries(1))


def test_routes_permissions_csrf_and_scope(setup, monkeypatch):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    provision_owner_from_bootstrap(
        1, "dom-owner@example.test", generate_password_hash("local-test-password")
    )
    platform.create_superadmin("dom-platform@example.test", "local-test-password", "QA")
    client = application.app.test_client()
    assert client.post("/admin/domicilio", data={"enabled": "1"}).status_code == 302
    assert client.post("/superadmin/negocios/1/domicilio").status_code == 302
    token = _csrf(client, "/login")
    assert (
        client.post(
            "/login",
            data={
                "email": "dom-owner@example.test",
                "password": "local-test-password",
                "csrf_token": token,
            },
        ).status_code
        == 302
    )
    token = _csrf(client, "/admin/domicilio")
    assert client.post("/admin/domicilio", data={"enabled": "1"}).status_code == 400
    assert (
        client.post("/admin/domicilio", data={"csrf_token": token, "mode": "local"}).status_code
        == 400
    )
    assert (
        client.post(
            "/superadmin/negocios/1/domicilio", data={"csrf_token": token, "authorized": "1"}
        ).status_code
        == 302
    )
    token = _csrf(client, "/superadmin/login")
    assert (
        client.post(
            "/superadmin/login",
            data={
                "email": "dom-platform@example.test",
                "password": "local-test-password",
                "csrf_token": token,
            },
        ).status_code
        == 302
    )
    token = _csrf(client, "/superadmin/negocios/1/domicilio")
    assert (
        client.post("/superadmin/negocios/1/domicilio", data={"authorized": "1"}).status_code == 400
    )
    assert (
        client.post(
            "/superadmin/negocios/1/domicilio", data={"authorized": "1", "csrf_token": token}
        ).status_code
        == 302
    )
    token = _csrf(client, "/admin/domicilio")
    config = domicilio.get_settings(1)
    form = {"csrf_token": token, "enabled": "1", "mode": "ambas"}
    form.update({f"service_{s['id']}": "ambas" for s in config["services"]})
    assert client.post("/admin/domicilio", data=form).status_code == 302
    assert domicilio.get_settings(1)["effective"]
    assert not domicilio.get_settings(setup[0])["authorized"]
    assert client.post("/b/otro-dom/admin/domicilio", data={"csrf_token": token}).status_code in (
        302,
        404,
    )


def test_local_booking_remains_available(setup, monkeypatch):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    domicilio.set_authorization(1, True, 1)
    day = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date() + timedelta(days=2)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    result = appointments.create_appointment(
        "Ana Perez", "3838439222", "Corte", day.isoformat(), "09:00", 1
    )
    assert result["success"]


def test_staff_cannot_configure(setup, monkeypatch):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    domicilio.set_authorization(1, True, 1)
    with closing(db.get_connection()) as conn:
        user = db.create_user_scoped(
            "dom-staff@example.test", generate_password_hash("staff-test-password")
        )
        db.create_membership_scoped(user, 1, "staff")
        conn.commit()
    client = application.app.test_client()
    token = _csrf(client, "/login")
    response = client.post(
        "/login",
        data={
            "email": "dom-staff@example.test",
            "password": "staff-test-password",
            "csrf_token": token,
        },
    )
    assert response.status_code == 302
    with client.session_transaction() as session:
        token = session["csrf_token"]
    response = client.post(
        "/admin/domicilio", data={"csrf_token": token, "enabled": "1", "mode": "ambas"}
    )
    assert response.status_code == 302
    assert not domicilio.get_settings(1)["effective"]


def test_postgres_adapter_preserves_integer_flags():
    from database.pg_pool import adapt_query_for_postgres

    _, params = adapt_query_for_postgres(
        "INSERT INTO domicilio_settings (business_id,authorized,module_active,mode) VALUES (?,?,0,?)",
        (1, 1, "local"),
    )
    assert type(params[1]) is int


def test_agenda_hours_are_per_mode_and_cannot_cross_business_hours(setup, monkeypatch):
    with closing(db.get_connection()) as conn:
        business_hours = {
            row["day_of_week"]: row
            for row in conn.execute(
                "SELECT day_of_week,is_open,morning_start,morning_end,afternoon_start,afternoon_end "
                "FROM weekly_schedules WHERE business_id=1"
            ).fetchall()
        }
    open_days = [day for day, row in business_hours.items() if row["is_open"]]
    local_day, home_day = open_days[:2]
    local_window = business_hours[local_day]
    home_window = business_hours[home_day]
    local_block = (str(local_window["morning_start"])[:5], str(local_window["morning_end"])[:5])
    home_block = (
        str(home_window["afternoon_start"] or home_window["morning_start"])[:5],
        str(home_window["afternoon_end"] or home_window["morning_end"])[:5],
    )
    service, mappings, _ = _configure_agenda(
        monkeypatch,
        schedule_overrides={
            ("local", local_day): [local_block],
            ("domicilio", home_day): [home_block],
        },
    )
    resource_id = mappings[0]["resource_id"]
    assert appointments.get_available_slots(
        _future_day(local_day), 1, service["name"], duration=15, resource_id=resource_id
    )
    assert (
        appointments.get_available_slots(
            _future_day(local_day),
            1,
            service["name"],
            duration=15,
            resource_id=resource_id,
            modality="domicilio",
        )
        == []
    )
    home_slots = appointments.get_available_slots(
        _future_day(home_day),
        1,
        service["name"],
        duration=15,
        resource_id=resource_id,
        modality="domicilio",
    )
    assert home_slots and home_slots[0] == home_block[0]
    with pytest.raises(domicilio.DomicilioError, match="horario general"):
        invalid = {
            (mappings[0]["user_id"], resource_id, mode, day): []
            for mode in ("local", "domicilio")
            for day in range(7)
        }
        invalid[(mappings[0]["user_id"], resource_id, "local", local_day)] = [("00:00", "01:00")]
        domicilio.save_settings(
            1,
            True,
            "ambas",
            _service_modes(),
            1,
            agenda_professionals=mappings,
            weekly_schedules=invalid,
        )


def test_professional_identity_and_resource_capacity_are_consistent(setup, monkeypatch):
    service, mappings, business_hours = _configure_agenda(monkeypatch, professional_count=2)
    open_day = next(day for day, row in business_hours.items() if row["is_open"])
    appointment_date = _future_day(open_day)
    start = str(business_hours[open_day]["morning_start"])[:5]
    first = appointments.create_appointment(
        "Ana Perez",
        "3838439201",
        service["name"],
        appointment_date,
        start,
        1,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
    )
    second = appointments.create_appointment(
        "Bea Perez",
        "3838439202",
        service["name"],
        appointment_date,
        start,
        1,
        resource_id=mappings[1]["resource_id"],
        enforce_contact_limit=False,
    )
    duplicate = appointments.create_appointment(
        "Ceci Perez",
        "3838439203",
        service["name"],
        appointment_date,
        start,
        1,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
    )
    assert first["success"] and second["success"]
    assert not duplicate["success"] and duplicate["reason"] == "occupied"

    duplicate_identity = [
        {"user_id": mappings[0]["user_id"], "resource_id": mappings[0]["resource_id"]},
        {"user_id": mappings[0]["user_id"], "resource_id": mappings[1]["resource_id"]},
    ]
    with pytest.raises(domicilio.DomicilioError, match="(?i)cada persona"):
        domicilio.save_settings(
            1,
            True,
            "ambas",
            _service_modes(),
            1,
            agenda_professionals=duplicate_identity,
            weekly_schedules={},
        )


def test_travel_transitions_use_one_directional_margin_and_allow_exact_boundary(setup, monkeypatch):
    service, mappings, business_hours = _configure_agenda(
        monkeypatch,
        travel={"local_to_domicilio": 20, "domicilio_to_local": 15, "domicilio_to_domicilio": 10},
    )
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-test-key-only-0123456789abcdef")
    location = {"locality": "Catamarca", "zone": "Centro", "reference": "Portón azul"}
    with closing(db.get_connection()) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(1,'Catamarca','Centro',500)"
        )
        conn.commit()
    open_day = next(day for day, row in business_hours.items() if row["is_open"])
    appointment_date = _future_day(open_day)
    resource_id = mappings[0]["resource_id"]
    start = str(business_hours[open_day]["morning_start"])[:5]
    start_minutes = appointments._to_minutes(start)
    with closing(db.get_connection()) as conn:
        conn.execute("UPDATE services SET duration=45 WHERE id=?", (service["id"],))
        conn.commit()
    local = appointments.create_appointment(
        "Dora Perez",
        "3838439211",
        service["name"],
        appointment_date,
        start,
        1,
        resource_id=resource_id,
        enforce_contact_limit=False,
    )
    assert local["success"]
    blocked_home = appointments._to_hhmm(start_minutes + 45 + 15)
    exact_home = appointments._to_hhmm(start_minutes + 45 + 20)
    assert _travel_conflict(
        resource_id,
        appointment_date,
        blocked_home,
        appointments._to_hhmm(appointments._to_minutes(blocked_home) + 45),
        "domicilio",
    )
    available_home = appointments.get_available_times(
        appointment_date, 1, service["name"], resource_id, modality="domicilio"
    )
    assert blocked_home not in available_home
    assert exact_home in available_home
    with closing(db.get_connection()) as conn:
        accepted_total = domicilio_booking.quote(conn, 1, service["name"], location)["total_cents"]
    home = appointments.create_appointment(
        "Ema Perez",
        "3838439212",
        service["name"],
        appointment_date,
        exact_home,
        1,
        resource_id=resource_id,
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=location,
        accepted_total_cents=accepted_total,
    )
    assert home["success"]
    home_end = appointments._to_hhmm(appointments._to_minutes(exact_home) + 45)
    blocked_home_again = appointments._to_hhmm(appointments._to_minutes(home_end) + 5)
    exact_home_again = appointments._to_hhmm(appointments._to_minutes(home_end) + 10)
    assert _travel_conflict(
        resource_id,
        appointment_date,
        blocked_home_again,
        appointments._to_hhmm(appointments._to_minutes(blocked_home_again) + 15),
        "domicilio",
    )
    assert not _travel_conflict(
        resource_id,
        appointment_date,
        exact_home_again,
        appointments._to_hhmm(appointments._to_minutes(exact_home_again) + 15),
        "domicilio",
    )
    exact_local = appointments._to_hhmm(appointments._to_minutes(home_end) + 15)
    blocked_local = appointments._to_hhmm(appointments._to_minutes(home_end) + 10)
    assert _travel_conflict(
        resource_id,
        appointment_date,
        blocked_local,
        appointments._to_hhmm(appointments._to_minutes(blocked_local) + 45),
        "local",
    )
    available_local = appointments.get_available_times(
        appointment_date, 1, service["name"], resource_id, modality="local"
    )
    assert blocked_local not in available_local
    assert exact_local in available_local
    assert not _travel_conflict(
        resource_id,
        appointment_date,
        exact_local,
        appointments._to_hhmm(appointments._to_minutes(exact_local) + 45),
        "local",
    )
    with closing(db.get_connection()) as conn:
        assert domicilio.travel_minutes(conn, 1, "local", "local") == 0


def test_revocation_blocks_home_availability_and_keeps_local_booking(setup, monkeypatch):
    service, mappings, business_hours = _configure_agenda(monkeypatch)
    open_day = next(day for day, row in business_hours.items() if row["is_open"])
    appointment_date = _future_day(open_day)
    resource_id = mappings[0]["resource_id"]
    start = str(business_hours[open_day]["morning_start"])[:5]
    domicilio.set_authorization(1, False, 99)
    assert (
        appointments.get_available_times(
            appointment_date, 1, service["name"], resource_id, modality="domicilio"
        )
        == []
    )
    home = appointments.create_appointment(
        "Feli Perez",
        "3838439221",
        service["name"],
        appointment_date,
        start,
        1,
        resource_id=resource_id,
        enforce_contact_limit=False,
        modality="domicilio",
    )
    local = appointments.create_appointment(
        "Gabi Perez",
        "3838439222",
        service["name"],
        appointment_date,
        start,
        1,
        resource_id=resource_id,
        enforce_contact_limit=False,
    )
    assert not home["success"]
    assert local["success"]


def test_schedule_updates_keep_existing_booking_and_failed_reschedule_keeps_origin(
    setup, monkeypatch
):
    service, mappings, business_hours = _configure_agenda(monkeypatch)
    open_day = next(day for day, row in business_hours.items() if row["is_open"])
    appointment_date = _future_day(open_day)
    resource_id = mappings[0]["resource_id"]
    start = str(business_hours[open_day]["morning_start"])[:5]
    booking = appointments.create_appointment(
        "Hana Perez",
        "3838439231",
        service["name"],
        appointment_date,
        start,
        1,
        resource_id=resource_id,
        enforce_contact_limit=False,
    )
    assert booking["success"]
    closed_schedule = {
        (mappings[0]["user_id"], resource_id, modality, day): []
        for modality in ("local", "domicilio")
        for day in range(7)
    }
    domicilio.save_settings(
        1,
        True,
        "ambas",
        _service_modes(),
        1,
        agenda_professionals=mappings,
        weekly_schedules=closed_schedule,
    )
    conn = db.get_connection()
    try:
        saved = conn.execute(
            "SELECT appointment_date,appointment_time FROM appointments WHERE id=?",
            (booking["appointment_id"],),
        ).fetchone()
    finally:
        conn.close()
    public_result = appointments.reschedule_appointment(
        booking["appointment_id"],
        appointment_date,
        "23:55",
        "3838439231",
        business_id=1,
        management_token=booking["management_token"],
    )
    admin_result = appointments.reschedule_appointment_admin(
        booking["appointment_id"], appointment_date, "23:55", business_id=1
    )
    assert not public_result["success"]
    assert not admin_result["success"]
    conn = db.get_connection()
    try:
        after = conn.execute(
            "SELECT appointment_date,appointment_time FROM appointments WHERE id=?",
            (booking["appointment_id"],),
        ).fetchone()
    finally:
        conn.close()
    assert tuple(saved) == tuple(after)


def test_sqlite_concurrent_bookings_serialize_one_professional(setup, monkeypatch):
    service, mappings, business_hours = _configure_agenda(monkeypatch)
    open_day = next(day for day, row in business_hours.items() if row["is_open"])
    appointment_date = _future_day(open_day)

    def book(index):
        return appointments.create_appointment(
            f"Concurrent SQLite {index}",
            f"383843926{index}",
            service["name"],
            appointment_date,
            str(business_hours[open_day]["morning_start"])[:5],
            1,
            resource_id=mappings[0]["resource_id"],
            enforce_contact_limit=False,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(book, (1, 2)))
    assert sum(bool(result["success"]) for result in results) == 1
    assert sum(result.get("reason") == "occupied" for result in results) == 1


def test_dom03_coverage_price_snapshot_and_private_address(setup, monkeypatch):
    service, mappings, hours = _configure_agenda(monkeypatch)
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-test-key-only-0123456789abcdef")
    day = next(day for day, row in hours.items() if row["is_open"])
    booking_date = _future_day(day)
    start = str(hours[day]["morning_start"])[:5]
    location = {"locality": "Catamarca", "zone": "Centro", "reference": "Portón azul"}
    with closing(db.get_connection()) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(1,'Catamarca','Centro',500)"
        )
        conn.commit()
        quote = domicilio_booking.quote(conn, 1, service["name"], location)
        assert quote["travel_cents"] == 500
        with pytest.raises(domicilio_booking.DomicilioBookingError):
            domicilio_booking.quote(conn, setup[0], service["name"], location)
        with pytest.raises(domicilio_booking.DomicilioBookingError):
            domicilio_booking.normalize_location({**location, "latitude": "91", "longitude": "-65"})
    values = dict(
        customer_name="Reserva Domicilio",
        phone="3838439901",
        service=service["name"],
        appointment_date=booking_date,
        appointment_time=start,
        business_id=1,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=location,
    )
    changed = appointments.create_appointment(
        **values, accepted_total_cents=quote["total_cents"] - 1
    )
    assert changed["reason"] == "price_changed"
    result = appointments.create_appointment(**values, accepted_total_cents=quote["total_cents"])
    assert result["success"]
    with closing(db.get_connection()) as conn:
        stored = conn.execute(
            "SELECT location_encrypted,total_cents FROM domicilio_appointment_details "
            "WHERE appointment_id=? AND business_id=1",
            (result["appointment_id"],),
        ).fetchone()
        assert stored["total_cents"] == quote["total_cents"]
        assert "Portón azul" not in stored["location_encrypted"]
        private = domicilio_booking.private_detail(conn, 1, result["appointment_id"])
        assert private["location"]["reference"] == "Portón azul"
        assert domicilio_booking.private_detail(conn, setup[0], result["appointment_id"]) is None
        conn.execute("UPDATE domicilio_zones SET active=0 WHERE business_id=1")
        conn.commit()
        with pytest.raises(domicilio_booking.DomicilioBookingError):
            domicilio_booking.quote(conn, 1, service["name"], location)


def test_dom03_zone_admin_csrf_and_public_quote(setup, monkeypatch):
    service, mappings, hours = _configure_agenda(monkeypatch)
    provision_owner_from_bootstrap(
        1, "dom03-owner@example.test", generate_password_hash("local-test-password")
    )
    client = application.app.test_client()
    token = _csrf(client, "/login")
    assert (
        client.post(
            "/login",
            data={
                "email": "dom03-owner@example.test",
                "password": "local-test-password",
                "csrf_token": token,
            },
        ).status_code
        == 302
    )
    page = client.get("/admin/domicilio")
    assert page.status_code == 200
    assert b"Cobertura y tarifas" in page.data
    zone_data = {
        "kind": "zone",
        "locality": "Catamarca",
        "name": "Centro",
        "fee": "7.50",
        "currency": "ARS",
        "active": "1",
    }
    assert client.post("/admin/domicilio/zones", data=zone_data).status_code == 400
    zone_data["csrf_token"] = _csrf(client, "/admin/domicilio")
    assert client.post("/admin/domicilio/zones", data=zone_data).status_code == 302
    with closing(db.get_connection()) as conn:
        slug = conn.execute("SELECT slug FROM businesses WHERE id=1").fetchone()["slug"]
    assert client.get(f"/b/{slug}/reservar").status_code == 200
    response = client.post(
        f"/b/{slug}/api/domicilio/quote",
        json={
            "service": service["name"],
            "location": {"locality": "Catamarca", "zone": "Centro", "reference": "Portón azul"},
        },
    )
    assert response.status_code == 200
    assert response.json["travel_cents"] == 750
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-test-key-only-0123456789abcdef")
    day = next(day for day, row in hours.items() if row["is_open"])
    booked = appointments.create_appointment(
        "Cliente Privado",
        "3838439631",
        service["name"],
        _future_day(day),
        str(hours[day]["morning_start"])[:5],
        1,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location={"locality": "Catamarca", "zone": "Centro", "reference": "Portón azul"},
        accepted_total_cents=response.json["total_cents"],
    )
    assert booked["success"]
    detail = client.get(f"/admin/domicilio/turno/{booked['appointment_id']}")
    assert detail.status_code == 200 and "Portón azul" in detail.get_data(as_text=True)
    change_form = {
        "csrf_token": _csrf(client, f"/admin/domicilio/turno/{booked['appointment_id']}"),
        "new_date": _future_day(day),
        "new_time": str(hours[day]["morning_start"])[:5],
        "locality": "Catamarca",
        "zone": "Centro",
        "reference": "Portón verde",
        "accepted_total_cents": str(response.json["total_cents"]),
    }
    assert (
        client.post(
            f"/admin/domicilio/turno/{booked['appointment_id']}", data=change_form
        ).status_code
        == 302
    )
    assert "Portón verde" in client.get(
        f"/admin/domicilio/turno/{booked['appointment_id']}"
    ).get_data(as_text=True)
    with closing(db.get_connection()) as conn:
        next_service = conn.execute(
            "INSERT INTO services(business_id,name,price,duration,active) "
            "VALUES(1,'Servicio domicilio nuevo',20,45,1) RETURNING id"
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO domicilio_service_modes(business_id,service_id,mode) "
            "VALUES(1,?,'domicilio')",
            (next_service,),
        )
        conn.commit()
        changed_price = domicilio_booking.quote(
            conn,
            1,
            "Servicio domicilio nuevo",
            {"locality": "Catamarca", "zone": "Centro", "reference": "Portón verde"},
        )["total_cents"]
    change_form["service"] = "Servicio domicilio nuevo"
    change_form["accepted_total_cents"] = str(changed_price)
    assert (
        client.post(
            f"/admin/domicilio/turno/{booked['appointment_id']}", data=change_form
        ).status_code
        == 302
    )
    with closing(db.get_connection()) as conn:
        updated = conn.execute(
            "SELECT service,duration FROM appointments WHERE id=?", (booked["appointment_id"],)
        ).fetchone()
        assert (updated["service"], updated["duration"]) == ("Servicio domicilio nuevo", 45)
    secure = client.get(
        f"/b/{slug}/turno/{booked['management_token']}?id={booked['appointment_id']}"
    )
    assert secure.status_code == 200 and "Portón verde" in secure.get_data(as_text=True)
    foreign = client.get(f"/b/otro-dom/admin/domicilio/turno/{booked['appointment_id']}")
    assert foreign.status_code in (302, 404)


def test_dom03_reschedule_price_change_preserves_original_and_revocation(setup, monkeypatch):
    service, mappings, hours = _configure_agenda(monkeypatch)
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-test-key-only-0123456789abcdef")
    day = next(day for day, row in hours.items() if row["is_open"])
    booking_date = _future_day(day)
    start = str(hours[day]["morning_start"])[:5]
    location = {"locality": "Catamarca", "zone": "Centro", "reference": "Portón azul"}
    with closing(db.get_connection()) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(1,'Catamarca','Centro',500)"
        )
        conn.commit()
        price = domicilio_booking.quote(conn, 1, service["name"], location)["total_cents"]
    booking = appointments.create_appointment(
        "Cambio Domicilio",
        "3838439611",
        service["name"],
        booking_date,
        start,
        1,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=location,
        accepted_total_cents=price,
    )
    assert booking["success"]
    with closing(db.get_connection()) as conn:
        conn.execute("UPDATE domicilio_zones SET fee_cents=900 WHERE business_id=1")
        conn.commit()
        new_price = domicilio_booking.quote(conn, 1, service["name"], location)["total_cents"]
    next_time = appointments._to_hhmm(appointments._to_minutes(start) + 120)
    failed = appointments.reschedule_appointment(
        booking["appointment_id"],
        booking_date,
        next_time,
        "",
        business_id=1,
        management_token=booking["management_token"],
    )
    assert failed["reason"] == "price_changed"
    with closing(db.get_connection()) as conn:
        row = conn.execute(
            "SELECT appointment_time FROM appointments WHERE id=?", (booking["appointment_id"],)
        ).fetchone()
        assert str(row["appointment_time"])[:5] == start
    changed = appointments.reschedule_appointment(
        booking["appointment_id"],
        booking_date,
        next_time,
        "",
        business_id=1,
        management_token=booking["management_token"],
        accepted_total_cents=new_price,
    )
    assert changed["success"]
    domicilio.set_authorization(1, False, 1)
    with closing(db.get_connection()) as conn:
        slug = conn.execute("SELECT slug FROM businesses WHERE id=1").fetchone()["slug"]
    quote_payload = {"service": service["name"], "location": location}
    client = application.app.test_client()
    assert client.post(f"/b/{slug}/api/domicilio/quote", json=quote_payload).status_code == 400
    quote_payload.update(
        {
            "appointment_id": booking["appointment_id"],
            "management_token": booking["management_token"],
        }
    )
    assert client.post(f"/b/{slug}/api/domicilio/quote", json=quote_payload).status_code == 200
    later = appointments._to_hhmm(appointments._to_minutes(start) + 60)
    preserved = appointments.reschedule_appointment(
        booking["appointment_id"],
        booking_date,
        later,
        "",
        business_id=1,
        management_token=booking["management_token"],
    )
    assert preserved["success"], preserved
    assert appointments.cancel_appointment(
        booking["appointment_id"], "", business_id=1, management_token=booking["management_token"]
    )


def test_dom03_free_fixed_and_zone_tariffs_and_migration_repeat(setup, monkeypatch):
    service, mappings, hours = _configure_agenda(monkeypatch)
    day = next(day for day, row in hours.items() if row["is_open"])
    location = {"locality": "Catamarca", "zone": "Centro", "reference": "Casa sin número"}
    with closing(db.get_connection()) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(1,'Catamarca','Centro',700)"
        )
        conn.commit()
        zone = domicilio_booking.quote(conn, 1, service["name"], location)
        assert zone["travel_cents"] == 700
        conn.execute(
            "INSERT INTO domicilio_pricing(business_id,tariff_mode,fixed_fee_cents) "
            "VALUES(1,'free',1100)"
        )
        conn.commit()
        assert domicilio_booking.quote(conn, 1, service["name"], location)["travel_cents"] == 0
        conn.execute("UPDATE domicilio_pricing SET tariff_mode='fixed' WHERE business_id=1")
        conn.commit()
        assert domicilio_booking.quote(conn, 1, service["name"], location)["travel_cents"] == 1100
    db.init_database()
    with closing(db.get_connection()) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM domicilio_zones WHERE business_id=1").fetchone()[0]
            == 1
        )
    result = appointments.create_appointment(
        "Sin Clave Domicilio",
        "3838439621",
        service["name"],
        _future_day(day),
        str(hours[day]["morning_start"])[:5],
        1,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=location,
        accepted_total_cents=zone["total_cents"],
    )
    assert result["reason"] in {"price_changed", "location_unavailable"}
