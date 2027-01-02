"""Contrato PostgreSQL DOM-02 sobre bases descartables."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import psycopg
import pytest

from database import database as db
from services import appointments, domicilio
from tests_pg._helpers import (
    make_pg_proxy,
    seed_business_settings,
    seed_resource,
    seed_service,
    seed_user,
)

pytestmark = pytest.mark.pg_live


def _configure_pg_agenda(pg_seed, pg_pool, monkeypatch, resource_count=1):
    monkeypatch.setattr(domicilio, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setattr(appointments, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setattr(db, "get_backend", lambda: "postgresql")
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    business_id = pg_seed["business_id"]
    seed_business_settings(pg_seed["url"], business_id)
    with psycopg.connect(pg_seed["url"]) as connection:
        connection.execute(
            "UPDATE business_settings SET slot_duration=5 WHERE business_id=%s", (business_id,)
        )
        for day in range(7):
            connection.execute(
                "INSERT INTO weekly_schedules(day_of_week,is_open,morning_start,morning_end,"
                "business_id) VALUES (%s,TRUE,'09:00','18:00',%s)",
                (day, business_id),
            )
    service_id = seed_service(pg_seed["url"], business_id, duration=30)
    mappings = []
    for index in range(resource_count):
        user_id = seed_user(pg_seed["url"], f"dom02-{business_id}-{index}@test.com")
        resource_id = seed_resource(pg_seed["url"], business_id, f"Profesional {index}")
        with psycopg.connect(pg_seed["url"]) as connection:
            connection.execute(
                "INSERT INTO business_users(user_id,business_id,role_id) "
                "SELECT %s,%s,id FROM roles WHERE name='staff'",
                (user_id, business_id),
            )
        mappings.append({"user_id": user_id, "resource_id": resource_id})
    schedules = {
        (row["user_id"], row["resource_id"], modality, day): [("09:00", "18:00")]
        for row in mappings
        for modality in ("local", "domicilio")
        for day in range(7)
    }
    domicilio.set_authorization(business_id, True, 1)
    domicilio.save_settings(
        business_id,
        True,
        "ambas",
        {service_id: "ambas"},
        2,
        agenda_professionals=mappings,
        weekly_schedules=schedules,
        travel={"local_to_domicilio": 20, "domicilio_to_local": 15, "domicilio_to_domicilio": 10},
    )
    monday = date.today() + timedelta(days=7)
    while monday.weekday() != 0:
        monday += timedelta(days=1)
    return business_id, service_id, mappings, monday.isoformat()


def test_domicilio_pg_authorization_schedules_and_transition_margins(pg_pool, pg_seed, monkeypatch):
    business_id, service_id, mappings, day = _configure_pg_agenda(pg_seed, pg_pool, monkeypatch)
    resource_id = mappings[0]["resource_id"]
    assert appointments.get_available_times(
        day, business_id, "Corte", resource_id, modality="domicilio"
    )
    local = appointments.create_appointment(
        "Test Local",
        "3838439291",
        "Corte",
        day,
        "09:00",
        business_id,
        resource_id=resource_id,
        enforce_contact_limit=False,
        modality="local",
    )
    assert local["success"]
    available_home = appointments.get_available_times(
        day, business_id, "Corte", resource_id, modality="domicilio"
    )
    assert "09:45" not in available_home
    assert "09:50" in available_home
    domicilio.set_authorization(business_id, False, 1)
    assert not appointments.get_available_times(
        day, business_id, "Corte", resource_id, modality="domicilio"
    )
    with psycopg.connect(pg_seed["url"]) as connection:
        row = connection.execute(
            "SELECT modality FROM appointments WHERE id=%s", (local["appointment_id"],)
        ).fetchone()
        assert row == ("local",)
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM domicilio_schedule_blocks WHERE business_id=%s",
                (business_id,),
            ).fetchone()[0]
            == 14
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM domicilio_service_modes WHERE business_id=%s AND service_id=%s",
                (business_id, service_id),
            ).fetchone()[0]
            == 1
        )


def test_domicilio_pg_distinct_resources_and_concurrent_same_professional(
    pg_pool, pg_seed, monkeypatch
):
    business_id, _, mappings, day = _configure_pg_agenda(
        pg_seed, pg_pool, monkeypatch, resource_count=2
    )
    first = appointments.create_appointment(
        "Test Uno",
        "3838439281",
        "Corte",
        day,
        "09:00",
        business_id,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
    )
    second = appointments.create_appointment(
        "Test Dos",
        "3838439282",
        "Corte",
        day,
        "09:00",
        business_id,
        resource_id=mappings[1]["resource_id"],
        enforce_contact_limit=False,
    )
    assert first["success"] and second["success"]

    def book(index):
        return appointments.create_appointment(
            f"Concurrent {index}",
            f"383843927{index}",
            "Corte",
            day,
            "10:00",
            business_id,
            resource_id=mappings[0]["resource_id"],
            enforce_contact_limit=False,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(book, (1, 2)))
    assert sum(bool(result["success"]) for result in results) == 1
    assert sum(result.get("reason") == "occupied" for result in results) == 1
