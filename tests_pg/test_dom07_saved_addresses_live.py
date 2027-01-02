"""DOM-07.1 schema and encryption on a disposable PostgreSQL database."""

import psycopg
import pytest

from services import domicilio_saved_addresses as saved

pytestmark = pytest.mark.pg_live


def test_saved_addresses_postgresql(pg_pool, pg_seed, monkeypatch):
    monkeypatch.setenv(
        "DOMICILIO_LOCATION_KEY", "test-only-location-key-with-at-least-32-characters"
    )
    monkeypatch.setattr("services.domicilio.feature_active", lambda *_: True)
    monkeypatch.setattr("database.customer_identity.is_identity_enabled", lambda *_: True)
    monkeypatch.setattr("services.identity.config.load", lambda *_: {"enabled": True})
    business_id = pg_seed["business_id"]
    with psycopg.connect(pg_seed["url"]) as conn:
        customer_id = conn.execute(
            "INSERT INTO customers(public_id,status) VALUES('dom07-pg','verified') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO domicilio_saved_address_settings(business_id,enabled) VALUES(%s,TRUE)",
            (business_id,),
        )
    from database.pg_pool import PgConnectionProxy

    conn = PgConnectionProxy(pg_pool.getconn(), pg_pool)
    try:
        saved.save_address(
            conn,
            business_id,
            customer_id,
            "Casa",
            {"locality": "Catamarca", "zone": "Centro", "street": "Secreto 123"},
        )
        conn.commit()
        rows = saved.list_addresses(conn, business_id, customer_id)
        assert rows[0]["location"]["street"] == "Secreto 123"
    finally:
        conn.close()
