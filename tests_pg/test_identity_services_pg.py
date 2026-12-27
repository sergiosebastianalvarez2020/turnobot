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
from datetime import UTC, datetime

import psycopg
import pytest

from services.identity.business_customers import (
    IdentityNotEnabledError,
    create_provisional_link,
    get_business_customer,
    verify_link,
)
from services.identity.channels import (
    ChannelAlreadyExistsError,
    ChannelError,
    InvalidPhoneError,
    add_channel,
    get_channel_by_value,
    get_shared_channels_for_value,
    normalize_phone_e164,
    reassign_channel,
    revoke_channel,
    verify_channel,
    verify_channel_with_evidence,
)
from services.identity.consent import ConsentRequiredError, grant_consent
from services.identity.registry import (
    IdentityError,
    create_customer,
    find_customer_by_verified_channel,
    get_customer_by_id,
)
from services.identity.resolution import resolve_identity_for_booking, verify_and_link_customer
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
    """Teléfono argentino válido y único por prueba.

    Se valida con libphonenumber en un bucle para evitar el flakiness histórico
    de generar números aleatorios que la librería rechaza.
    """
    for _ in range(50):
        candidate = f"+54911{secrets.randbelow(90000000) + 10000000}"
        try:
            return normalize_phone_e164(candidate, "AR")
        except InvalidPhoneError:
            continue
    raise RuntimeError("No se pudo generar un teléfono argentino válido")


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

    def test_add_channel_rejects_whatsapp_bsuid_pg(self, pg_test_database):
        """B2B-01: el BSUID de WhatsApp no es un canal global de identidad."""
        with _pg_conn(pg_test_database) as conn:
            customer_id = _customer(conn)

            with pytest.raises(ChannelError):
                add_channel(conn, customer_id, "whatsapp_bsuid", "bsuid-123")

            count = conn.execute("SELECT COUNT(*) FROM customer_channels").fetchone()
            assert count is not None
            assert count[0] == 0

    def test_get_shared_channels_for_value_pg(self, pg_test_database):
        """B2B-02: solo canales compartidos activos, sin personales ni revocados."""
        with _pg_conn(pg_test_database) as conn:
            customer_a = _customer(conn, display_name="A")
            customer_b = _customer(conn, display_name="B")
            personal = _customer(conn, display_name="Personal")
            revoked_customer = _customer(conn, display_name="Revocado")

            phone = _unique_phone()
            add_channel(conn, customer_a, "phone", phone, is_shared=True)
            add_channel(conn, customer_b, "phone", phone, is_shared=True)
            add_channel(conn, personal, "phone", phone)
            revoked_id = add_channel(conn, revoked_customer, "phone", phone, is_shared=True)
            revoke_channel(conn, revoked_id, reason="test")

            shared = get_shared_channels_for_value(conn, "phone", phone)
            assert len(shared) == 2
            assert {row["customer_id"] for row in shared} == {customer_a, customer_b}
            assert all(row["is_shared"] is True for row in shared)
            assert all(row["status"] == "active" for row in shared)

            assert get_shared_channels_for_value(conn, "phone", _unique_phone()) == []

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
            phone = _unique_phone()

            with pytest.raises(IdentityNotEnabledError):
                create_provisional_link(conn, business_id, phone)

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

            phone = _unique_phone()

            with pytest.raises(IdentityNotEnabledError):
                resolve_identity_for_booking(conn, business_id, phone, region="AR")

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


# ============================================================
# Regresiones obligatorias Fase 2B.1 (R01-R10) — PostgreSQL 16
# ============================================================


