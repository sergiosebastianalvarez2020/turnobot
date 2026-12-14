"""Operaciones y restricciones de identidad (011) sobre PostgreSQL real."""

from __future__ import annotations

import datetime

import psycopg
import pytest
from psycopg.errors import CheckViolation

from database.customer_identity import (
    MergeCycleError,
    MergeStateError,
    get_active_personal_customer_id,
    merge_customer,
    resolve_customer_root,
)
from tests_pg._helpers import connect_autocommit, seed_business, seed_business_settings

pytestmark = pytest.mark.pg_live


def _customer(conn: psycopg.Connection, public_id: str) -> int:
    row = conn.execute(
        "INSERT INTO customers (public_id) VALUES (%s) RETURNING id", (public_id,)
    ).fetchone()
    assert row is not None
    return int(row[0])


def _appointment(conn: psycopg.Connection, business_id: int) -> int:
    row = conn.execute(
        "INSERT INTO appointments (customer_name, service, appointment_date, "
        "appointment_time, appointment_end, duration, business_id) "
        "VALUES ('Cliente', 'Corte', %s, '09:00', '09:30', 30, %s) RETURNING id",
        (datetime.date(2099, 7, 1), business_id),
    ).fetchone()
    assert row is not None
    return int(row[0])


def test_backfill_issue_tenant_consistency(pg_test_database):
    first = seed_business(pg_test_database)
    second = seed_business(pg_test_database)
    with connect_autocommit(pg_test_database) as conn:
        appointment_id = _appointment(conn, first)
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO identity_backfill_issues "
                "(business_id, appointment_id, raw_phone, reason) "
                "VALUES (%s, %s, 'abc', 'invalid')",
                (second, appointment_id),
            )
        conn.execute(
            "INSERT INTO identity_backfill_issues "
            "(business_id, appointment_id, raw_phone, reason) "
            "VALUES (%s, %s, 'abc', 'invalid')",
            (first, appointment_id),
        )
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE identity_backfill_issues SET business_id=%s WHERE appointment_id=%s",
                (second, appointment_id),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE appointments SET business_id=%s WHERE id=%s", (second, appointment_id)
            )


def test_customer_merge_trigger_state_and_cycles(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        first = _customer(conn, "first")
        second = _customer(conn, "second")
        with pytest.raises(CheckViolation):
            conn.execute("UPDATE customers SET merged_into_id=%s WHERE id=%s", (second, first))
        with pytest.raises(CheckViolation):
            conn.execute("UPDATE customers SET status='merged' WHERE id=%s", (first,))
        conn.execute(
            "UPDATE customers SET status='merged', merged_into_id=%s WHERE id=%s", (second, first)
        )
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE customers SET status='merged', merged_into_id=%s WHERE id=%s",
                (first, second),
            )
        with pytest.raises(CheckViolation):
            conn.execute("UPDATE customers SET merged_into_id=id WHERE id=%s", (second,))


def test_temporal_purpose_format_and_business_customer_rules(pg_test_database):
    business_id = seed_business(pg_test_database)
    seed_business_settings(pg_test_database, business_id)
    with connect_autocommit(pg_test_database) as conn:
        customer_id = _customer(conn, "valid_ID-1")
        with pytest.raises(CheckViolation):
            _customer(conn, "bad id")

        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO contact_verifications "
                "(channel, destination_normalized, purpose, code_hash, expires_at, created_at) "
                "VALUES ('phone', '+5491100000800', 'booking', %s, "
                "'2098-01-01T00:00:00', '2099-01-01T00:00:00')",
                ("a" * 64,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO contact_verifications "
                "(channel, destination_normalized, purpose, code_hash, expires_at) "
                "VALUES ('phone', '+5491100000801', 'customer_login', %s, "
                "now() + interval '5 minutes')",
                ("b" * 64,),
            )
        conn.execute(
            "INSERT INTO contact_verifications "
            "(customer_id, channel, destination_normalized, purpose, code_hash, expires_at) "
            "VALUES (%s, 'phone', '+5491100000802', 'customer_login', %s, "
            "now() + interval '5 minutes')",
            (customer_id, "c" * 64),
        )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO contact_verifications "
                "(channel, destination_normalized, purpose, code_hash, expires_at) "
                "VALUES ('phone', '+5491100000803', 'booking', %s, "
                "now() + interval '5 minutes')",
                ("z" * 64,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO customer_sessions "
                "(customer_id, token_hash, csrf_hash, absolute_expires_at, idle_expires_at) "
                "VALUES (%s, %s, %s, now() + interval '1 day', now() + interval '1 day')",
                (customer_id, "z" * 64, "d" * 64),
            )
        with pytest.raises(CheckViolation):
            conn.execute("INSERT INTO audit_log (action, actor_type) VALUES ('x', 'root')")

        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO business_customers "
                "(business_id, customer_id, link_status) VALUES (%s, %s, 'verified')",
                (business_id, customer_id),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO business_customers "
                "(business_id, provisional_phone_e164, link_status, verified_at) "
                "VALUES (%s, '+5491100000804', 'provisional', now())",
                (business_id,),
            )
        conn.execute(
            "INSERT INTO business_customers "
            "(business_id, customer_id, link_status, verified_at) "
            "VALUES (%s, %s, 'verified', now())",
            (business_id, customer_id),
        )


def test_shared_channel_and_transactional_merge(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        root = _customer(conn, "root")
        source = _customer(conn, "source")
        shared = _customer(conn, "shared")
        conn.execute(
            "INSERT INTO customer_channels "
            "(customer_id, channel, normalized_value, verification_method, verified_at) "
            "VALUES (%s, 'phone', '+5491100000900', 'import', now())",
            (root,),
        )
        conn.execute(
            "INSERT INTO customer_channels "
            "(customer_id, channel, normalized_value, is_shared, verification_method, verified_at) "
            "VALUES (%s, 'phone', '+5491100000900', TRUE, 'import', now())",
            (shared,),
        )
        assert get_active_personal_customer_id(conn, "phone", "+5491100000900") == root

    with psycopg.connect(pg_test_database) as conn:
        assert merge_customer(conn, source, root) == root
        assert resolve_customer_root(conn, source) == root
        with pytest.raises(MergeStateError):
            merge_customer(conn, source, shared)
        with pytest.raises(MergeCycleError):
            merge_customer(conn, root, source)
        conn.commit()

    with psycopg.connect(pg_test_database) as conn:
        row = conn.execute(
            "SELECT status, merged_into_id FROM customers WHERE id=%s", (source,)
        ).fetchone()
        assert row == ("merged", root)

    with psycopg.connect(pg_test_database) as conn:
        third = _customer(conn, "third")
        conn.commit()
        merge_customer(conn, third, root)
        conn.rollback()

    with psycopg.connect(pg_test_database) as conn:
        assert conn.execute(
            "SELECT status, merged_into_id FROM customers WHERE id=%s", (third,)
        ).fetchone() == ("unverified", None)
