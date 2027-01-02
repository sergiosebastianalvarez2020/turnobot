"""Cross-feature configuration checks for the five DOM-07 capabilities."""

import os
from contextlib import closing

import pytest

from database.database import get_connection
from services import (
    domicilio_booking,
    domicilio_confirmation_notices,
    domicilio_group_bookings,
    domicilio_preparation,
    domicilio_saved_addresses,
    domicilio_technical_visits,
)
from services.identity import config as identity_config

os.environ.setdefault("PYTHON_DOTENV_DISABLED", "1")

from tests.test_domicilio import _configure_agenda

pytestmark = pytest.mark.no_pg


def test_dom07_features_toggle_independently_and_compose(sqlite_temp_db, monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "dom076-location-key-is-for-tests-only-0001")
    service, mappings, _ = _configure_agenda(monkeypatch)
    with closing(get_connection()) as conn:
        customer_id = conn.execute(
            "INSERT INTO customers(public_id,display_name,status) VALUES('dom076-customer','Customer','verified') RETURNING id"
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(1,'Catamarca','Centro',500,'ARS')"
        )
        conn.execute(
            "INSERT INTO domicilio_saved_address_settings(business_id,enabled) VALUES(1,TRUE)"
        )
        conn.execute(
            "UPDATE business_settings SET customer_identity_enabled=TRUE WHERE business_id=1"
        )
        conn.commit()
    identity_config.save({"enabled": True})
    with closing(get_connection()) as conn:
        domicilio_saved_addresses.save_address(
            conn,
            1,
            int(customer_id),
            "Casa",
            {"locality": "Catamarca", "zone": "Centro", "street": "Secreta 12"},
            make_default=True,
        )
        conn.commit()
    domicilio_group_bookings.configure(1, mappings[0]["user_id"], True, 4)
    domicilio_preparation.configure(1, mappings[0]["user_id"], True, False)
    domicilio_preparation.save_item(1, None, int(service["id"]), "Dejar acceso al tablero.", 1)
    domicilio_technical_visits.configure_service(
        1, int(service["id"]), mappings[0]["user_id"], True, 2500, 60
    )
    domicilio_confirmation_notices.configure(1, mappings[0]["user_id"], True, 1440, "none")

    with closing(get_connection()) as conn:
        public = domicilio_booking.public_config(conn, 1)
        service_config = next(row for row in public["services"] if row["id"] == service["id"])
        assert public["group_booking"]["enabled"]
        assert service_config["technical_visit"]["enabled"]
        assert service_config["preparation_instructions"] == ["Dejar acceso al tablero."]
        assert domicilio_saved_addresses.enabled(conn, 1)
        assert domicilio_saved_addresses.list_addresses(conn, 1, int(customer_id))[0]["is_default"]
        assert domicilio_confirmation_notices.preferences(conn, 1)["enabled"]

    domicilio_group_bookings.configure(1, mappings[0]["user_id"], False, 4)
    with closing(get_connection()) as conn:
        public = domicilio_booking.public_config(conn, 1)
        service_config = next(row for row in public["services"] if row["id"] == service["id"])
        assert not public["group_booking"]["enabled"]
        assert service_config["technical_visit"]["enabled"]
        assert service_config["preparation_instructions"] == ["Dejar acceso al tablero."]
        assert domicilio_confirmation_notices.preferences(conn, 1)["enabled"]
        conn.execute(
            "UPDATE domicilio_saved_address_settings SET enabled=FALSE WHERE business_id=1"
        )
        conn.commit()
        assert not domicilio_saved_addresses.enabled(conn, 1)

    domicilio_preparation.configure(1, mappings[0]["user_id"], False, False)
    domicilio_technical_visits.configure_service(
        1, int(service["id"]), mappings[0]["user_id"], False, 2500, 60
    )
    domicilio_confirmation_notices.configure(1, mappings[0]["user_id"], False, 1440, "none")
    with closing(get_connection()) as conn:
        public = domicilio_booking.public_config(conn, 1)
        service_config = next(row for row in public["services"] if row["id"] == service["id"])
        assert service_config["technical_visit"] is None
        assert service_config["preparation_instructions"] == []
        assert not domicilio_saved_addresses.enabled(conn, 1)
        assert not domicilio_confirmation_notices.preferences(conn, 1)["enabled"]
