"""HTTP contracts for owner distance settings and a server calculated preview."""

import re
from contextlib import closing

import pytest
from werkzeug.security import generate_password_hash

import app as application
from database.database import get_connection
from database.seed_auth import provision_owner_from_bootstrap
from services import (
    domicilio_distance_pricing,
    domicilio_group_bookings,
    domicilio_preparation,
    domicilio_route_estimator,
)
from services.identity import config as identity_config
from tests.test_domicilio import _configure_agenda

pytestmark = pytest.mark.no_pg

SETTINGS_URL = "/admin/domicilio/tarifas/distancia"
PREVIEW_URL = SETTINGS_URL + "/vista-previa"
ROUTES_URL = "/admin/domicilio/estimacion-rutas"
ADDRESSES_URL = "/admin/domicilio/domicilios"


@pytest.fixture
def owner(sqlite_temp_db, monkeypatch):
    application.rate_limit_state.clear()
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-dom082-http-key-0123456789abcdef")
    _configure_agenda(monkeypatch)
    with closing(get_connection()) as conn:
        zone_id = conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency) "
            "VALUES(1,'Catamarca','Centro',800,'ARS') RETURNING id"
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO domicilio_pricing(business_id,tariff_mode,fixed_fee_cents,currency) "
            "VALUES(1,'fixed',500,'ARS')"
        )
        conn.commit()
    provision_owner_from_bootstrap(
        1, "pricing-http@example.test", generate_password_hash("test-password")
    )
    client = application.app.test_client()
    login_page = client.get("/login")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)
    response = client.post(
        "/login",
        data={
            "email": "pricing-http@example.test",
            "password": "test-password",
            "csrf_token": csrf,
        },
    )
    assert response.status_code == 302
    admin_page = client.get("/admin/domicilio")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', admin_page.text).group(1)
    return client, csrf, zone_id


def _form(csrf, zone_id, **overrides):
    data = {
        "csrf_token": csrf,
        "enabled": "1",
        "base_mode": "fixed",
        "fallback_policy": "zone",
        "zone_ids": str(zone_id),
        "included_km": "2",
        "rate_per_km": "2.50",
        "max_fee": "0",
        "origin_latitude": "-34.5",
        "origin_longitude": "-58.3",
    }
    data.update(overrides)
    return data


def test_owner_configures_distance_tariff_and_previews_server_total(owner):
    client, csrf, zone_id = owner
    response = client.post(SETTINGS_URL, data=_form(csrf, zone_id))
    assert response.status_code == 302
    with closing(get_connection()) as conn:
        saved = domicilio_distance_pricing.settings(conn, 1)
    assert saved["enabled"] is True
    assert saved["zone_ids"] == [zone_id]
    assert saved["included_meters"] == 2000
    assert saved["rate_cents_per_km"] == 250
    assert "-34.5" not in str(saved)
    preview = client.get(PREVIEW_URL, query_string={"zone_id": zone_id, "distance_km": "3.001"})
    assert preview.status_code == 200
    assert "ARS 7.51" in preview.text


@pytest.mark.parametrize(
    "changes",
    [
        {"enabled": "yes"},
        {"zone_ids": "invalid"},
        {"included_km": "NaN"},
        {"included_km": "-1"},
        {"included_km": "1001"},
        {"included_km": "0.0001"},
        {"rate_per_km": "Infinity"},
        {"rate_per_km": "-1"},
        {"rate_per_km": "1000001"},
        {"rate_per_km": "0.001"},
        {"max_fee": "-1"},
        {"max_fee": "1000001"},
        {"max_fee": "0.001"},
        {"base_mode": "unknown"},
        {"fallback_policy": "unknown"},
        {"origin_latitude": "not-a-coordinate"},
    ],
)
def test_owner_rejects_invalid_tariff_without_mutating_settings(owner, changes):
    client, csrf, zone_id = owner
    response = client.post(SETTINGS_URL, data=_form(csrf, zone_id, **changes))
    assert response.status_code == 400
    with closing(get_connection()) as conn:
        assert domicilio_distance_pricing.settings(conn, 1)["enabled"] is False


