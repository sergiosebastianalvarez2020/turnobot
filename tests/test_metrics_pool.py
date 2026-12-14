"""Tests unitarios del pool/DSN independiente de métricas (A-11.45 / C4)."""

from __future__ import annotations

import pytest

import database.pg_pool as pg_pool
from database.pg_pool import (
    METRICS_APPLICATION_NAME,
    METRICS_PG_URL_ENV,
    MetricsPoolConfigError,
    close_metrics_pg_pool,
    configure_metrics_session,
    create_metrics_pg_pool,
    get_metrics_pg_pool,
    init_metrics_pg_pool,
    resolve_metrics_pg_url,
)

pytestmark = pytest.mark.no_pg

APP_URL = "postgresql://app_user:app_secret@localhost:5432/turnobot"
METRICS_URL = "postgresql://turnobot_metrics_ro:metrics_secret@localhost:5432/turnobot"


class _FakeConn:
    def __init__(self) -> None:
        self.autocommit = False
        self.executed: list[tuple[str, object]] = []

    def execute(self, query: str, params: object = None) -> None:
        self.executed.append((query, params))


@pytest.fixture(autouse=True)
def _clean_metrics_pool():
    close_metrics_pg_pool()
    yield
    close_metrics_pg_pool()


def test_missing_dsn_is_controlled_error_and_no_pool(monkeypatch):
    monkeypatch.delenv(METRICS_PG_URL_ENV, raising=False)
    monkeypatch.setenv("DATABASE_URL", APP_URL)

    with pytest.raises(MetricsPoolConfigError, match="no está definida"):
        resolve_metrics_pg_url()

    assert get_metrics_pg_pool() is None
    with pytest.raises(MetricsPoolConfigError):
        init_metrics_pg_pool(open=False)
    assert get_metrics_pg_pool() is None


def test_metrics_dsn_identical_to_app_is_rejected():
    environ = {METRICS_PG_URL_ENV: APP_URL, "DATABASE_URL": APP_URL}

    with pytest.raises(MetricsPoolConfigError, match="idéntica a DATABASE_URL"):
        resolve_metrics_pg_url(environ)


def test_metrics_dsn_normalized_identical_to_app_is_rejected():
    environ = {
        METRICS_PG_URL_ENV: APP_URL.replace("postgresql://", "postgres://"),
        "DATABASE_URL": APP_URL,
    }

    with pytest.raises(MetricsPoolConfigError, match="idéntica a DATABASE_URL"):
        resolve_metrics_pg_url(environ)


def test_independent_dsn_is_accepted_and_normalized():
    environ = {METRICS_PG_URL_ENV: METRICS_URL.replace("postgresql://", "postgres://")}

    assert resolve_metrics_pg_url(environ, app_url=APP_URL) == METRICS_URL


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "mysql://user:pass@localhost/db",
        "postgresql://user:pass@/turnobot",
        "postgresql://user:pass@localhost:notaport/turnobot",
        "postgresql://user:pass@localhost:70000/turnobot",
    ],
)
def test_invalid_metrics_dsn_is_rejected(bad_url):
    with pytest.raises(MetricsPoolConfigError):
        resolve_metrics_pg_url({METRICS_PG_URL_ENV: bad_url}, app_url=APP_URL)


def test_init_creates_pool_with_hard_limits(monkeypatch):
    monkeypatch.setenv(METRICS_PG_URL_ENV, METRICS_URL)
    monkeypatch.setenv("DATABASE_URL", APP_URL)

    pool = init_metrics_pg_pool(open=False)
    try:
        assert get_metrics_pg_pool() is pool
        assert pool.max_size == 2
        assert pool.min_size == 0
        assert pool.timeout == 5.0
        assert pool.kwargs["application_name"] == METRICS_APPLICATION_NAME
        assert pool.kwargs["connect_timeout"] == 5
    finally:
        close_metrics_pg_pool()


def test_init_rejects_same_dsn_even_when_passed_explicitly():
    with pytest.raises(MetricsPoolConfigError, match="idéntica a DATABASE_URL"):
        init_metrics_pg_pool(APP_URL, app_url=APP_URL, open=False)


def test_create_pool_validates_url():
    with pytest.raises(MetricsPoolConfigError):
        create_metrics_pg_pool("sqlite:///database/appointments.db", open=False)


def test_configure_metrics_session_sets_read_only():
    connection = _FakeConn()

    configure_metrics_session(connection)

    statements = [query for query, _ in connection.executed]
    assert any("default_transaction_read_only" in query for query in statements)
    assert any("statement_timeout" in query for query in statements)
    assert any("lock_timeout" in query for query in statements)
    assert connection.autocommit is False


def test_close_is_idempotent():
    assert get_metrics_pg_pool() is None
    close_metrics_pg_pool()
    close_metrics_pg_pool()


def test_config_error_does_not_leak_password():
    environ = {METRICS_PG_URL_ENV: APP_URL, "DATABASE_URL": APP_URL}

    with pytest.raises(MetricsPoolConfigError) as error:
        resolve_metrics_pg_url(environ)

    assert "app_secret" not in str(error.value)
    assert pg_pool.METRICS_PG_URL_ENV in str(error.value)
