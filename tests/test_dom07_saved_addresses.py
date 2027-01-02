"""Saved addresses remain encrypted, scoped and optional on SQLite."""

from contextlib import closing

import pytest

from database.database import get_connection
from services import appointments, domicilio_booking
from services import domicilio_saved_addresses as saved
from services.domicilio_booking import DomicilioBookingError
from tests.test_domicilio import _configure_agenda, _future_day


@pytest.mark.no_pg
def test_saved_address_scope_consent_and_defaults(sqlite_temp_db, monkeypatch):
    monkeypatch.setenv(
        "DOMICILIO_LOCATION_KEY", "test-only-location-key-with-at-least-32-characters"
    )
    monkeypatch.setattr("services.domicilio.feature_active", lambda *_: True)
    monkeypatch.setattr("database.customer_identity.is_identity_enabled", lambda *_: True)
    monkeypatch.setattr("services.identity.config.load", lambda *_: {"enabled": True})
    location = {"locality": "Catamarca", "zone": "Centro", "street": "Secreto 123"}
    with closing(get_connection()) as conn:
        customer = conn.execute(
            "INSERT INTO customers(public_id,status) VALUES('dom07-test','verified')"
        ).lastrowid
        other = conn.execute(
            "INSERT INTO customers(public_id,status) VALUES('dom07-other','verified')"
        ).lastrowid
        assert not saved.enabled(conn, 1)
        conn.execute(
            "INSERT INTO domicilio_saved_address_settings(business_id,enabled) VALUES(1,1)"
        )
        saved.save_address(conn, 1, customer, "Casa", location, make_default=True)
        conn.commit()
        rows = saved.list_addresses(conn, 1, customer)
        assert len(rows) == 1 and rows[0]["is_default"]
        assert rows[0]["location"]["street"] == "Secreto 123"
        assert saved.list_addresses(conn, 1, other) == []
        assert saved.get_address(conn, 1, other, rows[0]["id"]) is None
        stored = conn.execute(
            "SELECT location_encrypted FROM domicilio_saved_addresses WHERE id=?", (rows[0]["id"],)
        ).fetchone()[0]
        assert "Secreto 123" not in stored
        saved.save_address(conn, 1, customer, "Casa editada", location, address_id=rows[0]["id"])
        assert saved.list_addresses(conn, 1, customer)[0]["is_default"]
        with pytest.raises(DomicilioBookingError):
            saved.save_address(conn, 1, other, "Otro", location, address_id=rows[0]["id"])
        assert saved.delete_address(conn, 1, customer, rows[0]["id"])
        conn.commit()
        assert saved.list_addresses(conn, 1, customer) == []


@pytest.mark.no_pg
def test_reusing_address_requotes_and_preserves_booking(sqlite_temp_db, monkeypatch):
    service, mappings, hours = _configure_agenda(monkeypatch)
    monkeypatch.setenv(
        "DOMICILIO_LOCATION_KEY", "test-only-location-key-with-at-least-32-characters"
    )
    monkeypatch.setattr("database.customer_identity.is_identity_enabled", lambda *_: True)
    monkeypatch.setattr("services.identity.config.load", lambda *_: {"enabled": True})
    location = {"locality": "Catamarca", "zone": "Centro", "street": "Secreto 123"}
    with closing(get_connection()) as conn:
        customer = conn.execute(
            "INSERT INTO customers(public_id,status) VALUES('dom07-booking','verified')"
        ).lastrowid
        conn.execute(
            "INSERT INTO domicilio_saved_address_settings(business_id,enabled) VALUES(1,1)"
        )
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(1,'Catamarca','Centro',500)"
        )
        saved.save_address(conn, 1, customer, "Casa", location)
        address_id = saved.list_addresses(conn, 1, customer)[0]["id"]
        conn.commit()
        first_total = domicilio_booking.quote(conn, 1, service["name"], location)["total_cents"]
        conn.execute("UPDATE domicilio_zones SET fee_cents=900 WHERE business_id=1")
        conn.commit()
        selected = saved.get_address(conn, 1, customer, address_id)
        current_total = domicilio_booking.quote(conn, 1, service["name"], selected)["total_cents"]
        assert current_total == first_total + 400
        with pytest.raises(DomicilioBookingError):
            domicilio_booking.quote(conn, 1, service["name"], {**selected, "zone": "Fuera"})
    day = next(day for day, row in hours.items() if row["is_open"])
    rejected = appointments.create_appointment(
        "Cliente",
        "3838439700",
        service["name"],
        _future_day(day),
        str(hours[day]["morning_start"])[:5],
        1,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=selected,
        accepted_total_cents=1,
    )
    assert not rejected["success"]
    booking = appointments.create_appointment(
        "Cliente",
        "3838439701",
        service["name"],
        _future_day(day),
        str(hours[day]["morning_start"])[:5],
        1,
        resource_id=mappings[0]["resource_id"],
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=selected,
        accepted_total_cents=current_total,
    )
    assert booking["success"]
    with closing(get_connection()) as conn:
        assert saved.delete_address(conn, 1, customer, address_id)
        conn.commit()
        assert (
            domicilio_booking.private_detail(conn, 1, booking["appointment_id"])["location"][
                "street"
            ]
            == "Secreto 123"
        )