def test_tariff_requires_owner_session_and_csrf(owner):
    client, csrf, zone_id = owner
    assert client.post(SETTINGS_URL, data=_form("wrong", zone_id)).status_code == 400
    assert (
        client.post(
            SETTINGS_URL, data=_form(csrf, zone_id), headers={"Origin": "https://evil.example"}
        ).status_code
        == 403
    )
    stranger = application.app.test_client()
    assert stranger.post(SETTINGS_URL, data=_form(csrf, zone_id)).status_code in {302, 403}


def test_preview_rejects_unconfigured_and_invalid_distances(owner):
    client, csrf, zone_id = owner
    assert (
        client.get(PREVIEW_URL, query_string={"zone_id": zone_id, "distance_km": "2"}).status_code
        == 400
    )
    assert client.post(SETTINGS_URL, data=_form(csrf, zone_id)).status_code == 302
    for query in (
        {"zone_id": "invalid", "distance_km": "2"},
        {"zone_id": zone_id, "distance_km": "NaN"},
        {"zone_id": zone_id, "distance_km": "-1"},
        {"zone_id": zone_id + 999, "distance_km": "2"},
    ):
        assert client.get(PREVIEW_URL, query_string=query).status_code == 400


def test_owner_route_estimation_settings_validate_ttl_and_csrf(owner):
    client, csrf, _ = owner
    assert (
        client.post(
            ROUTES_URL, data={"csrf_token": csrf, "enabled": "1", "cache_ttl_seconds": "120"}
        ).status_code
        == 302
    )
    with closing(get_connection()) as conn:
        saved = domicilio_route_estimator.settings(conn, 1)
    assert saved["enabled"] is True
    assert saved["cache_ttl_seconds"] == 120
    for enabled, ttl in (("invalid", "120"), ("1", "x"), ("1", "59"), ("1", "3601")):
        response = client.post(
            ROUTES_URL, data={"csrf_token": csrf, "enabled": enabled, "cache_ttl_seconds": ttl}
        )
        assert response.status_code == 400
    assert (
        client.post(ROUTES_URL, data={"csrf_token": "invalid", "enabled": "0"}).status_code == 400
    )
    with closing(get_connection()) as conn:
        assert domicilio_route_estimator.settings(conn, 1) == saved


def test_saved_address_setting_requires_identity_and_valid_input(owner):
    client, csrf, _ = owner
    assert (
        client.post(ADDRESSES_URL, data={"csrf_token": csrf, "enabled": "bad"}).status_code == 400
    )
    assert client.post(ADDRESSES_URL, data={"csrf_token": csrf, "enabled": "1"}).status_code == 409
    identity_config.save({"enabled": True})
    with closing(get_connection()) as conn:
        conn.execute("UPDATE business_settings SET customer_identity_enabled=1 WHERE business_id=1")
        conn.commit()
    assert client.post(ADDRESSES_URL, data={"csrf_token": csrf, "enabled": "1"}).status_code == 302
    with closing(get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT enabled FROM domicilio_saved_address_settings WHERE business_id=1"
            ).fetchone()[0]
            == 1
        )
    assert (
        client.post(ADDRESSES_URL, data={"csrf_token": "invalid", "enabled": "0"}).status_code
        == 400
    )
    assert client.post(ADDRESSES_URL, data={"csrf_token": csrf, "enabled": "0"}).status_code == 302
    with closing(get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT enabled FROM domicilio_saved_address_settings WHERE business_id=1"
            ).fetchone()[0]
            == 0
        )


def test_owner_configures_group_and_preparation_without_crossing_features(owner):
    client, csrf, _ = owner
    group_url = "/admin/domicilio/grupal"
    preparation_url = "/admin/domicilio/preparacion"
    assert (
        client.post(
            group_url, data={"csrf_token": csrf, "enabled": "1", "max_participants": "3"}
        ).status_code
        == 302
    )
    assert (
        client.post(
            preparation_url, data={"csrf_token": csrf, "enabled": "1", "include_in_notices": "0"}
        ).status_code
        == 302
    )
    with closing(get_connection()) as conn:
        assert domicilio_group_bookings.settings(conn, 1)["max_participants"] == 3
        assert domicilio_preparation.settings(conn, 1)["enabled"] == 1
        assert domicilio_preparation.settings(conn, 1)["include_in_notices"] == 0
    for data in (
        {"enabled": "bad", "max_participants": "3"},
        {"enabled": "1", "max_participants": "11"},
    ):
        assert client.post(group_url, data={"csrf_token": csrf, **data}).status_code == 400
    for data in (
        {"enabled": "bad", "include_in_notices": "0"},
        {"enabled": "1", "include_in_notices": "bad"},
    ):
        assert client.post(preparation_url, data={"csrf_token": csrf, **data}).status_code == 400
    with closing(get_connection()) as conn:
        assert domicilio_group_bookings.settings(conn, 1)["max_participants"] == 3
        assert domicilio_preparation.settings(conn, 1)["include_in_notices"] == 0


