"""Transaction-bound invalidation shared by public and admin appointment changes."""

from contextlib import closing

import pytest

from database.database import get_connection
from services.appointment_changes import enqueue_change

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("kind", ["appointment_cancelled", "appointment_rescheduled"])
@pytest.mark.parametrize("rollback", [False, True])
def test_change_invalidation_is_atomic(sqlite_temp_db, kind, rollback):
    with closing(get_connection()) as conn:
        customer = conn.execute(
            "INSERT INTO customers(public_id) VALUES('confirmation-test')"
        ).lastrowid
        appointment = conn.execute(
            "INSERT INTO appointments(business_id,customer_name,phone,service,appointment_date,"
            "appointment_time,appointment_end,duration) VALUES(1,'Cliente','3838439222','Corte',"
            "'2031-02-05','10:00','10:30',30)"
        ).lastrowid
        conn.execute(
            "INSERT INTO domicilio_visit_confirmations(appointment_id,business_id,customer_id,"
            "appointment_date,appointment_time,status) VALUES(?,1,?,'2031-02-05','09:00','confirmed')",
            (appointment, customer),
        )
        conn.commit()
        enqueue_change(conn, 1, appointment, kind, ("2031-02-05", "09:00"))
        assert conn.execute("SELECT count(*) FROM domicilio_visit_confirmations").fetchone()[0] == 0
        if rollback:
            conn.rollback()
        else:
            conn.commit()
        assert conn.execute("SELECT count(*) FROM domicilio_visit_confirmations").fetchone()[
            0
        ] == int(rollback)
