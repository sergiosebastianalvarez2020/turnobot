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

from database.customer_identity import (
    MergeCycleError,
    MergeStateError,
    get_active_personal_customer_id,
    get_business_customer,
    get_pending_hold_minutes,
    get_security_level,
    get_unverified_fallback,
    is_identity_enabled,
    merge_customer,
    resolve_customer_root,
)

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
    business_id = cur.lastrowid
    conn.execute("INSERT INTO business_settings (business_id) VALUES (?)", (business_id,))
    return business_id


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
            "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
            "VALUES (1, ?, 'verified', '2099-01-01T00:00:00')",
            (customer_id,),
        )
    db.execute(
        "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
        "VALUES (?, ?, 'verified', '2099-01-01T00:00:00')",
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


def test_backfill_issue_rejects_cross_tenant(db):
    other_business = _new_business(db, "Otro", "otro")
    appointment_id = _appointment(db, date="2099-04-01")

    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO identity_backfill_issues "
            "(business_id, appointment_id, raw_phone, reason) "
            "VALUES (?, ?, 'abc', 'invalid')",
            (other_business, appointment_id),
        )

    db.execute(
        "INSERT INTO identity_backfill_issues "
        "(business_id, appointment_id, raw_phone, reason) "
        "VALUES (1, ?, 'abc', 'invalid')",
        (appointment_id,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "UPDATE identity_backfill_issues SET business_id=? WHERE appointment_id=?",
            (other_business, appointment_id),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "UPDATE appointments SET business_id=? WHERE id=?", (other_business, appointment_id)
        )


def test_customer_merge_state_and_cycles(db):
    first = _new_customer(db, "cust-1")
    second = _new_customer(db, "cust-2")

    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE customers SET merged_into_id=? WHERE id=?", (second, first))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE customers SET status='merged' WHERE id=?", (first,))

    db.execute("UPDATE customers SET status='merged', merged_into_id=? WHERE id=?", (second, first))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "UPDATE customers SET status='merged', merged_into_id=? WHERE id=?", (first, second)
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE customers SET merged_into_id=id WHERE id=?", (second,))


def test_contact_verification_temporal_coherence(db):
    insert = (
        "INSERT INTO contact_verifications "
        "(channel, destination_normalized, purpose, code_hash, status, "
        "expires_at, consumed_at, created_at) "
        "VALUES ('phone', ?, 'booking', ?, ?, ?, ?, ?)"
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            insert,
            (
                "+5491100000100",
                "a" * 64,
                "pending",
                "2098-01-01T00:00:00",
                None,
                "2099-01-01T00:00:00",
            ),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            insert,
            (
                "+5491100000101",
                "b" * 64,
                "consumed",
                "2099-01-01T00:05:00",
                None,
                "2099-01-01T00:00:00",
            ),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            insert,
            (
                "+5491100000102",
                "c" * 64,
                "pending",
                "2099-01-01T00:05:00",
                "2099-01-01T00:01:00",
                "2099-01-01T00:00:00",
            ),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            insert,
            (
                "+5491100000103",
                "d" * 64,
                "consumed",
                "2099-01-01T00:05:00",
                "2099-01-01T00:06:00",
                "2099-01-01T00:00:00",
            ),
        )
    db.execute(
        insert,
        (
            "+5491100000104",
            "e" * 64,
            "consumed",
            "2099-01-01T00:05:00",
            "2099-01-01T00:01:00",
            "2099-01-01T00:00:00",
        ),
    )


