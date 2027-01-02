"""Tests para services.identity (SQLite)."""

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


def _new_business(conn: sqlite3.Connection, name: str = "B2", slug: str = "b2") -> int:
    cur = conn.execute("INSERT INTO businesses (name, slug) VALUES (?, ?)", (name, slug))
    assert cur.lastrowid is not None
    business_id = cur.lastrowid
    conn.execute("INSERT INTO business_settings (business_id) VALUES (?)", (business_id,))
    return business_id


def _new_customer(conn: sqlite3.Connection, display_name: str = "") -> int:
    from services.identity.registry import create_customer

    return create_customer(conn, display_name=display_name)


@pytest.fixture
def db() -> Iterator[sqlite3.Connection]:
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

    def test_add_channel_rejects_whatsapp_bsuid(self, db):
        """B2B-01: el BSUID de WhatsApp no es un canal global de identidad."""
        customer_id = _new_customer(db)
        from services.identity.channels import ChannelError, add_channel

        with pytest.raises(ChannelError):
            add_channel(db, customer_id, "whatsapp_bsuid", "bsuid-123")

        count = db.execute("SELECT COUNT(*) FROM customer_channels").fetchone()[0]
        assert count == 0

    def test_get_shared_channels_for_value(self, db):
        """B2B-02: solo canales compartidos activos, sin personales ni revocados."""
        customer_a = _new_customer(db)
        customer_b = _new_customer(db)
        personal = _new_customer(db)
        revoked_customer = _new_customer(db)
        from services.identity.channels import (
            add_channel,
            get_shared_channels_for_value,
            normalize_phone_e164,
            revoke_channel,
        )

        phone = normalize_phone_e164("+5491123456789")
        add_channel(db, customer_a, "phone", phone, is_shared=True)
        add_channel(db, customer_b, "phone", phone, is_shared=True)
        add_channel(db, personal, "phone", phone)
        revoked_id = add_channel(db, revoked_customer, "phone", phone, is_shared=True)
        revoke_channel(db, revoked_id, reason="test")

        shared = get_shared_channels_for_value(db, "phone", phone)
        assert len(shared) == 2
        assert {row["customer_id"] for row in shared} == {customer_a, customer_b}
        assert all(int(row["is_shared"]) == 1 for row in shared)
        assert all(row["status"] == "active" for row in shared)

        assert get_shared_channels_for_value(db, "phone", "+5491100000000") == []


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


# ============================================================
# Regresiones obligatorias Fase 2B.1 (R01-R10) — SQLite
# ============================================================

_PHONE_A = "+5491130000001"
_PHONE_B = "+5491130000002"
_PHONE_C = "+5491130000003"
_EMAIL_A = "ana.fase2b@example.com"


def _enable_identity(conn: sqlite3.Connection, business_id: int) -> None:
    conn.execute(
        "UPDATE business_settings SET customer_identity_enabled = 1 WHERE business_id = ?",
        (business_id,),
    )


def _insert_evidence(
    conn: sqlite3.Connection,
    *,
    customer_id: int,
    channel: str,
    destination: str,
    business_id: int | None,
    purpose: str = "channel_link",
    status: str = "pending",
    created_at: str = "2026-01-01 00:00:00",
    expires_at: str = "2099-01-01T00:00:00",
    consumed_at: str | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO contact_verifications "
        "(customer_id, channel, destination_normalized, business_id, purpose, "
        " code_hash, status, created_at, expires_at, consumed_at, evidence_ref) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
            f"ev-{destination}",
        ),
    )
    assert cur.lastrowid is not None
    return int(cur.lastrowid)


