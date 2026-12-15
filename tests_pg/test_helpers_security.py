"""Pruebas unitarias de la guardia de seguridad de los helpers PostgreSQL.

Estas pruebas NO requieren un servidor PostgreSQL: ``_validate_test_db_name``
valida únicamente el nombre de la base de datos, y las funciones
``create_test_database``/``drop_test_database`` validan antes de conectar.
"""

import pytest

import tests_pg._helpers as _helpers
from tests_pg._helpers import (
    _TEST_DB_NAME_RE,
    _validate_test_db_name,
    _validate_test_pg_url,
    create_test_database,
    drop_test_database,
    new_db_name,
)


# Mantiene el patrón exacto del helper `new_db_name`.
def _valid_test_name(suffix: str) -> str:
    return f"turnobot_test_{suffix}"


# Mantiene el patrón exacto del helper `new_db_name`.
def _valid_bootstrap_name(suffix: str) -> str:
    return f"turnobot_bootstrap_{suffix}"


@pytest.mark.parametrize(
    "dbname",
    [
        _valid_test_name("1" * 32),
        _valid_bootstrap_name("1" * 10),
        _valid_test_name("0" * 32),
        _valid_bootstrap_name("abcdef1234567890"),
        # Sólo minúsculas (uuid4().hex es siempre minúsculas)
        _valid_test_name("a" * 32),
        _valid_bootstrap_name("abcdef123456789a"),
    ],
)
def test_valid_test_db_names_pass(dbname: str) -> None:
    assert _TEST_DB_NAME_RE.fullmatch(dbname) is not None
    _validate_test_db_name(dbname)  # no raise


@pytest.mark.parametrize(
    "dbname",
    [
        "postgres",
        "template1",
        "turnobot_prod_1",
        "turnobot_staging_1",
        "my_database",
        "turnobot_test",
        "turnobot_bootstrap",
        "turnobot_test_abc!",
        "turnobot_test_",
        "turnobot_test_123_ABC",  # mayúsculas no admitidas por el patrón seguro
        "",
        "other_test_123",
    ],
)
def test_invalid_test_db_names_rejected(dbname: str) -> None:
    with pytest.raises(ValueError):
        _validate_test_db_name(dbname)


def test_create_database_rejects_non_test_names() -> None:
    with pytest.raises(ValueError):
        create_test_database("postgresql://localhost:5433/postgres", "postgres")


def test_drop_database_rejects_non_test_names() -> None:
    with pytest.raises(ValueError):
        drop_test_database("postgresql://localhost:5433/postgres", "postgres")


def test_new_db_name_always_returns_valid_name() -> None:
    for _ in range(50):
        name = new_db_name()
        assert _TEST_DB_NAME_RE.fullmatch(name) is not None


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://restore_admin@127.0.0.1:55439/postgres?connect_timeout=3",
        "postgresql://u:p@localhost:5433/postgres",
        "postgresql://u:p@[::1]:55439/postgres",
        "host=127.0.0.1 port=55439 dbname=postgres user=restore_admin",
    ],
)
def test_valid_loopback_maintenance_urls_pass(url: str) -> None:
    _validate_test_pg_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@db.example.com:55439/postgres",
        "postgresql://u:p@10.0.0.5:5432/postgres",
        "postgresql://u:p@127.0.0.1:55439/turnobot",
        "postgresql://u:p@127.0.0.1:55439/postgres_prod",
    ],
)
def test_non_isolated_or_non_maintenance_urls_rejected(url: str) -> None:
    with pytest.raises(ValueError):
        _validate_test_pg_url(url)


def test_production_environment_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLASK_ENV", "production")
    with pytest.raises(ValueError, match="produccion"):
        _validate_test_pg_url("postgresql://u@127.0.0.1:55439/postgres")


def test_windows_main_port_5432_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_helpers.os, "name", "nt")
    with pytest.raises(ValueError, match="5432"):
        _validate_test_pg_url("postgresql://u@127.0.0.1:5432/postgres")
    _validate_test_pg_url("postgresql://u@127.0.0.1:55439/postgres")


def test_dotenv_database_url_cluster_is_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "DATABASE_URL=postgresql://turnobot:secret@localhost:55439/turnobot\n", encoding="utf-8"
    )
    monkeypatch.setattr(_helpers, "_DOTENV_PATH", dotenv)
    with pytest.raises(ValueError, match=r"\.env"):
        _validate_test_pg_url("postgresql://restore_admin@localhost:55439/postgres")


def test_apply_schema_url_requires_disposable_database() -> None:
    with pytest.raises(ValueError):
        _validate_test_pg_url(
            "postgresql://restore_admin@127.0.0.1:55439/postgres", require_maintenance_db=False
        )
    _validate_test_pg_url(
        "postgresql://restore_admin@127.0.0.1:55439/turnobot_test_abcd1234",
        require_maintenance_db=False,
    )
    _validate_test_pg_url(
        "postgresql://restore_admin@127.0.0.1:55439/turnobot_bootstrap_abcd1234",
        require_maintenance_db=False,
    )


def test_create_database_rejects_remote_url_without_exposing_password() -> None:
    with pytest.raises(ValueError) as excinfo:
        create_test_database(
            "postgresql://user:super-secret@db.example.com:55439/postgres", new_db_name()
        )
    assert "super-secret" not in str(excinfo.value)
