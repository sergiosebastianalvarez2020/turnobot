"""Esquema de identidad de clientes (Fase 2A) sobre PostgreSQL real.

Valida las migraciones 010/011 sobre una base descartable: tablas, columnas,
constraints, triggers, indices parciales, FK, cascadas y compatibilidad del
migrador versionado (009 -> 010 -> 011 con datos existentes).
"""

from __future__ import annotations

import datetime
import shutil
from pathlib import Path

import psycopg
import pytest
from psycopg.errors import CheckViolation, UniqueViolation

import database.pg_migrator as pgm
from tests_pg._helpers import (
    build_test_db_conninfo,
    connect_autocommit,
    create_test_database,
    drop_test_database,
    new_db_name,
    seed_business,
    seed_business_settings,
    seed_resource,
)

pytestmark = pytest.mark.pg_live

ROOT = Path(__file__).resolve().parent.parent
PG_MIGRATIONS = ROOT / "migrations_pg"
LEGACY_LAST_VERSION = 9
IDENTITY_VERSION = 11


def _appointment(
    conn: psycopg.Connection,
    business_id: int,
    *,
    date: datetime.date = datetime.date(2099, 1, 3),
    time: datetime.time = datetime.time(9, 0),
    status: str = "confirmed",
    resource_id: int | None = None,
) -> int:
    row = conn.execute(
        "INSERT INTO appointments (customer_name, service, appointment_date, appointment_time, "
        "appointment_end, duration, status, business_id, resource_id) "
        "VALUES ('Cliente', 'Corte', %s, %s, %s, 30, %s, %s, %s) RETURNING id",
        (date, time, datetime.time(9, 30), status, business_id, resource_id),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _new_customer(conn: psycopg.Connection, public_id: str = "cust-1") -> int:
    row = conn.execute(
        "INSERT INTO customers (public_id, display_name) VALUES (%s, 'Ana') RETURNING id",
        (public_id,),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _new_channel(
    conn: psycopg.Connection,
    customer_id: int,
    *,
    value: str = "+5491100000000",
    status: str = "active",
    shared: bool = False,
) -> None:
    conn.execute(
        "INSERT INTO customer_channels (customer_id, channel, normalized_value, status, "
        "is_shared, verification_method, verified_at, revoked_at) "
        "VALUES (%s, 'phone', %s, %s, %s, 'import', now(), "
        "CASE WHEN %s = 'revoked' THEN now() ELSE NULL END)",
        (customer_id, value, status, shared, status),
    )


def test_new_tables_and_columns_exist(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
            )
        }
        assert {
            "customers",
            "customer_channels",
            "business_customers",
            "contact_verifications",
            "customer_sessions",
            "trusted_devices",
            "customer_consents",
            "identity_backfill_issues",
        } <= tables

        appointment_columns = {
            row[0]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='appointments' "
                "AND column_name IN ('customer_id', 'hold_expires_at')"
            )
        }
        assert appointment_columns == {"customer_id", "hold_expires_at"}

        settings_columns = {
            row[0]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='business_settings' "
                "AND column_name IN ('default_region', 'customer_security_level', "
                "'unverified_fallback', 'pending_hold_minutes')"
            )
        }
        assert settings_columns == {
            "default_region",
            "customer_security_level",
            "unverified_fallback",
            "pending_hold_minutes",
        }

        audit_columns = {
            row[0]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='audit_log' AND column_name IN ('actor_type', 'actor_id')"
            )
        }
        assert audit_columns == {"actor_type", "actor_id"}

        slot_definition = conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE indexname='unique_confirmed_appointment_slot'"
        ).fetchone()[0]
        assert "pending_verification" in slot_definition
        assert "COALESCE(resource_id" in slot_definition

        old_index = conn.execute(
            "SELECT COUNT(*) FROM pg_indexes "
            "WHERE indexname='unique_confirmed_appointment_resource_slot'"
        ).fetchone()[0]
        assert old_index == 0


