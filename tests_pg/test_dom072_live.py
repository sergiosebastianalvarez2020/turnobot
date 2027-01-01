"""DOM-07.2 migrations, confirmations and stale notices on disposable PostgreSQL."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import psycopg
import pytest

from database.pg_migrator import run_migrations
from services import appointments, domicilio_booking
from services import domicilio_confirmation_notices as notices
from services import domicilio_visit_confirmations as confirmations
from services.domicilio_visits import NOTICE_LIFETIME, _expires_at
from services.identity import config
from services.queue_worker import _dispatch_email
from tests_pg._helpers import (
    build_test_db_conninfo,
    create_test_database,
    drop_test_database,
    make_pg_proxy,
    new_db_name,
)
from tests_pg.test_domicilio_live import _configure_pg_agenda

pytestmark = pytest.mark.pg_live


def test_dom072_versioned_migrations(pg_enabled):
    name = new_db_name()
    create_test_database(pg_enabled, name)
    try:
        url = build_test_db_conninfo(pg_enabled, name)
        assert run_migrations(url).current_version == 43
        second = run_migrations(url)
        assert second.current_version == 43 and not second.applied
        with psycopg.connect(url) as conn:
            assert (
                conn.execute(
                    "SELECT count(*) FROM schema_migrations WHERE version IN (36,37)"
                ).fetchone()[0]
                == 2
            )
    finally:
        drop_test_database(pg_enabled, name)


def test_confirmation_migrations_and_stale_notices(pg_pool, pg_seed, monkeypatch):
    bid, _, mappings, day = _configure_pg_agenda(pg_seed, pg_pool, monkeypatch)
    for module in (notices, confirmations, config):
        monkeypatch.setattr(module, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-test-key-only-0123456789abcdef")
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "synthetic-test-key-only-0123456789abcdef")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://turnobot.test")
    config.save({"enabled": True})
    with psycopg.connect(pg_seed["url"]) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM information_schema.columns WHERE table_name='domicilio_visit_confirmations' AND column_name='notice_key'"
            ).fetchone()[0]
            == 1
        )
        cid = conn.execute(
            "INSERT INTO customers(public_id,status) VALUES('dom072-pg','verified') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) VALUES(%s,'Catamarca','Centro',700)",
            (bid,),
        )
    location = {"locality": "Catamarca", "zone": "Centro", "reference": "Portón azul"}
    with closing(make_pg_proxy(pg_pool)) as conn:
        price = domicilio_booking.quote(conn, bid, "Corte", location)["total_cents"]
    booked = appointments.create_appointment(
        "Cliente",
        "3838439621",
        "Corte",
        day,
        "11:00",
        bid,
        email="synthetic@example.test",
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=location,
        accepted_total_cents=price,
    )
    assert booked["success"], booked
    aid = booked["appointment_id"]
    token = booked["management_token"]
    with closing(make_pg_proxy(pg_pool)) as conn:
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled=TRUE WHERE business_id=?",
            (bid,),
        )
        conn.execute(
            "UPDATE appointments SET customer_id=? WHERE id=? AND business_id=?", (cid, aid, bid)
        )
        conn.commit()
        row = conn.execute("SELECT * FROM appointments WHERE id=?", (aid,)).fetchone()
        start = _expires_at(conn, bid, row) - NOTICE_LIFETIME

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (start - timedelta(minutes=30)).astimezone(tz or UTC)

    monkeypatch.setattr(notices, "datetime", Clock)
    notices.configure(bid, 1, True, 60, "both")
    assert notices.generate_for_visit(bid, aid)
    assert notices.generate_for_visit(bid, aid)
    with closing(make_pg_proxy(pg_pool)) as conn:
        tasks = conn.execute(
            "SELECT * FROM notification_queue WHERE notification_type='domicilio_confirmation' AND business_id=?",
            (bid,),
        ).fetchall()
        assert len(tasks) == 1
        old = dict(tasks[0])
        assert notices.validate_email_task(conn, old)[1] is None
        assert notices.manual_whatsapp(conn, bid, aid)
    failed = appointments.reschedule_appointment(
        aid, day, "03:00", None, bid, management_token=token
    )
    assert not failed["success"]
    with closing(make_pg_proxy(pg_pool)) as conn:
        assert confirmations.get_confirmation(conn, bid, aid, cid)["status"] == "pending"
    moved = appointments.reschedule_appointment(
        aid, day, "12:00", None, bid, management_token=token
    )
    assert moved["success"], moved
    with closing(make_pg_proxy(pg_pool)) as conn:
        assert confirmations.get_confirmation(conn, bid, aid, cid) is None
        sent = []
        monkeypatch.setattr(
            "services.notifications._send_email", lambda *args: (sent.append(args) or True, None)
        )
        assert _dispatch_email(conn, old)[0] is False
        assert sent == []
    # The new slot starts one hour later: advance the simulated clock into
    # its reminder window before requesting the replacement notification.
    start += timedelta(hours=1)
    assert notices.generate_for_visit(bid, aid)
    with closing(make_pg_proxy(pg_pool)) as conn:
        new = dict(
            conn.execute(
                "SELECT * FROM notification_queue WHERE business_id=? AND notification_type='domicilio_confirmation' ORDER BY id DESC",
                (bid,),
            ).fetchone()
        )
        assert new["idempotency_key"] != old["idempotency_key"]
        first = confirmations.confirm_for_principal(
            conn, bid, aid, SimpleNamespace(customer_id=cid)
        )
        second = confirmations.confirm_for_principal(
            conn, bid, aid, SimpleNamespace(customer_id=cid)
        )
        assert first == second and first["status"] == "confirmed"
        assert (
            conn.execute(
                "SELECT count(*) FROM domicilio_visit_state WHERE appointment_id=?", (aid,)
            ).fetchone()[0]
            == 0
        )
        conn.rollback()
        assert _dispatch_email(conn, new)[0] is False
    assert appointments.cancel_appointment(aid, None, bid, management_token=token)
    with closing(make_pg_proxy(pg_pool)) as conn:
        assert confirmations.get_confirmation(conn, bid, aid, cid) is None
        assert (
            conn.execute(
                "SELECT count(*) FROM domicilio_visit_confirmations WHERE appointment_id=?", (aid,)
            ).fetchone()[0]
            == 0
        )
