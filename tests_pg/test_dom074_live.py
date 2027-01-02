"""DOM-07.4 migration and server quote checks on disposable PostgreSQL."""

from contextlib import closing

import psycopg
import pytest

from database.pg_migrator import run_migrations
from services import appointments
from services import domicilio_group_bookings as groups
from tests_pg._helpers import (
    build_test_db_conninfo,
    create_test_database,
    drop_test_database,
    make_pg_proxy,
    new_db_name,
    seed_service,
)

pytestmark = pytest.mark.pg_live


def test_dom074_migration_is_additive_and_idempotent(pg_enabled):
    name = new_db_name()
    create_test_database(pg_enabled, name)
    url = build_test_db_conninfo(pg_enabled, name)
    try:
        first = run_migrations(url)
        second = run_migrations(url)
        assert first.current_version == second.current_version == 43
        assert second.applied == []
        with psycopg.connect(url) as conn:
            assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 43
            assert conn.execute(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_name='domicilio_group_settings' AND column_name='enabled'"
            ).fetchone()[0] in {"false", "FALSE"}
    finally:
        drop_test_database(pg_enabled, name)


def test_dom074_server_quote_uses_service_prices_and_one_trip(pg_pool, pg_seed, monkeypatch):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    monkeypatch.setattr(groups, "get_connection", lambda: make_pg_proxy(pg_pool))
    business_id = int(pg_seed["business_id"])
    services = [
        seed_service(pg_seed["url"], business_id, "Grupo uno", duration=30),
        seed_service(pg_seed["url"], business_id, "Grupo dos", duration=20),
    ]
    with closing(make_pg_proxy(pg_pool)) as conn:
        conn.execute(
            "UPDATE services SET price=120 WHERE business_id=? AND id=?", (business_id, services[0])
        )
        conn.execute(
            "UPDATE services SET price=80 WHERE business_id=? AND id=?", (business_id, services[1])
        )
        conn.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) "
            "VALUES(?,?,?,'domicilio')",
            (business_id, 1, 1),
        )
        for service_id in services:
            conn.execute(
                "INSERT INTO domicilio_service_modes(business_id,service_id,mode) "
                "VALUES(?,?,'domicilio')",
                (business_id, service_id),
            )
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(?, 'Catamarca','Centro',700,'ARS')",
            (business_id,),
        )
        conn.execute(
            "INSERT INTO domicilio_travel_settings(business_id,local_to_domicilio,domicilio_to_local,domicilio_to_domicilio) "
            "VALUES(?,0,0,15)",
            (business_id,),
        )
        conn.commit()
    groups.configure(business_id, 1, True, 3)
    with closing(make_pg_proxy(pg_pool)) as conn:
        quote = groups.quote_group(
            conn,
            business_id,
            ["Grupo uno", "Grupo dos"],
            {"locality": "Catamarca", "zone": "Centro", "reference": "Consulta"},
        )
        assert quote["duration"] == 50
        assert quote["service_cents"] == 20000
        assert quote["travel_cents"] == 700
        assert quote["total_cents"] == 20700
        with pytest.raises(ValueError, match="no est\u00e1n habilitadas"):
            groups.quote_group(conn, business_id + 999, ["Grupo uno", "Grupo dos"], {})


def test_dom074_postgres_booking_is_atomic_and_idempotent(pg_pool, pg_seed, monkeypatch):
    from tests_pg.test_domicilio_live import _configure_pg_agenda

    business_id, first_service_id, mappings, day = _configure_pg_agenda(
        pg_seed, pg_pool, monkeypatch
    )
    monkeypatch.setattr(groups, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setattr(appointments, "_consume_otp", lambda *_args: (None, None))
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-pg-group-location-key-0123456789")
    second_service_id = seed_service(pg_seed["url"], business_id, "Grupo dos", duration=20)
    with closing(make_pg_proxy(pg_pool)) as conn:
        conn.execute(
            "INSERT INTO domicilio_service_modes(business_id,service_id,mode) VALUES(?,?,'ambas')",
            (business_id, second_service_id),
        )
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(?, 'Catamarca','Centro',700,'ARS')",
            (business_id,),
        )
        conn.execute(
            "UPDATE services SET price=80 WHERE business_id=? AND id=?",
            (business_id, second_service_id),
        )
        conn.execute(
            "UPDATE services SET price=120 WHERE business_id=? AND id=?",
            (business_id, first_service_id),
        )
        conn.commit()
    groups.configure(business_id, int(mappings[0]["user_id"]), True, 3)
    location = {"locality": "Catamarca", "zone": "Centro", "reference": "Acceso de prueba"}
    with closing(make_pg_proxy(pg_pool)) as conn:
        quote = groups.quote_group(conn, business_id, ["Corte", "Grupo dos"], location)
    values = {
        "customer_name": "Responsable PG",
        "phone": "3838439601",
        "service": "Corte",
        "appointment_date": day,
        "appointment_time": "11:00",
        "business_id": business_id,
        "resource_id": mappings[0]["resource_id"],
        "email": "responsable-pg@example.test",
        "enforce_contact_limit": False,
        "modality": "domicilio",
        "domicilio_location": location,
        "accepted_total_cents": quote["total_cents"],
        "group_services": ["Corte", "Grupo dos"],
        "verification_id": 777,
        "idempotency_key": "dom074-pg-group-key",
    }
    created = appointments.create_appointment(**values)
    assert created["success"], created
    assert created["duration"] == 50
    replay = appointments.create_appointment(**values)
    assert replay["success"] and replay.get("idempotent_replay") is True
    collision = appointments.create_appointment(
        **{**values, "idempotency_key": "dom074-pg-group-collision"}
    )
    assert not collision["success"] and collision["reason"] == "occupied"
    individual_collision = appointments.create_appointment(
        "Individual PG",
        "3838439610",
        "Corte",
        day,
        "11:15",
        business_id,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        idempotency_key="dom074-pg-individual-collision",
        modality="local",
    )
    assert not individual_collision["success"]
    individual = appointments.create_appointment(
        "Individual PG",
        "3838439611",
        "Corte",
        day,
        "13:00",
        business_id,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        idempotency_key="dom074-pg-individual-first",
        modality="local",
    )
    assert individual["success"], individual
    group_collision = appointments.create_appointment(
        **{
            **values,
            "appointment_time": "13:00",
            "idempotency_key": "dom074-pg-group-after-individual",
        }
    )
    assert not group_collision["success"]
    with psycopg.connect(pg_seed["url"]) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM domicilio_group_bookings g JOIN appointments a "
                "ON a.id=g.appointment_id AND a.business_id=g.business_id "
                "WHERE a.business_id=%s AND a.idempotency_key=%s",
                (business_id, "dom074-pg-group-after-individual"),
            ).fetchone()[0]
            == 0
        )
    with closing(make_pg_proxy(pg_pool)) as conn:
        persisted = groups.group_for_admin(conn, business_id, created["appointment_id"])
        assert persisted and persisted["participant_count"] == 2
        assert [item["service_name"] for item in persisted["participants"]] == [
            "Corte",
            "Grupo dos",
        ]
        assert (
            conn.execute(
                "SELECT count(*) FROM domicilio_group_bookings WHERE business_id=?", (business_id,)
            ).fetchone()[0]
            == 1
        )