def test_session_and_device_temporal_coherence(db):
    customer_id = _new_customer(db)
    session_insert = (
        "INSERT INTO customer_sessions "
        "(customer_id, token_hash, csrf_hash, absolute_expires_at, idle_expires_at, "
        "last_seen_at, revoked_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            session_insert,
            (
                customer_id,
                "a" * 64,
                "b" * 64,
                "2098-01-01T00:00:00",
                "2098-01-01T00:00:00",
                "2099-01-01T00:00:00",
                None,
                "2099-01-01T00:00:00",
            ),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            session_insert,
            (
                customer_id,
                "c" * 64,
                "d" * 64,
                "2099-01-02T00:00:00",
                "2099-01-03T00:00:00",
                "2099-01-01T00:00:00",
                None,
                "2099-01-01T00:00:00",
            ),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            session_insert,
            (
                customer_id,
                "e" * 64,
                "f" * 64,
                "2099-01-02T00:00:00",
                "2099-01-02T00:00:00",
                "2099-01-01T00:00:00",
                "2098-01-01T00:00:00",
                "2099-01-01T00:00:00",
            ),
        )
    db.execute(
        session_insert,
        (
            customer_id,
            "1" * 64,
            "2" * 64,
            "2099-01-02T00:00:00",
            "2099-01-02T00:00:00",
            "2099-01-01T00:00:00",
            None,
            "2099-01-01T00:00:00",
        ),
    )
    session_id = db.execute("SELECT id FROM customer_sessions").fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE customer_sessions SET rotated_from_id=id WHERE id=?", (session_id,))

    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO trusted_devices "
            "(customer_id, device_token_hash, expires_at, created_at) "
            "VALUES (?, ?, '2098-01-01T00:00:00', '2099-01-01T00:00:00')",
            (customer_id, "3" * 64),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO trusted_devices "
            "(customer_id, device_token_hash, expires_at, revoked_at, created_at) "
            "VALUES (?, ?, '2099-01-01T00:00:00', '2098-01-01T00:00:00', '2099-01-01T00:00:00')",
            (customer_id, "4" * 64),
        )


