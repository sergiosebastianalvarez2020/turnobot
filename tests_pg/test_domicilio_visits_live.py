"""DOM-04 en PostgreSQL descartable; no envía avisos reales."""

from contextlib import closing

import psycopg
import pytest

from services import appointments, domicilio_booking, domicilio_visits
from tests_pg._helpers import make_pg_proxy
from tests_pg.test_domicilio_live import _configure_pg_agenda

pytestmark = pytest.mark.pg_live


def test_visit_notifications_are_tenant_scoped_and_revalidated(pg_pool, pg_seed, monkeypatch):
    business_id, _, mappings, day = _configure_pg_agenda(pg_seed, pg_pool, monkeypatch)
    monkeypatch.setattr(domicilio_visits, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-test-key-only-0123456789abcdef")
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "synthetic-test-key-only-0123456789abcdef")
    with psycopg.connect(pg_seed["url"]) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(%s,'Catamarca','Centro',700)",
            (business_id,),
        )
    location = {"locality": "Catamarca", "zone": "Centro", "reference": "Portón azul"}
    with closing(make_pg_proxy(pg_pool)) as conn:
        price = domicilio_booking.quote(conn, business_id, "Corte", location)["total_cents"]
    result = appointments.create_appointment(
        "Cliente DOM",
        "3838439621",
        "Corte",
        day,
        "11:00",
        business_id,
        email="cliente@example.test",
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=location,
        accepted_total_cents=price,
    )
    assert result["success"]
    appointment_id = result["appointment_id"]
    domicilio_visits.configure(business_id, 2, "both", "none")
    assert domicilio_visits.transition(business_id, appointment_id, 2, "en_route")["changed"]
    assert not domicilio_visits.transition(business_id, appointment_id, 2, "en_route")["changed"]
    with closing(make_pg_proxy(pg_pool)) as conn:
        task = dict(
            conn.execute(
                "SELECT * FROM notification_queue WHERE business_id=? AND idempotency_key=?",
                (business_id, f"domicilio:{appointment_id}:1:en_route"),
            ).fetchone()
        )
        assert domicilio_visits.validate_email_task(conn, task)[1] is None
        assert domicilio_visits.manual_whatsapp(conn, business_id, appointment_id)
        assert (
            domicilio_visits.validate_email_task(conn, {**task, "business_id": business_id + 1})[1]
            == "visit_not_active"
        )
    with psycopg.connect(pg_seed["url"]) as conn:
        conn.execute(
            "UPDATE appointments SET appointment_time='12:00' WHERE id=%s", (appointment_id,)
        )
    with closing(make_pg_proxy(pg_pool)) as conn:
        assert domicilio_visits.validate_email_task(conn, task)[1] == "visit_rescheduled"
        assert domicilio_visits.manual_whatsapp(conn, business_id, appointment_id) is None
    assert domicilio_visits.transition(business_id, appointment_id, 2, "en_route")["changed"]
    with closing(make_pg_proxy(pg_pool)) as conn:
        state = conn.execute(
            "SELECT visit_version FROM domicilio_visit_state WHERE appointment_id=?",
            (appointment_id,),
        ).fetchone()
        assert state["visit_version"] == 2
