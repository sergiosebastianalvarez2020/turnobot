"""PostgreSQL contract for DOM-07.5 technical estimates."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from database import database as db
from services import domicilio_technical_visits as technical
from tests_pg._helpers import make_pg_proxy, seed_service

pytestmark = pytest.mark.pg_live


def test_dom075_estimate_versioning_and_customer_response(pg_pool, pg_seed, monkeypatch):
    business_id = pg_seed["business_id"]
    service_id = seed_service(pg_seed["url"], business_id, duration=30)
    with psycopg.connect(pg_seed["url"]) as conn:
        customer_id = conn.execute(
            "INSERT INTO customers(public_id,display_name,status) VALUES(%s,%s,'verified') RETURNING id",
            (f"dom075-{business_id}", "Technical customer"),
        ).fetchone()[0]
        appointment_id = conn.execute(
            "INSERT INTO appointments(customer_name,phone,service,appointment_date,appointment_time,"
            "appointment_end,duration,status,business_id,customer_id,modality) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,'confirmed',%s,%s,'domicilio') RETURNING id",
            (
                "Technical customer",
                "3838439000",
                "Servicio técnico",
                "2030-01-08",
                "09:00",
                "10:00",
                60,
                business_id,
                customer_id,
            ),
        ).fetchone()[0]
        conn.commit()

    monkeypatch.setattr(db, "get_backend", lambda: "postgresql")
    monkeypatch.setattr(technical, "get_connection", lambda: make_pg_proxy(pg_pool))
    conn = make_pg_proxy(pg_pool)
    try:
        visit_id = technical.record_diagnostic_visit(
            conn,
            business_id,
            appointment_id,
            customer_id,
            service_id,
            "El equipo se apaga luego de unos minutos.",
            2500,
            "ARS",
        )
        conn.commit()
    finally:
        conn.close()

    expires = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    estimate = technical.create_estimate(
        business_id,
        appointment_id,
        1,
        "Revisar placa y reemplazar componente.",
        [{"type": "labor", "description": "Diagnóstico", "quantity": "1.5", "unit_amount": "200"}],
        expires,
        90,
    )
    assert estimate["visit_id"] == visit_id
    assert estimate["total_cents"] == 30000
    accepted = technical.respond_to_estimate(
        business_id, appointment_id, customer_id, estimate["id"], "accept"
    )
    replay = technical.respond_to_estimate(
        business_id, appointment_id, customer_id, estimate["id"], "accept"
    )
    assert accepted["status"] == "accepted" and replay["idempotent_replay"] is True
    updated = technical.create_estimate(
        business_id,
        appointment_id,
        1,
        "Revisar placa, fuente y cableado.",
        [{"type": "labor", "description": "Trabajo", "quantity": 1, "unit_amount": "350"}],
        expires,
        120,
    )
    with psycopg.connect(pg_seed["url"]) as conn:
        rows = conn.execute(
            "SELECT status,total_cents FROM domicilio_technical_estimates "
            "WHERE business_id=%s AND visit_id=%s ORDER BY version",
            (business_id, visit_id),
        ).fetchall()
    assert rows == [("accepted", 30000), ("pending", 35000)]
    assert updated["version"] == 2

    def create_concurrently(_index):
        return technical.create_estimate(
            business_id,
            appointment_id,
            1,
            "Comprobar el sistema y documentar el resultado.",
            [{"type": "labor", "description": "Diagnóstico", "quantity": 1, "unit_amount": "75"}],
            expires,
            60,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        concurrent = list(executor.map(create_concurrently, (1, 2)))
    assert {row["version"] for row in concurrent} == {3, 4}
