"""Tests del ejecutor de métricas A-G (A-11.45 / C5), sin PostgreSQL real."""

from __future__ import annotations

import datetime as dt
import decimal
import json
import uuid

import pytest

import scripts.run_metrics_ro as metrics_cli
from database.metrics_ro import (
    METRICS,
    ReadOnlyQueryError,
    ensure_no_pii_columns,
    ensure_read_only_query,
    run_metrics,
)
from database.pg_pool import METRICS_PG_URL_ENV, MetricsPoolConfigError

pytestmark = pytest.mark.no_pg

_METRICS_URL = "postgresql://turnobot_metrics_ro:metrics_secret@localhost:5432/turnobot"


class _Cursor:
    def __init__(self, rows, columns):
        self.description = [(name,) for name in columns]
        self._rows = rows

    def fetchall(self):
        return self._rows


class _Conn:
    """Conexión falsa que devuelve filas mínimas y puede fallar por consulta."""

    def __init__(self, fail_marker: str | None = None) -> None:
        self.fail_marker = fail_marker
        self.sqls: list[str] = []

    def execute(self, sql: str):
        self.sqls.append(sql)
        if self.fail_marker and self.fail_marker in sql:
            raise RuntimeError(
                "permission denied while connecting to postgresql://u:secret@localhost/db"
            )
        if "current_database()" in sql:
            return _Cursor(
                [
                    {
                        "database": "turnobot",
                        "usuario": "turnobot_metrics_ro",
                        "server_version": "18.7",
                        "server_version_num": "180007",
                        "db_size": "100 MB",
                        "db_size_bytes": 104857600,
                    }
                ],
                [
                    "database",
                    "usuario",
                    "server_version",
                    "server_version_num",
                    "db_size",
                    "db_size_bytes",
                ],
            )
        if "max(version) AS version_actual" in sql:
            return _Cursor([{"version_actual": 10}], ["version_actual"])
        if "percentile_cont" in sql:
            return _Cursor(
                [
                    {
                        "negocios_con_turnos": 3,
                        "promedio": decimal.Decimal("4.50"),
                        "mediana": decimal.Decimal("2"),
                        "p90": decimal.Decimal("9"),
                        "p95": decimal.Decimal("9.5"),
                        "maximo": 12,
                    }
                ],
                ["negocios_con_turnos", "promedio", "mediana", "p90", "p95", "maximo"],
            )
        return _Cursor([], [])


class _Pool:
    def __init__(self, connection) -> None:
        self._connection = connection

    def connection(self):
        pool = self

        class _Context:
            def __enter__(self):
                return pool._connection

            def __exit__(self, *args):
                return False

        return _Context()


def test_all_queries_are_read_only_and_without_pii():
    for metric in METRICS:
        for query in metric.queries:
            ensure_read_only_query(query.sql)
            ensure_no_pii_columns(query.sql)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE public.appointments SET status = 'cancelled'",
        "DELETE FROM public.appointments",
        "SELECT 1; DROP TABLE public.appointments",
        "WITH x AS (DELETE FROM public.appointments RETURNING 1) SELECT * FROM x",
        "SET default_transaction_read_only = off",
    ],
)
def test_write_or_multi_statement_queries_are_rejected(sql):
    with pytest.raises(ReadOnlyQueryError):
        ensure_read_only_query(sql)


def test_pii_columns_are_rejected():
    with pytest.raises(ReadOnlyQueryError, match="phone"):
        ensure_no_pii_columns("SELECT phone FROM public.appointments")


def test_run_metrics_success_and_json_serialization():
    connection = _Conn()

    payload = run_metrics(connection, generated_at=dt.datetime(2026, 1, 2, tzinfo=dt.UTC))

    assert payload["status"] == "ok"
    assert payload["database"] == "turnobot"
    assert payload["schema_version"] == 10
    assert set(payload["metrics"]) == {"A", "B", "C", "D", "E", "F", "G"}
    assert all(metric["status"] == "ok" for metric in payload["metrics"].values())
    assert payload["generated_at"].startswith("2026-01-02")
    # Decimal, date/time y UUID son serializables sin objetos exóticos.
    json.dumps(payload, ensure_ascii=False)
    assert all(sql.lstrip().upper().startswith(("SELECT", "WITH")) for sql in connection.sqls)


