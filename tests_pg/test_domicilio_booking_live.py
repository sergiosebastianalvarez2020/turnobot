"""DOM-03 sobre PostgreSQL descartable."""

from contextlib import closing

import psycopg
import pytest

from database.pg_migrator import run_migrations
from services import appointments, domicilio_booking
from tests_pg._helpers import (
    build_test_db_conninfo,
    create_test_database,
    drop_test_database,
    new_db_name,
)
from tests_pg.test_domicilio_live import _configure_pg_agenda

pytestmark = pytest.mark.pg_live


def test_dom03_migrator_reexecution_on_disposable_database(pg_enabled):
    dbname = new_db_name()
    create_test_database(pg_enabled, dbname)
    conninfo = build_test_db_conninfo(pg_enabled, dbname)
    try:
        first = run_migrations(conninfo)
        second = run_migrations(conninfo)
        assert first.current_version == second.current_version == 43
        assert not second.applied
        with psycopg.connect(conninfo) as conn:
            assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone() == (43,)
    finally:
        drop_test_database(pg_enabled, dbname)


def test_home_booking_price_and_encrypted_location(pg_pool, pg_seed, monkeypatch):
    business_id, _, mappings, day = _configure_pg_agenda(pg_seed, pg_pool, monkeypatch)
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-test-key-only-0123456789abcdef")
    with psycopg.connect(pg_seed["url"]) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(%s,'Catamarca','Centro',700)",
            (business_id,),
        )
    location = {"locality": "Catamarca", "zone": "Centro", "reference": "Portón azul"}
    from tests_pg._helpers import make_pg_proxy

    with closing(make_pg_proxy(pg_pool)) as conn:
        price = domicilio_booking.quote(conn, business_id, "Corte", location)["total_cents"]
    result = appointments.create_appointment(
        "Cliente Domicilio",
        "3838439601",
        "Corte",
        day,
        "11:00",
        business_id,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=location,
        accepted_total_cents=price,
    )
    assert result["success"]
    with psycopg.connect(pg_seed["url"]) as conn:
        row = conn.execute(
            "SELECT location_encrypted,total_cents FROM domicilio_appointment_details "
            "WHERE appointment_id=%s AND business_id=%s",
            (result["appointment_id"], business_id),
        ).fetchone()
        assert row[1] == price
        assert "Portón azul" not in row[0]
        conn.execute(
            "UPDATE domicilio_zones SET fee_cents=900 WHERE business_id=%s", (business_id,)
        )
    failed = appointments.reschedule_appointment(
        result["appointment_id"],
        day,
        "13:00",
        "",
        business_id=business_id,
        management_token=result["management_token"],
    )
    assert failed["reason"] == "price_changed"
    moved = appointments.reschedule_appointment(
        result["appointment_id"],
        day,
        "13:00",
        "",
        business_id=business_id,
        management_token=result["management_token"],
        accepted_total_cents=price + 200,
    )
    assert moved["success"]
    corrected = appointments.reschedule_appointment_admin(
        result["appointment_id"],
        day,
        "13:00",
        business_id=business_id,
        domicilio_location={**location, "reference": "Portón verde"},
        accepted_total_cents=price + 200,
    )
    assert corrected["success"]
    with closing(make_pg_proxy(pg_pool)) as conn:
        assert (
            domicilio_booking.private_detail(conn, business_id, result["appointment_id"])[
                "location"
            ]["reference"]
            == "Portón verde"
        )
