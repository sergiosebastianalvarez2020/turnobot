"""Authenticated HTTP boundary for private technical estimates."""

import os
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from services import domicilio_technical_visits as technical

os.environ.setdefault("PYTHON_DOTENV_DISABLED", "1")

from tests.test_persistent_identity import (  # noqa: F401
    booking,
    db_connect,
    identity_env,
    login,
    post,
)

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_customer_estimate_response_requires_principal_and_csrf(identity_env, monkeypatch):  # noqa: F811
    env = identity_env
    monkeypatch.setattr(technical, "get_connection", env.connect)
    login(env)
    created = booking(env)
    assert created.status_code == 201
    appointment_id = created.json["appointment_id"]
    with closing(env.connect()) as conn:
        appointment = conn.execute(
            "SELECT customer_id,service FROM appointments WHERE id=? AND business_id=?",
            (appointment_id, env.bid),
        ).fetchone()
        service_id = conn.execute(
            "SELECT id FROM services WHERE business_id=? AND name=?",
            (env.bid, appointment["service"]),
        ).fetchone()[0]
        conn.execute("UPDATE appointments SET modality='domicilio' WHERE id=?", (appointment_id,))
        visit_id = conn.execute(
            "INSERT INTO domicilio_technical_visits "
            "(business_id,diagnostic_appointment_id,customer_id,service_id,problem_description,visit_fee_cents,currency) "
            "VALUES(?,?,?,?,?,?,?) RETURNING id",
            (
                env.bid,
                appointment_id,
                appointment["customer_id"],
                service_id,
                "El equipo no enciende.",
                2500,
                "ARS",
            ),
        ).fetchone()[0]
        conn.commit()
    estimate = technical.create_estimate(
        env.bid,
        appointment_id,
        1,
        "Revisar la fuente y reemplazar el fusible.",
        [{"type": "labor", "description": "Diagnóstico", "quantity": 1, "unit_amount": "80"}],
        (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        60,
    )
    assert estimate["visit_id"] == visit_id
    path = f"/b/identity/cliente/turnos/{appointment_id}/presupuesto"
    payload = {"estimate_id": estimate["id"], "action": "accept"}
    assert post(env, path, payload).status_code == 403
    accepted = post(env, path, payload, customer_csrf=True)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json["estimate"]["status"] == "accepted"
    replay = post(env, path, payload, customer_csrf=True)
    assert replay.status_code == 200 and replay.json["estimate"]["idempotent_replay"] is True
    other_tenant = post(
        env,
        f"/b/other-identity/cliente/turnos/{appointment_id}/presupuesto",
        payload,
        customer_csrf=True,
    )
    assert other_tenant.status_code in {403, 404, 409}
