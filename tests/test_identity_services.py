"""Tests para services.identity (SQLite)."""

from __future__ import annotations

import sqlite3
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


def _new_business(conn: sqlite3.Connection, name: str = "B2", slug: str = "b2") -> int:
    cur = conn.execute("INSERT INTO businesses (name, slug) VALUES (?, ?)", (name, slug))
    assert cur.lastrowid is not None
    business_id = cur.lastrowid
    conn.execute("INSERT INTO business_settings (business_id) VALUES (?)", (business_id,))
    return business_id


def _new_customer(conn: sqlite3.Connection, display_name: str = "") -> int:
    from services.identity.registry import create_customer

    return create_customer(conn, display_name=display_name)


@pytest.fixture()
def db() -> sqlite3.Connection:
    conn = _connect()
    _apply(conn, 1, 34)  # Aplicar todas las migraciones hasta 034
    try:
        yield conn
    finally:
        conn.close()


class TestRegistry:
    def test_create_customer(self, db):
        customer_id = _new_customer(db, "Ana")
        assert customer_id > 0

        from services.identity.registry import get_customer_by_id

        customer = get_customer_by_id(db, customer_id)
        assert customer is not None
        assert customer["display_name"] == "Ana"
        assert customer["status"] == "unverified"
        assert customer["public_id"] != ""

    def test_get_customer_by_public_id(self, db):
        customer_id = _new_customer(db)
        from services.identity.registry import get_customer_by_id, get_customer_by_public_id

        customer = get_customer_by_id(db, customer_id)
        public_id = customer["public_id"]

        found = get_customer_by_public_id(db, public_id)
        assert found is not None
        assert found["id"] == customer_id

    def test_update_display_name(self, db):
        customer_id = _new_customer(db)
        from services.identity.registry import update_customer_display_name

        ok = update_customer_display_name(db, customer_id, "Nuevo Nombre")
        assert ok

        from services.identity.registry import get_customer_by_id

        customer = get_customer_by_id(db, customer_id)
        assert customer["display_name"] == "Nuevo Nombre"

    def test_set_customer_status(self, db):
        customer_id = _new_customer(db)
        from services.identity.registry import set_customer_status

        ok = set_customer_status(db, customer_id, "verified")
        assert ok

        from services.identity.registry import get_customer_by_id

        customer = get_customer_by_id(db, customer_id)
        assert customer["status"] == "verified"

    def test_customer_not_found_for_merged(self, db):
        from database.customer_identity import merge_customer
        from services.identity.registry import create_customer, set_customer_status

        c1 = create_customer(db)
        c2 = create_customer(db)
        # Para marcar como merged, primero hay que hacer merge_customer
        merge_customer(db, c1, c2)
        # Ahora intentar actualizar un merged debería fallar
        from services.identity.registry import update_customer_display_name

        ok = update_customer_display_name(db, c1, "No debería")
        assert not ok

        # Intentar cambiar status de merged a verified también debería fallar
        with pytest.raises(sqlite3.IntegrityError):
            set_customer_status(db, c1, "verified")


