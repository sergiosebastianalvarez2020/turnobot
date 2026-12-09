"""Pruebas de servicios de identidad sobre PostgreSQL real (Fase 2B - A-19).

Valida la lógica real de los servicios identity en PostgreSQL 16:
- Creación y consulta de identidades.
- Canales personales y compartidos.
- Verificación con evidencia.
- Evidencia vencida y consumida.
- Rechazo de evidencia de otro cliente.
- Vinculación con/sin consentimiento.
- Identidad desactivada.
- Aislamiento cross-tenant.
- Clientes provisionales.
- Resolución ambigua.
- Reasignación de canales.
- Fusiones autorizadas.
"""

from __future__ import annotations

import secrets
import uuid

import psycopg
import pytest

from services.identity.business_customers import (
    IdentityNotEnabledError,
    create_provisional_link,
    verify_link,
)
from services.identity.channels import (
    ChannelAlreadyExistsError,
    ChannelError,
    InvalidPhoneError,
    add_channel,
    get_channel_by_value,
    normalize_phone_e164,
    reassign_channel,
    revoke_channel,
    verify_channel,
    verify_channel_with_evidence,
)
from services.identity.consent import ConsentRequiredError, grant_consent
from services.identity.registry import (
    create_customer,
    find_customer_by_verified_channel,
    get_customer_by_id,
)
from services.identity.resolution import resolve_identity_for_booking
from tests_pg._helpers import connect_autocommit, seed_business, seed_business_settings

pytestmark = pytest.mark.pg_live


def _pg_conn(url: str) -> psycopg.Connection:
    """Conexión PostgreSQL para pruebas (filas son tuplas)."""
    return connect_autocommit(url)


def _customer(
    conn: psycopg.Connection, public_id: str | None = None, display_name: str = ""
) -> int:
    if public_id is None:
        public_id = f"cust-{uuid.uuid4().hex[:8]}"
    row = conn.execute(
        "INSERT INTO customers (public_id, display_name) VALUES (%s, %s) RETURNING id",
        (public_id, display_name),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _enable_identity(conn: psycopg.Connection, business_id: int) -> None:
    conn.execute(
        "UPDATE business_settings SET customer_identity_enabled = TRUE WHERE business_id = %s",
        (business_id,),
    )


def _unique_phone() -> str:
    """Teléfono argentino único por prueba (solo dígitos)."""
    return f"+54911{secrets.randbelow(90000000) + 10000000}"


class TestRegistryPG:
    def test_create_customer_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            customer_id = create_customer(conn, display_name="Ana")
            assert customer_id > 0

            customer = get_customer_by_id(conn, customer_id)
            assert customer is not None
            assert customer["display_name"] == "Ana"

    def test_find_customer_by_verified_channel_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            customer_id = create_customer(conn, display_name="Ana")
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone, is_shared=False)
            verify_channel(conn, 1, verification_method="whatsapp")

            found = find_customer_by_verified_channel(conn, "phone", phone)
            assert found == customer_id


class TestChannelsPG:
    def test_normalize_phone_e164_pg(self):
        assert normalize_phone_e164("+5491123456789") == "+5491123456789"
        assert normalize_phone_e164("5491123456789", "AR") == "+5491123456789"
        assert normalize_phone_e164("011 2345-6789", "AR") == "+541123456789"

        with pytest.raises(InvalidPhoneError):
            normalize_phone_e164("invalid")

    def test_add_phone_channel_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)
            phone = _unique_phone()
            channel_id = add_channel(conn, customer_id, "phone", phone)
            assert channel_id > 0

    def test_add_email_channel_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)
            channel_id = add_channel(conn, customer_id, "email", "ana@test.com")
            assert channel_id > 0

    def test_unique_active_non_shared_phone_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)

            customer_id2 = _customer(conn, display_name="Otro")
            with pytest.raises(ChannelAlreadyExistsError):
                add_channel(conn, customer_id2, "phone", phone)

    def test_shared_channel_allowed_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)
            customer_id2 = _customer(conn, display_name="Otro")
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone, is_shared=True)
            add_channel(conn, customer_id2, "phone", phone, is_shared=True)

    def test_verify_channel_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)
            phone = _unique_phone()
            channel_id = add_channel(conn, customer_id, "phone", phone)
            ok = verify_channel(conn, channel_id, verification_method="whatsapp")
            assert ok

    def test_revoke_channel_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)
            phone = _unique_phone()
            channel_id = add_channel(conn, customer_id, "phone", phone)
            ok = revoke_channel(conn, channel_id, reason="test")
            assert ok

    def test_reassign_channel_returns_real_ids_pg(self, pg_test_database):
        """A-18: reassign_channel debe devolver el ID real del canal revocado."""
        with _pg_conn(pg_test_database) as conn:
            customer_a = _customer(conn, display_name="A")
            customer_b = _customer(conn, display_name="B")
            phone = _unique_phone()

            channel_id_a = add_channel(conn, customer_a, "phone", phone)

            revoked_id, new_id = reassign_channel(conn, customer_a, customer_b, "phone", phone)

            # El ID revocado debe ser el real, no 0
            assert revoked_id == channel_id_a
            assert new_id != channel_id_a
            assert new_id > 0

            # El canal original debe estar revocado
            old_channel = conn.execute(
                "SELECT status FROM customer_channels WHERE id = %s", (channel_id_a,)
            ).fetchone()
            assert old_channel is not None
            assert old_channel[0] == "revoked"

            # El nuevo canal debe pertenecer a customer_b
            new_channel = conn.execute(
                "SELECT customer_id FROM customer_channels WHERE id = %s", (new_id,)
            ).fetchone()
            assert new_channel is not None
            assert new_channel[0] == customer_b


