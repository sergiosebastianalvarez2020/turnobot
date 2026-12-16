"""Pruebas focalizadas A-11.69: flujo seguro de verificación de identidad."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from services.identity.business_customers import IdentityNotEnabledError
from services.identity.verification import (
    VerificationError,
    create_verification_challenge,
    verify_challenge_code,
)

pytestmark = pytest.mark.no_pg


@pytest.fixture()
def verif_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TURNOBOT_OTP_SECRET", "test-a1170-otp-secret-key")
    db_path = tmp_path / "a1169_verif.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    mig_dir = Path(__file__).resolve().parent.parent / "migrations"
    for sql_file in sorted(mig_dir.glob("*.sql")):
        conn.executescript(sql_file.read_text(encoding="utf-8"))

    conn.execute(
        "INSERT INTO businesses (id, name, slug, active, pending, created_at) "
        "VALUES (101, 'Comercio A', 'comercio-a', 1, 0, datetime('now'))"
    )
    conn.execute(
        "INSERT INTO businesses (id, name, slug, active, pending, created_at) "
        "VALUES (102, 'Comercio B', 'comercio-b', 1, 0, datetime('now'))"
    )
    conn.execute(
        "INSERT INTO business_settings (business_name, slot_duration, timezone, business_id, customer_identity_enabled) "
        "VALUES ('Comercio A', 30, 'America/Argentina/Buenos_Aires', 101, 1)"
    )
    conn.execute(
        "INSERT INTO business_settings (business_name, slot_duration, timezone, business_id, customer_identity_enabled) "
        "VALUES ('Comercio B', 30, 'America/Argentina/Buenos_Aires', 102, 0)"
    )
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def test_a_valid_otp_consumed_atomically_and_cannot_reuse(verif_db):
    vid, code = create_verification_challenge(verif_db, 101, "phone", "+5491122223333")
    row = verif_db.execute(
        "SELECT code_hash, status FROM contact_verifications WHERE id=?", (vid,)
    ).fetchone()
    assert len(row["code_hash"]) == 64 and row["code_hash"] != code
    assert row["status"] == "pending"

    consumed = verify_challenge_code(verif_db, vid, code, business_id=101)
    assert consumed["destination_normalized"] == "+5491122223333"

    # Reutilización rechazada
    with pytest.raises(VerificationError):
        verify_challenge_code(verif_db, vid, code, business_id=101)


def test_b_wrong_code_increments_attempts_and_locks(verif_db):
    vid, _ = create_verification_challenge(verif_db, 101, "phone", "+5491122224444", max_attempts=2)
    with pytest.raises(VerificationError):
        verify_challenge_code(verif_db, vid, "000000", business_id=101)
    with pytest.raises(VerificationError):
        verify_challenge_code(verif_db, vid, "000000", business_id=101)

    status = verif_db.execute(
        "SELECT status, attempts FROM contact_verifications WHERE id=?", (vid,)
    ).fetchone()
    assert status["status"] == "locked"
    assert status["attempts"] == 2


def test_c_expired_and_cross_tenant_rejected(verif_db):
    vid, code = create_verification_challenge(verif_db, 101, "email", "ana@example.com")
    # Otro comercio (deshabilitado) rechazado
    with pytest.raises(IdentityNotEnabledError):
        verify_challenge_code(verif_db, vid, code, business_id=102)

    # Forzar expiración respetando A-04 (created_at < expires_at)
    past_created = (datetime.now(UTC) - timedelta(minutes=11)).isoformat()
    past_expires = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    verif_db.execute(
        "UPDATE contact_verifications SET created_at=?, expires_at=? WHERE id=?",
        (past_created, past_expires, vid),
    )
    with pytest.raises(VerificationError):
        verify_challenge_code(verif_db, vid, code, business_id=101)


def test_d_disabled_business_rejected_without_writes(verif_db):
    before = verif_db.execute("SELECT COUNT(*) FROM contact_verifications").fetchone()[0]
    with pytest.raises(IdentityNotEnabledError):
        create_verification_challenge(verif_db, 102, "phone", "+5491122225555")
    after = verif_db.execute("SELECT COUNT(*) FROM contact_verifications").fetchone()[0]
    assert before == after


def test_e_missing_otp_secret_fails_closed(verif_db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("TURNOBOT_OTP_SECRET", raising=False)
    with pytest.raises(VerificationError):
        create_verification_challenge(verif_db, 101, "phone", "+5491122226666")


def test_f_unsupported_channel_rejected(verif_db):
    with pytest.raises(VerificationError, match="Canal no soportado"):
        create_verification_challenge(verif_db, 101, "sms", "+5491122227777")


def test_g_invalid_email_rejected(verif_db):
    with pytest.raises(VerificationError, match="Email inválido"):
        create_verification_challenge(verif_db, 101, "email", "not-an-email")


def test_h_non_booking_purpose_requires_customer_id(verif_db):
    with pytest.raises(VerificationError, match="requiere customer_id"):
        create_verification_challenge(
            verif_db, 101, "phone", "+5491122228888", purpose="manage"
        )


def test_i_verification_not_found_rejected(verif_db):
    with pytest.raises(VerificationError, match="no encontrado"):
        verify_challenge_code(verif_db, 99999, "123456", business_id=101)


def test_j_wrong_business_context_rejected(verif_db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TURNOBOT_OTP_SECRET", "test-a1170-otp-secret-key")
    vid, code = create_verification_challenge(verif_db, 101, "phone", "+5491122229999")
    # Enable identity for business 102 so the context check is reached
    verif_db.execute(
        "UPDATE business_settings SET customer_identity_enabled=1 WHERE business_id=102"
    )
    verif_db.commit()
    with pytest.raises(VerificationError, match="Contexto de verificación inválido"):
        verify_challenge_code(verif_db, vid, code, business_id=102)


def test_k_wrong_purpose_context_rejected(verif_db):
    vid, code = create_verification_challenge(verif_db, 101, "phone", "+5491122220000")
    with pytest.raises(VerificationError, match="Contexto de verificación inválido"):
        verify_challenge_code(verif_db, vid, code, business_id=101, purpose="manage")


def test_l_already_consumed_challenge_rejected(verif_db):
    vid, code = create_verification_challenge(verif_db, 101, "phone", "+5491122221111")
    verify_challenge_code(verif_db, vid, code, business_id=101)
    with pytest.raises(VerificationError, match="en estado 'consumed'"):
        verify_challenge_code(verif_db, vid, code, business_id=101)


def test_m_naive_datetime_expires_handled(verif_db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TURNOBOT_OTP_SECRET", "test-a1170-otp-secret-key")
    vid, code = create_verification_challenge(verif_db, 101, "phone", "+5491122222222")
    # Insert naive datetime (no timezone) into expires_at
    naive_expires = (datetime.now(UTC) + timedelta(minutes=10)).replace(tzinfo=None).isoformat()
    verif_db.execute(
        "UPDATE contact_verifications SET expires_at=? WHERE id=?", (naive_expires, vid)
    )
    verif_db.commit()
    # Should not raise - naive datetime gets UTC tzinfo added
    row = verify_challenge_code(verif_db, vid, code, business_id=101)
    assert row["destination_normalized"] == "+5491122222222"


def test_n_attempts_at_max_reaches_locked_check(verif_db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TURNOBOT_OTP_SECRET", "test-a1170-otp-secret-key")
    vid, code = create_verification_challenge(verif_db, 101, "phone", "+5491122223333")
    # Set attempts >= max_attempts directly in DB to reach the locked check
    verif_db.execute(
        "UPDATE contact_verifications SET attempts=5, max_attempts=5, status='pending' WHERE id=?",
        (vid,),
    )
    verif_db.commit()
    with pytest.raises(VerificationError, match="Máximo de intentos alcanzado"):
        verify_challenge_code(verif_db, vid, code, business_id=101)
