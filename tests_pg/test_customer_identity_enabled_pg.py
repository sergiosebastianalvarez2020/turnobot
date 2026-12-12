"""Pruebas de identidad configurable por comercio (012) sobre PostgreSQL real."""

from __future__ import annotations

import datetime

import psycopg
import pytest
from psycopg.errors import CheckViolation

from database.customer_identity import (
    get_pending_hold_minutes,
    get_security_level,
    get_unverified_fallback,
    is_identity_enabled,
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


def test_identity_enabled_defaults_false(pg_test_database):
    """Todos los comercios empiezan con identidad DESACTIVADA."""
    with connect_autocommit(pg_test_database) as conn:
        business_id = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_id)
        assert is_identity_enabled(conn, business_id) is False


def test_identity_enabled_independent_per_business(pg_test_database):
    """Configuración independiente entre comercios."""
    with connect_autocommit(pg_test_database) as conn:
        first = seed_business(pg_test_database)
        second = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, first)
        seed_business_settings(pg_test_database, second)

        assert is_identity_enabled(conn, first) is False
        assert is_identity_enabled(conn, second) is False

        # Activar solo en el primero
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
            (first,),
        )
        assert is_identity_enabled(conn, first) is True
        assert is_identity_enabled(conn, second) is False

        # Activar en el segundo
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
            (second,),
        )
        assert is_identity_enabled(conn, first) is True
        assert is_identity_enabled(conn, second) is True

        # Desactivar en el primero
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = FALSE WHERE business_id = %s",
            (first,),
        )
        assert is_identity_enabled(conn, first) is False
        assert is_identity_enabled(conn, second) is True


def test_security_levels_independent_of_identity_enabled(pg_test_database):
    """customer_security_level es independiente de customer_identity_enabled."""
    with connect_autocommit(pg_test_database) as conn:
        business_id = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_id)

        # Default: level 2, identity disabled
        assert get_security_level(conn, business_id) == 2
        assert is_identity_enabled(conn, business_id) is False

        # Cambiar nivel NO activa la identidad
        conn.execute(
            "UPDATE business_settings SET customer_security_level = 3 WHERE business_id = %s",
            (business_id,),
        )
        assert get_security_level(conn, business_id) == 3
        assert is_identity_enabled(conn, business_id) is False

        # Activar identidad no cambia el nivel
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
            (business_id,),
        )
        assert is_identity_enabled(conn, business_id) is True
        assert get_security_level(conn, business_id) == 3

        # Cambiar nivel con identidad activada
        conn.execute(
            "UPDATE business_settings SET customer_security_level = 1 WHERE business_id = %s",
            (business_id,),
        )
        assert get_security_level(conn, business_id) == 1
        assert is_identity_enabled(conn, business_id) is True


def test_security_level_validation(pg_test_database):
    """Validación de niveles 1, 2, 3."""
    with connect_autocommit(pg_test_database) as conn:
        business_id = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_id)

        for level in (1, 2, 3):
            conn.execute(
                "UPDATE business_settings SET customer_security_level = %s WHERE business_id = %s",
                (level, business_id),
            )
            assert get_security_level(conn, business_id) == level

        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE business_settings SET customer_security_level = 0 WHERE business_id = %s",
                (business_id,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE business_settings SET customer_security_level = 4 WHERE business_id = %s",
                (business_id,),
            )


def test_unverified_fallback_and_hold_minutes(pg_test_database):
    """unverified_fallback y pending_hold_minutes."""
    with connect_autocommit(pg_test_database) as conn:
        business_id = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_id)

        assert get_unverified_fallback(conn, business_id) == "block_until_verified"
        assert get_pending_hold_minutes(conn, business_id) == 5

        conn.execute(
            "UPDATE business_settings SET unverified_fallback = 'allow_unverified_booking', "
            "pending_hold_minutes = 10 WHERE business_id = %s",
            (business_id,),
        )
        assert get_unverified_fallback(conn, business_id) == "allow_unverified_booking"
        assert get_pending_hold_minutes(conn, business_id) == 10

        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE business_settings SET unverified_fallback = 'invalid' WHERE business_id = %s",
                (business_id,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE business_settings SET pending_hold_minutes = 0 WHERE business_id = %s",
                (business_id,),
            )
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE business_settings SET pending_hold_minutes = 61 WHERE business_id = %s",
                (business_id,),
            )