def test_channel_and_business_customer_time_coherence(db):
    customer_id = _new_customer(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO customer_channels "
            "(customer_id, channel, normalized_value, verification_method, verified_at, created_at) "
            "VALUES (?, 'phone', '+5491100000200', 'import', '2098-01-01T00:00:00', '2099-01-01T00:00:00')",
            (customer_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO business_customers "
            "(business_id, customer_id, link_status, verified_at, first_seen_at, last_seen_at) "
            "VALUES (1, ?, 'verified', '2099-01-01T00:00:00', '2099-01-02T00:00:00', '2099-01-01T00:00:00')",
            (customer_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO business_customers "
            "(business_id, customer_id, link_status) VALUES (1, ?, 'verified')",
            (customer_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO business_customers "
            "(business_id, provisional_phone_e164, link_status, verified_at) "
            "VALUES (1, '+5491100000201', 'provisional', '2099-01-01T00:00:00')"
        )


def test_purpose_requires_customer_except_booking(db):
    for purpose in ("customer_login", "manage", "channel_link"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO contact_verifications "
                "(channel, destination_normalized, purpose, code_hash, expires_at) "
                "VALUES ('phone', ?, ?, ?, '2099-01-01T00:05:00')",
                (f"+54911000003{purpose[:1]}", purpose, "a" * 64),
            )

    customer_id = _new_customer(db)
    db.execute(
        "INSERT INTO contact_verifications "
        "(channel, destination_normalized, purpose, code_hash, expires_at) "
        "VALUES ('phone', '+5491100000300', 'booking', ?, '2099-01-01T00:05:00')",
        ("b" * 64,),
    )
    for index, purpose in enumerate(("customer_login", "manage", "channel_link")):
        db.execute(
            "INSERT INTO contact_verifications "
            "(customer_id, channel, destination_normalized, purpose, code_hash, expires_at) "
            "VALUES (?, 'phone', ?, ?, ?, '2099-01-01T00:05:00')",
            (customer_id, f"+549110000031{index}", purpose, f"{index + 1}" * 64),
        )


def test_format_rules_for_public_id_hashes_and_actor(db):
    with pytest.raises(sqlite3.IntegrityError):
        _new_customer(db, "bad id")
    with pytest.raises(sqlite3.IntegrityError):
        _new_customer(db, "x" * 129)

    customer_id = _new_customer(db, "good_ID-123")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO contact_verifications "
            "(channel, destination_normalized, purpose, code_hash, expires_at) "
            "VALUES ('phone', '+5491100000400', 'booking', ?, '2099-01-01T00:05:00')",
            ("z" * 64,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO customer_sessions "
            "(customer_id, token_hash, csrf_hash, absolute_expires_at, idle_expires_at) "
            "VALUES (?, ?, ?, '2099-01-02T00:00:00', '2099-01-02T00:00:00')",
            (customer_id, "z" * 64, "a" * 64),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO trusted_devices (customer_id, device_token_hash, expires_at) "
            "VALUES (?, ?, '2099-01-02T00:00:00')",
            (customer_id, "z" * 64),
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO audit_log (action, actor_type) VALUES ('x', 'root')")
    db.execute("INSERT INTO audit_log (action, actor_type) VALUES ('x', 'system')")


def test_shared_channel_is_never_used_for_identity(db):
    personal_customer = _new_customer(db, "personal-1")
    shared_customer = _new_customer(db, "shared-1")
    _new_channel(db, personal_customer)
    _new_channel(db, shared_customer, shared=1)

    assert get_active_personal_customer_id(db, "phone", "+5491100000000") == personal_customer
    db.execute(
        "UPDATE customer_channels SET status='revoked', revoked_at='2099-01-02T00:00:00' "
        "WHERE customer_id=? AND is_shared=0",
        (personal_customer,),
    )
    assert get_active_personal_customer_id(db, "phone", "+5491100000000") is None


def test_business_customer_repository_scopes_tenant(db):
    customer_id = _new_customer(db)
    other_business = _new_business(db, "Otro", "otro")
    db.execute(
        "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
        "VALUES (1, ?, 'verified', '2099-01-01T00:00:00')",
        (customer_id,),
    )
    assert get_business_customer(db, 1, customer_id) is not None
    assert get_business_customer(db, other_business, customer_id) is None


def test_merge_customer_operation_is_transactional(db):
    root = _new_customer(db, "root-1")
    first = _new_customer(db, "source-1")
    second = _new_customer(db, "source-2")
    _new_channel(db, first, value="+5491100000500")
    db.commit()

    db.execute("BEGIN IMMEDIATE")
    assert merge_customer(db, first, root) == root
    assert merge_customer(db, second, first) == root
    assert resolve_customer_root(db, second) == root
    with pytest.raises(MergeStateError):
        merge_customer(db, first, second)
    with pytest.raises(MergeCycleError):
        merge_customer(db, root, second)
    db.commit()

    assert tuple(
        db.execute("SELECT status, merged_into_id FROM customers WHERE id=?", (first,)).fetchone()
    ) == ("merged", root)
    assert (
        db.execute(
            "SELECT customer_id FROM customer_channels WHERE customer_id=?", (first,)
        ).fetchone()[0]
        == first
    )

    third = _new_customer(db, "source-3")
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    merge_customer(db, third, root)
    db.rollback()
    assert tuple(
        db.execute("SELECT status, merged_into_id FROM customers WHERE id=?", (third,)).fetchone()
    ) == ("unverified", None)


def test_incremental_033_preserves_existing_identity_rows():
    conn = _connect()
    try:
        _apply(conn, 1, 32)
        customer_id = _new_customer(conn, "legacy-1")
        _new_channel(conn, customer_id, value="+5491100000600")
        appointment_id = _appointment(conn, date="2099-05-01")
        conn.execute(
            "INSERT INTO identity_backfill_issues "
            "(business_id, appointment_id, raw_phone, reason) VALUES (1, ?, 'abc', 'invalid')",
            (appointment_id,),
        )
        conn.commit()

        assert _migration_files(33, 33)[0].name == "033_customer_identity_hardening.sql"
        _apply(conn, 33, 33)

        assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM customer_channels").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM identity_backfill_issues").fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()


def test_identity_enabled_defaults_false(db):
    """Todos los comercios existentes y nuevos empiezan con identidad DESACTIVADA."""
    assert is_identity_enabled(db, 1) is False

    other = _new_business(db, "Otro", "otro")
    assert is_identity_enabled(db, other) is False


def test_identity_enabled_independent_per_business(db):
    """Configuración independiente entre comercios."""
    other = _new_business(db, "Otro", "otro")

    # Activar solo en el primer comercio
    db.execute("UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = 1")
    assert is_identity_enabled(db, 1) is True
    assert is_identity_enabled(db, other) is False

    # Activar en el segundo comercio
    db.execute(
        "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?", (other,)
    )
    assert is_identity_enabled(db, 1) is True
    assert is_identity_enabled(db, other) is True

    # Desactivar en el primero
    db.execute("UPDATE business_settings SET customer_identity_enabled = 0 WHERE business_id = 1")
    assert is_identity_enabled(db, 1) is False
    assert is_identity_enabled(db, other) is True


def test_security_levels_independent_of_identity_enabled(db):
    """customer_security_level es independiente de customer_identity_enabled."""
    # Default: level 2, identity disabled
    assert get_security_level(db, 1) == 2
    assert is_identity_enabled(db, 1) is False

    # Cambiar nivel NO activa la identidad
    db.execute("UPDATE business_settings SET customer_security_level = 3 WHERE business_id = 1")
    assert get_security_level(db, 1) == 3
    assert is_identity_enabled(db, 1) is False

    # Activar identidad no cambia el nivel
    db.execute("UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = 1")
    assert is_identity_enabled(db, 1) is True
    assert get_security_level(db, 1) == 3

    # Cambiar nivel con identidad activada
    db.execute("UPDATE business_settings SET customer_security_level = 1 WHERE business_id = 1")
    assert get_security_level(db, 1) == 1
    assert is_identity_enabled(db, 1) is True


def test_security_level_validation(db):
    """Validación de niveles 1, 2, 3."""
    for level in (1, 2, 3):
        db.execute(
            "UPDATE business_settings SET customer_security_level = ? WHERE business_id = 1",
            (level,),
        )
        assert get_security_level(db, 1) == level

    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE business_settings SET customer_security_level = 0 WHERE business_id = 1")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE business_settings SET customer_security_level = 4 WHERE business_id = 1")


def test_unverified_fallback_and_hold_minutes(db):
    """unverified_fallback y pending_hold_minutes solo tienen efecto con identidad activada."""
    # Defaults
    assert get_unverified_fallback(db, 1) == "block_until_verified"
    assert get_pending_hold_minutes(db, 1) == 5

    # Cambiar valores (identidad desactivada - solo configuración)
    db.execute(
        "UPDATE business_settings SET unverified_fallback = 'allow_unverified_booking', "
        "pending_hold_minutes = 10 WHERE business_id = 1"
    )
    assert get_unverified_fallback(db, 1) == "allow_unverified_booking"
    assert get_pending_hold_minutes(db, 1) == 10

    # Validaciones
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "UPDATE business_settings SET unverified_fallback = 'invalid' WHERE business_id = 1"
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE business_settings SET pending_hold_minutes = 0 WHERE business_id = 1")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE business_settings SET pending_hold_minutes = 61 WHERE business_id = 1")


def test_disable_identity_preserves_data(db):
    """Desactivar identidad NO borra perfiles, clientes, turnos, consentimientos ni auditoría."""
    # Setup: activar identidad, crear datos
    db.execute("UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = 1")
    customer_id = _new_customer(db, "cust-disable")
    _new_channel(db, customer_id)
    db.execute(
        "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
        "VALUES (1, ?, 'verified', '2099-01-01T00:00:00')",
        (customer_id,),
    )
    db.execute(
        "INSERT INTO customer_sessions (customer_id, token_hash, csrf_hash, "
        "absolute_expires_at, idle_expires_at) VALUES (?, ?, ?, '2099-02-01', '2099-01-31')",
        (customer_id, "a" * 64, "b" * 64),
    )
    db.execute(
        "INSERT INTO trusted_devices (customer_id, device_token_hash, expires_at) "
        "VALUES (?, ?, '2099-04-01')",
        (customer_id, "c" * 64),
    )
    db.execute(
        "INSERT INTO customer_consents (customer_id, purpose, policy_version) "
        "VALUES (?, 'booking', 'v1')",
        (customer_id,),
    )
    appointment_id = _appointment(db, status="confirmed")
    db.execute(
        "UPDATE appointments SET customer_id = ? WHERE id = ?", (customer_id, appointment_id)
    )
    db.execute(
        "INSERT INTO audit_log (action, actor_type, business_id) VALUES ('test', 'customer', 1)"
    )

    # Desactivar identidad
    db.execute("UPDATE business_settings SET customer_identity_enabled = 0 WHERE business_id = 1")
    assert is_identity_enabled(db, 1) is False

    # Verificar que NO se borró nada
    assert (
        db.execute("SELECT COUNT(*) FROM customers WHERE id = ?", (customer_id,)).fetchone()[0] == 1
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM customer_channels WHERE customer_id = ?", (customer_id,)
        ).fetchone()[0]
        == 1
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM business_customers WHERE customer_id = ?", (customer_id,)
        ).fetchone()[0]
        == 1
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM customer_sessions WHERE customer_id = ?", (customer_id,)
        ).fetchone()[0]
        == 1
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM trusted_devices WHERE customer_id = ?", (customer_id,)
        ).fetchone()[0]
        == 1
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM customer_consents WHERE customer_id = ?", (customer_id,)
        ).fetchone()[0]
        == 1
    )
    assert (
        db.execute(
            "SELECT customer_id FROM appointments WHERE id = ?", (appointment_id,)
        ).fetchone()[0]
        == customer_id
    )
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE business_id = 1").fetchone()[0] == 1