def test_business_settings_security_defaults_and_checks(pg_test_database):
    business_id = seed_business(pg_test_database)
    seed_business_settings(pg_test_database, business_id)
    with connect_autocommit(pg_test_database) as conn:
        row = conn.execute(
            "SELECT default_region, customer_security_level, unverified_fallback, "
            "pending_hold_minutes FROM business_settings WHERE business_id=%s",
            (business_id,),
        ).fetchone()
        assert row == (None, 2, "block_until_verified", 5)

        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE business_settings SET customer_security_level=9 WHERE business_id=%s",
                (business_id,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE business_settings SET unverified_fallback='whatever' WHERE business_id=%s",
                (business_id,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE business_settings SET pending_hold_minutes=0 WHERE business_id=%s",
                (business_id,),
            )

        conn.execute(
            "UPDATE business_settings SET default_region='AR', customer_security_level=3, "
            "unverified_fallback='allow_unverified_booking', pending_hold_minutes=10 "
            "WHERE business_id=%s",
            (business_id,),
        )


def test_slot_uniqueness_includes_pending_verification(pg_test_database):
    business_id = seed_business(pg_test_database)
    with connect_autocommit(pg_test_database) as conn:
        _appointment(conn, business_id, date=datetime.date(2099, 2, 1))
        with pytest.raises(UniqueViolation):
            _appointment(conn, business_id, date=datetime.date(2099, 2, 1))

        _appointment(
            conn, business_id, date=datetime.date(2099, 2, 2), status="pending_verification"
        )
        with pytest.raises(UniqueViolation):
            _appointment(conn, business_id, date=datetime.date(2099, 2, 2))
        with pytest.raises(UniqueViolation):
            _appointment(
                conn, business_id, date=datetime.date(2099, 2, 2), status="pending_verification"
            )

        _appointment(conn, business_id, date=datetime.date(2099, 2, 3), status="cancelled")
        _appointment(
            conn, business_id, date=datetime.date(2099, 2, 3), status="pending_verification"
        )
        _appointment(conn, business_id, date=datetime.date(2099, 2, 4), status="expired")
        _appointment(conn, business_id, date=datetime.date(2099, 2, 4))

        resource_a = seed_resource(pg_test_database, business_id, "A")
        resource_b = seed_resource(pg_test_database, business_id, "B")
        _appointment(
            conn, business_id, date=datetime.date(2099, 2, 5), status="pending_verification"
        )
        _appointment(conn, business_id, date=datetime.date(2099, 2, 5), resource_id=resource_a)
        with pytest.raises(UniqueViolation):
            _appointment(conn, business_id, date=datetime.date(2099, 2, 5))

        _appointment(
            conn,
            business_id,
            date=datetime.date(2099, 2, 6),
            status="pending_verification",
            resource_id=resource_a,
        )
        with pytest.raises(UniqueViolation):
            _appointment(conn, business_id, date=datetime.date(2099, 2, 6), resource_id=resource_a)
        _appointment(conn, business_id, date=datetime.date(2099, 2, 6), resource_id=resource_b)


def test_customer_channels_and_business_customers(pg_test_database):
    business_id = seed_business(pg_test_database)
    other_business_id = seed_business(pg_test_database)
    with connect_autocommit(pg_test_database) as conn:
        customer_id = _new_customer(conn)
        _new_channel(conn, customer_id)
        with pytest.raises(UniqueViolation):
            _new_channel(conn, customer_id)
        _new_channel(conn, customer_id, shared=True)

        conn.execute(
            "UPDATE customer_channels SET status='revoked', revoked_at=now() "
            "WHERE customer_id=%s AND status='active' AND is_shared=FALSE",
            (customer_id,),
        )
        _new_channel(conn, customer_id)

        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO customer_channels "
                "(customer_id, channel, normalized_value, verified_at) "
                "VALUES (%s, 'email', 'a@example.com', now())",
                (customer_id,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO customer_channels (customer_id, channel, normalized_value) "
                "VALUES (%s, 'whatsapp_bsuid', 'bsuid-1')",
                (customer_id,),
            )

        conn.execute(
            "INSERT INTO business_customers (business_id, provisional_phone_e164) "
            "VALUES (%s, '+5491100000000')",
            (business_id,),
        )
        with pytest.raises(UniqueViolation):
            conn.execute(
                "INSERT INTO business_customers (business_id, provisional_phone_e164) "
                "VALUES (%s, '+5491100000000')",
                (business_id,),
            )
        conn.execute(
            "INSERT INTO business_customers (business_id, provisional_phone_e164) "
            "VALUES (%s, '+5491100000000')",
            (other_business_id,),
        )

        conn.execute(
            "UPDATE business_customers SET customer_id=%s, provisional_phone_e164=NULL, "
            "link_status='verified', verified_at=now() "
            "WHERE business_id=%s AND provisional_phone_e164='+5491100000000'",
            (customer_id, business_id),
        )
        conn.execute(
            "INSERT INTO business_customers (business_id, provisional_phone_e164) "
            "VALUES (%s, '+5491100000000')",
            (business_id,),
        )
        with pytest.raises(UniqueViolation):
            conn.execute(
                "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
                "VALUES (%s, %s, 'verified', now())",
                (business_id, customer_id),
            )
        conn.execute(
            "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
            "VALUES (%s, %s, 'verified', now())",
            (other_business_id, customer_id),
        )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO business_customers "
                "(business_id, customer_id, provisional_phone_e164, link_status) "
                "VALUES (%s, %s, '+5491100000000', 'verified')",
                (business_id, customer_id),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO business_customers (business_id, link_status) "
                "VALUES (%s, 'provisional')",
                (business_id,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO business_customers (business_id, customer_id, link_status) "
                "VALUES (%s, %s, 'provisional')",
                (business_id, customer_id),
            )


def test_contact_verifications_sessions_devices_consents(pg_test_database):
    business_id = seed_business(pg_test_database)
    other_business_id = seed_business(pg_test_database)
    with connect_autocommit(pg_test_database) as conn:
        insert = (
            "INSERT INTO contact_verifications "
            "(channel, destination_normalized, business_id, purpose, code_hash, expires_at) "
            "VALUES ('phone', '+5491100000000', %s, 'booking', %s, now() + interval '5 minutes')"
        )
        conn.execute(insert, (None, "a" * 64))
        with pytest.raises(UniqueViolation):
            conn.execute(insert, (None, "b" * 64))
        conn.execute(insert, (business_id, "c" * 64))
        conn.execute(insert, (other_business_id, "d" * 64))

        conn.execute(
            "UPDATE contact_verifications SET status='consumed', consumed_at=now() "
            "WHERE business_id IS NULL AND status='pending'"
        )
        conn.execute(insert, (None, "e" * 64))

        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO contact_verifications "
                "(channel, destination_normalized, purpose, code_hash, expires_at, "
                "attempts, max_attempts) "
                "VALUES ('phone', '+5491100000001', 'booking', %s, "
                "now() + interval '5 minutes', 6, 5)",
                ("f" * 64,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO contact_verifications "
                "(channel, destination_normalized, purpose, code_hash, expires_at) "
                "VALUES ('phone', '+5491100000002', 'booking', 'short', "
                "now() + interval '5 minutes')"
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO contact_verifications "
                "(channel, destination_normalized, purpose, code_hash, expires_at) "
                "VALUES ('phone', '+5491100000003', 'unknown', %s, "
                "now() + interval '5 minutes')",
                ("g" * 64,),
            )

        customer_id = _new_customer(conn)
        _new_channel(conn, customer_id)
        conn.execute(
            "INSERT INTO contact_verifications "
            "(customer_id, channel, destination_normalized, business_id, purpose, "
            "code_hash, expires_at) "
            "VALUES (%s, 'phone', '+5491100000000', %s, 'customer_login', %s, "
            "now() + interval '5 minutes')",
            (customer_id, business_id, "9" * 64),
        )
        conn.execute(
            "INSERT INTO customer_sessions "
            "(customer_id, token_hash, csrf_hash, absolute_expires_at, idle_expires_at) "
            "VALUES (%s, %s, %s, now() + interval '30 days', now() + interval '30 days')",
            (customer_id, "1" * 64, "2" * 64),
        )
        with pytest.raises(UniqueViolation):
            conn.execute(
                "INSERT INTO customer_sessions "
                "(customer_id, token_hash, csrf_hash, absolute_expires_at, idle_expires_at) "
                "VALUES (%s, %s, %s, now() + interval '30 days', now() + interval '30 days')",
                (customer_id, "1" * 64, "3" * 64),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO customer_sessions "
                "(customer_id, token_hash, csrf_hash, absolute_expires_at, idle_expires_at) "
                "VALUES (%s, %s, %s, now() + interval '30 days', now() + interval '31 days')",
                (customer_id, "4" * 64, "5" * 64),
            )

        conn.execute(
            "INSERT INTO trusted_devices (customer_id, device_token_hash, expires_at) "
            "VALUES (%s, %s, now() + interval '90 days')",
            (customer_id, "6" * 64),
        )
        conn.execute(
            "INSERT INTO customer_consents (customer_id, purpose, policy_version) "
            "VALUES (%s, 'booking', 'v1')",
            (customer_id,),
        )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO customer_consents "
                "(customer_id, purpose, policy_version, granted_at, revoked_at) "
                "VALUES (%s, 'booking', 'v1', now(), now() - interval '1 day')",
                (customer_id,),
            )

        conn.execute("DELETE FROM customers WHERE id=%s", (customer_id,))
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM customer_channels WHERE customer_id=%s", (customer_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM customer_sessions WHERE customer_id=%s", (customer_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM trusted_devices WHERE customer_id=%s", (customer_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM customer_consents WHERE customer_id=%s", (customer_id,)
            ).fetchone()[0]
            == 0
        )
        assert conn.execute(
            "SELECT customer_id FROM contact_verifications "
            "WHERE destination_normalized='+5491100000000' AND customer_id IS NULL "
            "AND purpose='customer_login'"
        ).fetchall()


