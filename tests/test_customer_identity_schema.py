"""Esquema de identidad de clientes (Fase 2A) sobre SQLite.

Valida la migracion 032 de forma aislada y sobre una base preexistente:
tablas, columnas, constraints, indices parciales, FK y preservacion de datos.
No requiere PostgreSQL ni levanta la aplicacion.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS = ROOT / "migrations"
LEGACY_LAST_VERSION = 31
IDENTITY_VERSION = 32

pytestmark = pytest.mark.no_pg

NEW_TABLES = {
    "customers",
    "customer_channels",
    "business_customers",
    "contact_verifications",
    "customer_sessions",
    "trusted_devices",
    "customer_consents",
    "identity_backfill_issues",
}


def _migration_files(lo: int = 1, hi: int = 999) -> list[Path]:
    files: list[Path] = []
    for path in sorted(MIGRATIONS.glob("*.sql")):
        prefix = path.name.split("_", 1)[0]
        if not prefix.isdigit():
            continue
        version = int(prefix)
        if lo <= version <= hi:
            files.append(path)
    return files


def _apply(conn: sqlite3.Connection, lo: int = 1, hi: int = 999) -> None:
    for path in _migration_files(lo, hi):
        conn.executescript(path.read_text(encoding="utf-8"))


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@pytest.fixture()
def db() -> Generator[sqlite3.Connection, None, None]:
    conn = _connect()
    _apply(conn)
    try:
        yield conn
    finally:
        conn.close()


def _new_business(conn: sqlite3.Connection, name: str = "B2", slug: str = "b2") -> int:
    cur = conn.execute("INSERT INTO businesses (name, slug) VALUES (?, ?)", (name, slug))
    assert cur.lastrowid is not None
    return cur.lastrowid


def _new_customer(conn: sqlite3.Connection, public_id: str = "cust-1") -> int:
    cur = conn.execute(
        "INSERT INTO customers (public_id, display_name) VALUES (?, 'Ana')", (public_id,)
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


def _appointment(
    conn: sqlite3.Connection,
    *,
    business_id: int = 1,
    date: str = "2099-01-03",
    time: str = "09:00",
    status: str = "confirmed",
    resource_id: int | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO appointments (customer_name, service, appointment_date, appointment_time, "
        "appointment_end, duration, status, business_id, resource_id) "
        "VALUES ('Cliente', 'Corte', ?, ?, '09:30', 30, ?, ?, ?)",
        (date, time, status, business_id, resource_id),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


def _new_resource(conn: sqlite3.Connection, name: str, business_id: int = 1) -> int:
    cur = conn.execute(
        "INSERT INTO resources (name, business_id) VALUES (?, ?)", (name, business_id)
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


def _new_channel(
    conn: sqlite3.Connection,
    customer_id: int,
    *,
    value: str = "+5491100000000",
    status: str = "active",
    shared: int = 0,
) -> None:
    conn.execute(
        "INSERT INTO customer_channels (customer_id, channel, normalized_value, status, "
        "is_shared, verification_method, verified_at, revoked_at) "
        "VALUES (?, 'phone', ?, ?, ?, 'import', '2099-01-01T00:00:00', ?)",
        (
            customer_id,
            value,
            status,
            shared,
            "2099-01-01T00:00:00" if status == "revoked" else None,
        ),
    )


def test_new_tables_and_columns_exist(db):
    tables = {
        row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert NEW_TABLES <= tables

    appointment_columns = {row["name"] for row in db.execute("PRAGMA table_info(appointments)")}
    assert {"customer_id", "hold_expires_at"} <= appointment_columns

    settings_columns = {row["name"] for row in db.execute("PRAGMA table_info(business_settings)")}
    assert {
        "default_region",
        "customer_security_level",
        "unverified_fallback",
        "pending_hold_minutes",
    } <= settings_columns

    audit_columns = {row["name"] for row in db.execute("PRAGMA table_info(audit_log)")}
    assert {"actor_type", "actor_id"} <= audit_columns


def test_business_settings_security_defaults_and_checks(db):
    row = db.execute(
        "SELECT default_region, customer_security_level, unverified_fallback, "
        "pending_hold_minutes FROM business_settings WHERE business_id = 1"
    ).fetchone()
    assert row["default_region"] is None
    assert row["customer_security_level"] == 2
    assert row["unverified_fallback"] == "block_until_verified"
    assert row["pending_hold_minutes"] == 5

    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE business_settings SET customer_security_level = 9 WHERE business_id = 1")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "UPDATE business_settings SET unverified_fallback = 'whatever' WHERE business_id = 1"
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE business_settings SET pending_hold_minutes = 0 WHERE business_id = 1")

    db.execute(
        "UPDATE business_settings SET default_region = 'AR', customer_security_level = 3, "
        "unverified_fallback = 'allow_unverified_booking', pending_hold_minutes = 10 "
        "WHERE business_id = 1"
    )


def test_slot_uniqueness_includes_pending_verification(db):
    _appointment(db, date="2099-02-01")
    with pytest.raises(sqlite3.IntegrityError):
        _appointment(db, date="2099-02-01")

    _appointment(db, date="2099-02-02", status="pending_verification")
    with pytest.raises(sqlite3.IntegrityError):
        _appointment(db, date="2099-02-02", status="confirmed")
    with pytest.raises(sqlite3.IntegrityError):
        _appointment(db, date="2099-02-02", status="pending_verification")

    _appointment(db, date="2099-02-03", status="cancelled")
    _appointment(db, date="2099-02-03", status="pending_verification")
    _appointment(db, date="2099-02-04", status="expired")
    _appointment(db, date="2099-02-04", status="confirmed")

    resource_a = _new_resource(db, "A")
    resource_b = _new_resource(db, "B")
    _appointment(db, date="2099-02-05", status="pending_verification")
    _appointment(db, date="2099-02-05", resource_id=resource_a)
    with pytest.raises(sqlite3.IntegrityError):
        _appointment(db, date="2099-02-05")

    _appointment(db, date="2099-02-06", status="pending_verification", resource_id=resource_a)
    with pytest.raises(sqlite3.IntegrityError):
        _appointment(db, date="2099-02-06", resource_id=resource_a)
    _appointment(db, date="2099-02-06", resource_id=resource_b)

    indexes = {row["name"] for row in db.execute("PRAGMA index_list(appointments)")}
    assert "unique_confirmed_appointment_slot" in indexes
    assert "unique_confirmed_appointment_resource_slot" not in indexes
    definition = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' "
        "AND name='unique_confirmed_appointment_slot'"
    ).fetchone()["sql"]
    assert "pending_verification" in definition
    assert "COALESCE(resource_id, -1)" in definition


def test_customer_channels_active_unique_and_shared(db):
    customer_id = _new_customer(db)
    _new_channel(db, customer_id)

    with pytest.raises(sqlite3.IntegrityError):
        _new_channel(db, customer_id)

    _new_channel(db, customer_id, shared=1)

    db.execute(
        "UPDATE customer_channels SET status='revoked', revoked_at='2099-01-02T00:00:00' "
        "WHERE customer_id=? AND status='active' AND is_shared=0",
        (customer_id,),
    )
    _new_channel(db, customer_id)

    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO customer_channels (customer_id, channel, normalized_value, verified_at) "
            "VALUES (?, 'email', 'a@example.com', '2099-01-01T00:00:00')",
            (customer_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO customer_channels (customer_id, channel, normalized_value) "
            "VALUES (?, 'whatsapp_bsuid', 'bsuid-1')",
            (customer_id,),
        )


def test_business_customers_provisional_and_link(db):
    customer_id = _new_customer(db)
    other_business = _new_business(db)

    db.execute(
        "INSERT INTO business_customers (business_id, provisional_phone_e164) "
        "VALUES (1, '+5491100000000')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO business_customers (business_id, provisional_phone_e164) "
            "VALUES (1, '+5491100000000')"
        )
    db.execute(
        "INSERT INTO business_customers (business_id, provisional_phone_e164) "
        "VALUES (?, '+5491100000000')",
        (other_business,),
    )

    db.execute(
        "UPDATE business_customers SET customer_id=?, provisional_phone_e164=NULL, "
        "link_status='verified', verified_at='2099-01-01T00:00:00' "
        "WHERE business_id=1 AND provisional_phone_e164='+5491100000000'",
        (customer_id,),
    )
    db.execute(
        "INSERT INTO business_customers (business_id, provisional_phone_e164) "
        "VALUES (1, '+5491100000000')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO business_customers (business_id, customer_id, link_status) "
            "VALUES (1, ?, 'verified')",
            (customer_id,),
        )
    db.execute(
        "INSERT INTO business_customers (business_id, customer_id, link_status) "
        "VALUES (?, ?, 'verified')",
        (other_business, customer_id),
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO business_customers "
            "(business_id, customer_id, provisional_phone_e164, link_status) "
            "VALUES (1, ?, '+5491100000000', 'verified')",
            (customer_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO business_customers (business_id, link_status) VALUES (1, 'provisional')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO business_customers (business_id, customer_id, link_status) "
            "VALUES (1, ?, 'provisional')",
            (customer_id,),
        )


def test_contact_verifications_scope_and_checks(db):
    other_business = _new_business(db)
    _insert = (
        "INSERT INTO contact_verifications "
        "(channel, destination_normalized, business_id, purpose, code_hash, expires_at) "
        "VALUES ('phone', '+5491100000000', ?, 'booking', ?, '2099-01-01T00:05:00')"
    )
    db.execute(_insert, (None, "a" * 64))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(_insert, (None, "b" * 64))
    db.execute(_insert, (1, "c" * 64))
    db.execute(_insert, (other_business, "d" * 64))

    db.execute(
        "UPDATE contact_verifications SET status='consumed', "
        "consumed_at='2099-01-01T00:01:00' "
        "WHERE business_id IS NULL AND status='pending'"
    )
    db.execute(_insert, (None, "e" * 64))

    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO contact_verifications "
            "(channel, destination_normalized, purpose, code_hash, expires_at, attempts, max_attempts) "
            "VALUES ('phone', '+5491100000001', 'booking', ?, '2099-01-01T00:05:00', 6, 5)",
            ("f" * 64,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO contact_verifications "
            "(channel, destination_normalized, purpose, code_hash, expires_at) "
            "VALUES ('phone', '+5491100000002', 'booking', 'short', '2099-01-01T00:05:00')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO contact_verifications "
            "(channel, destination_normalized, purpose, code_hash, expires_at) "
            "VALUES ('phone', '+5491100000003', 'unknown', ?, '2099-01-01T00:05:00')",
            ("g" * 64,),
        )


def test_sessions_devices_consents_and_cascade(db):
    customer_id = _new_customer(db)
    _new_channel(db, customer_id)
    db.execute(
        "INSERT INTO contact_verifications "
        "(customer_id, channel, destination_normalized, business_id, purpose, code_hash, expires_at) "
        "VALUES (?, 'phone', '+5491100000000', 1, 'customer_login', ?, '2099-01-01T00:05:00')",
        (customer_id, "a" * 64),
    )
    db.execute(
        "INSERT INTO customer_sessions "
        "(customer_id, token_hash, csrf_hash, absolute_expires_at, idle_expires_at) "
        "VALUES (?, ?, ?, '2099-02-01T00:00:00', '2099-01-31T00:00:00')",
        (customer_id, "b" * 64, "c" * 64),
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO customer_sessions "
            "(customer_id, token_hash, csrf_hash, absolute_expires_at, idle_expires_at) "
            "VALUES (?, ?, ?, '2099-02-01T00:00:00', '2099-01-31T00:00:00')",
            (customer_id, "b" * 64, "d" * 64),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO customer_sessions "
            "(customer_id, token_hash, csrf_hash, absolute_expires_at, idle_expires_at) "
            "VALUES (?, ?, ?, '2099-01-31T00:00:00', '2099-02-01T00:00:00')",
            (customer_id, "e" * 64, "f" * 64),
        )

    db.execute(
        "INSERT INTO trusted_devices (customer_id, device_token_hash, expires_at) "
        "VALUES (?, ?, '2099-04-01T00:00:00')",
        (customer_id, "1" * 64),
    )
    db.execute(
        "INSERT INTO customer_consents (customer_id, purpose, policy_version) "
        "VALUES (?, 'booking', 'v1')",
        (customer_id,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO customer_consents "
            "(customer_id, purpose, policy_version, granted_at, revoked_at) "
            "VALUES (?, 'booking', 'v1', '2099-01-02T00:00:00', '2099-01-01T00:00:00')",
            (customer_id,),
        )

    db.execute("DELETE FROM customers WHERE id=?", (customer_id,))
    assert (
        db.execute(
            "SELECT COUNT(*) FROM customer_channels WHERE customer_id=?", (customer_id,)
        ).fetchone()[0]
        == 0
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM customer_sessions WHERE customer_id=?", (customer_id,)
        ).fetchone()[0]
        == 0
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM trusted_devices WHERE customer_id=?", (customer_id,)
        ).fetchone()[0]
        == 0
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM customer_consents WHERE customer_id=?", (customer_id,)
        ).fetchone()[0]
        == 0
    )
    assert (
        db.execute(
            "SELECT customer_id FROM contact_verifications WHERE destination_normalized='+5491100000000'"
        ).fetchone()[0]
        is None
    )


def test_backfill_issues_are_idempotent(db):
    appointment_id = _appointment(db)
    insert = (
        "INSERT INTO identity_backfill_issues (business_id, appointment_id, raw_phone, reason) "
        "VALUES (1, ?, 'abc', ?)"
    )
    db.execute(insert, (appointment_id, "invalid"))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(insert, (appointment_id, "invalid"))
    db.execute(insert, (appointment_id, "ambiguous"))
    db.execute(
        "INSERT INTO identity_backfill_issues (business_id, appointment_id, raw_phone, reason) "
        "VALUES (1, NULL, 'abc', 'missing_region')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO identity_backfill_issues (business_id, appointment_id, raw_phone, reason) "
            "VALUES (1, NULL, 'abc', 'missing_region')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO identity_backfill_issues (business_id, raw_phone, reason, status) "
            "VALUES (1, 'def', 'invalid', 'resolved')"
        )
    db.execute(
        "UPDATE identity_backfill_issues SET status='resolved', "
        "resolved_at='2099-01-01T00:00:00' "
        "WHERE business_id=1 AND appointment_id=? AND reason='invalid'",
        (appointment_id,),
    )


def test_audit_log_actor_columns_and_index(db):
    row = db.execute(
        "INSERT INTO audit_log (action) VALUES ('identity.test') RETURNING actor_type, actor_id"
    ).fetchone()
    assert row["actor_type"] == "platform"
    assert row["actor_id"] is None
    indexes = {row["name"] for row in db.execute("PRAGMA index_list(audit_log)")}
    assert "idx_audit_log_actor" in indexes


def test_migration_over_existing_schema_preserves_rows():
    conn = _connect()
    try:
        _apply(conn, 1, LEGACY_LAST_VERSION)
        appointment_id = _appointment(conn, date="2099-03-01")
        conn.execute("UPDATE business_settings SET business_name='Legacy' WHERE business_id=1")
        conn.commit()

        assert _migration_files(IDENTITY_VERSION, IDENTITY_VERSION)[0].name == (
            "032_customer_identity.sql"
        )
        _apply(conn, IDENTITY_VERSION, IDENTITY_VERSION)

        row = conn.execute(
            "SELECT customer_id, hold_expires_at, customer_name, status "
            "FROM appointments WHERE id=?",
            (appointment_id,),
        ).fetchone()
        assert row is not None
        assert row["customer_id"] is None
        assert row["hold_expires_at"] is None
        assert row["customer_name"] == "Cliente"
        assert row["status"] == "confirmed"
        assert (
            conn.execute(
                "SELECT business_name FROM business_settings WHERE business_id=1"
            ).fetchone()[0]
            == "Legacy"
        )
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()


def test_full_schema_is_internally_consistent():
    conn = _connect()
    try:
        _apply(conn)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert int(
            conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name IN "
                "('customers','customer_channels','business_customers','contact_verifications',"
                "'customer_sessions','trusted_devices','customer_consents','identity_backfill_issues')"
            ).fetchone()[0]
        ) == len(NEW_TABLES)
    finally:
        conn.close()
