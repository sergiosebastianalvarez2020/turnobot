"""Tests de cobertura para services.identity (SQLite).

Cubre escenarios no probados en test_identity_services.py para elevar la
cobertura de negocio por módulo. Todos los tests usan SQLite en memoria.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS = ROOT / "migrations"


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


def _new_business(conn: sqlite3.Connection, name: str = "B", slug: str = "b") -> int:
    cur = conn.execute("INSERT INTO businesses (name, slug) VALUES (?, ?)", (name, slug))
    assert cur.lastrowid is not None
    business_id = cur.lastrowid
    conn.execute("INSERT INTO business_settings (business_id) VALUES (?)", (business_id,))
    return business_id


def _new_customer(conn: sqlite3.Connection, display_name: str = "") -> int:
    from services.identity.registry import create_customer

    return create_customer(conn, display_name=display_name)


def _enable_identity(conn: sqlite3.Connection, business_id: int) -> None:
    conn.execute(
        "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
        (business_id,),
    )


def _add_phone_channel(
    conn: sqlite3.Connection, customer_id: int, phone: str = "+5491123456789"
) -> int:
    from services.identity.channels import add_channel, normalize_phone_e164

    norm = normalize_phone_e164(phone)
    return add_channel(conn, customer_id, "phone", norm)


def _verify_channel(conn: sqlite3.Connection, channel_id: int) -> None:
    from services.identity.channels import verify_channel

    verify_channel(conn, channel_id, verification_method="whatsapp")


def test_booking_rejects_unproven_authenticated_customer_id(db):
    from services.identity.authorization import AuthorizationError, booking_customer

    business_id = _new_business(db, "Identity proof", "identity-proof")
    _enable_identity(db, business_id)
    with pytest.raises(AuthorizationError, match="identity_mismatch"):
        booking_customer(
            db,
            business_id,
            "+5491123456789",
            otp_customer_id=None,
            authenticated_customer_id=999999,
        )


@pytest.fixture
def db() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    _apply(conn, 1, 34)
    try:
        yield conn
    finally:
        conn.close()


# ============================================================
# Registry — get_customer_by_public_id, get_customer_channels,
# get_verified_channels, has_verified_channel, update/set returning False
# ============================================================


class TestRegistryCoverage:
    def test_get_customer_by_public_id_not_found(self, db):
        from services.identity.registry import get_customer_by_public_id

        assert get_customer_by_public_id(db, "no-existe") is None

    def test_get_customer_channels_empty(self, db):
        from services.identity.registry import get_customer_channels

        customer_id = _new_customer(db)
        assert get_customer_channels(db, customer_id) == []

    def test_get_verified_channels_empty(self, db):
        from services.identity.registry import get_verified_channels

        customer_id = _new_customer(db)
        assert get_verified_channels(db, customer_id) == []

    def test_has_verified_channel_false(self, db):
        from services.identity.registry import has_verified_channel

        customer_id = _new_customer(db)
        assert not has_verified_channel(db, customer_id, "phone")

    def test_update_customer_display_name_false(self, db):
        from services.identity.registry import update_customer_display_name

        assert not update_customer_display_name(db, 999999, "No existe")

    def test_set_customer_status_false(self, db):
        from services.identity.registry import set_customer_status

        assert not set_customer_status(db, 999999, "verified")

    def test_generate_public_id_unique(self, db):
        from services.identity.registry import generate_public_id

        a = generate_public_id()
        b = generate_public_id()
        assert a != b
        assert len(a) > 0


# ============================================================
# Channels — normalize_email, invalid channel, merged customer,
# verify_channel invalid method / already verified,
# verify_channel_with_evidence error paths, revoke already revoked,
# reassign_channel, get_channel_by_value active_only=False,
# list_customer_channels
# ============================================================


class TestChannelsCoverage:
    def test_normalize_email(self):
        from services.identity.channels import normalize_email

        assert normalize_email("  Ana@Example.COM ") == "ana@example.com"

    def test_normalize_email_empty_raises(self):
        from services.identity.channels import ChannelError, normalize_email

        with pytest.raises(ChannelError):
            normalize_email("")

    def test_add_channel_invalid_channel(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import ChannelError, add_channel

        with pytest.raises(ChannelError):
            add_channel(db, customer_id, "whatsapp_bsuid", "bsuid-1")

    def test_add_channel_merged_customer(self, db):
        from database.customer_identity import merge_customer
        from services.identity.channels import add_channel, normalize_phone_e164

        c1 = _new_customer(db, "c1")
        c2 = _new_customer(db, "c2")
        merge_customer(db, c1, c2)
        phone = normalize_phone_e164("+5491123456789")
        with pytest.raises(Exception):
            add_channel(db, c1, "phone", phone)

    def test_verify_channel_invalid_method(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import (
            ChannelError,
            add_channel,
            normalize_phone_e164,
            verify_channel,
        )

        phone = normalize_phone_e164("+5491123456789")
        channel_id = add_channel(db, customer_id, "phone", phone)
        with pytest.raises(ChannelError):
            verify_channel(db, channel_id, verification_method="invalid")

    def test_verify_channel_already_verified(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel

        phone = normalize_phone_e164("+5491123456789")
        channel_id = add_channel(db, customer_id, "phone", phone)
        verify_channel(db, channel_id, verification_method="whatsapp")
        assert verify_channel(db, channel_id, verification_method="sms") is True

    def test_verify_channel_not_found(self, db):
        from services.identity.channels import verify_channel

        assert verify_channel(db, 999999, verification_method="whatsapp") is False

    def test_revoke_channel_already_revoked(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, normalize_phone_e164, revoke_channel

        phone = normalize_phone_e164("+5491123456789")
        channel_id = add_channel(db, customer_id, "phone", phone)
        revoke_channel(db, channel_id, reason="first")
        assert not revoke_channel(db, channel_id, reason="second")

    def test_reassign_channel(self, db):
        from services.identity.channels import (
            add_channel,
            normalize_phone_e164,
            reassign_channel,
            revoke_channel,
        )

        c1 = _new_customer(db)
        c2 = _new_customer(db)
        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, c1, "phone", phone)
        revoked_id, new_id = reassign_channel(db, c1, c2, "phone", phone)
        assert revoked_id > 0
        assert new_id > 0
        # El canal de origen quedó revocado
        assert revoke_channel(db, revoked_id, reason="x") is False  # ya revocado

    def test_get_channel_by_value_active_only_false(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import (
            add_channel,
            get_channel_by_value,
            normalize_phone_e164,
            revoke_channel,
        )

        phone = normalize_phone_e164("+5491123456789")
        channel_id = add_channel(db, customer_id, "phone", phone)
        revoke_channel(db, channel_id, reason="x")
        # active_only=True (por defecto) no encuentra revocado
        assert get_channel_by_value(db, "phone", phone) is None
        # active_only=False lo encuentra
        ch = get_channel_by_value(db, "phone", phone, active_only=False)
        assert ch is not None

    def test_list_customer_channels(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import (
            add_channel,
            list_customer_channels,
            normalize_phone_e164,
        )

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)
        channels = list_customer_channels(db, customer_id)
        assert len(channels) == 1


# ============================================================
# Consent — validate_purpose invalid, grant_consent with business_id,
# grant_consent superseded, revoke_consent_by_purpose,
# list_customer_consents include_revoked, get_consent_history,
# get_business_consents_for_customer, require_consent with business_id
# ============================================================


class TestConsentCoverage:
    def test_validate_purpose_invalid(self, db):
        from services.identity.consent import ConsentError, validate_purpose

        with pytest.raises(ConsentError):
            validate_purpose("propósito_inexistente")

    def test_grant_consent_with_business_id(self, db):
        business_id = _new_business(db)
        customer_id = _new_customer(db)
        from services.identity.consent import grant_consent, has_consent

        consent_id = grant_consent(db, customer_id, "booking", "v1", business_id=business_id)
        assert consent_id > 0
        assert has_consent(db, customer_id, "booking", business_id)

    def test_grant_consent_superseded(self, db):
        customer_id = _new_customer(db)
        from services.identity.consent import get_active_consent, grant_consent

        consent_id_1 = grant_consent(db, customer_id, "booking", "v1")
        assert get_active_consent(db, customer_id, "booking")["id"] == consent_id_1
        consent_id_2 = grant_consent(db, customer_id, "booking", "v2")
        assert consent_id_2 != consent_id_1
        # El primero debe estar revocado
        assert get_active_consent(db, customer_id, "booking")["id"] == consent_id_2

    def test_revoke_consent_by_purpose(self, db):
        customer_id = _new_customer(db)
        from services.identity.consent import grant_consent, has_consent, revoke_consent_by_purpose

        grant_consent(db, customer_id, "booking", "v1")
        grant_consent(db, customer_id, "marketing", "v1")
        assert has_consent(db, customer_id, "booking")
        assert has_consent(db, customer_id, "marketing")
        count = revoke_consent_by_purpose(db, customer_id, "booking")
        assert count == 1
        assert not has_consent(db, customer_id, "booking")
        assert has_consent(db, customer_id, "marketing")

    def test_list_customer_consents_include_revoked(self, db):
        customer_id = _new_customer(db)
        from services.identity.consent import grant_consent, list_customer_consents, revoke_consent

        consent_id = grant_consent(db, customer_id, "booking", "v1")
        revoke_consent(db, consent_id)
        all_consents = list_customer_consents(db, customer_id, include_revoked=True)
        assert len(all_consents) == 1
        assert all_consents[0]["revoked_at"] is not None

    def test_get_consent_history(self, db):
        customer_id = _new_customer(db)
        from services.identity.consent import get_consent_history, grant_consent

        grant_consent(db, customer_id, "booking", "v1")
        history = get_consent_history(db, customer_id, "booking")
        assert len(history) == 1

    def test_get_business_consents_for_customer(self, db):
        business_id = _new_business(db)
        customer_id = _new_customer(db)
        from services.identity.consent import get_business_consents_for_customer, grant_consent

        grant_consent(db, customer_id, "booking", "v1", business_id=business_id)
        consents = get_business_consents_for_customer(db, business_id, customer_id)
        assert len(consents) == 1

    def test_require_consent_with_business_id(self, db):
        business_id = _new_business(db)
        customer_id = _new_customer(db)
        from services.identity.consent import ConsentRequiredError, require_consent

        with pytest.raises(ConsentRequiredError):
            require_consent(db, customer_id, "booking", business_id)


# ============================================================
# BusinessCustomers — verify_link merged/no-phone/new-verified/existing,
# update_business_customer_display_name, update_last_seen,
# increment_booking_count, increment_no_show_count, block/unblock/unlink,
# security_level_override, get_customer_businesses, error paths
# ============================================================


class TestBusinessCustomersCoverage:
    def _setup_business_and_customer(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        return business_id, customer_id

    def _setup_verified_link(self, db):
        """Crea un vínculo verificado y retorna (business_id, customer_id)."""
        business_id, customer_id = self._setup_business_and_customer(db)
        from services.identity.business_customers import verify_link
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)
        verify_channel(db, 1, verification_method="whatsapp")
        verify_link(db, business_id, customer_id)
        return business_id, customer_id

    def test_verify_link_merged_customer(self, db):
        business_id, customer_id = self._setup_business_and_customer(db)
        from database.customer_identity import merge_customer
        from services.identity.business_customers import IdentityError, verify_link
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel

        customer_id_2 = _new_customer(db)
        merge_customer(db, customer_id, customer_id_2)
        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id_2, "phone", phone)
        verify_channel(db, 1, verification_method="whatsapp")
        with pytest.raises(IdentityError):
            verify_link(db, business_id, customer_id)

    def test_verify_link_no_phone_channel(self, db):
        business_id, customer_id = self._setup_business_and_customer(db)
        from services.identity.business_customers import BusinessCustomerError, verify_link

        with pytest.raises(BusinessCustomerError):
            verify_link(db, business_id, customer_id)

    def test_verify_link_creates_new_verified_without_provisional(self, db):
        business_id, customer_id = self._setup_business_and_customer(db)
        from services.identity.business_customers import verify_link
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)
        verify_channel(db, 1, verification_method="whatsapp")
        link_id = verify_link(db, business_id, customer_id)
        assert link_id > 0

    def test_verify_link_existing_verified_raises(self, db):
        business_id, customer_id = self._setup_business_and_customer(db)
        from services.identity.business_customers import LinkAlreadyExistsError, verify_link
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)
        verify_channel(db, 1, verification_method="whatsapp")
        verify_link(db, business_id, customer_id)
        with pytest.raises(LinkAlreadyExistsError):
            verify_link(db, business_id, customer_id)

    def test_update_business_customer_display_name(self, db):
        business_id, customer_id = self._setup_verified_link(db)
        from services.identity.business_customers import update_business_customer_display_name

        assert update_business_customer_display_name(db, business_id, customer_id, "Nombre Nuevo")
        assert not update_business_customer_display_name(db, business_id, 999999, "X")

    def test_update_last_seen(self, db):
        business_id, customer_id = self._setup_verified_link(db)
        from services.identity.business_customers import update_last_seen

        assert update_last_seen(db, business_id, customer_id)
        assert not update_last_seen(db, business_id, 999999)

    def test_increment_booking_count(self, db):
        business_id, customer_id = self._setup_verified_link(db)
        from services.identity.business_customers import increment_booking_count

        assert increment_booking_count(db, business_id, customer_id)
        assert not increment_booking_count(db, business_id, 999999)

    def test_increment_no_show_count(self, db):
        business_id, customer_id = self._setup_verified_link(db)
        from services.identity.business_customers import increment_no_show_count

        assert increment_no_show_count(db, business_id, customer_id)
        assert not increment_no_show_count(db, business_id, 999999)

    def test_unlink_customer(self, db):
        business_id, customer_id = self._setup_verified_link(db)
        from services.identity.business_customers import unlink_customer

        assert unlink_customer(db, business_id, customer_id)
        assert not unlink_customer(db, business_id, customer_id)

    def test_security_level_override(self, db):
        business_id, customer_id = self._setup_verified_link(db)
        from services.identity.business_customers import (
            BusinessCustomerError,
            get_security_level_override,
            set_security_level_override,
        )

        assert get_security_level_override(db, business_id, customer_id) is None
        assert set_security_level_override(db, business_id, customer_id, 1)
        assert get_security_level_override(db, business_id, customer_id) == 1
        with pytest.raises(BusinessCustomerError):
            set_security_level_override(db, business_id, customer_id, 99)

    def test_get_customer_businesses(self, db):
        business_id, customer_id = self._setup_verified_link(db)
        from services.identity.business_customers import get_customer_businesses

        businesses = get_customer_businesses(db, customer_id)
        assert len(businesses) == 1

    def test_create_provisional_link_duplicate(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        from services.identity.business_customers import (
            LinkAlreadyExistsError,
            create_provisional_link,
        )

        create_provisional_link(db, business_id, "+5491123456789")
        with pytest.raises(LinkAlreadyExistsError):
            create_provisional_link(db, business_id, "+5491123456789")


# ============================================================
# Resolution — verify_and_link_customer phone/email/conflict/error paths,
# resolve_identity_for_booking blocked link, authenticated no link + consent,
# get_customer_resolution_context with existing identity,
# detect_duplicate_candidates with email
# ============================================================


class TestResolutionCoverage:
    def _setup_verified_customer(self, db, phone="+5491123456789"):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel
        from services.identity.consent import grant_consent

        norm = normalize_phone_e164(phone)
        add_channel(db, customer_id, "phone", norm)
        verify_channel(db, 1, verification_method="whatsapp")
        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)
        return business_id, customer_id

    def test_verify_and_link_customer_with_evidence(self, db):
        business_id, customer_id = self._setup_verified_customer(db)
        from services.identity.channels import add_channel
        from services.identity.resolution import verify_and_link_customer

        new_phone = "+5491123456790"
        add_channel(db, customer_id, "phone", new_phone)
        # Insert evidence
        db.execute(
            "INSERT INTO contact_verifications "
            "(customer_id, channel, destination_normalized, business_id, purpose, "
            "code_hash, status, created_at, expires_at, consumed_at, evidence_ref) "
            "VALUES (?, 'phone', ?, ?, 'channel_link', ?, 'pending', '2026-01-01 00:00:00', "
            "'2099-01-01T00:00:00', NULL, 'ev-1')",
            (customer_id, new_phone, business_id, "a" * 64),
        )
        result = verify_and_link_customer(
            db,
            business_id,
            customer_id,
            phone=new_phone,
            verification_evidence_id="ev-1",
            verification_evidence_destination=new_phone,
        )
        assert result["customer_id"] == customer_id

    def test_verify_and_link_customer_email(self, db):
        business_id, customer_id = self._setup_verified_customer(db)
        from services.identity.channels import add_channel, normalize_email, verify_channel
        from services.identity.resolution import verify_and_link_customer

        email = "ana@example.com"
        norm_email = normalize_email(email)
        ch = add_channel(db, customer_id, "email", norm_email)
        verify_channel(db, ch, verification_method="email")
        result = verify_and_link_customer(db, business_id, customer_id, email=email)
        assert result["customer_id"] == customer_id

    def test_verify_and_link_customer_channel_conflict(self, db):
        business_id, customer_id = self._setup_verified_customer(db)
        customer_id_2 = _new_customer(db)
        from services.identity.channels import ChannelError
        from services.identity.consent import grant_consent
        from services.identity.resolution import verify_and_link_customer

        # customer_id ya tiene el teléfono +5491123456789 verificado (del setup).
        # customer_id_2 intenta vincular el mismo teléfono -> conflicto.
        # customer_id_2 necesita consentimiento para llegar a la validación de canal.
        grant_consent(db, customer_id_2, "identity_link", "v1", business_id=business_id)
        phone = "+5491123456789"
        with pytest.raises(ChannelError):
            verify_and_link_customer(db, business_id, customer_id_2, phone=phone)

    def test_resolve_identity_blocked_link(self, db):
        business_id, customer_id = self._setup_verified_customer(db)
        from services.identity.business_customers import block_link, verify_link
        from services.identity.resolution import (
            IdentityNotLinkableError,
            resolve_identity_for_booking,
        )

        phone = "+5491123456789"
        verify_link(db, business_id, customer_id)
        block_link(db, business_id, customer_id)
        with pytest.raises(IdentityNotLinkableError):
            resolve_identity_for_booking(
                db, business_id, phone, region="AR", authenticated_customer_id=customer_id
            )

    def test_resolve_identity_authenticated_no_link(self, db):
        business_id, customer_id = self._setup_verified_customer(db)
        from services.identity.business_customers import unlink_customer
        from services.identity.resolution import resolve_identity_for_booking

        # Quitar el vínculo para probar la ruta de creación
        unlink_customer(db, business_id, customer_id)
        from services.identity.consent import grant_consent

        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)
        phone = "+5491123456789"
        result = resolve_identity_for_booking(
            db, business_id, phone, region="AR", authenticated_customer_id=customer_id
        )
        assert result["authenticated"]
        assert result["link_id"] is not None

    def test_get_customer_resolution_context_with_identity(self, db):
        business_id, customer_id = self._setup_verified_customer(db)
        from services.identity.resolution import get_customer_resolution_context

        phone = "+5491123456789"
        ctx = get_customer_resolution_context(db, business_id, phone, region="AR")
        assert ctx["has_global_identity"]
        assert ctx["identity_enabled"]

    def test_detect_duplicate_candidates_with_email(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel
        from services.identity.resolution import detect_duplicate_candidates

        add_channel(db, customer_id, "email", "ana@example.com")
        candidates = detect_duplicate_candidates(
            db, "+5491123456789", email="ana@example.com", region="AR"
        )
        assert len(candidates) >= 1
        assert any(c["customer_id"] == customer_id for c in candidates)