class TestRegressions:
    def test_r01_new_channel_without_evidence(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.channels import ChannelError, get_channel_by_value
        from services.identity.consent import grant_consent
        from services.identity.registry import get_customer_by_id
        from services.identity.resolution import verify_and_link_customer

        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)

        with pytest.raises(ChannelError):
            verify_and_link_customer(db, business_id, customer_id, phone=_PHONE_A)

        assert get_channel_by_value(db, "phone", _PHONE_A, active_only=False) is None
        assert get_customer_by_id(db, customer_id)["status"] == "unverified"
        assert (
            db.execute(
                "SELECT COUNT(*) FROM business_customers WHERE business_id = ?", (business_id,)
            ).fetchone()[0]
            == 0
        )

    def test_r02_evidence_of_another_customer_is_rejected(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_a = _new_customer(db, "A")
        customer_b = _new_customer(db, "B")
        from services.identity.channels import ChannelError, add_channel, get_channel_by_value
        from services.identity.consent import grant_consent
        from services.identity.resolution import verify_and_link_customer

        grant_consent(db, customer_a, "identity_link", "v1", business_id=business_id)
        add_channel(db, customer_a, "phone", _PHONE_A)
        ev = _insert_evidence(
            db,
            customer_id=customer_b,
            channel="phone",
            destination=_PHONE_A,
            business_id=business_id,
        )

        with pytest.raises(ChannelError):
            verify_and_link_customer(
                db,
                business_id,
                customer_a,
                phone=_PHONE_A,
                verification_evidence_id=str(ev),
                verification_evidence_destination=_PHONE_A,
            )

        row = db.execute(
            "SELECT status, consumed_at FROM contact_verifications WHERE id = ?", (ev,)
        ).fetchone()
        assert row[0] == "pending"
        assert row[1] is None
        ch = get_channel_by_value(db, "phone", _PHONE_A, active_only=False)
        assert ch is not None
        assert ch["verified_at"] is None

    def test_r03_evidence_with_other_destination_is_rejected(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.channels import ChannelError, add_channel
        from services.identity.consent import grant_consent
        from services.identity.resolution import verify_and_link_customer

        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)
        add_channel(db, customer_id, "phone", _PHONE_A)
        ev = _insert_evidence(
            db,
            customer_id=customer_id,
            channel="phone",
            destination=_PHONE_B,
            business_id=business_id,
        )

        with pytest.raises(ChannelError):
            verify_and_link_customer(
                db,
                business_id,
                customer_id,
                phone=_PHONE_A,
                verification_evidence_id=str(ev),
                verification_evidence_destination=_PHONE_B,
            )

        row = db.execute(
            "SELECT status, consumed_at FROM contact_verifications WHERE id = ?", (ev,)
        ).fetchone()
        assert row[0] == "pending"
        assert row[1] is None

    def test_r04_expired_evidence_is_rejected(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.channels import ChannelError, add_channel
        from services.identity.consent import grant_consent
        from services.identity.resolution import verify_and_link_customer

        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)
        add_channel(db, customer_id, "phone", _PHONE_A)
        ev = _insert_evidence(
            db,
            customer_id=customer_id,
            channel="phone",
            destination=_PHONE_A,
            business_id=business_id,
            created_at="2020-01-01 00:00:00",
            expires_at="2020-01-01 00:10:00",
        )

        with pytest.raises(ChannelError):
            verify_and_link_customer(
                db,
                business_id,
                customer_id,
                phone=_PHONE_A,
                verification_evidence_id=str(ev),
                verification_evidence_destination=_PHONE_A,
            )

        row = db.execute(
            "SELECT status, consumed_at FROM contact_verifications WHERE id = ?", (ev,)
        ).fetchone()
        assert row[0] == "pending"
        assert row[1] is None

    def test_r05_consumed_evidence_cannot_be_reused(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.channels import ChannelError, add_channel
        from services.identity.consent import grant_consent
        from services.identity.resolution import verify_and_link_customer

        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)
        add_channel(db, customer_id, "phone", _PHONE_A)
        ev = _insert_evidence(
            db,
            customer_id=customer_id,
            channel="phone",
            destination=_PHONE_A,
            business_id=business_id,
            status="consumed",
            created_at="2020-01-01 00:00:00",
            consumed_at="2020-01-01 00:05:00",
        )

        with pytest.raises(ChannelError):
            verify_and_link_customer(
                db,
                business_id,
                customer_id,
                phone=_PHONE_A,
                verification_evidence_id=str(ev),
                verification_evidence_destination=_PHONE_A,
            )

        row = db.execute(
            "SELECT status, consumed_at FROM contact_verifications WHERE id = ?", (ev,)
        ).fetchone()
        assert row[0] == "consumed"
        assert row[1] == "2020-01-01 00:05:00"

    def test_r06_without_consent_nothing_changes(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, get_channel_by_value
        from services.identity.consent import ConsentRequiredError
        from services.identity.resolution import verify_and_link_customer

        add_channel(db, customer_id, "phone", _PHONE_A)
        ev = _insert_evidence(
            db,
            customer_id=customer_id,
            channel="phone",
            destination=_PHONE_A,
            business_id=business_id,
        )

        with pytest.raises(ConsentRequiredError):
            verify_and_link_customer(
                db,
                business_id,
                customer_id,
                phone=_PHONE_A,
                verification_evidence_id=str(ev),
                verification_evidence_destination=_PHONE_A,
            )

        row = db.execute(
            "SELECT status, consumed_at FROM contact_verifications WHERE id = ?", (ev,)
        ).fetchone()
        assert row[0] == "pending"
        assert row[1] is None
        ch = get_channel_by_value(db, "phone", _PHONE_A, active_only=False)
        assert ch is not None
        assert ch["verified_at"] is None
        assert (
            db.execute(
                "SELECT COUNT(*) FROM business_customers WHERE business_id = ?", (business_id,)
            ).fetchone()[0]
            == 0
        )

    def test_r07_rollback_after_consuming_evidence(self, db, monkeypatch):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.channels import get_channel_by_value
        from services.identity.consent import grant_consent
        from services.identity.registry import IdentityError, get_customer_by_id
        from services.identity.resolution import verify_and_link_customer

        email = f"r07-{customer_id}@example.com"
        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)
        ev = _insert_evidence(
            db, customer_id=customer_id, channel="email", destination=email, business_id=business_id
        )
        db.commit()

        def unavailable_link(conn, *args, **kwargs):
            assert (
                conn.execute(
                    "SELECT status FROM contact_verifications WHERE id=?", (ev,)
                ).fetchone()[0]
                == "consumed"
            )
            raise IdentityError("synthetic link persistence failure after evidence consumption")

        monkeypatch.setattr("services.identity.resolution.verify_link", unavailable_link)
        with pytest.raises(IdentityError):
            verify_and_link_customer(
                db,
                business_id,
                customer_id,
                email=email,
                verification_evidence_id=str(ev),
                verification_evidence_destination=email,
            )
        db.rollback()

        assert get_channel_by_value(db, "email", email, active_only=False) is None
        row = db.execute(
            "SELECT status, consumed_at FROM contact_verifications WHERE id = ?", (ev,)
        ).fetchone()
        assert row[0] == "pending"
        assert row[1] is None
        assert get_customer_by_id(db, customer_id)["status"] == "unverified"
        assert (
            db.execute(
                "SELECT COUNT(*) FROM business_customers WHERE business_id = ?", (business_id,)
            ).fetchone()[0]
            == 0
        )

    def test_r07b_rollback_when_link_conflicts(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.business_customers import verify_link
        from services.identity.channels import add_channel, get_channel_by_value, verify_channel
        from services.identity.consent import grant_consent
        from services.identity.registry import IdentityError
        from services.identity.resolution import verify_and_link_customer

        phone_channel = add_channel(db, customer_id, "phone", _PHONE_A)
        verify_channel(db, phone_channel, verification_method="whatsapp")
        existing_link = verify_link(db, business_id, customer_id)
        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)
        email = f"r07b-{customer_id}@example.com"
        ev = _insert_evidence(
            db, customer_id=customer_id, channel="email", destination=email, business_id=business_id
        )
        db.commit()

        with pytest.raises(IdentityError):
            verify_and_link_customer(
                db,
                business_id,
                customer_id,
                email=email,
                verification_evidence_id=str(ev),
                verification_evidence_destination=email,
            )
        db.rollback()

        assert get_channel_by_value(db, "email", email, active_only=False) is None
        row = db.execute(
            "SELECT status, consumed_at FROM contact_verifications WHERE id = ?", (ev,)
        ).fetchone()
        assert row[0] == "pending"
        assert row[1] is None
        link = db.execute(
            "SELECT id, link_status FROM business_customers WHERE business_id = ? AND customer_id = ?",
            (business_id, customer_id),
        ).fetchone()
        assert link is not None
        assert link[0] == existing_link
        assert link[1] == "verified"

    def test_r08_resolution_requires_authentication(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, verify_channel
        from services.identity.resolution import resolve_identity_for_booking

        ch_id = add_channel(db, customer_id, "phone", _PHONE_A)
        verify_channel(db, ch_id, verification_method="whatsapp")
        count_before = db.execute("SELECT COUNT(*) FROM customers").fetchone()[0]

        result = resolve_identity_for_booking(db, business_id, _PHONE_A, region="AR")

        assert result["customer_id"] is None
        assert result["authenticated"] is False
        assert result["is_provisional"] is True
        assert result["candidate_customer_id"] == customer_id
        count_after = db.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
        assert count_after == count_before

    def test_r08_no_public_route_exposes_identity_services(self):
        """Ningún endpoint público puede aceptar customer_id/evidencia arbitrarios."""
        forbidden = (
            "resolve_identity_for_booking",
            "verify_and_link_customer",
            "verification_evidence_id",
        )
        offenders: list[tuple[str, str]] = []
        for base in ("routes", "application"):
            for path in (ROOT / base).rglob("*.py"):
                text = path.read_text(encoding="utf-8", errors="ignore")
                for token in forbidden:
                    if token in text:
                        offenders.append((path.name, token))
        assert not offenders, offenders
        route = (ROOT / "routes" / "customer_identity.py").read_text(encoding="utf-8")
        assert "authenticated_customer_id=principal.customer_id" in route
        assert "authenticated_customer_id=data[" not in route
        assert "authenticated_customer_id=request." not in route

    def test_r09_cross_business_consent_isolation(self, db):
        business_1 = _new_business(db, "B1", "b1")
        business_2 = _new_business(db, "B2", "b2")
        _enable_identity(db, business_1)
        _enable_identity(db, business_2)
        customer_id = _new_customer(db)
        from services.identity.business_customers import verify_link
        from services.identity.channels import add_channel, verify_channel
        from services.identity.consent import ConsentRequiredError, grant_consent
        from services.identity.resolution import verify_and_link_customer

        ch_id = add_channel(db, customer_id, "phone", _PHONE_A)
        verify_channel(db, ch_id, verification_method="whatsapp")
        link_1 = verify_link(db, business_1, customer_id)
        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_1)

        with pytest.raises(ConsentRequiredError):
            verify_and_link_customer(db, business_2, customer_id, phone=_PHONE_A)

        assert (
            db.execute(
                "SELECT COUNT(*) FROM business_customers WHERE business_id = ? AND customer_id = ?",
                (business_2, customer_id),
            ).fetchone()[0]
            == 0
        )
        keep = db.execute(
            "SELECT id FROM business_customers WHERE business_id = ? AND customer_id = ?",
            (business_1, customer_id),
        ).fetchone()
        assert keep is not None
        assert keep[0] == link_1

        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_2)
        result = verify_and_link_customer(db, business_2, customer_id, phone=_PHONE_A)
        assert result["link_id"] is not None
        link_2 = db.execute(
            "SELECT id, link_status FROM business_customers WHERE business_id = ? AND customer_id = ?",
            (business_2, customer_id),
        ).fetchone()
        assert link_2 is not None
        assert link_2[1] == "verified"
        assert link_2[0] != link_1

    def test_r10_disabled_business_rejects_everything(self, db):
        business_id = _new_business(db)
        customer_id = _new_customer(db)
        from services.identity.business_customers import IdentityNotEnabledError
        from services.identity.channels import get_channel_by_value
        from services.identity.resolution import verify_and_link_customer

        with pytest.raises(IdentityNotEnabledError):
            verify_and_link_customer(db, business_id, customer_id, phone=_PHONE_A)

        assert get_channel_by_value(db, "phone", _PHONE_A, active_only=False) is None
        assert (
            db.execute(
                "SELECT COUNT(*) FROM business_customers WHERE business_id = ?", (business_id,)
            ).fetchone()[0]
            == 0
        )