def test_sessions_valid_in_other_enabled_businesses(db):
    """Sesiones válidas en otros comercios con identidad activada no se ven afectadas."""
    other = _new_business(db, "Otro", "otro")

    # Activar identidad en ambos comercios
    db.execute("UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = 1")
    db.execute(
        "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?", (other,)
    )

    customer_id = _new_customer(db, "cust-sessions")
    _new_channel(db, customer_id)
    db.execute(
        "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
        "VALUES (1, ?, 'verified', '2099-01-01T00:00:00')",
        (customer_id,),
    )
    db.execute(
        "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
        "VALUES (?, ?, 'verified', '2099-01-01T00:00:00')",
        (other, customer_id),
    )
    db.execute(
        "INSERT INTO customer_sessions (customer_id, token_hash, csrf_hash, "
        "absolute_expires_at, idle_expires_at) VALUES (?, ?, ?, '2099-02-01', '2099-01-31')",
        (customer_id, "a" * 64, "b" * 64),
    )

    # Desactivar solo en el primer comercio
    db.execute("UPDATE business_settings SET customer_identity_enabled = 0 WHERE business_id = 1")
    assert is_identity_enabled(db, 1) is False
    assert is_identity_enabled(db, other) is True

    # La sesión global del cliente sigue existiendo
    assert (
        db.execute(
            "SELECT COUNT(*) FROM customer_sessions WHERE customer_id = ?", (customer_id,)
        ).fetchone()[0]
        == 1
    )
    # El vínculo en el segundo comercio sigue activo
    assert (
        db.execute(
            "SELECT link_status FROM business_customers WHERE business_id = ? AND customer_id = ?",
            (other, customer_id),
        ).fetchone()[0]
        == "verified"
    )


