from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import psycopg
import psycopg_pool
import pytest

from database.metrics_ro import METRICS, run_metrics
from database.migration_window import (
    APPROVED_SHA256_010,
    EXPECTED_NAMES,
    MANIFEST_FILENAME,
    MigrationWindowError,
    prepare_migration_window,
    validate_window_manifest,
)
from database.pg_pool import (
    METRICS_APPLICATION_NAME,
    MetricsPoolConfigError,
    close_metrics_pg_pool,
    get_metrics_pg_pool,
    init_metrics_pg_pool,
)

pytestmark = pytest.mark.pg_live

ADMIN_URL = os.getenv("TURNOBOT_A1146_ADMIN_URL") or ""
METRICS_URL = os.getenv("TURNOBOT_A1146_METRICS_URL") or ""
APP_URL = os.getenv("TURNOBOT_A1146_APP_URL") or ""
WINDOW_DIR = os.getenv("TURNOBOT_A1146_WINDOW_DIR") or ""
EMPTY_URL = os.getenv("TURNOBOT_A1146_EMPTY_URL") or ""

if not all((ADMIN_URL, METRICS_URL, APP_URL, WINDOW_DIR)):
    pytest.skip(
        "Integración A-11.46 omitida: faltan TURNOBOT_A1146_* de PostgreSQL descartable.",
        allow_module_level=True,
    )

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "migrations_pg"
WINDOW = Path(WINDOW_DIR)


def _admin_scalar(sql: str, params: tuple[object, ...] = ()) -> object:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


def _admin_rows(sql: str) -> list[tuple[object, ...]]:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        return conn.execute(sql).fetchall()


def _metric_rows(payload: dict, key: str, label: str) -> list[dict]:
    for result in payload["metrics"][key]["results"]:
        if result["label"] == label:
            return result["rows"]
    raise AssertionError(f"No existe {key}/{label}")


def _copy_window(tmp_path: Path) -> Path:
    target = tmp_path / "window"
    shutil.copytree(WINDOW, target)
    return target


def test_metrics_pool_real_lifecycle(monkeypatch):
    close_metrics_pg_pool()
    monkeypatch.setenv("TURNOBOT_METRICS_PG_URL", METRICS_URL)
    monkeypatch.setenv("DATABASE_URL", APP_URL)
    pool = init_metrics_pg_pool(app_url=APP_URL)
    try:
        assert pool.max_size == 2
        assert pool.timeout == 5.0
        with pool.connection() as first:
            metrics_user = first.execute("SELECT current_user").fetchone()[0]
            with psycopg.connect(APP_URL) as app_connection:
                app_user = app_connection.execute("SELECT current_user").fetchone()[0]
            assert metrics_user != app_user
            assert first.execute("SELECT current_setting('application_name')").fetchone()[0] == (
                METRICS_APPLICATION_NAME
            )
            assert first.execute("SHOW transaction_read_only").fetchone()[0] == "on"
            assert first.execute("SHOW idle_in_transaction_session_timeout").fetchone()[0] in (
                "60s",
                "1min",
            )
            assert first.execute("SHOW statement_timeout").fetchone()[0] != "0"
            pid = first.execute("SELECT pg_backend_pid()").fetchone()[0]
            activity = _admin_rows(
                f"SELECT application_name, state FROM pg_stat_activity WHERE pid = {int(pid)}"
            )
            assert activity[0][0] == METRICS_APPLICATION_NAME
            assert activity[0][1] in ("active", "idle in transaction")
            with pool.connection() as second:
                assert second.execute("SELECT 1").fetchone()[0] == 1
                with pytest.raises(psycopg_pool.PoolTimeout):
                    with pool.connection(timeout=0.5):
                        pass
        assert get_metrics_pg_pool() is pool
    finally:
        close_metrics_pg_pool()
    assert get_metrics_pg_pool() is None


def test_metrics_pool_has_no_fallback(monkeypatch):
    monkeypatch.delenv("TURNOBOT_METRICS_PG_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", APP_URL)
    with pytest.raises(MetricsPoolConfigError):
        init_metrics_pg_pool(app_url=APP_URL)


def test_metrics_pool_rejects_identical_dsn():
    with pytest.raises(MetricsPoolConfigError):
        init_metrics_pg_pool(conninfo=APP_URL, app_url=APP_URL)