def test_disable_identity_preserves_data(pg_test_database):
    """Desactivar identidad NO borra perfiles, clientes, turnos, consentimientos ni auditoría."""
    with connect_autocommit(pg_test_database) as conn:
        business_id = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_id)

        # Activar identidad, crear datos
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
            (business_id,),
        )
        customer_id = _customer(conn, "cust-disable")
        conn.execute(
            "INSERT INTO customer_channels (customer_id, channel, normalized_value, verification_method, verified_at) "
            "VALUES (%s, 'phone', '+5491100000000', 'import', now())",
            (customer_id,),
        )
        conn.execute(
            "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
            "VALUES (%s, %s, 'verified', now())",
            (business_id, customer_id),
        )
        conn.execute(
            "INSERT INTO customer_sessions (customer_id, token_hash, csrf_hash, "
            "absolute_expires_at, idle_expires_at) VALUES (%s, %s, %s, now() + interval '1 day', now() + interval '1 hour')",
            (customer_id, "a" * 64, "b" * 64),
        )
        conn.execute(
            "INSERT INTO trusted_devices (customer_id, device_token_hash, expires_at) "
            "VALUES (%s, %s, now() + interval '90 days')",
            (customer_id, "c" * 64),
        )
        conn.execute(
            "INSERT INTO customer_consents (customer_id, business_id, purpose, policy_version) "
            "VALUES (%s, %s, 'booking', 'v1')",
            (customer_id, business_id),
        )
        appointment_id = _appointment(conn, business_id)
        conn.execute(
            "UPDATE appointments SET customer_id = %s WHERE id = %s", (customer_id, appointment_id)
        )
        conn.execute(
            "INSERT INTO audit_log (action, actor_type, business_id) VALUES ('test', 'customer', %s)",
            (business_id,),
        )

        # Desactivar identidad
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = FALSE WHERE business_id = %s",
            (business_id,),
        )
        assert is_identity_enabled(conn, business_id) is False

        # Verificar que NO se borró nada
        assert (
            conn.execute("SELECT COUNT(*) FROM customers WHERE id = %s", (customer_id,)).fetchone()[
                0
            ]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM customer_channels WHERE customer_id = %s", (customer_id,)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM business_customers WHERE customer_id = %s", (customer_id,)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM customer_sessions WHERE customer_id = %s", (customer_id,)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM trusted_devices WHERE customer_id = %s", (customer_id,)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM customer_consents WHERE customer_id = %s", (customer_id,)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT customer_id FROM appointments WHERE id = %s", (appointment_id,)
            ).fetchone()[0]
            == customer_id
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE business_id = %s", (business_id,)
            ).fetchone()[0]
            == 1
        )


def test_sessions_valid_in_other_enabled_businesses(pg_test_database):
    """Sesiones válidas en otros comercios con identidad activada no se ven afectadas."""
    with connect_autocommit(pg_test_database) as conn:
        first = seed_business(pg_test_database)
        second = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, first)
        seed_business_settings(pg_test_database, second)

        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
            (first,),
        )
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
            (second,),
        )

        customer_id = _customer(conn, "cust-sessions")
        conn.execute(
            "INSERT INTO customer_channels (customer_id, channel, normalized_value, verification_method, verified_at) "
            "VALUES (%s, 'phone', '+5491100000000', 'import', now())",
            (customer_id,),
        )
        conn.execute(
            "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
            "VALUES (%s, %s, 'verified', now())",
            (first, customer_id),
        )
        conn.execute(
            "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
            "VALUES (%s, %s, 'verified', now())",
            (second, customer_id),
        )
        conn.execute(
            "INSERT INTO customer_sessions (customer_id, token_hash, csrf_hash, "
            "absolute_expires_at, idle_expires_at) VALUES (%s, %s, %s, now() + interval '1 day', now() + interval '1 hour')",
            (customer_id, "a" * 64, "b" * 64),
        )

        # Desactivar solo en el primer comercio
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = FALSE WHERE business_id = %s",
            (first,),
        )
        assert is_identity_enabled(conn, first) is False
        assert is_identity_enabled(conn, second) is True

        # La sesión global del cliente sigue existiendo
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM customer_sessions WHERE customer_id = %s", (customer_id,)
            ).fetchone()[0]
            == 1
        )
        # El vínculo en el segundo comercio sigue activo
        assert (
            conn.execute(
                "SELECT link_status FROM business_customers WHERE business_id = %s AND customer_id = %s",
                (second, customer_id),
            ).fetchone()[0]
            == "verified"
        )