class TestResolutionRefactorA1138:
    """Cobertura de ramas de resolution.py tras la refactorización A-11.38."""

    def test_authenticated_customer_not_found(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        from services.identity.registry import IdentityError
        from services.identity.resolution import resolve_identity_for_booking

        with pytest.raises(IdentityError, match="no encontrado"):
            resolve_identity_for_booking(
                db, business_id, _PHONE_A, region="AR", authenticated_customer_id=999999
            )

    def test_authenticated_merged_customer_rejected(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        from database.customer_identity import merge_customer
        from services.identity.registry import IdentityError
        from services.identity.resolution import resolve_identity_for_booking

        root_id = _new_customer(db)
        merged_id = _new_customer(db)
        merge_customer(db, merged_id, root_id)

        with pytest.raises(IdentityError, match="fusionado"):
            resolve_identity_for_booking(
                db, business_id, _PHONE_A, region="AR", authenticated_customer_id=merged_id
            )

    def test_anonymous_existing_provisional_is_reused(self, db):
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        from services.identity.resolution import resolve_identity_for_booking

        first = resolve_identity_for_booking(db, business_id, _PHONE_A, region="AR")
        second = resolve_identity_for_booking(db, business_id, _PHONE_A, region="AR")

        assert first["is_new"] is True
        assert second["is_new"] is False
        assert second["link_id"] == first["link_id"]
        assert second["customer_id"] is None
        assert second["channel_status"] == "pending"

    def test_anonymous_candidate_does_not_leak_link_across_businesses(self, db):
        business_1 = _new_business(db, "B1", "b1")
        business_2 = _new_business(db, "B2", "b2")
        _enable_identity(db, business_1)
        _enable_identity(db, business_2)
        customer_id = _new_customer(db)
        from services.identity.business_customers import verify_link
        from services.identity.channels import add_channel, verify_channel
        from services.identity.resolution import resolve_identity_for_booking

        ch_id = add_channel(db, customer_id, "phone", _PHONE_A)
        verify_channel(db, ch_id, verification_method="whatsapp")
        verify_link(db, business_1, customer_id)

        result = resolve_identity_for_booking(db, business_2, _PHONE_A, region="AR")

        assert result["customer_id"] is None
        assert result["authenticated"] is False
        assert result["candidate_customer_id"] == customer_id
        assert result["link_id"] is None  # sin vínculo en business_2: no filtra el de business_1

    def test_verify_and_link_accepts_consent_source_kwarg(self, db):
        """A-11.40: `consent_source` se conserva por contrato público (compatible)."""
        business_id = _new_business(db)
        _enable_identity(db, business_id)
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel, verify_channel
        from services.identity.consent import grant_consent
        from services.identity.resolution import verify_and_link_customer

        ch_id = add_channel(db, customer_id, "phone", _PHONE_A)
        verify_channel(db, ch_id, verification_method="whatsapp")
        grant_consent(db, customer_id, "identity_link", "v1", business_id=business_id)

        result = verify_and_link_customer(
            db, business_id, customer_id, phone=_PHONE_A, consent_source="api"
        )

        assert result["customer_id"] == customer_id
        assert result["link_id"] is not None

    def test_detect_duplicate_candidates_dedupes_same_customer(self, db):
        customer_id = _new_customer(db)
        from services.identity.channels import add_channel
        from services.identity.resolution import detect_duplicate_candidates

        add_channel(db, customer_id, "phone", _PHONE_A)
        add_channel(db, customer_id, "email", "dup@example.com")

        candidates = detect_duplicate_candidates(db, _PHONE_A, email="Dup@Example.com", region="AR")

        assert len(candidates) == 1
        assert candidates[0]["customer_id"] == customer_id
        assert candidates[0]["match_channel"] == "phone"


class TestTimestampConsistencyA1138:
    """_now_ts() debe emitir UTC aware en los cuatro servicios (A-11.38, Fase D)."""

    def test_all_now_ts_are_aware_utc_isoformat(self):
        from datetime import datetime

        from services.identity import business_customers, channels, consent, registry

        for module in (business_customers, channels, consent, registry):
            parsed = datetime.fromisoformat(module._now_ts())
            assert parsed.tzinfo is not None
            assert parsed.utcoffset().total_seconds() == 0

    def test_registry_updates_persist_aware_timestamp(self, db):
        customer_id = _new_customer(db)
        from services.identity.registry import get_customer_by_id, update_customer_display_name

        assert update_customer_display_name(db, customer_id, "Ana")

        customer = get_customer_by_id(db, customer_id)
        assert customer["updated_at"].endswith("+00:00")