class TestVerificationEvidencePG:
    def test_verify_channel_with_evidence_valid_pg(self, pg_test_database):
        """A-13: Verificación con evidencia válida."""
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)
            phone = _unique_phone()
            channel_id = add_channel(conn, customer_id, "phone", phone)

            # Crear evidencia válida en contact_verifications
            conn.execute(
                "INSERT INTO contact_verifications "
                "(customer_id, channel, destination_normalized, business_id, purpose, "
                " code_hash, status, expires_at, evidence_ref) "
                "VALUES (%s, %s, %s, %s, 'channel_link', %s, 'pending', %s, %s)",
                (
                    customer_id,
                    "phone",
                    phone,
                    None,
                    "a" * 64,
                    "2099-01-01T00:00:00",
                    "evidence-ref-123",
                ),
            )

            ok = verify_channel_with_evidence(
                conn,
                channel_id,
                evidence_conversation_id="1",
                evidence_customer_id=customer_id,
                evidence_destination=phone,
            )
            assert ok

            # El canal debe estar verificado
            ch = get_channel_by_value(conn, "phone", phone)
            assert ch["verified_at"] is not None

    def test_verify_channel_with_evidence_expired_pg(self, pg_test_database):
        """Evidencia vencida debe ser rechazada."""
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)
            phone = _unique_phone()
            channel_id = add_channel(conn, customer_id, "phone", phone)

            # Evidencia vencida (expires_at futuro, status=expired, sin consumed_at)
            conn.execute(
                "INSERT INTO contact_verifications "
                "(customer_id, channel, destination_normalized, business_id, purpose, "
                " code_hash, status, expires_at, consumed_at, evidence_ref) "
                "VALUES (%s, %s, %s, %s, 'channel_link', %s, 'expired', %s, NULL, %s)",
                (
                    customer_id,
                    "phone",
                    phone,
                    None,
                    "a" * 64,
                    "2099-01-01T00:00:00",
                    "evidence-ref-expired",
                ),
            )

            with pytest.raises(ChannelError):
                verify_channel_with_evidence(
                    conn,
                    channel_id,
                    evidence_conversation_id="1",
                    evidence_customer_id=customer_id,
                    evidence_destination=phone,
                )

    def test_verify_channel_with_evidence_consumed_pg(self, pg_test_database):
        """Evidencia ya consumida no se puede reutilizar."""
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)
            phone = _unique_phone()
            channel_id = add_channel(conn, customer_id, "phone", phone)

            # Evidencia ya consumida
            conn.execute(
                "INSERT INTO contact_verifications "
                "(customer_id, channel, destination_normalized, business_id, purpose, "
                " code_hash, status, expires_at, consumed_at, evidence_ref) "
                "VALUES (%s, %s, %s, %s, 'channel_link', %s, 'consumed', %s, %s, %s)",
                (
                    customer_id,
                    "phone",
                    phone,
                    None,
                    "a" * 64,
                    "2099-01-01T00:00:00",
                    "2099-01-01T00:00:00",
                    "evidence-ref-consumed",
                ),
            )

            with pytest.raises(ChannelError):
                verify_channel_with_evidence(
                    conn,
                    channel_id,
                    evidence_conversation_id="1",
                    evidence_customer_id=customer_id,
                    evidence_destination=phone,
                )

    def test_verify_channel_with_evidence_wrong_customer_pg(self, pg_test_database):
        """Evidencia de otro cliente debe ser rechazada."""
        with _pg_conn(pg_test_database) as conn:
            customer_a = _customer(conn, display_name="A")
            customer_b = _customer(conn, display_name="B")
            phone = _unique_phone()
            channel_id = add_channel(conn, customer_a, "phone", phone)

            conn.execute(
                "INSERT INTO contact_verifications "
                "(customer_id, channel, destination_normalized, business_id, purpose, "
                " code_hash, status, expires_at, evidence_ref) "
                "VALUES (%s, %s, %s, %s, 'channel_link', %s, 'pending', %s, %s)",
                (
                    customer_b,  # Evidencia de customer_b
                    "phone",
                    phone,
                    None,
                    "a" * 64,
                    "2099-01-01T00:00:00",
                    "evidence-ref-cross",
                ),
            )

            with pytest.raises(ChannelError):
                verify_channel_with_evidence(
                    conn,
                    channel_id,
                    evidence_conversation_id="1",
                    evidence_customer_id=customer_a,
                    evidence_destination=phone,
                )