def test_metrics_pool_errors_and_logs_do_not_leak_password(caplog):
    bad = "postgresql://turnobot:SuperSecretA1146@127.0.0.1:1/a1146_admin"
    pool = init_metrics_pg_pool(conninfo=bad, app_url=APP_URL, open=True)
    try:
        with pytest.raises(Exception) as error:
            with pool.connection(timeout=1.0):
                pass
        assert "SuperSecretA1146" not in str(error.value)
        assert "SuperSecretA1146" not in caplog.text
    finally:
        close_metrics_pg_pool(pool)


def test_metrics_a_to_g_are_correct_and_json_safe():
    with psycopg.connect(METRICS_URL) as conn:
        payload = run_metrics(conn)

    assert payload["status"] == "ok"
    assert list(payload["metrics"]) == [metric.key for metric in METRICS]
    assert len(METRICS) == 7
    assert sum(len(metric.queries) for metric in METRICS) == 14
    assert all(metric["status"] == "ok" for metric in payload["metrics"].values())
    assert payload["schema_version"] == 10

    total = _admin_scalar("SELECT count(*) FROM public.appointments")
    assert _metric_rows(payload, "B", "total") == [{"total_turnos": total}]
    status_rows = _admin_rows(
        "SELECT status, count(*) AS n FROM public.appointments GROUP BY status ORDER BY n DESC"
    )
    assert [(row["status"], row["n"]) for row in _metric_rows(payload, "B", "by_status")] == [
        (status, count) for status, count in status_rows
    ]

    windows = _admin_rows(
        "SELECT count(created_at) FILTER (WHERE created_at >= now() - INTERVAL '30 days'), "
        "count(created_at) FILTER (WHERE created_at >= now() - INTERVAL '90 days'), "
        "count(created_at) FILTER (WHERE created_at >= now() - INTERVAL '365 days'), "
        "count(status) FROM public.appointments"
    )[0]
    observed = _metric_rows(payload, "C", "windows")[0]
    assert windows[:3] == (
        observed["ultimos_30d"],
        observed["ultimos_90d"],
        observed["ultimos_365d"],
    )
    assert observed["total"] == windows[3]

    duplicates = _admin_scalar(
        "WITH dup AS (SELECT 1 FROM public.appointments "
        "WHERE status IN ('confirmed','pending_verification') "
        "GROUP BY business_id, appointment_date, appointment_time, COALESCE(resource_id, -1) "
        "HAVING count(*) > 1) SELECT count(*) FROM dup"
    )
    assert _metric_rows(payload, "D", "duplicates")[0]["grupos_duplicados"] == duplicates
    assert _metric_rows(payload, "F", "current_version") == [{"version_actual": 10}]
    assert _metric_rows(payload, "F", "applied_010") == [{"v10_aplicada": True}]

    businesses, maximum = _admin_rows(
        "SELECT count(DISTINCT business_id), max(n) FROM "
        "(SELECT business_id, count(*) AS n FROM public.appointments GROUP BY business_id) q"
    )[0]
    distribution = _metric_rows(payload, "G", "per_business")[0]
    assert distribution["negocios_con_turnos"] == businesses
    assert distribution["maximo"] == maximum

    serialized = json.dumps(payload, ensure_ascii=False)
    for column in ("customer_name", "customer_email", "management_token_hash"):
        assert f'"{column}"' not in serialized
    for column in ("customer_name", "phone", "customer_email"):
        values = _admin_scalar(
            f"SELECT coalesce(json_agg(DISTINCT {column})::text, '[]') FROM public.appointments"
        )
        for value in json.loads(values):
            if value:
                assert value not in serialized


def test_partial_failure_in_real_database_is_reported():
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(
            "REVOKE SELECT (version, name, checksum, applied_at) "
            "ON public.schema_migrations FROM turnobot_a1146_metrics"
        )
        try:
            with psycopg.connect(METRICS_URL) as conn:
                payload = run_metrics(conn)
        finally:
            admin.execute(
                "GRANT SELECT (version, name, checksum, applied_at) "
                "ON public.schema_migrations TO turnobot_a1146_metrics"
            )
    assert payload["status"] == "partial"
    assert payload["metrics"]["F"]["status"] == "error"
    assert payload["metrics"]["B"]["status"] == "ok"


