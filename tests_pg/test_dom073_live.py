"""DOM-07.3 migration and tenant-scoped preparation tests on disposable PostgreSQL."""

from contextlib import closing

import psycopg
import pytest

from database.pg_migrator import run_migrations
from services import domicilio_preparation as preparation
from tests_pg._helpers import (
    build_test_db_conninfo,
    create_test_database,
    drop_test_database,
    make_pg_proxy,
    new_db_name,
    seed_service,
)

pytestmark = pytest.mark.pg_live


def test_dom073_versioned_migrations(pg_enabled):
    name = new_db_name()
    create_test_database(pg_enabled, name)
    try:
        url = build_test_db_conninfo(pg_enabled, name)
        result = run_migrations(url)
        assert result.current_version == 43
        assert run_migrations(url).current_version == 43
        with psycopg.connect(url) as conn:
            assert (
                conn.execute("SELECT count(*) FROM schema_migrations WHERE version=39").fetchone()[
                    0
                ]
                == 1
            )
            assert conn.execute(
                "SELECT column_default FROM information_schema.columns WHERE table_name='domicilio_preparation_settings' AND column_name='enabled'"
            ).fetchone()[0] in {"false", "FALSE"}
    finally:
        drop_test_database(pg_enabled, name)


def test_preparation_crud_order_scope_and_notice_opt_in(pg_pool, pg_seed, monkeypatch):
    bid = int(pg_seed["business_id"])
    service_id = seed_service(pg_seed["url"], bid, "Preparación PG")
    with closing(make_pg_proxy(pg_pool)) as conn:
        conn.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) VALUES(?,?,?,'domicilio')",
            (bid, 1, 1),
        )
        conn.execute(
            "INSERT INTO domicilio_service_modes(business_id,service_id,mode) VALUES(?,?,'domicilio')",
            (bid, service_id),
        )
        conn.commit()
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    monkeypatch.setattr(preparation, "get_connection", lambda: make_pg_proxy(pg_pool))
    with closing(make_pg_proxy(pg_pool)) as conn:
        assert preparation.settings(conn, bid)["enabled"] == 0
    preparation.configure(bid, 1, True, False)
    preparation.save_item(bid, None, service_id, "Preparar equipo", 0)
    preparation.save_item(bid, None, service_id, "Dejar silla disponible", 0)
    with closing(make_pg_proxy(pg_pool)) as conn:
        items = preparation.list_for_service(conn, bid, service_id)
        assert [item["instruction"] for item in items] == [
            "Dejar silla disponible",
            "Preparar equipo",
        ]
        assert preparation.included_in_notices(conn, bid, "Preparación PG") == []
        target = items[0]["id"]
    preparation.save_item(bid, target, service_id, "Permitir acceso", 1)
    preparation.configure(bid, 1, True, True)
    with closing(make_pg_proxy(pg_pool)) as conn:
        assert preparation.included_in_notices(conn, bid, "Preparación PG") == [
            "Preparar equipo",
            "Permitir acceso",
        ]
        assert preparation.list_for_service(conn, bid + 999, service_id) == []
