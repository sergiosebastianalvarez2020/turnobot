"""Pruebas locales del circuito administrativo global de métricas A-11.56."""

from __future__ import annotations

import pytest
from flask import Flask

from database import pg_pool
from database.metrics_admin import run_admin_metrics
from routes import register_superadmin
from routes import superadmin as superadmin_routes

pytestmark = pytest.mark.no_pg

ADMIN_DSN = "postgresql://turnobot_metrics_admin_ro:secret@localhost:5432/turnobot"
BUSINESS_DSN = "postgresql://turnobot_metrics_business_ro:secret@localhost:5432/turnobot"


def test_admin_dsn_is_required_and_never_falls_back():
    with pytest.raises(pg_pool.MetricsAdminPoolConfigError, match="no está definida"):
        pg_pool.resolve_metrics_admin_pg_url(environ={"DATABASE_URL": BUSINESS_DSN})


@pytest.mark.parametrize(
    "url",
    [
        "mysql://turnobot_metrics_admin_ro:secret@localhost/turnobot",
        "postgresql://other_role:secret@localhost/turnobot",
        "postgresql:///turnobot",
        "postgresql://turnobot_metrics_admin_ro@localhost:notaport/turnobot",
    ],
)
def test_admin_dsn_rejects_invalid_scheme_host_port_or_role(url):
    with pytest.raises(pg_pool.MetricsAdminPoolConfigError):
        pg_pool.resolve_metrics_admin_pg_url(environ={pg_pool.METRICS_ADMIN_PG_URL_ENV: url})


@pytest.mark.parametrize(
    "other_env", ["DATABASE_URL", pg_pool.METRICS_PG_URL_ENV, pg_pool.METRICS_BUSINESS_PG_URL_ENV]
)
def test_admin_dsn_cannot_be_reused_by_another_metrics_circuit(other_env):
    with pytest.raises(pg_pool.MetricsAdminPoolConfigError, match="no puede ser idéntica"):
        pg_pool.resolve_metrics_admin_pg_url(
            environ={pg_pool.METRICS_ADMIN_PG_URL_ENV: ADMIN_DSN, other_env: ADMIN_DSN}
        )


def test_business_dsn_cannot_reuse_the_admin_dsn():
    with pytest.raises(pg_pool.MetricsBusinessPoolConfigError, match="rol administrativo"):
        pg_pool.resolve_metrics_business_pg_url(
            environ={
                pg_pool.METRICS_BUSINESS_PG_URL_ENV: ADMIN_DSN,
                pg_pool.METRICS_ADMIN_PG_URL_ENV: ADMIN_DSN,
            }
        )


def test_admin_pool_factory_uses_own_name_and_hard_limits(monkeypatch):
    captured = {}
    marker = object()

    def fake_pool(**kwargs):
        captured.update(kwargs)
        return marker

    monkeypatch.setattr(pg_pool.psycopg_pool, "ConnectionPool", fake_pool)
    assert pg_pool.create_metrics_admin_pg_pool(ADMIN_DSN, open=False) is marker
    assert captured["conninfo"] == ADMIN_DSN
    assert captured["min_size"] == 0
    assert captured["max_size"] == 2
    assert captured["open"] is False
    assert captured["configure"] is pg_pool.configure_metrics_session
    assert captured["kwargs"]["application_name"] == "turnobot-metrics-admin-ro"


def test_admin_pool_init_is_idempotent_and_rejects_business_dsn(monkeypatch):
    class Pool:
        def close(self, timeout=5.0):
            self.closed = True

    pool = Pool()
    created = []
    monkeypatch.setattr(pg_pool, "_metrics_admin_pool", None)
    monkeypatch.setattr(pg_pool, "_metrics_admin_pool_conninfo", None)
    monkeypatch.setattr(pg_pool, "_metrics_admin_atexit_registered", True)
    monkeypatch.setattr(
        pg_pool, "create_metrics_admin_pg_pool", lambda *a, **k: created.append(1) or pool
    )
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:secret@localhost:5432/turnobot")
    monkeypatch.setenv(pg_pool.METRICS_BUSINESS_PG_URL_ENV, BUSINESS_DSN)
    monkeypatch.setenv(pg_pool.METRICS_PG_URL_ENV, "")

    first = pg_pool.init_metrics_admin_pg_pool(ADMIN_DSN, open=False)
    second = pg_pool.init_metrics_admin_pg_pool(ADMIN_DSN, open=False)
    assert first is second is pool
    assert created == [1]
    assert pg_pool.get_metrics_admin_pg_pool() is pool

    monkeypatch.setenv(pg_pool.METRICS_BUSINESS_PG_URL_ENV, ADMIN_DSN)
    with pytest.raises(
        pg_pool.MetricsAdminPoolConfigError, match="TURNOBOT_METRICS_BUSINESS_PG_URL"
    ):
        pg_pool.init_metrics_admin_pg_pool(ADMIN_DSN, open=False)


def test_superadmin_metrics_rejects_direct_or_business_only_session(monkeypatch):
    app = Flask(__name__)
    app.secret_key = "test-only"
    register_superadmin.register(app)
    monkeypatch.setattr(
        superadmin_routes,
        "init_metrics_admin_pg_pool",
        lambda: pytest.fail("pool must not be opened"),
        raising=False,
    )

    client = app.test_client()
    response = client.get("/superadmin/metricas?business_id=17")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/superadmin/login")
    with client.session_transaction() as session:
        session["business_id"] = 17
        session["user_id"] = 99
    response = client.get("/superadmin/metricas?business_id=17")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/superadmin/login")