@pytest.mark.skipif(not EMPTY_URL, reason="TURNOBOT_A1146_EMPTY_URL no definida")
def test_empty_database_returns_zero_and_null_aggregates():
    with psycopg.connect(EMPTY_URL) as conn:
        payload = run_metrics(conn)
    assert payload["status"] == "ok"
    assert _metric_rows(payload, "B", "total") == [{"total_turnos": 0}]
    windows = _metric_rows(payload, "C", "windows")[0]
    assert (windows["ultimos_30d"], windows["ultimos_90d"], windows["ultimos_365d"]) == (0, 0, 0)
    assert windows["total"] == 0
    assert windows["primer_registro"] is None
    assert windows["ultimo_registro"] is None
    assert _metric_rows(payload, "D", "duplicates")[0]["grupos_duplicados"] == 0
    distribution = _metric_rows(payload, "G", "per_business")[0]
    assert distribution["negocios_con_turnos"] == 0
    assert distribution["maximo"] is None


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO public.a1146_probe (id, note) VALUES (91, 'x')",
        "UPDATE public.a1146_probe SET note = 'x'",
        "DELETE FROM public.a1146_probe",
        "CREATE TABLE public.a1146_evil (id integer)",
        "CREATE TEMP TABLE a1146_temp (id integer)",
        "ALTER TABLE public.a1146_probe ADD COLUMN evil integer",
        "DROP TABLE public.a1146_probe",
        "GRANT SELECT ON public.a1146_probe TO PUBLIC",
        "WITH x AS (INSERT INTO public.a1146_probe (id, note) VALUES (92, 'x') RETURNING id) "
        "SELECT * FROM x",
        "SELECT public.a1146_side_effect()",
        "SELECT 1; INSERT INTO public.a1146_probe (id, note) VALUES (94, 'x')",
        "SELECT * FROM public.appointments",
        "SELECT customer_name FROM public.appointments",
        "SELECT phone FROM public.appointments",
        "SELECT pg_read_file('/etc/passwd')",
        "SET ROLE postgres",
    ],
)
def test_metrics_role_cannot_write_or_escalate(statement):
    with psycopg.connect(METRICS_URL, autocommit=True) as conn:
        with pytest.raises(psycopg.Error):
            conn.execute(statement)


def test_metrics_permissions_remain_blocked_without_read_only_setting():
    with psycopg.connect(METRICS_URL, autocommit=True) as conn:
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.Error):
            conn.execute("INSERT INTO public.a1146_probe (id, note) VALUES (93, 'x')")
    assert _admin_scalar("SELECT count(*) FROM public.a1146_probe") == 0


def test_metrics_role_attributes_and_catalog_privileges():
    row = _admin_rows(
        "SELECT rolsuper, rolcreaterole, rolcreatedb, rolcanlogin, rolconnlimit "
        "FROM pg_roles WHERE rolname = 'turnobot_a1146_metrics'"
    )[0]
    assert row == (False, False, False, True, 5)
    rolconfig = _admin_scalar(
        "SELECT rolconfig FROM pg_roles WHERE rolname = 'turnobot_a1146_metrics'"
    )
    assert "temp_file_limit=128MB" in (rolconfig or [])
    assert (
        _admin_scalar(
            "SELECT has_table_privilege('turnobot_a1146_metrics','public.appointments','INSERT')"
        )
        is False
    )
    assert (
        _admin_scalar(
            "SELECT has_table_privilege('turnobot_a1146_metrics','public.appointments','UPDATE')"
        )
        is False
    )
    assert (
        _admin_scalar(
            "SELECT has_table_privilege('turnobot_a1146_metrics','public.appointments','DELETE')"
        )
        is False
    )
    assert (
        _admin_scalar("SELECT has_schema_privilege('turnobot_a1146_metrics','public','CREATE')")
        is False
    )
    assert (
        _admin_scalar(
            "SELECT has_database_privilege('turnobot_a1146_metrics','a1146_admin','CREATE')"
        )
        is False
    )