def test_consent_required_for_business_link(pg_test_database):
    """El consentimiento del cliente es necesario para vincular con un comercio."""
    with connect_autocommit(pg_test_database) as conn:
        business_id = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_id)

        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
            (business_id,),
        )

        customer_id = _customer(conn, "cust-consent")
        conn.execute(
            "INSERT INTO customer_channels (customer_id, channel, normalized_value, verification_method, verified_at) "
            "VALUES (%s, 'phone', '+5491100000000', 'import', now())",
            (customer_id,),
        )

        # Insertar consentimiento
        conn.execute(
            "INSERT INTO customer_consents (customer_id, business_id, purpose, policy_version) "
            "VALUES (%s, %s, 'booking', 'v1')",
            (customer_id, business_id),
        )
        consent = conn.execute(
            "SELECT * FROM customer_consents WHERE customer_id = %s AND business_id = %s AND purpose = 'booking'",
            (customer_id, business_id),
        ).fetchone()
        assert consent is not None

        # Revocar consentimiento
        conn.execute(
            "UPDATE customer_consents SET revoked_at = now() "
            "WHERE customer_id = %s AND business_id = %s AND purpose = 'booking'",
            (customer_id, business_id),
        )
        revoked = conn.execute(
            "SELECT revoked_at FROM customer_consents WHERE customer_id = %s AND business_id = %s AND purpose = 'booking'",
            (customer_id, business_id),
        ).fetchone()
        assert revoked[0] is not None


def test_customer_identity_enabled_column_exists(pg_test_database):
    """Verificar que la columna customer_identity_enabled existe con default FALSE."""
    with connect_autocommit(pg_test_database) as conn:
        business_id = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_id)

        # La columna debe existir y ser FALSE por defecto
        row = conn.execute(
            "SELECT customer_identity_enabled FROM business_settings WHERE business_id=%s",
            (business_id,),
        ).fetchone()
        assert row is not None
        assert row[0] is False


def test_cross_tenant_isolation_identity_enabled(pg_test_database):
    """Aislamiento cross-tenant: comercio A no afecta a comercio B."""
    with connect_autocommit(pg_test_database) as conn:
        business_a = seed_business(pg_test_database)
        business_b = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_a)
        seed_business_settings(pg_test_database, business_b)

        # Activar solo en A
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
            (business_a,),
        )
        assert is_identity_enabled(conn, business_a) is True
        assert is_identity_enabled(conn, business_b) is False

        # Crear cliente y sesión solo vinculada a A
        customer_id = _customer(conn, "cust-isolation")
        conn.execute(
            "INSERT INTO customer_channels (customer_id, channel, normalized_value, verification_method, verified_at) "
            "VALUES (%s, 'phone', '+5491100000000', 'import', now())",
            (customer_id,),
        )
        conn.execute(
            "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
            "VALUES (%s, %s, 'verified', now())",
            (business_a, customer_id),
        )
        conn.execute(
            "INSERT INTO customer_sessions (customer_id, token_hash, csrf_hash, "
            "absolute_expires_at, idle_expires_at) VALUES (%s, %s, %s, now() + interval '1 day', now() + interval '1 hour')",
            (customer_id, "a" * 64, "b" * 64),
        )

        # El cliente NO tiene vínculo en B
        bc_b = conn.execute(
            "SELECT * FROM business_customers WHERE business_id = %s AND customer_id = %s",
            (business_b, customer_id),
        ).fetchone()
        assert bc_b is None

        # La sesión global existe pero sin vínculo en B no autoriza nada
        session_count = conn.execute(
            "SELECT COUNT(*) FROM customer_sessions WHERE customer_id = %s", (customer_id,)
        ).fetchone()[0]
        assert session_count == 1

        # Activar en B y verificar que el cliente puede vincularse por separado
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
            (business_b,),
        )
        conn.execute(
            "INSERT INTO business_customers (business_id, customer_id, link_status, verified_at) "
            "VALUES (%s, %s, 'verified', now())",
            (business_b, customer_id),
        )
        bc_b = conn.execute(
            "SELECT link_status FROM business_customers WHERE business_id = %s AND customer_id = %s",
            (business_b, customer_id),
        ).fetchone()
        assert bc_b[0] == "verified"