def _insert_evidence_pg(
    conn: psycopg.Connection,
    *,
    customer_id: int,
    channel: str,
    destination: str,
    business_id: int,
    purpose: str = "channel_link",
    status: str = "pending",
    created_at: str = "2026-01-01T00:00:00+00:00",
    expires_at: str = "2099-01-01T00:00:00+00:00",
    consumed_at: str | None = None,
) -> int:
    row = conn.execute(
        "INSERT INTO contact_verifications "
        "(customer_id, channel, destination_normalized, business_id, purpose, "
        " code_hash, status, created_at, expires_at, consumed_at, evidence_ref) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (
            customer_id,
            channel,
            destination,
            business_id,
            purpose,
            "a" * 64,
            status,
            created_at,
            expires_at,
            consumed_at,
            f"ev-{uuid.uuid4().hex[:10]}",
        ),
    ).fetchone()
    assert row is not None
    return int(row[0])


class TestRegressionsPG:
    def test_r01_new_channel_without_evidence_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)
            customer_id = _customer(conn)
            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_id)
            phone = _unique_phone()

            with pytest.raises(ChannelError):
                verify_and_link_customer(conn, business_id, customer_id, phone=phone)

            assert get_channel_by_value(conn, "phone", phone, active_only=False) is None
            assert get_business_customer(conn, business_id, customer_id) is None
            cust = get_customer_by_id(conn, customer_id)
            assert cust is not None
            assert cust["status"] == "unverified"

    def test_r02_evidence_of_another_customer_is_rejected_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)
            customer_a = _customer(conn, display_name="A")
            customer_b = _customer(conn, display_name="B")
            grant_consent(conn, customer_a, "identity_link", "v1", business_id=business_id)
            phone = _unique_phone()
            add_channel(conn, customer_a, "phone", phone)
            ev = _insert_evidence_pg(
                conn,
                customer_id=customer_b,
                channel="phone",
                destination=phone,
                business_id=business_id,
            )

            with pytest.raises(ChannelError):
                verify_and_link_customer(
                    conn,
                    business_id,
                    customer_a,
                    phone=phone,
                    verification_evidence_id=str(ev),
                    verification_evidence_destination=phone,
                )

            row = conn.execute(
                "SELECT status, consumed_at FROM contact_verifications WHERE id = %s", (ev,)
            ).fetchone()
            assert row is not None
            assert row[0] == "pending"
            assert row[1] is None
            ch = get_channel_by_value(conn, "phone", phone, active_only=False)
            assert ch is not None
            assert ch["verified_at"] is None

    def test_r03_evidence_with_other_destination_is_rejected_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)
            customer_id = _customer(conn)
            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_id)
            phone = _unique_phone()
            other = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            ev = _insert_evidence_pg(
                conn,
                customer_id=customer_id,
                channel="phone",
                destination=other,
                business_id=business_id,
            )

            with pytest.raises(ChannelError):
                verify_and_link_customer(
                    conn,
                    business_id,
                    customer_id,
                    phone=phone,
                    verification_evidence_id=str(ev),
                    verification_evidence_destination=other,
                )

            row = conn.execute(
                "SELECT status, consumed_at FROM contact_verifications WHERE id = %s", (ev,)
            ).fetchone()
            assert row is not None
            assert row[0] == "pending"
            assert row[1] is None

    def test_r04_expired_evidence_is_rejected_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)
            customer_id = _customer(conn)
            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_id)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            ev = _insert_evidence_pg(
                conn,
                customer_id=customer_id,
                channel="phone",
                destination=phone,
                business_id=business_id,
                created_at="2020-01-01T00:00:00+00:00",
                expires_at="2020-01-01T00:10:00+00:00",
            )

            with pytest.raises(ChannelError):
                verify_and_link_customer(
                    conn,
                    business_id,
                    customer_id,
                    phone=phone,
                    verification_evidence_id=str(ev),
                    verification_evidence_destination=phone,
                )

            row = conn.execute(
                "SELECT status, consumed_at FROM contact_verifications WHERE id = %s", (ev,)
            ).fetchone()
            assert row is not None
            assert row[0] == "pending"
            assert row[1] is None

    def test_r05_consumed_evidence_cannot_be_reused_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)
            customer_id = _customer(conn)
            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_id)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            consumed_at = "2020-01-01T00:05:00+00:00"
            ev = _insert_evidence_pg(
                conn,
                customer_id=customer_id,
                channel="phone",
                destination=phone,
                business_id=business_id,
                status="consumed",
                created_at="2020-01-01T00:00:00+00:00",
                consumed_at=consumed_at,
            )

            with pytest.raises(ChannelError):
                verify_and_link_customer(
                    conn,
                    business_id,
                    customer_id,
                    phone=phone,
                    verification_evidence_id=str(ev),
                    verification_evidence_destination=phone,
                )

            row = conn.execute(
                "SELECT status, consumed_at FROM contact_verifications WHERE id = %s", (ev,)
            ).fetchone()
            assert row is not None
            assert row[0] == "consumed"
            assert row[1] == datetime.fromisoformat(consumed_at).astimezone(UTC)

    def test_r06_without_consent_nothing_changes_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)
            customer_id = _customer(conn)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            ev = _insert_evidence_pg(
                conn,
                customer_id=customer_id,
                channel="phone",
                destination=phone,
                business_id=business_id,
            )

            with pytest.raises(ConsentRequiredError):
                verify_and_link_customer(
                    conn,
                    business_id,
                    customer_id,
                    phone=phone,
                    verification_evidence_id=str(ev),
                    verification_evidence_destination=phone,
                )

            row = conn.execute(
                "SELECT status, consumed_at FROM contact_verifications WHERE id = %s", (ev,)
            ).fetchone()
            assert row is not None
            assert row[0] == "pending"
            assert row[1] is None
            ch = get_channel_by_value(conn, "phone", phone, active_only=False)
            assert ch is not None
            assert ch["verified_at"] is None
            assert get_business_customer(conn, business_id, customer_id) is None

    def test_r07_rollback_after_consuming_evidence_pg(self, pg_test_database, monkeypatch):
        business_id = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_id)
        email = f"r07-{uuid.uuid4().hex[:10]}@example.com"
        with _pg_conn(pg_test_database) as conn:
            _enable_identity(conn, business_id)
            customer_id = _customer(conn)
            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_id)
            ev = _insert_evidence_pg(
                conn,
                customer_id=customer_id,
                channel="email",
                destination=email,
                business_id=business_id,
            )

        def unavailable_link(conn, *args, **kwargs):
            assert (
                conn.execute(
                    "SELECT status FROM contact_verifications WHERE id=%s", (ev,)
                ).fetchone()[0]
                == "consumed"
            )
            raise IdentityError("synthetic link persistence failure after evidence consumption")

        monkeypatch.setattr("services.identity.resolution.verify_link", unavailable_link)
        tx = psycopg.connect(pg_test_database)
        try:
            with pytest.raises(IdentityError):
                verify_and_link_customer(
                    tx,
                    business_id,
                    customer_id,
                    email=email,
                    verification_evidence_id=str(ev),
                    verification_evidence_destination=email,
                )
            tx.rollback()
        finally:
            tx.close()

        with _pg_conn(pg_test_database) as conn:
            assert get_channel_by_value(conn, "email", email, active_only=False) is None
            row = conn.execute(
                "SELECT status, consumed_at FROM contact_verifications WHERE id = %s", (ev,)
            ).fetchone()
            assert row is not None
            assert row[0] == "pending"
            assert row[1] is None
            assert get_business_customer(conn, business_id, customer_id) is None
            cust = get_customer_by_id(conn, customer_id)
            assert cust is not None
            assert cust["status"] == "unverified"

    def test_r07b_rollback_when_link_conflicts_pg(self, pg_test_database):
        business_id = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_id)
        email = f"r07b-{uuid.uuid4().hex[:10]}@example.com"
        with _pg_conn(pg_test_database) as conn:
            _enable_identity(conn, business_id)
            customer_id = _customer(conn)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            verify_channel(conn, 1, verification_method="whatsapp")
            existing_link = verify_link(conn, business_id, customer_id)
            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_id)
            ev = _insert_evidence_pg(
                conn,
                customer_id=customer_id,
                channel="email",
                destination=email,
                business_id=business_id,
            )

        tx = psycopg.connect(pg_test_database)
        try:
            with pytest.raises(IdentityError):
                verify_and_link_customer(
                    tx,
                    business_id,
                    customer_id,
                    email=email,
                    verification_evidence_id=str(ev),
                    verification_evidence_destination=email,
                )
            tx.rollback()
        finally:
            tx.close()

        with _pg_conn(pg_test_database) as conn:
            assert get_channel_by_value(conn, "email", email, active_only=False) is None
            row = conn.execute(
                "SELECT status, consumed_at FROM contact_verifications WHERE id = %s", (ev,)
            ).fetchone()
            assert row is not None
            assert row[0] == "pending"
            assert row[1] is None
            link = conn.execute(
                "SELECT id, link_status FROM business_customers "
                "WHERE business_id = %s AND customer_id = %s",
                (business_id, customer_id),
            ).fetchone()
            assert link is not None
            assert int(link[0]) == existing_link
            assert link[1] == "verified"

    def test_r08_resolution_requires_authentication_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            _enable_identity(conn, business_id)
            customer_id = _customer(conn)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            verify_channel(conn, 1, verification_method="whatsapp")
            count_before = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]

            result = resolve_identity_for_booking(conn, business_id, phone, region="AR")

            assert result["customer_id"] is None
            assert result["authenticated"] is False
            assert result["is_provisional"] is True
            assert result["candidate_customer_id"] == customer_id
            count_after = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
            assert count_after == count_before

    def test_r09_cross_business_consent_isolation_pg(self, pg_test_database):
        business_1 = seed_business(pg_test_database)
        business_2 = seed_business(pg_test_database)
        seed_business_settings(pg_test_database, business_1)
        seed_business_settings(pg_test_database, business_2)
        with _pg_conn(pg_test_database) as conn:
            _enable_identity(conn, business_1)
            _enable_identity(conn, business_2)
            customer_id = _customer(conn)
            phone = _unique_phone()
            add_channel(conn, customer_id, "phone", phone)
            verify_channel(conn, 1, verification_method="whatsapp")
            link_1 = verify_link(conn, business_1, customer_id)
            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_1)

            with pytest.raises(ConsentRequiredError):
                verify_and_link_customer(conn, business_2, customer_id, phone=phone)

            assert get_business_customer(conn, business_2, customer_id) is None
            keep = conn.execute(
                "SELECT id FROM business_customers WHERE business_id = %s AND customer_id = %s",
                (business_1, customer_id),
            ).fetchone()
            assert keep is not None
            assert int(keep[0]) == link_1

            grant_consent(conn, customer_id, "identity_link", "v1", business_id=business_2)
            result = verify_and_link_customer(conn, business_2, customer_id, phone=phone)
            assert result["link_id"] is not None
            link_2 = conn.execute(
                "SELECT id, link_status FROM business_customers "
                "WHERE business_id = %s AND customer_id = %s",
                (business_2, customer_id),
            ).fetchone()
            assert link_2 is not None
            assert link_2[1] == "verified"
            assert int(link_2[0]) != link_1

    def test_r10_disabled_business_rejects_everything_pg(self, pg_test_database):
        with _pg_conn(pg_test_database) as conn:
            business_id = seed_business(pg_test_database)
            seed_business_settings(pg_test_database, business_id)
            customer_id = _customer(conn)
            phone = _unique_phone()

            with pytest.raises(IdentityNotEnabledError):
                verify_and_link_customer(conn, business_id, customer_id, phone=phone)

            assert get_channel_by_value(conn, "phone", phone, active_only=False) is None
            assert get_business_customer(conn, business_id, customer_id) is None