def test_technical_visit_fee_is_server_validated(owner):
    client, csrf, _ = owner
    with closing(get_connection()) as conn:
        service_id = conn.execute(
            "SELECT id FROM services WHERE business_id=1 AND active=TRUE LIMIT 1"
        ).fetchone()[0]
    path = "/admin/domicilio/visitas-tecnicas"
    valid = {
        "csrf_token": csrf,
        "service_id": str(service_id),
        "enabled": "1",
        "visit_fee": "120.50",
        "duration_minutes": "60",
        "currency": "ARS",
    }
    assert client.post(path, data=valid).status_code == 302
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT visit_fee_cents,duration_minutes FROM domicilio_technical_visit_settings WHERE business_id=1 AND service_id=?",
            (service_id,),
        ).fetchone()
        assert tuple(row) == (12050, 60)
    for changed in (
        {"service_id": "bad"},
        {"enabled": "bad"},
        {"duration_minutes": "bad"},
        {"duration_minutes": "10"},
        {"visit_fee": "NaN"},
        {"visit_fee": "-1"},
        {"visit_fee": "1000000000"},
        {"currency": "X"},
    ):
        assert client.post(path, data={**valid, **changed}).status_code == 400
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT visit_fee_cents,duration_minutes FROM domicilio_technical_visit_settings WHERE business_id=1 AND service_id=?",
            (service_id,),
        ).fetchone()
        assert tuple(row) == (12050, 60)


def test_public_quote_uses_server_technical_fee_and_rejects_group_mix(owner):
    client, csrf, _ = owner
    with closing(get_connection()) as conn:
        service = conn.execute(
            "SELECT id,name FROM services WHERE business_id=1 AND active=TRUE LIMIT 1"
        ).fetchone()
    configured = client.post(
        "/admin/domicilio/visitas-tecnicas",
        data={
            "csrf_token": csrf,
            "service_id": str(service["id"]),
            "enabled": "1",
            "visit_fee": "120.50",
            "duration_minutes": "60",
            "currency": "ARS",
        },
    )
    assert configured.status_code == 302
    payload = {
        "service": service["name"],
        "location": {"locality": "Catamarca", "zone": "Centro", "reference": "Portón de prueba"},
        "technical_visit": True,
    }
    quote = client.post("/b/el-corte/api/domicilio/quote", json=payload)
    assert quote.status_code == 200, quote.text
    assert quote.json["service_cents"] == 12050
    assert quote.json["total_cents"] == quote.json["service_cents"] + quote.json["travel_cents"]
    assert quote.json["duration_minutes"] == 60
    assert quote.json["technical_visit"] is True
    combined = client.post(
        "/b/el-corte/api/domicilio/quote", json={**payload, "group_services": [service["name"]]}
    )
    assert combined.status_code == 400
    assert combined.json["success"] is False


def test_public_group_quote_uses_one_travel_fee_and_consecutive_duration(owner):
    client, _csrf_token, _ = owner
    with closing(get_connection()) as conn:
        services = conn.execute(
            "SELECT name,duration,price FROM services WHERE business_id=1 AND active=TRUE LIMIT 2"
        ).fetchall()
    assert len(services) == 2
    domicilio_group_bookings.configure(1, 1, True, 3)
    result = client.post(
        "/b/el-corte/api/domicilio/quote",
        json={
            "group_services": [row["name"] for row in services],
            "location": {
                "locality": "Catamarca",
                "zone": "Centro",
                "reference": "Portón de prueba",
            },
        },
    )
    assert result.status_code == 200, result.text
    assert result.json["participant_count"] == 2
    assert result.json["duration_minutes"] == sum(int(row["duration"]) for row in services)
    assert result.json["travel_cents"] == 500
    assert result.json["total_cents"] == result.json["service_cents"] + 500
