"""Integración OTP -> reserva: evidencia confirmada y consumo atómico.

Cubre el recorrido completo:
1. Solicitar OTP, confirmarlo y crear la reserva.
2. Persistencia del ``customer_id`` verificado en ``contact_verifications``.
3. Consumo único de la evidencia dentro de la transacción de la reserva.
4. Rechazo de evidencia vencida, no confirmada o de otro comercio.
5. Rechazo del segundo intento de reutilización.
6. Un fallo al crear la reserva no consume la evidencia.
7. La resolución secundaria de identidad no pisa el ``customer_id`` de OTP.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from flask import Flask

from routes.public import public_verify_confirm, public_verify_request
from services import appointments

# Sin TURNOBOT_PG_URL la suite conserva el backend SQLite para desarrollo local.
# En GitHub Actions la variable está definida y los mismos casos se ejecutan
# contra PostgreSQL real, sin duplicar la suite.
pytestmark = [] if os.environ.get("TURNOBOT_PG_URL") else pytest.mark.no_pg

BUSINESS_A = 201
BUSINESS_B = 202
SERVICE = "Corte"
LOCAL_PHONE = "3838439222"
OTHER_LOCAL_PHONE = "3838439333"
TIMEZONE = ZoneInfo("America/Argentina/Buenos_Aires")


class _FakeApp:
    def __init__(self, business_id: int) -> None:
        self.bid = business_id

    def get_current_business_id(self) -> int:
        return self.bid


def _seed_business(conn: sqlite3.Connection, business_id: int, slug: str) -> None:
    conn.execute(
        "INSERT INTO businesses (id, name, slug, active, pending, created_at) "
        "VALUES (?, ?, ?, 1, 0, datetime('now'))",
        (business_id, f"Comercio {business_id}", slug),
    )
    conn.execute(
        "INSERT INTO business_settings "
        "(business_name, slot_duration, timezone, business_id, customer_identity_enabled) "
        "VALUES (?, 30, 'America/Argentina/Buenos_Aires', ?, 1)",
        (f"Comercio {business_id}", business_id),
    )
    conn.execute(
        "INSERT INTO services (name, price, duration, active, business_id) VALUES (?, 0, 30, 1, ?)",
        (SERVICE, business_id),
    )
    for day in range(7):
        conn.execute(
            "INSERT INTO weekly_schedules "
            "(day_of_week, is_open, morning_start, morning_end, "
            " afternoon_start, afternoon_end, business_id) "
            "VALUES (?, 1, '09:00', '12:00', '14:00', '18:00', ?)",
            (day, business_id),
        )


@pytest.fixture()
def otp_booking_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request):
    monkeypatch.setenv("TURNOBOT_OTP_SECRET", "test-otp-booking-secret")
    pool = None
    try:
        if os.environ.get("TURNOBOT_PG_URL"):
            from database.pg_pool import create_pg_pool
            from tests_pg._helpers import (
                make_pg_proxy,
                seed_business,
                seed_business_settings,
                seed_full_week,
                seed_service,
            )

            test_url = request.getfixturevalue("pg_test_database")
            pool = create_pg_pool(test_url, min_size=1, max_size=4, open=True)
            pool.wait(timeout=15.0)

            def _get_conn():
                return make_pg_proxy(pool)

            business_a = seed_business(test_url)
            business_b = seed_business(test_url)
            for business_id in (business_a, business_b):
                seed_business_settings(test_url, business_id)
                seed_full_week(test_url, business_id)
                seed_service(test_url, business_id, SERVICE)
            conn = _get_conn()
            try:
                conn.execute(
                    "UPDATE business_settings SET customer_identity_enabled = TRUE "
                    "WHERE business_id IN (?, ?)",
                    (business_a, business_b),
                )
                conn.commit()
            finally:
                conn.close()
            db_path = None
        else:
            db_path = tmp_path / "otp_booking.db"
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            mig_dir = Path(__file__).resolve().parent.parent / "migrations"
            for sql_file in sorted(mig_dir.glob("*.sql")):
                conn.executescript(sql_file.read_text(encoding="utf-8"))

            _seed_business(conn, BUSINESS_A, "comercio-a")
            _seed_business(conn, BUSINESS_B, "comercio-b")
            conn.commit()
            conn.close()

            def _get_conn():
                new_conn = sqlite3.connect(db_path)
                new_conn.row_factory = sqlite3.Row
                return new_conn

            business_a, business_b = BUSINESS_A, BUSINESS_B

        monkeypatch.setattr("database.database.get_connection", _get_conn)
        monkeypatch.setattr("services.appointments.get_connection", _get_conn)
        monkeypatch.setattr("extensions.valid_csrf_token", lambda token: token == "valid-csrf")

        captured: dict[str, str] = {}

        def _deliver(business_id, channel, destination, code, **kwargs):
            captured["code"] = code
            return {"ok": True}

        monkeypatch.setattr("services.identity.delivery.deliver_otp", _deliver)

        fake_app = _FakeApp(business_a)
        app = Flask(__name__)
        app.secret_key = "test-otp-booking"
        app.add_url_rule(
            "/verify/request",
            endpoint="verify_request",
            view_func=lambda: public_verify_request(fake_app),
            methods=["POST"],
        )
        app.add_url_rule(
            "/verify/confirm",
            endpoint="verify_confirm",
            view_func=lambda: public_verify_confirm(fake_app),
            methods=["POST"],
        )

        appointment_date = (datetime.now(TIMEZONE).date() + timedelta(days=2)).isoformat()
        yield {
            "client": app.test_client(),
            "fake_app": fake_app,
            "db_path": db_path,
            "connect": _get_conn,
            "business_a": business_a,
            "business_b": business_b,
            "captured": captured,
            "date": appointment_date,
        }
    finally:
        if pool is not None:
            pool.close()


def _request_otp(client, destination: str) -> int:
    resp = client.post(
        "/verify/request",
        json={
            "csrf_token": "valid-csrf",
            "channel": "phone",
            "destination": destination,
            "purpose": "booking",
        },
    )
    assert resp.status_code == 200, resp.get_json()
    return int(resp.get_json()["verification_id"])


def _confirm_otp(client, verification_id: int, code: str) -> dict:
    resp = client.post(
        "/verify/confirm",
        json={
            "csrf_token": "valid-csrf",
            "verification_id": verification_id,
            "code": code,
            "purpose": "booking",
            "consent_granted": True,
        },
    )
    assert resp.status_code == 200, resp.get_json()
    with client.session_transaction() as sess:
        return dict(sess["verified_identity"])


def _request_and_confirm(client, captured: dict[str, str], destination: str) -> tuple[int, dict]:
    verification_id = _request_otp(client, destination)
    session_ctx = _confirm_otp(client, verification_id, captured["code"])
    return verification_id, session_ctx


def _verification_row(connect, verification_id: int):
    conn = connect()
    try:
        return conn.execute(
            "SELECT id, customer_id, channel, destination_normalized, business_id, purpose, "
            "status, attempts, max_attempts, consumed_at, evidence_ref "
            "FROM contact_verifications WHERE id = ?",
            (verification_id,),
        ).fetchone()
    finally:
        conn.close()


def _appointment_count(connect, business_id: int) -> int:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM appointments WHERE business_id = ?", (business_id,)
        ).fetchone()
        return int(row["total"])
    finally:
        conn.close()


def _appointment_customer_id(connect, appointment_id: int):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT customer_id FROM appointments WHERE id = ?", (appointment_id,)
        ).fetchone()
        return None if row is None else row["customer_id"]
    finally:
        conn.close()


def _force_expired(connect, verification_id: int) -> None:
    conn = connect()
    try:
        created_at = (datetime.now(UTC) - timedelta(minutes=11)).isoformat()
        expires_at = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
        conn.execute(
            "UPDATE contact_verifications SET created_at = ?, expires_at = ? WHERE id = ?",
            (created_at, expires_at, verification_id),
        )
        conn.commit()
    finally:
        conn.close()


def _set_max_attempts(connect, verification_id: int, max_attempts: int) -> None:
    conn = connect()
    try:
        conn.execute(
            "UPDATE contact_verifications SET max_attempts = ? WHERE id = ?",
            (max_attempts, verification_id),
        )
        conn.commit()
    finally:
        conn.close()


def _confirm_wrong_code(client, verification_id: int, code: str = "000000"):
    return client.post(
        "/verify/confirm",
        json={
            "csrf_token": "valid-csrf",
            "verification_id": verification_id,
            "code": code,
            "purpose": "booking",
        },
    )


def test_request_confirm_then_book_persists_customer_and_consumes(otp_booking_env):
    client = otp_booking_env["client"]
    connect = otp_booking_env["connect"]
    business_a = otp_booking_env["business_a"]

    verification_id, session_ctx = _request_and_confirm(
        client, otp_booking_env["captured"], LOCAL_PHONE
    )

    # La confirmación conserva evidencia pendiente (no consumida) con identidad.
    row = _verification_row(connect, verification_id)
    assert row["status"] == "pending"
    assert row["consumed_at"] is None
    assert row["customer_id"] is not None
    assert row["evidence_ref"].startswith("otp-confirmed:")
    assert "customer_id" not in session_ctx
    assert session_ctx["verification_id"] == verification_id

    result = appointments.create_appointment(
        "Ana Pérez",
        LOCAL_PHONE,
        SERVICE,
        otp_booking_env["date"],
        "09:00",
        business_a,
        verification_id=session_ctx["verification_id"],
    )

    assert result["success"] is True, result
    assert result["customer_id"] == row["customer_id"]

    after = _verification_row(connect, verification_id)
    assert after["status"] == "consumed"
    assert after["consumed_at"] is not None

    assert _appointment_customer_id(connect, result["appointment_id"]) == row["customer_id"]


def test_unconfirmed_evidence_is_rejected(otp_booking_env):
    client = otp_booking_env["client"]
    connect = otp_booking_env["connect"]
    business_a = otp_booking_env["business_a"]
    verification_id = _request_otp(client, LOCAL_PHONE)

    result = appointments.create_appointment(
        "Ana Pérez",
        LOCAL_PHONE,
        SERVICE,
        otp_booking_env["date"],
        "09:00",
        business_a,
        verification_id=verification_id,
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_verification"
    assert _appointment_count(connect, business_a) == 0
    row = _verification_row(connect, verification_id)
    assert row["status"] == "pending"
    assert row["consumed_at"] is None


def test_evidence_from_another_business_is_rejected(otp_booking_env):
    client = otp_booking_env["client"]
    connect = otp_booking_env["connect"]
    business_b = otp_booking_env["business_b"]
    verification_id, _ = _request_and_confirm(client, otp_booking_env["captured"], LOCAL_PHONE)

    result = appointments.create_appointment(
        "Ana Pérez",
        LOCAL_PHONE,
        SERVICE,
        otp_booking_env["date"],
        "09:00",
        business_b,
        verification_id=verification_id,
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_verification"
    assert _appointment_count(connect, business_b) == 0
    row = _verification_row(connect, verification_id)
    assert row["status"] == "pending"
    assert row["consumed_at"] is None


def test_expired_evidence_is_rejected(otp_booking_env):
    client = otp_booking_env["client"]
    connect = otp_booking_env["connect"]
    business_a = otp_booking_env["business_a"]
    verification_id, _ = _request_and_confirm(client, otp_booking_env["captured"], LOCAL_PHONE)
    _force_expired(connect, verification_id)

    result = appointments.create_appointment(
        "Ana Pérez",
        LOCAL_PHONE,
        SERVICE,
        otp_booking_env["date"],
        "09:00",
        business_a,
        verification_id=verification_id,
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_verification"
    assert _appointment_count(connect, business_a) == 0
    row = _verification_row(connect, verification_id)
    assert row["status"] == "pending"
    assert row["consumed_at"] is None


def test_second_booking_reusing_evidence_is_rejected(otp_booking_env):
    client = otp_booking_env["client"]
    connect = otp_booking_env["connect"]
    business_a = otp_booking_env["business_a"]
    verification_id, session_ctx = _request_and_confirm(
        client, otp_booking_env["captured"], LOCAL_PHONE
    )

    first = appointments.create_appointment(
        "Ana Pérez",
        LOCAL_PHONE,
        SERVICE,
        otp_booking_env["date"],
        "09:00",
        business_a,
        verification_id=session_ctx["verification_id"],
    )
    assert first["success"] is True, first

    second = appointments.create_appointment(
        "Ana Pérez",
        LOCAL_PHONE,
        SERVICE,
        otp_booking_env["date"],
        "10:00",
        business_a,
        verification_id=verification_id,
    )

    assert second["success"] is False
    assert second["reason"] == "invalid_verification"
    assert _appointment_count(connect, business_a) == 1
    row = _verification_row(connect, verification_id)
    assert row["status"] == "consumed"


def test_booking_failure_does_not_consume_evidence(
    otp_booking_env, monkeypatch: pytest.MonkeyPatch
):
    client = otp_booking_env["client"]
    connect = otp_booking_env["connect"]
    business_a = otp_booking_env["business_a"]
    verification_id, session_ctx = _request_and_confirm(
        client, otp_booking_env["captured"], LOCAL_PHONE
    )

    def _fail_after_evidence(*args, **kwargs):
        raise RuntimeError("fallo simulado al crear la reserva")

    monkeypatch.setattr("services.appointments.secrets.token_urlsafe", _fail_after_evidence)

    with pytest.raises(RuntimeError, match="fallo simulado"):
        appointments.create_appointment(
            "Ana Pérez",
            LOCAL_PHONE,
            SERVICE,
            otp_booking_env["date"],
            "09:00",
            business_a,
            verification_id=session_ctx["verification_id"],
        )

    row = _verification_row(connect, verification_id)
    assert row["status"] == "pending"
    assert row["consumed_at"] is None
    assert _appointment_count(connect, business_a) == 0


def test_secondary_identity_resolution_does_not_override_otp_customer(
    otp_booking_env, monkeypatch: pytest.MonkeyPatch
):
    client = otp_booking_env["client"]
    business_a = otp_booking_env["business_a"]
    _, session_ctx = _request_and_confirm(client, otp_booking_env["captured"], OTHER_LOCAL_PHONE)

    def _should_not_run(*args, **kwargs):
        raise AssertionError("la resolución secundaria no debe pisar el customer_id de OTP")

    monkeypatch.setattr(
        "services.identity.resolution.resolve_identity_for_booking", _should_not_run
    )

    result = appointments.create_appointment(
        "Ana Pérez",
        OTHER_LOCAL_PHONE,
        SERVICE,
        otp_booking_env["date"],
        "09:00",
        business_a,
        verification_id=session_ctx["verification_id"],
    )

    assert result["success"] is True, result
    assert result["customer_id"] is not None


def test_wrong_code_increments_attempts_and_persists(otp_booking_env):
    client = otp_booking_env["client"]
    connect = otp_booking_env["connect"]
    verification_id = _request_otp(client, LOCAL_PHONE)
    wrong_code = "000000" if otp_booking_env["captured"]["code"] != "000000" else "111111"

    response = _confirm_wrong_code(client, verification_id, wrong_code)
    assert response.status_code == 400

    row = _verification_row(connect, verification_id)
    assert row["attempts"] == 1
    assert row["status"] == "pending"
    assert row["consumed_at"] is None


def test_max_attempts_locks_and_persists(otp_booking_env):
    client = otp_booking_env["client"]
    connect = otp_booking_env["connect"]
    verification_id = _request_otp(client, LOCAL_PHONE)
    wrong_code = "000000" if otp_booking_env["captured"]["code"] != "000000" else "111111"
    _set_max_attempts(connect, verification_id, 2)

    for _ in range(2):
        assert _confirm_wrong_code(client, verification_id, wrong_code).status_code == 400

    row = _verification_row(connect, verification_id)
    assert row["attempts"] == 2
    assert row["status"] == "locked"

    assert _confirm_wrong_code(client, verification_id, wrong_code).status_code == 400
    still_locked = _verification_row(connect, verification_id)
    assert still_locked["attempts"] == 2
    assert still_locked["status"] == "locked"
    assert still_locked["consumed_at"] is None
