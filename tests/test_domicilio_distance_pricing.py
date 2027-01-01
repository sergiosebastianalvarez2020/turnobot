"""Tarifa por distancia contra SQLite temporal."""

from contextlib import closing
from decimal import Decimal

import pytest

from database import database as db
from services import domicilio_booking, domicilio_distance_pricing, domicilio_route_estimator
from tests.test_domicilio import _configure_agenda, _future_day
from tests.test_domicilio import setup as domicilio_setup  # noqa: F401

pytestmark = pytest.mark.no_pg


@pytest.fixture
def route_setup(request):
    return request.getfixturevalue("domicilio_setup")


def _configure(monkeypatch, fallback="zone", base_mode="fixed", max_fee=0, origin=None):
    service, mappings, hours = _configure_agenda(monkeypatch)
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "dom08-2-test-key-0123456789abcdef")
    location = {
        "locality": "Catamarca",
        "zone": "Centro",
        "reference": "Puerta de prueba",
        "latitude": "-34.60",
        "longitude": "-58.40",
    }
    with closing(db.get_connection()) as conn:
        zone_id = conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(1,'Catamarca','Centro',800,'ARS') RETURNING id"
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO domicilio_pricing(business_id,tariff_mode,fixed_fee_cents,currency) "
            "VALUES(1,'fixed',500,'ARS')"
        )
        conn.commit()
    domicilio_route_estimator.configure(1, True)
    domicile_origin = origin or {"latitude": "-34.5", "longitude": "-58.3"}
    domicilio_distance_pricing.configure(
        1, 1, True, base_mode, 2000, 250, max_fee, fallback, [zone_id], domicile_origin
    )
    return service, mappings[0]["resource_id"], hours, zone_id, location


def _mock_route(monkeypatch, distance_meters=3001, source="authorized_external"):
    seen = []

    def estimate(connection, business_id, origin, destination):
        seen.append((business_id, origin, destination))
        return {
            "distance_meters": distance_meters,
            "distance_km": float(Decimal(distance_meters) / Decimal(1000)),
            "duration_minutes": 20,
            "source": source,
        }

    monkeypatch.setattr(domicilio_route_estimator, "estimate_route", estimate)
    return seen


def test_distance_fee_uses_included_distance_ceiling_and_single_base(route_setup, monkeypatch):
    _service, _resource, _hours, _zone, location = _configure(monkeypatch)
    seen = _mock_route(monkeypatch)
    with closing(db.get_connection()) as conn:
        quote = domicilio_booking.quote(conn, 1, "Corte", location)
    assert quote["travel_cents"] == 751  # $5.00 base + ceil(1.001 km * $2.50)
    assert quote["distance_quote"]["billed"] is True
    assert quote["distance_quote"]["distance_fee_cents"] == 251
    assert quote["distance_quote"]["origin_kind"] == "business_location"
    assert quote["distance_quote"]["destination_kind"] == "customer_location"
    assert seen[0][1] == {"latitude": "-34.5", "longitude": "-58.3"}
    with closing(db.get_connection()) as conn:
        assert "-34.5" not in str(domicilio_distance_pricing.settings(conn, 1))


def test_zone_base_and_max_cap_do_not_add_zone_twice(route_setup, monkeypatch):
    _service, _resource, _hours, _zone, location = _configure(
        monkeypatch, base_mode="zone", max_fee=900
    )
    _mock_route(monkeypatch)
    with closing(db.get_connection()) as conn:
        quote = domicilio_booking.quote(conn, 1, "Corte", location)
    assert quote["distance_quote"]["base_fee_cents"] == 800
    assert quote["distance_quote"]["distance_fee_cents"] == 251
    assert quote["travel_cents"] == 900


def test_distance_pricing_disabled_keeps_the_existing_fixed_tariff(route_setup, monkeypatch):
    _service, _resource, _hours, _zone, location = _configure(monkeypatch)
    with closing(db.get_connection()) as conn:
        conn.execute("UPDATE domicilio_distance_pricing SET enabled=0 WHERE business_id=1")
        conn.commit()
        quote = domicilio_booking.quote(conn, 1, "Corte", location)
    assert quote["travel_cents"] == 500
    assert "distance_quote" not in quote


