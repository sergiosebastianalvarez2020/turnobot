"""Server authority and idempotence for prior visit confirmations."""

from contextlib import closing

import pytest

from database.database import get_connection
from services import domicilio_visit_confirmations as confirmations

pytestmark = pytest.mark.no_pg


@pytest.fixture
def visit(sqlite_temp_db, monkeypatch):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    with closing(get_connection()) as conn:
        conn.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) "
            "VALUES(1,1,1,'ambas')"
        )
        customer_id = conn.execute(
            "INSERT INTO customers(public_id) VALUES('prior-confirmation-customer') RETURNING id"
        ).fetchone()["id"]
        other_id = conn.execute(
            "INSERT INTO customers(public_id) VALUES('other-confirmation-customer') RETURNING id"
        ).fetchone()["id"]
        appointment_id = conn.execute(
            "INSERT INTO appointments(business_id,customer_id,customer_name,phone,service,"
            "appointment_date,appointment_time,appointment_end,duration,modality) "
            "VALUES(1,?,'Cliente','3838439222','Consulta','2031-02-05','09:00','09:30',30,'domicilio') "
            "RETURNING id",
            (customer_id,),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO domicilio_appointment_details(appointment_id,business_id,zone_name,"
            "locality,service_cents,travel_cents,total_cents,currency,duration_minutes,"
            "local_to_domicilio,domicilio_to_local,domicilio_to_domicilio,accepted_at) "
            "VALUES(?,1,'Centro','Catamarca',0,0,0,'ARS',30,0,0,0,CURRENT_TIMESTAMP)",
            (appointment_id,),
        )
        conn.commit()
    return appointment_id, customer_id, other_id


def test_request_confirm_and_repeat_preserve_operational_status(visit):
    appointment_id, customer_id, _ = visit
    first = confirmations.request_confirmation(1, appointment_id, customer_id)
    assert first["status"] == "pending"
    assert confirmations.request_confirmation(1, appointment_id, customer_id) == first
    with closing(get_connection()) as conn:
        assert confirmations.get_confirmation(conn, 1, appointment_id, customer_id) == first
    confirmed = confirmations.confirm_attendance(1, appointment_id, customer_id)
    assert confirmed["status"] == "confirmed"
    assert confirmed["responded_at"]
    assert confirmations.confirm_attendance(1, appointment_id, customer_id) == confirmed
    with closing(get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT status FROM appointments WHERE id=?", (appointment_id,)
            ).fetchone()[0]
            == "confirmed"
        )


def test_request_and_confirmation_reject_other_customer_or_business(visit):
    appointment_id, customer_id, other_id = visit
    for business_id, requester in ((1, other_id), (999, customer_id)):
        with pytest.raises(ValueError, match="inexistente|autorizada"):
            confirmations.request_confirmation(business_id, appointment_id, requester)
        with pytest.raises(ValueError, match="inexistente|autorizada"):
            confirmations.confirm_attendance(business_id, appointment_id, requester)
        with closing(get_connection()) as conn:
            assert (
                confirmations.get_confirmation(conn, business_id, appointment_id, requester) is None
            )


def test_changed_or_cancelled_visit_cannot_reuse_confirmation(visit):
    appointment_id, customer_id, _ = visit
    with pytest.raises(ValueError, match="pendiente"):
        confirmations.confirm_attendance(1, appointment_id, customer_id)
    confirmations.request_confirmation(1, appointment_id, customer_id)
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE appointments SET appointment_time='10:00' WHERE id=?", (appointment_id,)
        )
        conn.commit()
        assert confirmations.get_confirmation(conn, 1, appointment_id, customer_id) is None
    with pytest.raises(ValueError, match="cambi"):
        confirmations.confirm_attendance(1, appointment_id, customer_id)
    with closing(get_connection()) as conn:
        conn.execute("UPDATE appointments SET status='cancelled' WHERE id=?", (appointment_id,))
        conn.commit()
    with pytest.raises(ValueError, match="inexistente|autorizada"):
        confirmations.request_confirmation(1, appointment_id, customer_id)