def _authed_platform_client(monkeypatch):
    from application import platform

    app = Flask(__name__)
    app.secret_key = "test-only"
    register_superadmin.register(app)
    monkeypatch.setattr(
        platform,
        "get_platform_user_by_id",
        lambda user_id: {
            "id": user_id,
            "email": "root@test",
            "display_name": "Root",
            "active": True,
        },
    )
    monkeypatch.setattr(platform, "_hash_session_token", lambda token: "hashed-platform-token")
    monkeypatch.setattr(platform, "_now_iso", lambda: "2026-12-13T00:00:00Z")
    monkeypatch.setattr(platform, "is_platform_session_valid", lambda *args: True)
    client = app.test_client()
    with client.session_transaction() as session:
        session["platform_user_id"] = 7
        session["platform_session_token"] = "platform-token"
    return client


def test_superadmin_metrics_returns_only_aggregates_for_authenticated_platform_user(monkeypatch):
    client = _authed_platform_client(monkeypatch)

    class Conn:
        def execute(self, sql):
            class C:
                description = [
                    ("total_appointments",),
                    ("businesses_with_appointments",),
                    ("suppression_threshold",),
                ]

                def fetchall(self_inner):
                    if "v_global_summary" in sql:
                        return [(10, 4, 3)]
                    return []

            return C()

    class Pool:
        def connection(self):
            class Ctx:
                def __enter__(self_inner):
                    return Conn()

                def __exit__(self_inner, *args):
                    return False

            return Ctx()

    monkeypatch.setattr(
        superadmin_routes, "init_metrics_admin_pg_pool", lambda: Pool(), raising=False
    )
    monkeypatch.setattr(
        "database.metrics_admin.ADMIN_METRICS_VIEWS",
        (("global_summary", "SELECT * FROM metrics_admin.v_global_summary"),),
    )
    response = client.get("/superadmin/metricas?business_id=999")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert body["status"] == "ok"
    assert body["suppression_threshold"] == 3
    assert "business_id=999" not in str(body)
    row = body["metrics"]["global_summary"]["rows"][0]
    assert row["total_appointments"] == 10
    assert "customer_name" not in str(body).lower()
    assert "phone" not in str(body).lower()


def test_superadmin_metrics_fails_closed_when_admin_dsn_missing(monkeypatch):
    client = _authed_platform_client(monkeypatch)
    monkeypatch.setattr(
        superadmin_routes,
        "init_metrics_admin_pg_pool",
        lambda: (_ for _ in ()).throw(
            pg_pool.MetricsAdminPoolConfigError("TURNOBOT_METRICS_ADMIN_PG_URL no está definida")
        ),
        raising=False,
    )
    response = client.get("/superadmin/metricas")

    assert response.status_code == 503
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert body["status"] == "unavailable"
    assert "no disponibles" in body["error"].lower()
    assert "secret" not in str(body).lower()


def test_superadmin_metrics_rejects_revoked_platform_session(monkeypatch):
    from application import platform

    app = Flask(__name__)
    app.secret_key = "test-only"
    register_superadmin.register(app)
    monkeypatch.setattr(
        platform,
        "get_platform_user_by_id",
        lambda user_id: {
            "id": user_id,
            "email": "root@test",
            "display_name": "Root",
            "active": True,
        },
    )
    monkeypatch.setattr(platform, "_hash_session_token", lambda token: "revoked-hash")
    monkeypatch.setattr(platform, "_now_iso", lambda: "2026-12-13T00:00:00Z")
    monkeypatch.setattr(platform, "is_platform_session_valid", lambda *args: False)
    monkeypatch.setattr(
        superadmin_routes,
        "init_metrics_admin_pg_pool",
        lambda: pytest.fail("revoked platform sessions must not open the pool"),
        raising=False,
    )
    client = app.test_client()
    with client.session_transaction() as session:
        session["platform_user_id"] = 7
        session["platform_session_token"] = "old-token"

    response = client.get("/superadmin/metricas")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/superadmin/login")


def test_run_admin_metrics_sanitizes_forbidden_columns():
    class Cursor:
        description = [("status_bucket",), ("appointment_count",), ("business_id",), ("phone",)]

        def fetchall(self):
            return [("confirmed", 5, 99, "555")]

    class Conn:
        def execute(self, sql):
            return Cursor()

    payload = run_admin_metrics(Conn(), generated_at=None)
    row = payload["metrics"]["global_summary"]["rows"][0]
    assert row == {"status_bucket": "confirmed", "appointment_count": 5}
    assert payload["suppression_threshold"] == 3


def test_admin_role_script_requires_explicit_target_and_n3_suppression():
    from pathlib import Path

    sql = Path("scripts/provision_metrics_admin_ro.sql").read_text(encoding="utf-8").lower()
    assert "on_error_stop" in sql
    assert "target_db" in sql
    assert "umbral mínimo n=3" in sql
    assert "metrics_admin.v_global_summary" in sql
    assert "create role turnobot_metrics_admin_ro" in sql
    assert "grant select on metrics_admin.v_global_summary to turnobot_metrics_admin_ro" in sql
    assert (
        "revoke all privileges on table public.appointments from turnobot_metrics_admin_ro" in sql
    )
    assert "raise exception 'a-11.56 blocked" not in sql
