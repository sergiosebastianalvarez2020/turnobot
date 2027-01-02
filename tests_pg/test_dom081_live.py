"""Contratos DOM-08.1 sobre PostgreSQL descartable."""

from services import domicilio_route_estimator
from tests_pg._helpers import make_pg_proxy


def test_route_estimation_settings_default_disabled_and_cache_is_tenant_scoped(
    pg_pool, pg_seed, monkeypatch
):
    business_id = pg_seed["business_id"]
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    provider = domicilio_route_estimator.SimulatedRouteProvider()
    conn = make_pg_proxy(pg_pool)
    try:
        assert domicilio_route_estimator.settings(conn, business_id)["enabled"] is False
        with pg_pool.connection() as raw:
            raw.execute(
                "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) "
                "VALUES(%s,1,1,'ambas')",
                (business_id,),
            )
            raw.execute(
                "INSERT INTO domicilio_route_estimation_settings(business_id,enabled) VALUES(%s,TRUE)",
                (business_id,),
            )
        result = domicilio_route_estimator.estimate_route(
            conn,
            business_id,
            {"latitude": -34.6, "longitude": -58.4},
            {"latitude": -34.7, "longitude": -58.5},
            provider,
        )
        assert result is not None and result["distance_km"] > 0 and result["duration_minutes"] > 0
        assert (
            domicilio_route_estimator.estimate_minutes(
                conn,
                business_id + 10000,
                {"latitude": -34.6, "longitude": -58.4},
                {"latitude": -34.7, "longitude": -58.5},
                provider,
            )
            is None
        )
    finally:
        conn.close()
