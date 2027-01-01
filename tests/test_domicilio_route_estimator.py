import pytest

from services import domicilio_route_estimator as routes
from tests.test_domicilio import _configure_agenda, _future_day
from tests.test_domicilio import setup as domicilio_setup  # noqa: F401

pytestmark = pytest.mark.no_pg


@pytest.fixture
def route_setup(request):
    return request.getfixturevalue("domicilio_setup")


class FixedProvider:
    source = "simulated"

    def __init__(self, minutes=37):
        self.minutes = minutes
        self.calls = 0

    def estimate(self, origin, destination, *, timeout_seconds=2.0):
        self.calls += 1
        return 22000, self.minutes


def _enabled_connection(route_setup, monkeypatch):
    from database.database import get_connection

    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    conn = get_connection()
    conn.execute(
        "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) "
        "VALUES(1,1,1,'ambas')"
    )
    conn.execute("INSERT INTO domicilio_route_estimation_settings(business_id,enabled) VALUES(1,1)")
    conn.commit()
    return conn


def test_estimation_disabled_and_insufficient_coordinates_fall_back(route_setup, monkeypatch):
    from database.database import get_connection

    routes.clear_cache()
    conn = get_connection()
    assert (
        routes.estimate_minutes(
            conn, 1, {"latitude": 1, "longitude": 2}, {"latitude": 2, "longitude": 3}
        )
        is None
    )
    conn.close()
    conn = _enabled_connection(route_setup, monkeypatch)
    assert (
        routes.estimate_minutes(conn, 1, {"latitude": 1}, {"latitude": 2, "longitude": 3}) is None
    )
    conn.close()


def test_provider_timeout_or_invalid_result_falls_back(route_setup, monkeypatch):
    class TimeoutProvider:
        def estimate(self, origin, destination, *, timeout_seconds=2.0):
            raise TimeoutError("route provider timeout")

    routes.clear_cache()
    conn = _enabled_connection(route_setup, monkeypatch)
    locations = ({"latitude": -34.6, "longitude": -58.4}, {"latitude": -34.7, "longitude": -58.5})
    assert routes.estimate_minutes(conn, 1, *locations, provider=TimeoutProvider()) is None
    conn.close()


def test_cache_is_bounded_opaque_and_scoped_by_business(route_setup, monkeypatch):
    routes.clear_cache()
    conn = _enabled_connection(route_setup, monkeypatch)
    provider = FixedProvider()
    first = {"latitude": -34.6, "longitude": -58.4}
    second = {"latitude": -34.7, "longitude": -58.5}
    route = routes.estimate_route(conn, 1, first, second, provider)
    assert route == {
        "distance_meters": 22000,
        "distance_km": 22,
        "duration_minutes": 37,
        "source": "simulated",
    }
    assert routes.estimate_minutes(conn, 1, first, second, provider) == 37
    assert provider.calls == 1
    key = next(iter(routes._cache))
    assert "-34.60000" not in key and "-58.40000" not in key
    assert routes.estimate_minutes(conn, 2, first, second, provider) is None
    conn.close()


def test_configuration_requires_authorized_domicilio_and_valid_cache_ttl(route_setup, monkeypatch):
    from contextlib import closing

    from database.database import get_connection
    from services import domicilio

    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    with pytest.raises(ValueError, match="Domicilio autorizado y activo"):
        routes.configure(1, True, 900)
    _configure_agenda(monkeypatch)
    routes.configure(1, True, 60)
    with pytest.raises(ValueError, match="Configuración de estimación inválida"):
        routes.configure(1, True, 59)
    with closing(get_connection()) as conn:
        assert domicilio.feature_active(conn, 1)
        assert routes.settings(conn, 1) == {
            "enabled": True,
            "provider": "simulated",
            "cache_ttl_seconds": 60,
        }


def test_simulated_provider_returns_positive_distance_and_time():
    distance, minutes = routes.SimulatedRouteProvider().estimate((-34.6, -58.4), (-34.7, -58.5))
    assert distance > 0
    assert 1 <= minutes <= routes.MAX_ESTIMATE_MINUTES


def test_fixed_margin_remains_default_and_route_estimate_blocks_only_when_enabled(
    route_setup, monkeypatch
):
    from contextlib import closing

    from database import database as db
    from services import appointments, domicilio, domicilio_booking

    service, professionals, hours = _configure_agenda(
        monkeypatch, travel={"domicilio_to_domicilio": 10}
    )
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-route-test-key-0123456789abcdef")
    open_day = next(day for day, row in hours.items() if row["is_open"])
    day = _future_day(open_day)
    start = str(hours[open_day]["morning_start"])[:5]
    first_location = {
        "locality": "Catamarca",
        "zone": "Centro",
        "reference": "First",
        "latitude": -34.6,
        "longitude": -58.4,
    }
    second_location = {
        "locality": "Catamarca",
        "zone": "Centro",
        "reference": "Second",
        "latitude": -34.7,
        "longitude": -58.5,
    }
    with closing(db.get_connection()) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) VALUES(1,'Catamarca','Centro',0)"
        )
        conn.execute(
            "INSERT INTO domicilio_route_estimation_settings(business_id,enabled) VALUES(1,0)"
        )
        conn.commit()
        accepted_total = domicilio_booking.quote(conn, 1, service["name"], first_location)[
            "total_cents"
        ]
    resource_id = professionals[0]["resource_id"]
    first = appointments.create_appointment(
        "Route Client A",
        "3838439121",
        service["name"],
        day,
        start,
        1,
        resource_id=resource_id,
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=first_location,
        accepted_total_cents=accepted_total,
    )
    assert first["success"]
    second_start = appointments._to_hhmm(appointments._to_minutes(start) + 120)
    with closing(db.get_connection()) as conn:
        second_total = domicilio_booking.quote(conn, 1, service["name"], second_location)[
            "total_cents"
        ]
    second = appointments.create_appointment(
        "Route Client B",
        "3838439122",
        service["name"],
        day,
        second_start,
        1,
        resource_id=resource_id,
        enforce_contact_limit=False,
        modality="domicilio",
        domicilio_location=second_location,
        accepted_total_cents=second_total,
    )
    assert second["success"]
    next_start = appointments._to_hhmm(appointments._to_minutes(start) + 45)
    margin_slot = next_start
    with closing(db.get_connection()) as conn:
        assert not domicilio.travel_conflict(
            conn,
            1,
            resource_id,
            day,
            margin_slot,
            appointments._to_hhmm(appointments._to_minutes(margin_slot) + 30),
            "domicilio",
            candidate_location=second_location,
        )
    with closing(db.get_connection()) as conn:
        conn.execute("UPDATE domicilio_route_estimation_settings SET enabled=1 WHERE business_id=1")
        conn.commit()
    with closing(db.get_connection()) as conn:
        assert domicilio.travel_conflict(
            conn,
            1,
            resource_id,
            day,
            margin_slot,
            appointments._to_hhmm(appointments._to_minutes(margin_slot) + 30),
            "domicilio",
            candidate_location=second_location,
        )
        assert appointments._find_reschedule_overlap(
            conn,
            1,
            second["appointment_id"],
            day,
            margin_slot,
            appointments._to_hhmm(appointments._to_minutes(margin_slot) + 30),
            resource_id,
            "domicilio",
        )
