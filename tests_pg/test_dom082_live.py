"""DOM-08.2 pricing schema and simulated-source safety on disposable PostgreSQL."""

import shutil
from contextlib import closing
from pathlib import Path

import psycopg
import pytest

from database.pg_migrator import run_migrations
from services import domicilio_booking
from tests_pg._helpers import (
    build_test_db_conninfo,
    create_test_database,
    drop_test_database,
    make_pg_proxy,
    new_db_name,
    seed_business,
    seed_service,
)

pytestmark = pytest.mark.pg_live


def test_dom082_migration_clean_upgrade_and_idempotence(pg_enabled, tmp_path):
    name = new_db_name()
    create_test_database(pg_enabled, name)
    url = build_test_db_conninfo(pg_enabled, name)
    source = Path(__file__).resolve().parents[1] / "migrations_pg"
    prior = tmp_path / "migrations_pg_prior"
    complete = tmp_path / "migrations_pg_complete"
    prior.mkdir()
    complete.mkdir()
    for migration in sorted(source.glob("*.sql")):
        shutil.copy2(migration, complete / migration.name)
        if int(migration.name.split("_", 1)[0]) < 43:
            shutil.copy2(migration, prior / migration.name)
    try:
        baseline = run_migrations(url, migrations_dir=prior, allow_external=True)
        assert baseline.current_version == 42
        business_id = seed_business(url)
        first = run_migrations(url, migrations_dir=complete, allow_external=True)
        second = run_migrations(url, migrations_dir=complete, allow_external=True)
        assert first.current_version == second.current_version == 43
        assert len(first.applied) == 1
        assert second.applied == []
        with psycopg.connect(url) as conn:
            assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 43
            assert (
                conn.execute(
                    "SELECT count(*) FROM businesses WHERE id=%s", (business_id,)
                ).fetchone()[0]
                == 1
            )
            assert conn.execute(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_name='domicilio_distance_pricing' AND column_name='enabled'"
            ).fetchone()[0] in {"false", "FALSE"}
            assert (
                conn.execute(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_name IN ('domicilio_distance_pricing_zones',"
                    "'domicilio_distance_quote_snapshots')"
                ).fetchone()[0]
                == 2
            )
    finally:
        drop_test_database(pg_enabled, name)


def test_pg_simulated_route_never_bills_distance_and_uses_fallback(pg_pool, pg_seed, monkeypatch):
    business_id = int(pg_seed["business_id"])
    service_name = "Servicio de distancia PG"
    seed_service(pg_seed["url"], business_id, service_name)
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-dom082-pg-key-0123456789abcdef")
    with pg_pool.connection() as raw:
        raw.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) "
            "VALUES(%s,1,1,'domicilio')",
            (business_id,),
        )
        zone_id = raw.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(%s,'Ciudad de prueba','Centro',800,'ARS') RETURNING id",
            (business_id,),
        ).fetchone()[0]
        raw.execute(
            "INSERT INTO domicilio_pricing(business_id,tariff_mode,fixed_fee_cents,currency) "
            "VALUES(%s,'fixed',500,'ARS')",
            (business_id,),
        )
        raw.execute(
            "INSERT INTO domicilio_route_estimation_settings(business_id,enabled,provider,cache_ttl_seconds) "
            "VALUES(%s,TRUE,'simulated',900)",
            (business_id,),
        )
        encrypted_origin = domicilio_booking.encrypt_private_coordinates(
            business_id, "distance-pricing-origin", {"latitude": "-34.5", "longitude": "-58.3"}
        )
        raw.execute(
            "INSERT INTO domicilio_distance_pricing(business_id,enabled,base_mode,included_meters,"
            "rate_cents_per_km,max_fee_cents,fallback_policy,origin_location_encrypted) "
            "VALUES(%s,TRUE,'fixed',1000,250,0,'zone',%s)",
            (business_id, encrypted_origin),
        )
        raw.execute(
            "INSERT INTO domicilio_distance_pricing_zones(business_id,zone_id) VALUES(%s,%s)",
            (business_id, zone_id),
        )
    location = {
        "locality": "Ciudad de prueba",
        "zone": "Centro",
        "reference": "Domicilio simulado",
        "latitude": "-34.6",
        "longitude": "-58.4",
    }
    with closing(make_pg_proxy(pg_pool)) as conn:
        quote = domicilio_booking.quote(conn, business_id, service_name, location)
    assert quote["travel_cents"] == 800
    assert quote["distance_quote"]["estimation_source"] == "simulated"
    assert quote["distance_quote"]["billed"] is False
    assert quote["distance_quote"]["fallback_applied"] is True
    assert quote["distance_quote"]["origin_kind"] == "business_location"