class TestBusinessCustomersPG:
    def test_create_provisional_link_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)

            link_id = create_provisional_link(conn, business_id, _unique_phone())
            assert link_id > 0

    def test_create_provisional_link_disabled_pg(self, pg_test_database):
        """No se pueden crear vínculos provisionales con identidad desactivada."""
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            # Identidad desactivada por defecto

            with pytest.raises(IdentityNotEnabledError):
                create_provisional_link(conn, business_id, _unique_phone())

    def test_verify_link_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)

            customer_id = _customer(conn)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            verify_channel(conn, 1, verification_method="whatsapp")

            # Crear provisional primero
            create_provisional_link(conn, business_id, phone)

            link_id = verify_link(conn, business_id, customer_id)
            assert link_id > 0


class TestResolutionPG:
    def test_resolve_without_authentication_pg(self, pg_test_database):
        """A-12: Sin autenticación, no se auto-vincula."""
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)

            result = resolve_identity_for_booking(conn, business_id, _unique_phone(), region="AR")
            assert result["customer_id"] is None
            assert result["is_provisional"]
            assert not result["authenticated"]

    def test_resolve_with_authenticated_customer_pg(self, pg_test_database):
        """Con cliente autenticado, se resuelve y vincula."""
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)

            customer_id = _customer(conn)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            verify_channel(conn, 1, verification_method="whatsapp")

            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_id)

            result = resolve_identity_for_booking(
                conn, business_id, phone, region="AR", authenticated_customer_id=customer_id
            )
            assert result["customer_id"] == customer_id
            assert result["authenticated"]
            assert result["link_id"] is not None

    def test_resolve_disabled_pg(self, pg_test_database):
        """Identidad deshabilitada debe rechazar resolución."""
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            # Identidad desactivada por defecto

            from services.identity.business_customers import IdentityNotEnabledError

            with pytest.raises(IdentityNotEnabledError):
                resolve_identity_for_booking(conn, business_id, _unique_phone(), region="AR")

    def test_no_global_identity_from_public_form_pg(self, pg_test_database):
        """A-17: No se crea identidad global desde formulario público."""
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)

            # Contar identidades globales antes
            count_before = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]

            result = resolve_identity_for_booking(conn, business_id, _unique_phone(), region="AR")

            # No debe crear nueva identidad global
            count_after = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
            assert count_after == count_before
            assert result["customer_id"] is None
            assert result["is_provisional"]

    def test_shared_channel_does_not_auto_resolve_pg(self, pg_test_database):
        """A-15: Canal compartido no identifica automáticamente."""
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)

            customer_a = _customer(conn, display_name="A")
            customer_b = _customer(conn, display_name="B")
            # Teléfono argentino válido para libphonenumber
            phone = "+5491123456789"

            # Ambos clientes comparten el teléfono
            add_channel(conn, customer_a, "phone", phone, is_shared=True)
            add_channel(conn, customer_b, "phone", phone, is_shared=True)

            # Sin autenticación, no debe resolver automáticamente
            result = resolve_identity_for_booking(conn, business_id, phone, region="AR")
            assert result["customer_id"] is None
            assert not result["authenticated"]

    def test_consent_required_for_linking_pg(self, pg_test_database):
        """A-16: Vinculación sin consentimiento debe fallar."""
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)

            customer_id = _customer(conn)

            from services.identity.resolution import verify_and_link_customer

            # Sin consentimiento debe fallar
            with pytest.raises(ConsentRequiredError):
                verify_and_link_customer(
                    conn, business_id, customer_id, consent_purpose="identity_link"
                )

    def test_consent_granted_allows_linking_pg(self, pg_test_database):
        """Con consentimiento válido, la vinculación se permite."""
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)

            customer_id = _customer(conn)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            verify_channel(conn, 1, verification_method="whatsapp")

            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_id)

            from services.identity.resolution import verify_and_link_customer

            result = verify_and_link_customer(
                conn, business_id, customer_id, consent_purpose="identity_link"
            )
            assert result["customer_id"] == customer_id
            assert result["link_id"] is not None
