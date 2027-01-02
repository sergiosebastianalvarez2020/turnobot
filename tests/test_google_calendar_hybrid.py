"""Hybrid Calendar behavior on SQLite and real disposable PostgreSQL."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from threading import Barrier
from urllib.parse import parse_qs, urlsplit

import pytest

from database import database
from database.pg_pool import PgConnectionProxy, create_pg_pool
from services import appointments, calendar_availability, domicilio
from services import calendar_hybrid_settings as settings
from services import google_calendar_hybrid as hybrid
from services import google_calendar_outbox as outbox

pytestmark = pytest.mark.no_pg

DAY = "2031-02-05"
NOW = int(datetime(2031, 2, 5, 8, tzinfo=UTC).timestamp())


def _insert(db, sql, params):
    cursor = db.execute(sql, params)
    assert cursor.lastrowid
    return cursor.lastrowid


@pytest.fixture(params=("sqlite", "postgresql"))
def db_connect(request, tmp_path, monkeypatch):
    if request.param == "sqlite":
        path = tmp_path / "hybrid.db"
        monkeypatch.setattr(database, "DATABASE_PATH", path)
        database.init_database()

        def connect():
            db = sqlite3.connect(path)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            return db

        yield connect
        return

    monkeypatch.setattr(database, "get_backend", lambda: "postgresql")
    url = request.getfixturevalue("pg_test_database")
    with closing(create_pg_pool(url, min_size=1, max_size=4, timeout=5, open=True)) as pool:
        yield lambda: PgConnectionProxy(pool.getconn(), pool)


@pytest.fixture
def tenant(db_connect, monkeypatch):
    for module in (database, appointments, hybrid, settings, domicilio):
        monkeypatch.setattr(module, "get_connection", db_connect)
    for module in (settings, calendar_availability, hybrid):
        monkeypatch.setattr(module, "time", lambda: NOW)
    monkeypatch.setattr(
        hybrid, "_access_token", lambda db, row, force=False: ("provider-token", None)
    )
    with closing(db_connect()) as db:
        business = _insert(
            db, "INSERT INTO businesses (slug, name) VALUES (?, ?)", ("hybrid", "Hybrid")
        )
        other = _insert(
            db, "INSERT INTO businesses (slug, name) VALUES (?, ?)", ("outside", "Outside")
        )
        resource = _insert(
            db, "INSERT INTO resources (business_id, name) VALUES (?, ?)", (business, "A")
        )
        second = _insert(
            db, "INSERT INTO resources (business_id, name) VALUES (?, ?)", (business, "B")
        )
        outside = _insert(
            db, "INSERT INTO resources (business_id, name) VALUES (?, ?)", (other, "C")
        )
        db.execute(
            "INSERT INTO business_settings (business_id, timezone) VALUES (?, 'UTC')", (business,)
        )
        db.execute(
            """INSERT INTO google_calendar_connections
               (business_id, google_calendar_id, generation, access_token_encrypted)
               VALUES (?, 'primary', 'generation-a', 'encrypted')""",
            (business,),
        )
        db.execute(
            """INSERT INTO weekly_schedules (business_id, day_of_week, is_open, morning_start, morning_end)
               VALUES (?, ?, TRUE, '09:00', '17:00')""",
            (business, datetime.fromisoformat(DAY).weekday()),
        )
        db.execute(
            "INSERT INTO services (business_id, name, duration) VALUES (?, 'Consulta', 60)",
            (business,),
        )
        db.commit()
    return db_connect, business, resource, second, outside


def _event(start, end, **details):
    return {
        "id": details.pop("id", "external"),
        "start": {"dateTime": f"{DAY}T{start}:00+00:00"},
        "end": {"dateTime": f"{DAY}T{end}:00+00:00"},
        **details,
    }


def _response(*events, **kwargs):
    return 200, {"timeZone": "UTC", "items": list(events), **kwargs}


def _read(tenant, resource):
    connect, business, *_ = tenant
    with closing(connect()) as db:
        return calendar_availability.calendar_availability(db, business, resource, DAY, "UTC")


def _execute(tenant, sql, params=()):
    with closing(tenant[0]()) as db:
        cursor = db.execute(sql, params)
        if cursor.description:
            cursor.fetchall()
        db.commit()


def _force_refresh(tenant):
    _execute(
        tenant, "UPDATE google_calendar_hybrid SET due_at = 0 WHERE business_id = ?", (tenant[1],)
    )


def test_mode_scope_ownership_and_unverified_availability(tenant, monkeypatch):
    _, business, resource, second, outside = tenant
    assert settings.calendar_mode_status(business) is None
    assert _read(tenant, resource) is None
    assert not settings.configure_calendar_mode(business, "hybrid", outside)
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    assert not _read(tenant, resource).permits(600, 660)
    assert not _read(tenant, None).permits(600, 660)
    assert _read(tenant, second) is None
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(_event("10:15", "10:45"))
    )
    assert hybrid.process_hybrid_calendar()
    slots = appointments.get_available_times(
        DAY, business, service="Consulta", resource_id=resource
    )
    assert "09:00" in slots
    assert "10:00" not in slots
    assert "11:00" in slots
    assert "10:00" in appointments.get_available_times(
        DAY, business, service="Consulta", resource_id=second
    )
    assert settings.configure_calendar_mode(business, "basic", None)
    assert _read(tenant, resource) is None
    assert settings.calendar_mode_status(business) is None


def test_external_calendar_busy_uses_domicilio_transition_margin(tenant, monkeypatch):
    connect, business, resource, *_ = tenant
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    with closing(connect()) as db:
        user_id = _insert(
            db,
            "INSERT INTO users (email,password_hash,active) VALUES (?,'hash',TRUE)",
            ("dom-calendar@example.test",),
        )
        db.execute(
            "INSERT INTO business_users(user_id,business_id,role_id) "
            "SELECT ?,?,id FROM roles WHERE name='staff'",
            (user_id, business),
        )
        db.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) "
            "VALUES(?,1,1,'ambas') ON CONFLICT(business_id) DO UPDATE SET "
            "authorized=1,module_active=1,mode='ambas'",
            (business,),
        )
        db.execute(
            "INSERT INTO domicilio_professionals(business_id,user_id,resource_id) VALUES(?,?,?)",
            (business, user_id, resource),
        )
        db.execute(
            "INSERT INTO domicilio_travel_settings "
            "(business_id,local_to_domicilio,domicilio_to_local,domicilio_to_domicilio) "
            "VALUES(?,15,30,10)",
            (business,),
        )
        db.commit()
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(_event("10:00", "10:30"))
    )
    assert hybrid.process_hybrid_calendar()
    availability = _read(tenant, resource)
    assert availability is not None
    assert availability.permits(540, 570)
    assert not availability.permits(570, 600)
    assert not availability.permits(630, 660)
    assert availability.permits(660, 690)


def test_expanded_pages_private_fields_own_legacy_and_release(tenant, monkeypatch):
    connect, business, resource, *_ = tenant
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    stable = outbox.calendar_event_id(business, 123)
    _execute(
        tenant,
        """INSERT INTO google_calendar_outbox (business_id, appointment_id, generation, calendar_id, event_id)
           VALUES (?, 124, 'prior', 'primary', 'legacy') RETURNING appointment_id""",
        (business,),
    )
    responses = iter(
        (
            _response(
                _event(
                    "09:00",
                    "10:00",
                    id=stable,
                    extendedProperties={"private": {"turnobotAppointment": "123"}},
                ),
                _event("10:00", "11:00", id="legacy"),
                _event("11:00", "12:00", status="cancelled"),
                _event("12:00", "13:00", transparency="transparent"),
                _event(
                    "13:00",
                    "14:00",
                    id="recurrence-1",
                    summary="Private",
                    attendees=[{"email": "private@test"}],
                ),
                nextPageToken="second-page",
            ),
            _response(_event("13:30", "14:30", id="recurrence-2")),
        )
    )
    queries = []

    def request(url, method, **kwargs):
        assert method == "GET"
        params = parse_qs(urlsplit(url).query)
        queries.append(params)
        assert params["singleEvents"] == ["true"]
        assert params["showDeleted"] == ["false"]
        assert "summary" not in params["fields"][0]
        assert "attendees" not in params["fields"][0]
        return next(responses)

    monkeypatch.setattr(hybrid, "_request", request)
    assert hybrid.process_hybrid_calendar()
    assert queries[1]["pageToken"] == ["second-page"]
    snapshot = _read(tenant, resource)
    assert snapshot.permits(540, 780)
    assert not snapshot.permits(810, 870)
    assert not snapshot.permits(860, 920)
    assert snapshot.permits(870, 900)
    with closing(connect()) as db:
        rows = db.execute("SELECT * FROM google_calendar_busy").fetchall()
        assert len(rows) == 1
        assert len(rows[0]) == 3
    _force_refresh(tenant)
    monkeypatch.setattr(hybrid, "_request", lambda *args, **kwargs: _response())
    assert hybrid.process_hybrid_calendar()
    assert _read(tenant, resource).permits(780, 870)


def test_all_day_end_is_exclusive_in_calendar_timezone(tenant, monkeypatch):
    _, business, resource, *_ = tenant
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    event = {"id": "all-day", "start": {"date": DAY}, "end": {"date": "2031-02-06"}}
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(event, timeZone="America/Montevideo")
    )
    assert hybrid.process_hybrid_calendar()
    snapshot = _read(tenant, resource)
    assert snapshot.permits(0, 180)
    assert not snapshot.permits(180, 240)
    assert not snapshot.permits(1440, 1500)
    assert snapshot.permits(1620, 1680)


def test_expiry_quota_reauth_and_recovery(tenant, monkeypatch):
    _, business, resource, *_ = tenant
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    monkeypatch.setattr(hybrid, "_request", lambda *args, **kwargs: _response())
    assert hybrid.process_hybrid_calendar()
    assert settings.schedule_calendar_refresh(business)
    assert not settings.schedule_calendar_refresh(business)
    monkeypatch.setattr(hybrid, "_request", lambda *args, **kwargs: (429, {}))
    assert hybrid.process_hybrid_calendar()
    assert settings.calendar_mode_status(business)["error"] == "quota"
    assert _read(tenant, resource).permits(600, 660)
    monkeypatch.setattr(calendar_availability, "time", lambda: NOW + hybrid.FRESH_SECONDS)
    assert not _read(tenant, resource).permits(600, 660)
    _force_refresh(tenant)
    monkeypatch.setattr(hybrid, "_request", lambda *args, **kwargs: (401, {}))
    assert hybrid.process_hybrid_calendar()
    assert settings.calendar_mode_status(business)["error"] == "reconnect_required"
    _force_refresh(tenant)
    monkeypatch.setattr(calendar_availability, "time", lambda: NOW)
    monkeypatch.setattr(hybrid, "_request", lambda *args, **kwargs: _response())
    assert hybrid.process_hybrid_calendar()
    assert settings.calendar_mode_status(business)["fresh"]


def test_account_change_during_fetch_and_disconnect_discard_intervals(tenant, monkeypatch):
    connect, business, resource, *_ = tenant
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(_event("09:00", "10:00"))
    )
    assert hybrid.process_hybrid_calendar()
    _force_refresh(tenant)

    def change_account(*args, **kwargs):
        _execute(
            tenant,
            "UPDATE google_calendar_connections SET generation = 'generation-b' WHERE business_id = ?",
            (business,),
        )
        return _response(_event("10:00", "11:00"))

    monkeypatch.setattr(hybrid, "_request", change_account)
    assert hybrid.process_hybrid_calendar()
    assert not _read(tenant, resource).permits(600, 660)
    with closing(connect()) as db:
        assert not db.execute("SELECT * FROM google_calendar_busy").fetchall()
    monkeypatch.setattr(hybrid, "_request", lambda *args, **kwargs: _response())
    assert settings.calendar_mode_status(business)["needs_mapping"]
    assert not hybrid.process_hybrid_calendar()
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    assert hybrid.process_hybrid_calendar()
    assert _read(tenant, resource).permits(600, 660)
    _execute(tenant, "DELETE FROM google_calendar_connections WHERE business_id = ?", (business,))
    assert not _read(tenant, resource).permits(600, 660)
    assert settings.calendar_mode_status(business)["last_success"] is None


def test_booking_conflict_revalidation_and_concurrent_reservations(tenant, monkeypatch):
    _, business, resource, second, _ = tenant
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    assert (
        appointments.create_appointment(
            "Cliente",
            "3834000001",
            "Consulta",
            DAY,
            "10:00",
            business,
            resource_id=resource,
            enforce_contact_limit=False,
        )["reason"]
        == "occupied"
    )
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(_event("10:35", "11:15"))
    )
    assert hybrid.process_hybrid_calendar()
    assert (
        appointments.create_appointment(
            "Cliente",
            "3834000001",
            "Consulta",
            DAY,
            "10:00",
            business,
            resource_id=resource,
            enforce_contact_limit=False,
        )["reason"]
        == "occupied"
    )
    accepted = appointments.create_appointment(
        "Cliente",
        "3834000001",
        "Consulta",
        DAY,
        "10:00",
        business,
        resource_id=second,
        enforce_contact_limit=False,
    )
    assert accepted["success"]

    barrier = Barrier(2)

    def reserve(phone):
        barrier.wait(timeout=5)
        return appointments.create_appointment(
            "Cliente",
            phone,
            "Consulta",
            DAY,
            "12:00",
            business,
            resource_id=resource,
            enforce_contact_limit=False,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(reserve, ("3834000002", "3834000003")))
    assert [result["success"] for result in results].count(True) == 1
    assert any(result["reason"] == "occupied" for result in results)
    booked = next(result for result in results if result["success"])
    moved = appointments.reschedule_appointment_admin(
        booked["appointment_id"], DAY, "11:00", business
    )
    assert moved["reason"] == "occupied"
    assert settings.calendar_mode_status(business)["conflicts"] == 0
    _force_refresh(tenant)
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(_event("12:10", "12:20"))
    )
    assert hybrid.process_hybrid_calendar()
    assert settings.calendar_mode_status(business)["conflicts"] == 1


def test_daylight_saving_gap_and_repeated_time_are_safe():
    from zoneinfo import ZoneInfo

    zone = ZoneInfo("America/New_York")
    spring = datetime(2031, 3, 9, tzinfo=zone)
    spring_snapshot = calendar_availability.CalendarAvailability(spring, 0, 2**62, ())
    assert not spring_snapshot.permits(120, 150)
    assert spring_snapshot.permits(180, 210)

    autumn = datetime(2031, 11, 2, tzinfo=zone)
    later_start = int(autumn.replace(hour=1, minute=40, fold=1).timestamp())
    autumn_snapshot = calendar_availability.CalendarAvailability(
        autumn, 0, 2**62, ((later_start, later_start + 600),)
    )
    assert not autumn_snapshot.permits(90, 120)
    assert autumn_snapshot.permits(120, 150)


def test_partial_pagination_never_publishes_availability(tenant, monkeypatch):
    _, business, resource, *_ = tenant
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    monkeypatch.setattr(hybrid, "MAX_PAGES", 1)
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(nextPageToken="incomplete")
    )
    assert hybrid.process_hybrid_calendar()
    assert not _read(tenant, resource).permits(600, 660)
    assert settings.calendar_mode_status(business)["error"] == "calendar_too_large"
    _force_refresh(tenant)
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response({"id": "malformed", "start": {}})
    )
    assert hybrid.process_hybrid_calendar()
    assert settings.calendar_mode_status(business)["error"] == "invalid_snapshot"


def test_local_ai_availability_uses_tenant_snapshot_and_expiry(tenant, monkeypatch):
    from services import ai

    _, business, resource, second, outside = tenant
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(_event("10:00", "11:00"))
    )
    assert hybrid.process_hybrid_calendar()
    monkeypatch.setattr(ai, "get_available_times", appointments.get_available_times)
    arguments = {"fecha": DAY, "servicio": "Consulta", "resource_id": resource}
    result = ai.execute_tool("consultar_disponibilidad", arguments, business)
    assert "09:00" in result["horarios_disponibles"]
    assert "10:00" not in result["horarios_disponibles"]
    rendered = ai._tool_result_response(
        "consultar_disponibilidad", arguments, result, business, None, None, set()
    )
    assert "09:00" in rendered["return"][0]
    assert "10:00" not in rendered["return"][0]
    other_resource = ai.execute_tool(
        "consultar_disponibilidad", {**arguments, "resource_id": second}, business
    )
    assert "10:00" in other_resource["horarios_disponibles"]
    assert not ai.execute_tool(
        "consultar_disponibilidad", {**arguments, "resource_id": outside}, business
    )["horarios_disponibles"]
    monkeypatch.setattr(calendar_availability, "time", lambda: NOW + hybrid.FRESH_SECONDS)
    expired = ai.execute_tool("consultar_disponibilidad", arguments, business)
    assert expired["horarios_disponibles"] == []
    assert "return" in ai._tool_result_response(
        "consultar_disponibilidad", arguments, expired, business, None, None, set()
    )


def test_confirm_reschedule_cancel_expiry_and_disconnect_remain_local(tenant, monkeypatch):
    from services import google_calendar

    connect, business, resource, *_ = tenant
    monkeypatch.setattr(google_calendar, "get_connection", connect)
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(_event("10:00", "11:00"))
    )
    assert hybrid.process_hybrid_calendar()
    booked = appointments.create_appointment(
        "Synthetic", "3834000001", "Consulta", DAY, "09:00", business, resource_id=resource
    )
    assert booked["success"]
    aid, token = booked["appointment_id"], booked["management_token"]
    assert not appointments.reschedule_appointment(aid, DAY, "10:00", "", business, token)[
        "success"
    ]
    assert appointments.reschedule_appointment(aid, DAY, "12:00", "", business, token)["success"]
    _force_refresh(tenant)
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(_event("12:00", "13:00"))
    )
    assert hybrid.process_hybrid_calendar()
    with closing(connect()) as db:
        other = db.execute("SELECT id FROM businesses WHERE slug = 'outside'").fetchone()[0]
    assert not appointments.cancel_appointment(aid, "", other, token)
    assert appointments.cancel_appointment(aid, "", business, token)
    # Canceling the TurnoBot reservation cannot release a Google busy interval.
    assert "12:00" not in appointments.get_available_times(DAY, business, "Consulta", resource)
    monkeypatch.setattr(calendar_availability, "time", lambda: NOW + hybrid.FRESH_SECONDS)
    assert not appointments.create_appointment(
        "Synthetic", "3834000001", "Consulta", DAY, "14:00", business, resource_id=resource
    )["success"]
    with closing(connect()) as db:
        retained = db.execute(
            "SELECT COUNT(*) FROM google_calendar_outbox WHERE business_id = ?", (business,)
        ).fetchone()[0]
        assert retained > 0
    assert google_calendar.disconnect_google_calendar(business)
    with closing(connect()) as db:
        assert not db.execute(
            "SELECT * FROM google_calendar_connections WHERE business_id = ?", (business,)
        ).fetchall()
        assert not db.execute(
            "SELECT * FROM google_calendar_busy WHERE business_id = ?", (business,)
        ).fetchall()
        assert (
            db.execute(
                "SELECT COUNT(*) FROM google_calendar_outbox WHERE business_id = ?", (business,)
            ).fetchone()[0]
            == retained
        )
    # Hybrid mode stays fail-closed after disconnect, until explicitly disabled.
    assert appointments.get_available_times(DAY, business, "Consulta", resource) == []
    assert settings.configure_calendar_mode(business, "basic", None)
    assert "12:00" in appointments.get_available_times(DAY, business, "Consulta", resource)
