"""Pruebas focalizadas A-11.68: integración de identidad en Web y WhatsApp."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from services.appointments import create_appointment
from services.identity.channels import add_channel, verify_channel
from services.identity.consent import grant_consent
from services.identity.registry import create_customer, set_customer_status
from services.identity.verification import (
    create_verification_challenge,
    mark_challenge_confirmed,
    validate_challenge_code,
)
from services.identity.whatsapp import authenticated_flow_sender

pytestmark = pytest.mark.no_pg

_two_weeks_out = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date() + timedelta(
    days=14
)
_test_monday = _two_weeks_out + timedelta(days=(7 - _two_weeks_out.weekday()) % 7)
WEB_DATE = _test_monday.isoformat()
NEXT_DATE = (_test_monday + timedelta(days=1)).isoformat()


@pytest.fixture
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TURNOBOT_OTP_SECRET", "synthetic-test-secret")
    db_path = tmp_path / "a1168_multichannel.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    mig_dir = Path(__file__).resolve().parent.parent / "migrations"
    for sql_file in sorted(mig_dir.glob("*.sql")):
        conn.executescript(sql_file.read_text(encoding="utf-8"))

    # Dos comercios: A (101) y B (102)
    conn.execute(
        "INSERT INTO businesses (id, name, slug, active, pending, created_at) "
        "VALUES (101, 'Comercio A', 'comercio-a', 1, 0, datetime('now'))"
    )
    conn.execute(
        "INSERT INTO businesses (id, name, slug, active, pending, created_at) "
        "VALUES (102, 'Comercio B', 'comercio-b', 1, 0, datetime('now'))"
    )
    for bid, name in [(101, "Comercio A"), (102, "Comercio B")]:
        conn.execute(
            "INSERT INTO business_settings "
            "(business_name, slot_duration, timezone, business_id, customer_identity_enabled) "
            "VALUES (?, 30, 'America/Argentina/Buenos_Aires', ?, 0)",
            (name, bid),
        )
        conn.execute(
            "INSERT INTO services (business_id, name, duration, price, active) "
            "VALUES (?, 'Corte', 30, 1000, 1)",
            (bid,),
        )
    conn.commit()
    conn.close()

    def _get_conn():
        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        return c

    monkeypatch.setattr("services.appointments.get_connection", _get_conn)
    monkeypatch.setattr("services.appointments.acquire_contact_locks", lambda *a, **kw: None)
    monkeypatch.setattr("services.appointments.acquire_business_write_lock", lambda *a, **kw: None)
    monkeypatch.setattr(
        "services.appointments.get_weekly_schedule_scoped",
        lambda weekday, business_id, connection=None: {
            "is_open": 1,
            "morning_start": "08:00",
            "morning_end": "13:00",
            "afternoon_start": "14:00",
            "afternoon_end": "20:00",
        },
    )
    return db_path, _get_conn


def test_9_1_disabled_web_and_whatsapp_no_identity_writes(isolated_db):
    _, get_conn = isolated_db
    res_web = create_appointment(
        customer_name="Ana Web",
        phone="+5491123456789",
        service="Corte",
        appointment_date=WEB_DATE,
        appointment_time="10:00",
        business_id=101,
    )
    assert res_web["success"] is True, res_web
    assert res_web["customer_id"] is None

    res_wa = create_appointment(
        customer_name="Ana WA",
        phone="+5491123456789",
        service="Corte",
        appointment_date=WEB_DATE,
        appointment_time="11:00",
        business_id=101,
        external_customer_id="bsuid-123",
    )
    assert res_wa["success"] is True
    assert res_wa["customer_id"] is None

    with get_conn() as c:
        assert c.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM business_customers").fetchone()[0] == 0
        row = c.execute(
            "SELECT external_customer_id, customer_id FROM appointments WHERE id=?",
            (res_wa["appointment_id"],),
        ).fetchone()
        assert row["external_customer_id"] == "bsuid-123"
        assert row["customer_id"] is None


def test_9_2_web_enabled_verified_vs_unverified(isolated_db):
    _, get_conn = isolated_db
    with get_conn() as c:
        c.execute("UPDATE business_settings SET customer_identity_enabled=1 WHERE business_id=101")
        cid = create_customer(c, display_name="Carlos")
        ch = add_channel(c, cid, "phone", "+5491133334444")
        verify_channel(c, ch, verification_method="whatsapp")
        grant_consent(c, cid, "identity_link", "v1", business_id=101)
        c.commit()

    with get_conn() as c:
        set_customer_status(c, cid, "verified")
        vid, code = create_verification_challenge(c, 101, "phone", "+5491133334444")
        validate_challenge_code(c, vid, code, business_id=101)
        mark_challenge_confirmed(c, vid, business_id=101, customer_id=cid)
        c.commit()
    # Server-verified OTP, not an arbitrary customer_id, authorizes the booking.
    res_auth = create_appointment(
        customer_name="Carlos",
        phone="+5491133334444",
        service="Corte",
        appointment_date=WEB_DATE,
        appointment_time="10:00",
        business_id=101,
        verification_id=vid,
    )
    assert res_auth["success"] is True
    assert res_auth["customer_id"] == cid

    # Sin autenticacion (solo telefono coincidente) -> NO auto-autentica
    res_anon = create_appointment(
        customer_name="Otro",
        phone="+5491133334444",
        service="Corte",
        appointment_date=WEB_DATE,
        appointment_time="11:00",
        business_id=101,
    )
    assert res_anon["success"] is False
    assert res_anon["reason"] == "verification_required"


def test_9_3_9_4_9_5_multichannel_web_whatsapp_and_bsuid(isolated_db):
    _, get_conn = isolated_db
    with get_conn() as c:
        c.execute("UPDATE business_settings SET customer_identity_enabled=1 WHERE business_id=101")
        cid = create_customer(c, display_name="Lucia")
        ch = add_channel(c, cid, "phone", "+5491155556666")
        verify_channel(c, ch, verification_method="whatsapp")
        grant_consent(c, cid, "identity_link", "v1", business_id=101)
        c.commit()

    with get_conn() as c:
        set_customer_status(c, cid, "verified")
        vid, code = create_verification_challenge(c, 101, "phone", "+5491155556666")
        validate_challenge_code(c, vid, code, business_id=101)
        mark_challenge_confirmed(c, vid, business_id=101, customer_id=cid)
        c.commit()
    # Web OTP -> verified server-side Meta Flow, with an existing consenting link.
    r_web = create_appointment(
        customer_name="Lucia",
        phone="+5491155556666",
        service="Corte",
        appointment_date=NEXT_DATE,
        appointment_time="10:00",
        business_id=101,
        verification_id=vid,
    )
    with authenticated_flow_sender(101, "+5491155556666", "bsuid-lucia-99"):
        r_wa = create_appointment(
            customer_name="Lucia",
            phone="+5491155556666",
            service="Corte",
            appointment_date=NEXT_DATE,
            appointment_time="11:00",
            business_id=101,
            external_customer_id="bsuid-lucia-99",
            authenticated_customer_id=cid,
        )
    assert r_web["customer_id"] == cid
    assert r_wa["customer_id"] == cid

    with get_conn() as c:
        # BSUID no se guarda en customer_channels
        bsuid_rows = c.execute(
            "SELECT COUNT(*) FROM customer_channels WHERE channel='whatsapp_bsuid'"
        ).fetchone()[0]
        assert bsuid_rows == 0
        # No se duplico el cliente
        assert c.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 1


def test_9_6_multitenant_isolation(isolated_db):
    _, get_conn = isolated_db
    with get_conn() as c:
        c.execute("UPDATE business_settings SET customer_identity_enabled=1 WHERE business_id=101")
        cid = create_customer(c, display_name="Tenant A")
        ch = add_channel(c, cid, "phone", "+5491177778888")
        verify_channel(c, ch, verification_method="whatsapp")
        grant_consent(c, cid, "identity_link", "v1", business_id=101)
        c.commit()

    # Comercio B deshabilitado: no usa identidad de A aunque comparta telefono
    r_b = create_appointment(
        customer_name="Tenant B",
        phone="+5491177778888",
        service="Corte",
        appointment_date=NEXT_DATE,
        appointment_time="12:00",
        business_id=102,
    )
    assert r_b["success"] is True
    assert r_b["customer_id"] is None