class TestChannels:
    def test_normalize_phone_e164(self):
        from services.identity.channels import InvalidPhoneError, normalize_phone_e164

        assert normalize_phone_e164("+5491123456789") == "+5491123456789"
        assert normalize_phone_e164("5491123456789", "AR") == "+5491123456789"
        assert normalize_phone_e164("011 2345-6789", "AR") == "+541123456789"

        with pytest.raises(InvalidPhoneError):
            normalize_phone_e164("invalid")

    def test_add_phone_channel(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, normalize_phone_e164

        phone = normalize_phone_e164("+5491123456789")
        channel_id = add_channel(db, customer_id, "phone", phone)
        assert channel_id > 0

    def test_add_email_channel(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, normalize_email

        email = normalize_email("ANA@EXAMPLE.COM")
        channel_id = add_channel(db, customer_id, "email", email)
        assert channel_id > 0

    def test_unique_active_non_shared_phone(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import (
            ChannelAlreadyExistsError,
            add_channel,
            normalize_phone_e164,
        )

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)

        customer_id2 = _new_customer(db)
        with pytest.raises(ChannelAlreadyExistsError):
            add_channel(db, customer_id2, "phone", phone)

    def test_shared_channel_allowed(self, db):
        customer_id = _new_customer(db)
        customer_id2 = _new_customer(db)
        from services.identity.channels import add_channel, normalize_phone_e164

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone, is_shared=True)
        add_channel(db, customer_id2, "phone", phone, is_shared=True)

    def test_verify_channel(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel

        phone = normalize_phone_e164("+5491123456789")
        channel_id = add_channel(db, customer_id, "phone", phone)
        ok = verify_channel(db, channel_id, verification_method="whatsapp")
        assert ok

    def test_revoke_channel(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, normalize_phone_e164, revoke_channel

        phone = normalize_phone_e164("+5491123456789")
        channel_id = add_channel(db, customer_id, "phone", phone)
        ok = revoke_channel(db, channel_id, reason="test")
        assert ok


class TestBusinessCustomers:
    def test_create_provisional_link(self, db):
        business_id = _new_business(db)
        # Activar identidad para el comercio
        db.execute(
            "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
            (business_id,),
        )
        from services.identity.business_customers import create_provisional_link

        link_id = create_provisional_link(db, business_id, "+5491123456789")
        assert link_id > 0

    def test_create_provisional_link_disabled(self, db):
        """No se pueden crear vínculos provisionales si la identidad está deshabilitada."""
        business_id = _new_business(db)
        # Identidad desactivada por defecto
        from services.identity.business_customers import (
            IdentityNotEnabledError,
            create_provisional_link,
        )

        with pytest.raises(IdentityNotEnabledError):
            create_provisional_link(db, business_id, "+5491123456789")

    def test_get_provisional_link(self, db):
        business_id = _new_business(db)
        db.execute(
            "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
            (business_id,),
        )
        from services.identity.business_customers import (
            create_provisional_link,
            get_provisional_link,
        )

        create_provisional_link(db, business_id, "+5491123456789")
        link = get_provisional_link(db, business_id, "+5491123456789")
        assert link is not None
        assert link["link_status"] == "provisional"
        assert link["customer_id"] is None

    def test_verify_link(self, db):
        business_id = _new_business(db)
        db.execute(
            "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
            (business_id,),
        )
        customer_id = _new_customer(db)

        from services.identity.business_customers import verify_link
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)
        verify_channel(db, 1, verification_method="whatsapp")  # channel_id=1

        link_id = verify_link(db, business_id, customer_id)
        assert link_id > 0

    def test_verify_link_disabled(self, db):
        """No se pueden verificar vínculos si la identidad está deshabilitada."""
        business_id = _new_business(db)
        customer_id = _new_customer(db)
        from services.identity.business_customers import IdentityNotEnabledError, verify_link

        with pytest.raises(IdentityNotEnabledError):
            verify_link(db, business_id, customer_id)

    def test_list_business_customers(self, db):
        business_id = _new_business(db)
        db.execute(
            "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
            (business_id,),
        )
        customer_id = _new_customer(db)

        from services.identity.business_customers import list_business_customers, verify_link
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)
        verify_channel(db, 1, verification_method="whatsapp")
        verify_link(db, business_id, customer_id)

        links = list_business_customers(db, business_id)
        assert len(links) == 1
        assert links[0]["link_status"] == "verified"


class TestConsent:
    def test_grant_consent(self, db):
        customer_id = _new_customer(db)
        from services.identity.consent import grant_consent, has_consent

        consent_id = grant_consent(db, customer_id, "booking", "v1")
        assert consent_id > 0

        assert has_consent(db, customer_id, "booking")

    def test_revoke_consent(self, db):
        customer_id = _new_customer(db)
        from services.identity.consent import grant_consent, has_consent, revoke_consent

        consent_id = grant_consent(db, customer_id, "booking", "v1")
        assert has_consent(db, customer_id, "booking")

        revoke_consent(db, consent_id)
        assert not has_consent(db, customer_id, "booking")

    def test_require_consent_raises(self, db):
        customer_id = _new_customer(db)
        from services.identity.consent import ConsentRequiredError, require_consent

        with pytest.raises(ConsentRequiredError):
            require_consent(db, customer_id, "booking")

    def test_business_specific_consent(self, db):
        business_id = _new_business(db)
        customer_id = _new_customer(db)
        from services.identity.consent import grant_consent, has_consent

        grant_consent(db, customer_id, "booking", "v1", business_id=business_id)
        assert has_consent(db, customer_id, "booking", business_id)
        assert not has_consent(db, customer_id, "booking")  # global no tiene


class TestResolution:
    def test_resolve_identity_new_customer(self, db):
        """Sin autenticación, solo se crea vínculo provisional local (no identidad global)."""
        business_id = _new_business(db)
        db.execute(
            "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
            (business_id,),
        )

        from services.identity.resolution import resolve_identity_for_booking

        result = resolve_identity_for_booking(db, business_id, "+5491123456789", region="AR")
        assert result["is_new"]
        assert result["is_provisional"]
        assert result["requires_verification"]
        assert result["customer_id"] is None  # No identidad global sin autenticación
        assert result["link_id"] is not None
        assert not result["authenticated"]

    def test_resolve_identity_with_authenticated_customer(self, db):
        """Con cliente autenticado, se resuelve y vincula correctamente."""
        business_id = _new_business(db)
        db.execute(
            "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
            (business_id,),
        )

        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel
        from services.identity.consent import grant_consent
        from services.identity.resolution import resolve_identity_for_booking

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)
        verify_channel(db, 1, verification_method="whatsapp")
        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)

        result = resolve_identity_for_booking(
            db, business_id, "+5491123456789", region="AR", authenticated_customer_id=customer_id
        )
        assert not result["is_new"]
        assert not result["is_provisional"]
        assert result["customer_id"] == customer_id
        assert result["link_id"] is not None
        assert result["authenticated"]

    def test_resolve_identity_disabled(self, db):
        business_id = _new_business(db)
        # Identidad deshabilitada por defecto
        from services.identity.business_customers import IdentityNotEnabledError
        from services.identity.resolution import resolve_identity_for_booking

        with pytest.raises(IdentityNotEnabledError):
            resolve_identity_for_booking(db, business_id, "+5491123456789", region="AR")

    def test_resolve_existing_verified_without_auth(self, db):
        """Sin autenticación, incluso con identidad verificada, no se auto-vincula."""
        business_id = _new_business(db)
        db.execute(
            "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
            (business_id,),
        )

        customer_id = _new_customer(db)
        from services.identity.business_customers import verify_link
        from services.identity.channels import add_channel, normalize_phone_e164, verify_channel
        from services.identity.consent import grant_consent

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)
        verify_channel(db, 1, verification_method="whatsapp")
        verify_link(db, business_id, customer_id)
        grant_consent(db, customer_id, "booking", "v1", business_id=business_id)

        from services.identity.resolution import resolve_identity_for_booking

        # Sin authenticated_customer_id -> solo candidato, no auto-vinculado
        result = resolve_identity_for_booking(db, business_id, "+5491123456789", region="AR")
        assert result["customer_id"] is None
        assert result["is_provisional"]
        assert not result["authenticated"]
        assert result["candidate_customer_id"] == customer_id

    def test_detect_duplicate_candidates(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, normalize_phone_e164
        from services.identity.resolution import detect_duplicate_candidates

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_id, "phone", phone)

        candidates = detect_duplicate_candidates(db, "+5491123456789", region="AR")
        assert len(candidates) == 1
        assert candidates[0]["customer_id"] == customer_id

    def test_get_customer_resolution_context(self, db):
        business_id = _new_business(db)
        db.execute(
            "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
            (business_id,),
        )

        from services.identity.resolution import get_customer_resolution_context

        ctx = get_customer_resolution_context(db, business_id, "+5491123456789", region="AR")
        assert ctx["phone_e164"] == "+5491123456789"
        assert ctx["identity_enabled"]
        assert not ctx["has_global_identity"]
        assert not ctx["has_provisional"]