def test_consent_required_for_business_link(db):
    """El consentimiento del cliente es necesario para vincular con un comercio."""
    # Activar identidad
    db.execute("UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = 1")

    customer_id = _new_customer(db, "cust-consent")
    _new_channel(db, customer_id)

    # Sin consentimiento: no se debe vincular automáticamente
    # (esto es una prueba de contrato: la aplicación en 2B debe exigir consentimiento)
    # Aquí verificamos que la estructura de consentimientos existe y funciona
    db.execute(
        "INSERT INTO customer_consents (customer_id, business_id, purpose, policy_version) "
        "VALUES (?, 1, 'booking', 'v1')",
        (customer_id,),
    )
    consent = db.execute(
        "SELECT * FROM customer_consents WHERE customer_id = ? AND business_id = 1 AND purpose = 'booking'",
        (customer_id,),
    ).fetchone()
    assert consent is not None

    # Revocar consentimiento
    db.execute(
        "UPDATE customer_consents SET revoked_at = '2099-01-02T00:00:00' "
        "WHERE customer_id = ? AND business_id = 1 AND purpose = 'booking'",
        (customer_id,),
    )
    revoked = db.execute(
        "SELECT revoked_at FROM customer_consents WHERE customer_id = ? AND business_id = 1 AND purpose = 'booking'",
        (customer_id,),
    ).fetchone()
    assert revoked[0] is not None