def test_backfill_issues_are_idempotent(pg_test_database):
    business_id = seed_business(pg_test_database)
    with connect_autocommit(pg_test_database) as conn:
        appointment_id = _appointment(conn, business_id)
        insert = (
            "INSERT INTO identity_backfill_issues "
            "(business_id, appointment_id, raw_phone, reason) VALUES (%s, %s, 'abc', %s)"
        )
        conn.execute(insert, (business_id, appointment_id, "invalid"))
        with pytest.raises(UniqueViolation):
            conn.execute(insert, (business_id, appointment_id, "invalid"))
        conn.execute(insert, (business_id, appointment_id, "ambiguous"))
        conn.execute(
            "INSERT INTO identity_backfill_issues "
            "(business_id, appointment_id, raw_phone, reason) "
            "VALUES (%s, NULL, 'abc', 'missing_region')",
            (business_id,),
        )
        with pytest.raises(UniqueViolation):
            conn.execute(
                "INSERT INTO identity_backfill_issues "
                "(business_id, appointment_id, raw_phone, reason) "
                "VALUES (%s, NULL, 'abc', 'missing_region')",
                (business_id,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO identity_backfill_issues "
                "(business_id, raw_phone, reason, status) "
                "VALUES (%s, 'def', 'invalid', 'resolved')",
                (business_id,),
            )
        conn.execute(
            "UPDATE identity_backfill_issues SET status='resolved', resolved_at=now() "
            "WHERE business_id=%s AND appointment_id=%s AND reason='invalid'",
            (business_id, appointment_id),
        )


def test_audit_log_actor_columns_and_index(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        row = conn.execute(
            "INSERT INTO audit_log (action) VALUES ('identity.test') RETURNING actor_type, actor_id"
        ).fetchone()
        assert row == ("platform", None)
        index_count = conn.execute(
            "SELECT COUNT(*) FROM pg_indexes WHERE indexname='idx_audit_log_actor'"
        ).fetchone()[0]
        assert index_count == 1


def test_incremental_migration_from_009_preserves_data(pg_enabled, tmp_path):
    dbname = new_db_name()
    create_test_database(pg_enabled, dbname)
    test_url = build_test_db_conninfo(pg_enabled, dbname)
    try:
        for migration in sorted(PG_MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(migration.name.split("_", 1)[0])
            if version <= LEGACY_LAST_VERSION:
                shutil.copy(migration, tmp_path / migration.name)

        first = pgm.run_migrations(test_url, migrations_dir=tmp_path, allow_external=True)
        assert first.current_version == LEGACY_LAST_VERSION

        business_id = seed_business(test_url)
        with connect_autocommit(test_url) as conn:
            appointment_id = _appointment(conn, business_id)

        shutil.copy(
            PG_MIGRATIONS / "010_customer_identity.sql", tmp_path / "010_customer_identity.sql"
        )
        second = pgm.run_migrations(test_url, migrations_dir=tmp_path, allow_external=True)
        assert [m.version for m in second.applied] == [10]
        assert second.current_version == 10

        shutil.copy(
            PG_MIGRATIONS / "011_customer_identity_hardening.sql",
            tmp_path / "011_customer_identity_hardening.sql",
        )
        third = pgm.run_migrations(test_url, migrations_dir=tmp_path, allow_external=True)
        assert [m.version for m in third.applied] == [IDENTITY_VERSION]
        assert third.current_version == IDENTITY_VERSION

        with connect_autocommit(test_url) as conn:
            row = conn.execute(
                "SELECT customer_id, hold_expires_at, customer_name, status "
                "FROM appointments WHERE id=%s",
                (appointment_id,),
            ).fetchone()
            assert row is not None
            assert row[0] is None
            assert row[1] is None
            assert row[2] == "Cliente"
            assert row[3] == "confirmed"
            versions = [
                r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
            ]
            assert versions == list(range(1, IDENTITY_VERSION + 1))
    finally:
        drop_test_database(pg_enabled, dbname)