def test_metrics_role_column_grants_are_exact():
    allowed = {
        "appointments": {
            "status",
            "business_id",
            "appointment_date",
            "appointment_time",
            "resource_id",
            "created_at",
        },
        "schema_migrations": {"version", "name", "checksum", "applied_at"},
    }
    for table, columns in allowed.items():
        for column in columns:
            assert _admin_scalar(
                "SELECT has_column_privilege("
                f"'turnobot_a1146_metrics','public.{table}','{column}','SELECT')"
            ), f"{table}.{column} debería estar concedida"
    denied = {
        "appointments": {
            "id",
            "customer_name",
            "phone",
            "customer_email",
            "external_customer_id",
            "customer_id",
            "hold_expires_at",
            "service",
            "appointment_end",
            "duration",
        },
        "schema_migrations": set(),
    }
    for table, columns in denied.items():
        for column in columns:
            assert not _admin_scalar(
                "SELECT has_column_privilege("
                f"'turnobot_a1146_metrics','public.{table}','{column}','SELECT')"
            ), f"{table}.{column} no debería estar concedida"


def test_window_manifest_is_exact_and_excludes_011_012():
    manifest = validate_window_manifest(WINDOW, WINDOW / MANIFEST_FILENAME)
    files = [item["name"] for item in manifest["files"]]
    assert files == [EXPECTED_NAMES[version] for version in range(1, 11)]
    assert manifest["approved_sha256"]["010"] == APPROVED_SHA256_010
    assert not (WINDOW / "011_customer_identity_hardening.sql").exists()
    assert not (WINDOW / "012_customer_identity_enabled.sql").exists()
    assert sorted(path.name for path in WINDOW.glob("*.sql")) == files


def test_window_preparation_does_not_modify_sources(tmp_path):
    before = {name: (SOURCE_DIR / name).read_bytes() for name in EXPECTED_NAMES.values()}
    prepared = prepare_migration_window(tmp_path / "prepared", source_dir=SOURCE_DIR)
    assert len(prepared["files"]) == 10
    after = {name: (SOURCE_DIR / name).read_bytes() for name in EXPECTED_NAMES.values()}
    assert before == after


def test_window_rejects_missing_manifest(tmp_path):
    copied = _copy_window(tmp_path)
    (copied / MANIFEST_FILENAME).unlink()
    with pytest.raises(MigrationWindowError):
        validate_window_manifest(copied, copied / MANIFEST_FILENAME)


def test_window_rejects_additional_sql(tmp_path):
    copied = _copy_window(tmp_path)
    (copied / "013_unexpected.sql").write_text("SELECT 1;\n", encoding="utf-8")
    with pytest.raises(MigrationWindowError):
        validate_window_manifest(copied, copied / MANIFEST_FILENAME)


def test_window_rejects_altered_manifest_hash(tmp_path):
    copied = _copy_window(tmp_path)
    manifest_path = copied / MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["approved_sha256"]["010"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(MigrationWindowError):
        validate_window_manifest(copied, manifest_path)


def test_window_rejects_repository_directory_with_011_and_012():
    with pytest.raises(MigrationWindowError):
        validate_window_manifest(SOURCE_DIR, WINDOW / MANIFEST_FILENAME)


def test_disposable_schema_contains_010_and_not_011_012():
    assert _admin_scalar("SELECT max(version) FROM public.schema_migrations") == 10
    assert (
        _admin_scalar("SELECT count(*) FROM public.schema_migrations WHERE version IN (11, 12)")
        == 0
    )
    for table in (
        "customers",
        "customer_channels",
        "business_customers",
        "contact_verifications",
        "customer_sessions",
        "trusted_devices",
        "customer_consents",
        "identity_backfill_issues",
        "business_settings",
    ):
        assert _admin_scalar(f"SELECT to_regclass('public.{table}')") is not None
    for index in (
        "idx_customers_status",
        "uq_customer_channels_active",
        "uq_business_customers_customer",
        "uq_contact_verifications_active",
    ):
        assert (
            _admin_scalar(
                "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' "
                f"AND indexname = '{index}'"
            )
            == 1
        )
    assert (
        _admin_scalar(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'appointments_customer_id_fkey'"
        )
        == 1
    )
    assert (
        _admin_scalar(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'appointments' "
            "AND column_name = 'customer_id'"
        )
        == 1
    )
    assert (
        _admin_scalar(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'business_settings' "
            "AND column_name = 'customer_identity_enabled'"
        )
        == 0
    )
    assert _admin_scalar("SELECT to_regprocedure('public.identity_is_hex64(text)')") is None
    assert (
        _admin_scalar(
            "SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_customers_merge_state_insert'"
        )
        == 0
    )
    assert (
        _admin_scalar(
            "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' "
            "AND indexname = 'unique_confirmed_appointment_slot'"
        )
        == 1
    )