def test_missing_route_uses_the_selected_fallback_without_billing(route_setup, monkeypatch):
    _service, _resource, _hours, _zone, location = _configure(monkeypatch, fallback="zone")
    monkeypatch.setattr(domicilio_route_estimator, "estimate_route", lambda *_args: None)
    with closing(db.get_connection()) as conn:
        quote = domicilio_booking.quote(conn, 1, "Corte", location)
    assert quote["travel_cents"] == 800
    assert quote["distance_quote"]["estimation_source"] == "unavailable"
    assert quote["distance_quote"]["billed"] is False
    assert quote["distance_quote"]["fallback_applied"] is True


@pytest.mark.parametrize("fallback,expected", [("fixed", 500), ("zone", 800)])
def test_simulated_distance_uses_configured_fallback_and_is_not_billed(
    route_setup, monkeypatch, fallback, expected
):
    _service, _resource, _hours, _zone, location = _configure(monkeypatch, fallback=fallback)
    _mock_route(monkeypatch, source="simulated")
    with closing(db.get_connection()) as conn:
        quote = domicilio_booking.quote(conn, 1, "Corte", location)
    assert quote["travel_cents"] == expected
    assert quote["distance_quote"]["billed"] is False
    assert quote["distance_quote"]["estimation_source"] == "simulated"
    assert quote["distance_quote"]["fallback_applied"] is True


def test_manual_fallback_rejects_missing_or_simulated_distance(route_setup, monkeypatch):
    _service, _resource, _hours, _zone, location = _configure(monkeypatch, fallback="manual")
    _mock_route(monkeypatch, source="simulated")
    with closing(db.get_connection()) as conn:
        with pytest.raises(domicilio_booking.DomicilioBookingError, match="cotización manual"):
            domicilio_booking.quote(conn, 1, "Corte", location)


def test_invalid_and_cross_business_zone_configuration_is_rejected(route_setup, monkeypatch):
    service, _mappings, _hours = _configure_agenda(monkeypatch)
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "dom08-2-test-key-0123456789abcdef")
    with pytest.raises(ValueError, match="zona"):
        domicilio_distance_pricing.configure(1, 1, True, "zone", 0, 0, 0, "manual", [], None)
    with closing(db.get_connection()) as conn:
        foreign_zone = conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(2,'Otra','Ajena',100) RETURNING id"
        ).fetchone()["id"]
        conn.commit()
    with pytest.raises(ValueError, match="pertenece a otro comercio"):
        domicilio_distance_pricing.configure(
            1,
            1,
            True,
            "zone",
            0,
            0,
            0,
            "manual",
            [foreign_zone],
            {"latitude": -34.5, "longitude": -58.3},
        )
    with pytest.raises(ValueError, match="Importe por kilómetro"):
        domicilio_distance_pricing.configure(1, 1, False, "zone", 0, -1, 0, "manual", [])


def test_quote_snapshot_and_reprice_require_acceptance_after_total_changes(
    route_setup, monkeypatch
):
    service, resource_id, hours, _zone, location = _configure(monkeypatch)
    _mock_route(monkeypatch)
    day_key = next(day for day, row in hours.items() if row["is_open"])
    day = _future_day(day_key)
    start = str(hours[day_key]["morning_start"])[:5]
    with closing(db.get_connection()) as conn:
        quote = domicilio_booking.quote(conn, 1, service["name"], location)
    from services import appointments

    created = appointments.create_appointment(
        "Distance Customer",
        "3838439151",
        service["name"],
        day,
        start,
        1,
        resource_id=resource_id,
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=location,
        accepted_total_cents=quote["total_cents"],
    )
    assert created["success"]
    with closing(db.get_connection()) as conn:
        snapshot = conn.execute(
            "SELECT estimation_source,billed,travel_fee_cents FROM domicilio_distance_quote_snapshots "
            "WHERE business_id=1 AND appointment_id=?",
            (created["appointment_id"],),
        ).fetchone()
        assert snapshot["estimation_source"] == "authorized_external"
        assert snapshot["billed"] == 1
        assert snapshot["travel_fee_cents"] == quote["travel_cents"]
        conn.execute(
            "UPDATE domicilio_distance_pricing SET rate_cents_per_km=500 WHERE business_id=1"
        )
        conn.commit()
        with pytest.raises(domicilio_booking.DomicilioBookingError, match="price_changed"):
            domicilio_booking.reprice_existing(conn, 1, created["appointment_id"], service["name"])
        updated = domicilio_booking.reprice_existing(
            conn,
            1,
            created["appointment_id"],
            service["name"],
            accepted_total_cents=quote["service_cents"] + 1001,
        )
        assert updated["total_cents"] == quote["service_cents"] + 1001