def test_migration_034_preserves_existing_settings():
    """Migración 034 incremental sobre esquema con datos preserva configuración existente."""
    conn = _connect()
    try:
        _apply(conn, 1, 33)
        # Configuración existente
        conn.execute(
            "UPDATE business_settings SET business_name='Test', customer_security_level=3, "
            "unverified_fallback='allow_unverified_booking', pending_hold_minutes=15 WHERE business_id=1"
        )
        conn.commit()

        assert _migration_files(34, 34)[0].name == "034_customer_identity_enabled.sql"
        _apply(conn, 34, 34)

        row = conn.execute(
            "SELECT business_name, customer_security_level, unverified_fallback, "
            "pending_hold_minutes, customer_identity_enabled FROM business_settings WHERE business_id=1"
        ).fetchone()
        assert row["business_name"] == "Test"
        assert row["customer_security_level"] == 3
        assert row["unverified_fallback"] == "allow_unverified_booking"
        assert row["pending_hold_minutes"] == 15
        assert row["customer_identity_enabled"] == 0  # Default FALSE

        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()


def test_etl_migration_table_order_includes_new_tables():
    """MIGRATION_TABLE_ORDER incluye las 8 tablas nuevas en orden válido."""
    from database.migrator import MIGRATION_TABLE_ORDER

    # customers antes de appointments (FK appointments.customer_id -> customers.id)
    idx_customers = MIGRATION_TABLE_ORDER.index("customers")
    idx_appointments = MIGRATION_TABLE_ORDER.index("appointments")
    assert idx_customers < idx_appointments

    # business_settings antes de appointments (FK appointments.business_id -> businesses.id via business_settings)
    idx_settings = MIGRATION_TABLE_ORDER.index("business_settings")
    assert idx_settings < idx_appointments

    # Tablas que referencian appointments deben ir después
    for table in ("business_customers", "contact_verifications", "identity_backfill_issues"):
        idx = MIGRATION_TABLE_ORDER.index(table)
        assert idx > idx_appointments, f"{table} debe ir después de appointments"

    # customer_channels, customer_sessions, trusted_devices, customer_consents
    # solo dependen de customers, pueden ir antes o después de appointments
    for table in ("customer_channels", "customer_sessions", "trusted_devices", "customer_consents"):
        assert table in MIGRATION_TABLE_ORDER, f"{table} debe estar en MIGRATION_TABLE_ORDER"