def test_partial_failure_is_reported_without_secret():
    payload = run_metrics(_Conn(fail_marker="pg_index"))

    assert payload["status"] == "partial"
    assert payload["metrics"]["E"]["status"] == "error"
    error_text = json.dumps(payload)
    assert "metrics_secret" not in error_text
    assert "secret" not in error_text
    assert "***" in error_text


def test_all_queries_failing_reports_error():
    class _AlwaysFail(_Conn):
        def execute(self, sql):
            raise RuntimeError("sin conexión")

    payload = run_metrics(_AlwaysFail())
    assert payload["status"] == "error"
    assert all(metric["status"] == "error" for metric in payload["metrics"].values())


def test_json_values_cover_dates_and_uuid():
    payload = {
        "d": dt.date(2026, 1, 2),
        "t": dt.time(3, 4, 5),
        "dt": dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC),
        "u": uuid.UUID("12345678-1234-5678-1234-567812345678"),
        "dec": decimal.Decimal("1.25"),
    }
    from database.metrics_ro import _json_value

    serialized = {key: _json_value(value) for key, value in payload.items()}
    json.dumps(serialized)
    assert serialized["dec"] == 1.25
    assert serialized["u"] == "12345678-1234-5678-1234-567812345678"


def test_cli_missing_dsn_fails_without_fallback(monkeypatch, capsys):
    monkeypatch.delenv(METRICS_PG_URL_ENV, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:secret@localhost:5432/turnobot")

    code = metrics_cli.main([])

    assert code == 1
    error = capsys.readouterr().err
    assert METRICS_PG_URL_ENV in error
    assert "secret" not in error


def test_cli_success_writes_json(monkeypatch, tmp_path):
    calls = []
    payload = {
        "generated_at": "2026-01-02T00:00:00+00:00",
        "application_name": "turnobot-metrics-ro",
        "database": "turnobot",
        "schema_version": 10,
        "status": "ok",
        "metrics": {},
    }
    connection = _Conn()
    monkeypatch.setattr(metrics_cli, "init_metrics_pg_pool", lambda: _Pool(connection))
    monkeypatch.setattr(metrics_cli, "run_metrics", lambda conn: payload)
    monkeypatch.setattr(metrics_cli, "close_metrics_pg_pool", lambda: calls.append("closed"))
    output = tmp_path / "metrics.json"

    code = metrics_cli.main(["--output", str(output), "--pretty"])

    assert code == 0
    assert calls == ["closed"]
    assert json.loads(output.read_text(encoding="utf-8"))["status"] == "ok"


def test_cli_partial_returns_two(monkeypatch):
    payload = {"status": "partial", "metrics": {}, "schema_version": None}
    monkeypatch.setattr(metrics_cli, "init_metrics_pg_pool", lambda: _Pool(_Conn()))
    monkeypatch.setattr(metrics_cli, "run_metrics", lambda conn: payload)
    monkeypatch.setattr(metrics_cli, "close_metrics_pg_pool", lambda: None)

    assert metrics_cli.main([]) == 2


def test_cli_refuses_overwrite_without_force(monkeypatch, tmp_path, capsys):
    output = tmp_path / "metrics.json"
    output.write_text("previo", encoding="utf-8")
    monkeypatch.setattr(
        metrics_cli,
        "init_metrics_pg_pool",
        lambda: pytest.fail("no debe inicializar el pool si el destino existe"),
    )

    assert metrics_cli.main(["--output", str(output)]) == 1
    assert output.read_text(encoding="utf-8") == "previo"
    assert "use --force" in capsys.readouterr().err


def test_cli_error_is_sanitized(monkeypatch, capsys):
    def _fail():
        raise MetricsPoolConfigError(f"DSN inválido: {_METRICS_URL}")

    monkeypatch.setattr(metrics_cli, "init_metrics_pg_pool", _fail)

    assert metrics_cli.main([]) == 1
    error = capsys.readouterr().err
    assert "metrics_secret" not in error
    assert "***" in error
