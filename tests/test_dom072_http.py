"""Real HTTP session/CSRF boundaries for visit confirmation on SQLite."""

from contextlib import closing

import pytest

from tests.test_persistent_identity import (  # noqa: F401
    ORIGIN,
    db_connect,
    identity_env,
    login,
    post,
)

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("db_connect", ["sqlite", "postgresql"], indirect=True)
@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "csrf",
        "foreign_customer",
        "foreign_business",
        "cancelled",
        "rescheduled",
        "expired",
        "confirmed_rescheduled",
    ],
)
def test_confirmation_http(identity_env, monkeypatch, case):  # noqa: F811
    env = identity_env
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    login(env)
    with closing(env.connect()) as db:
        cid = db.execute("SELECT id FROM customers").fetchone()[0]
        db.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) VALUES(?,1,1,'ambas') RETURNING business_id",
            (env.bid,),
        )
        aid = db.execute(
            "INSERT INTO appointments(business_id,customer_id,customer_name,phone,service,appointment_date,appointment_time,appointment_end,duration,modality) "
            "VALUES(?,?,'Cliente','3838439222','Consulta','2031-02-05','09:00','09:30',30,'domicilio')",
            (env.bid, cid),
        ).lastrowid
        db.execute(
            "INSERT INTO domicilio_appointment_details(appointment_id,business_id,zone_name,locality,service_cents,travel_cents,total_cents,currency,duration_minutes,local_to_domicilio,domicilio_to_local,domicilio_to_domicilio,accepted_at) "
            "VALUES(?,?,'Centro','Catamarca',0,0,0,'ARS',30,0,0,0,CURRENT_TIMESTAMP)",
            (aid, env.bid),
        )
        db.execute(
            "INSERT INTO domicilio_visit_confirmations(appointment_id,business_id,customer_id,appointment_date,appointment_time) VALUES(?,?,?,'2031-02-05','09:00') RETURNING appointment_id",
            (aid, env.bid, cid),
        )
        if case == "foreign_customer":
            other = db.execute(
                "INSERT INTO customers(public_id) VALUES('foreign-confirmation')"
            ).lastrowid
            db.execute("UPDATE appointments SET customer_id=? WHERE id=?", (other, aid))
        if case == "cancelled":
            db.execute("UPDATE appointments SET status='cancelled' WHERE id=?", (aid,))
        if case in {"rescheduled", "confirmed_rescheduled"}:
            db.execute("UPDATE appointments SET appointment_time='10:00' WHERE id=?", (aid,))
        if case == "confirmed_rescheduled":
            db.execute(
                "UPDATE domicilio_visit_confirmations SET status='confirmed' WHERE appointment_id=?",
                (aid,),
            )
        if case == "expired":
            db.execute("UPDATE appointments SET appointment_date='2020-01-01' WHERE id=?", (aid,))
        db.commit()
    slug = "other-identity" if case == "foreign_business" else "identity"
    path = f"/b/{slug}/cliente/turnos/{aid}/confirmacion-visita"
    response = post(env, path, {"customer_id": cid}, customer_csrf=case != "csrf")
    if case == "valid":
        assert response.status_code == 200, response.text
        repeated = post(env, path, {}, customer_csrf=True)
        assert repeated.json == response.json
        assert env.client.get(path, base_url=ORIGIN).json == response.json
    else:
        assert response.status_code == (403 if case == "csrf" else 409), response.text
        if case != "csrf":
            assert env.client.get(path, base_url=ORIGIN).status_code == 404
