"""A-11.55.4 SECURITY DEFINER tests against a dedicated PostgreSQL 16 lab.

Set TURNOBOT_A11554_PG_URL only for the disposable PostgreSQL 16 container
named by TURNOBOT_A11554_CONTAINER (loopback URL, label
com.turnobot.stage=A-11.55.4).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

URL_ENV = "TURNOBOT_A11554_PG_URL"
CONTAINER_NAME = "turnobot-a11554-test"
CONTAINER_NAME_ENV = "TURNOBOT_A11554_CONTAINER"
CONTAINER_LABEL = "com.turnobot.stage"
CONTAINER_LABEL_VALUE = "A-11.55.4"
ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "func_metricas_clientes_negocio.sql"
OWNER_SCHEMA = "turnobot_metricas_clientes_schema"
OWNER_FUNCTION = "turnobot_metricas_clientes_agregados"
COMMERCIAL_ROLE = "turnobot_metrics_business_ro"
pytestmark = pytest.mark.no_pg


def _dsn_for_database(parts: dict[str, str], database: str) -> str:
    values = {key: value for key, value in parts.items() if key != "dbname"}
    values["dbname"] = database
    return make_conninfo(**values)


def _check_lab_container(port: str) -> None:
    docker = shutil.which("docker")
    if docker is None:
        pytest.fail("Docker CLI is required to verify the dedicated A-11.55.4 lab")
    result = subprocess.run(
        [
            docker,
            "inspect",
            os.getenv(CONTAINER_NAME_ENV, CONTAINER_NAME),
            "--format",
            '{{.Id}}|{{.Created}}|{{.Config.Image}}|{{.State.Status}}|{{index .Config.Labels "com.turnobot.stage"}}|{{json .NetworkSettings.Ports}}',
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    if result.returncode != 0:
        pytest.fail("The dedicated PostgreSQL lab container could not be verified")
    fields = result.stdout.strip().split("|", maxsplit=5)
    if len(fields) != 6:
        pytest.fail("Docker returned incomplete lab identity metadata")
    _, _, image, state, label, raw_ports = fields
    ports = json.loads(raw_ports)
    mapped = {
        item["HostPort"]
        for mappings in ports.values()
        if mappings
        for item in mappings
        if item.get("HostIp") in {"127.0.0.1", "::1", "0.0.0.0", "::"}
    }
    if image != "postgres:16" or state != "running" or label != CONTAINER_LABEL_VALUE:
        pytest.fail("The container is not the dedicated A-11.55.4 PostgreSQL 16 lab")
    if port not in mapped:
        pytest.fail("The supplied database URL does not map to the verified lab container")


@pytest.fixture(scope="module")
def security_lab():
    raw_url = os.getenv(URL_ENV)
    if not raw_url:
        pytest.skip(f"{URL_ENV} is unset; no PostgreSQL lab was used")
    parts = conninfo_to_dict(raw_url)
    host = parts.get("host", "")
    if host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("The A-11.55.4 test URL must point to loopback only")
    port = parts.get("port", "")
    if not port:
        pytest.fail("The A-11.55.4 test URL must specify the dedicated lab port")
    direct_psql = os.getenv("TURNOBOT_A11554_DIRECT_PSQL") == "1"
    if not direct_psql:
        _check_lab_container(port)
    docker = shutil.which("docker")
    psql = shutil.which("psql") if direct_psql else None
    if direct_psql and psql is None:
        pytest.fail("psql is required when TURNOBOT_A11554_DIRECT_PSQL=1")
    if not direct_psql and docker is None:
        pytest.fail("Docker CLI is required to execute the installer in the disposable lab")

    admin_url = _dsn_for_database(parts, "postgres")
    probe_role = f"a11554_probe_{uuid.uuid4().hex[:10]}"
    noexec_role = f"a11554_noexec_{uuid.uuid4().hex[:10]}"
    probe_password = uuid.uuid4().hex
    noexec_password = uuid.uuid4().hex
    database = f"turnobot_a11554_{uuid.uuid4().hex[:12]}"

    with psycopg.connect(admin_url, autocommit=True) as admin:
        version_num = admin.execute("SHOW server_version_num").fetchone()[0]
        assert str(version_num).startswith("16"), "the disposable server must be PostgreSQL 16"
        is_superuser = admin.execute(
            "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
        ).fetchone()[0]
        assert is_superuser, "installer lab credentials must be a disposable superuser"
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        admin.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'turnobot_metrics_business_ro') "
            "THEN CREATE ROLE turnobot_metrics_business_ro NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS; END IF; END $$"
        )
        admin.execute(
            sql.SQL(
                "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT NOBYPASSRLS"
            ).format(sql.Identifier(probe_role), sql.Literal(probe_password))
        )
        admin.execute(
            sql.SQL(
                "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS"
            ).format(sql.Identifier(noexec_role), sql.Literal(noexec_password))
        )
        admin.execute(
            sql.SQL("GRANT {} TO {}").format(
                sql.Identifier(COMMERCIAL_ROLE), sql.Identifier(probe_role)
            )
        )

    test_url = _dsn_for_database(parts, database)
    try:
        with psycopg.connect(test_url, autocommit=True) as conn:
            conn.execute(
                """
                CREATE TABLE public.appointments (
                    id bigserial PRIMARY KEY,
                    business_id integer NOT NULL,
                    customer_name text,
                    customer_email text,
                    phone text,
                    customer_id text,
                    external_customer_id text,
                    management_token_hash text,
                    appointment_date date NOT NULL,
                    status text NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO public.appointments
                    (business_id, customer_name, customer_email, phone, customer_id,
                     external_customer_id, management_token_hash, appointment_date, status)
                VALUES
                    (1, 'private A1', 'a1@example.invalid', '5491111111', 'cid-a1', 'bsuid-a1', 'hash-a1', '2026-01-02', 'completed'),
                    (1, 'private A2', 'a2@example.invalid', '+54 (9) 222-2222', 'cid-a2', 'bsuid-a2', 'hash-a2', '2026-01-01', 'completed'),
                    (1, 'private A3', 'a3@example.invalid', '5492222222', 'cid-a3', 'bsuid-a3', 'hash-a3', '2026-01-02', 'completed'),
                    (1, 'private A4', 'a4@example.invalid', '333-333', 'cid-a4', 'bsuid-a4', 'hash-a4', '2026-01-01', 'completed'),
                    (1, 'private A5', 'a5@example.invalid', '333333', 'cid-a5', 'bsuid-a5', 'hash-a5', '2026-01-02', 'completed'),
                    (2, 'private B1', 'b1@example.invalid', '444444', 'cid-b1', 'bsuid-b1', 'hash-b1', '2026-01-02', 'completed'),
                    (3, 'private C1', 'c1@example.invalid', '555555', 'cid-c1', 'bsuid-c1', 'hash-c1', '2026-01-02', 'confirmed')
                """
            )

        environment = os.environ.copy()
        for key in ("PGSERVICE", "PGSERVICEFILE", "PGPASSFILE", "PGOPTIONS"):
            environment.pop(key, None)
        for key, variable in (
            ("host", "PGHOST"),
            ("port", "PGPORT"),
            ("user", "PGUSER"),
            ("password", "PGPASSWORD"),
        ):
            if parts.get(key):
                environment[variable] = parts[key]
        environment["PGSSLMODE"] = "disable"

        install_number = 0

        def install() -> None:
            nonlocal install_number
            install_number += 1
            command = (
                [psql, "-X", "-U", parts.get("user", "postgres"), "--no-password"]
                if direct_psql
                else [
                    docker,
                    "exec",
                    "-i",
                    os.getenv(CONTAINER_NAME_ENV, CONTAINER_NAME),
                    "psql",
                    "-X",
                    "-U",
                    parts.get("user", "postgres"),
                    "--no-password",
                ]
            )
            result = subprocess.run(
                command
                + [
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-v",
                    f"TARGET_DB={database}",
                    "-d",
                    database,
                    "-f",
                    "-",
                ],
                env=environment,
                capture_output=True,
                input=INSTALLER.read_text(encoding="utf-8").encode("utf-8"),
                check=False,
                timeout=30,
            )
            assert result.returncode == 0, (
                "installer failed on run "
                + str(install_number)
                + "; stdout/stderr:\n"
                + result.stdout.decode("utf-8", errors="replace")
                + result.stderr.decode("utf-8", errors="replace")
            )

        install()
        install()

        # Give a non-superuser test role schema visibility but no function grant.
        with psycopg.connect(test_url, autocommit=True) as conn:
            conn.execute(
                sql.SQL("GRANT USAGE ON SCHEMA metrica_agregada TO {}").format(
                    sql.Identifier(noexec_role)
                )
            )

        probe_url = _dsn_for_database(
            parts | {"user": probe_role, "password": probe_password}, database
        )
        noexec_url = _dsn_for_database(
            parts | {"user": noexec_role, "password": noexec_password}, database
        )
        yield {
            "admin_url": test_url,
            "probe_url": probe_url,
            "noexec_url": noexec_url,
            "probe_role": probe_role,
            "noexec_role": noexec_role,
        }
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database))
            )
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(probe_role)))
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(noexec_role)))


def test_installer_has_safe_order_and_refuses_definition_drift():
    source = INSTALLER.read_text(encoding="utf-8")
    assert source.index("CREATE ROLE turnobot_metricas_clientes_schema") < source.index(
        "CREATE SCHEMA metrica_agregada AUTHORIZATION turnobot_metricas_clientes_schema"
    )
    assert source.index("CREATE SCHEMA metrica_agregada AUTHORIZATION") < source.index(
        "CREATE FUNCTION metrica_agregada.calcular_metricas_clientes_negocio"
    )
    assert "CREATE OR REPLACE FUNCTION" not in source
    assert "pg_catalog.md5(p.prosrc)" in source
    assert "ALTER FUNCTION metrica_agregada.calcular_metricas_clientes_negocio" in source
    temporary_grant = source.index(
        "GRANT CREATE ON SCHEMA metrica_agregada TO turnobot_metricas_clientes_agregados"
    )
    transfer_owner = source.index(
        "ALTER FUNCTION metrica_agregada.calcular_metricas_clientes_negocio"
    )
    revoke_create = source.index(
        "REVOKE CREATE ON SCHEMA metrica_agregada FROM turnobot_metricas_clientes_agregados",
        transfer_owner,
    )
    assert temporary_grant < transfer_owner < revoke_create
    assert (
        "REVOKE CREATE ON SCHEMA metrica_agregada FROM turnobot_metricas_clientes_agregados"
        in source
    )
    assert "SET search_path = pg_catalog, metrica_agregada, pg_temp" in source
    function_sql = source.split(
        "CREATE FUNCTION metrica_agregada.calcular_metricas_clientes_negocio", 1
    )[1]
    function_body = function_sql.split("AS $$", 1)[1].split("$$;", 1)[0]
    stored_hash = re.search(r"md5\(p\.prosrc\) = '([0-9a-f]+)'", source)
    assert stored_hash is not None
    assert hashlib.md5(function_body.encode("utf-8")).hexdigest() == stored_hash.group(1)


def test_clean_install_is_idempotent_and_separates_owners(security_lab):
    with psycopg.connect(security_lab["admin_url"]) as conn:
        schema_owner, function_owner, function_security, function_config = conn.execute(
            """
            SELECT n.nspowner::regrole::text, p.proowner::regrole::text,
                   p.prosecdef, p.proconfig
            FROM pg_namespace n JOIN pg_proc p ON p.pronamespace = n.oid
            WHERE n.nspname = 'metrica_agregada'
              AND p.proname = 'calcular_metricas_clientes_negocio'
            """
        ).fetchone()
        assert schema_owner == OWNER_SCHEMA
        assert function_owner == OWNER_FUNCTION
        assert function_security is True
        assert function_config == ["search_path=pg_catalog, metrica_agregada, pg_temp"]
        assert (
            conn.execute(
                "SELECT bool_and(NOT rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolinherit AND NOT rolbypassrls) FROM pg_roles WHERE rolname IN (%s, %s)",
                (OWNER_SCHEMA, OWNER_FUNCTION),
            ).fetchone()[0]
            is True
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM pg_auth_members WHERE roleid IN (%s::regrole, %s::regrole) OR member IN (%s::regrole, %s::regrole)",
                (OWNER_SCHEMA, OWNER_FUNCTION, OWNER_SCHEMA, OWNER_FUNCTION),
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT has_schema_privilege(%s, 'metrica_agregada', 'CREATE')", (OWNER_FUNCTION,)
            ).fetchone()[0]
            is False
        )
        assert (
            conn.execute(
                "SELECT pg_has_role(%s, %s, 'MEMBER') OR pg_has_role(%s, %s, 'MEMBER')",
                (COMMERCIAL_ROLE, OWNER_SCHEMA, COMMERCIAL_ROLE, OWNER_FUNCTION),
            ).fetchone()[0]
            is False
        )


def test_only_expected_columns_and_execute_are_granted(security_lab):
    with psycopg.connect(security_lab["admin_url"]) as conn:
        assert conn.execute(
            "SELECT has_column_privilege(%s, 'public.appointments', %s, 'SELECT')",
            (OWNER_FUNCTION, "phone"),
        ).fetchone()[0]
        for column in ("business_id", "appointment_date", "status"):
            assert conn.execute(
                "SELECT has_column_privilege(%s, 'public.appointments', %s, 'SELECT')",
                (OWNER_FUNCTION, column),
            ).fetchone()[0]
        assert (
            conn.execute(
                """
            SELECT count(*) FROM pg_attribute a
            WHERE a.attrelid = 'public.appointments'::regclass
              AND a.attnum > 0 AND NOT a.attisdropped
              AND has_column_privilege(%s, a.attrelid, a.attnum, 'SELECT')
              AND a.attname NOT IN ('business_id', 'phone', 'appointment_date', 'status')
            """,
                (OWNER_FUNCTION,),
            ).fetchone()[0]
            == 0
        )
        assert conn.execute(
            "SELECT has_function_privilege(%s, 'metrica_agregada.calcular_metricas_clientes_negocio(integer,date,date,date)', 'EXECUTE')",
            (COMMERCIAL_ROLE,),
        ).fetchone()[0]
        assert conn.execute(
            """
            SELECT NOT EXISTS (
                SELECT 1 FROM pg_proc p
                CROSS JOIN LATERAL aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) acl
                WHERE p.oid = 'metrica_agregada.calcular_metricas_clientes_negocio(integer,date,date,date)'::regprocedure
                  AND acl.grantee = 0 AND acl.privilege_type = 'EXECUTE'
            )
            """
        ).fetchone()[0]


def test_aggregates_are_correct_and_return_no_personal_data(security_lab):
    with psycopg.connect(security_lab["probe_url"]) as conn:
        conn.execute("SET ROLE turnobot_metrics_business_ro")
        cur = conn.execute(
            "SELECT * FROM metrica_agregada.calcular_metricas_clientes_negocio(%s,%s,%s,%s)",
            (1, "2026-01-02", "2026-01-02", "2026-04-01"),
        )
        assert [column.name for column in cur.description] == [
            "unique_completed",
            "new_clients",
            "recurrent_clients",
            "inactive_count",
        ]
        assert cur.fetchone() == (3, 1, 2, 2)
        other = conn.execute(
            "SELECT * FROM metrica_agregada.calcular_metricas_clientes_negocio(%s,%s,%s,%s)",
            (2, "2026-01-02", "2026-01-02", "2026-04-01"),
        ).fetchone()
        assert other == (1, 1, 0, 0)
        empty_business = conn.execute(
            "SELECT * FROM metrica_agregada.calcular_metricas_clientes_negocio(%s,%s,%s,%s)",
            (3, "2026-01-02", "2026-01-02", "2026-04-01"),
        ).fetchone()
        assert empty_business == (0, 0, 0, 0)

    for column in (
        "customer_name",
        "customer_email",
        "phone",
        "customer_id",
        "external_customer_id",
        "management_token_hash",
    ):
        with psycopg.connect(security_lab["probe_url"]) as conn:
            conn.execute("SET ROLE turnobot_metrics_business_ro")
            query = sql.SQL("SELECT {} FROM public.appointments LIMIT 1").format(
                sql.Identifier(column)
            )
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(query)


def test_invalid_inputs_are_rejected(security_lab):
    invalid = (
        (None, "2026-01-01", "2026-01-02", "2026-04-01"),
        (0, "2026-01-01", "2026-01-02", "2026-04-01"),
        (-1, "2026-01-01", "2026-01-02", "2026-04-01"),
        (1, None, "2026-01-02", "2026-04-01"),
        (1, "2026-01-01", None, "2026-04-01"),
        (1, "2026-01-01", "2026-01-02", None),
        (1, "2026-01-02", "2026-01-01", "2026-04-01"),
    )
    for parameters in invalid:
        with psycopg.connect(security_lab["probe_url"]) as conn:
            conn.execute("SET ROLE turnobot_metrics_business_ro")
            with pytest.raises(psycopg.errors.RaiseException):
                conn.execute(
                    "SELECT * FROM metrica_agregada.calcular_metricas_clientes_negocio(%s,%s,%s,%s)",
                    parameters,
                )


def test_search_path_and_temp_object_spoofing_are_inert(security_lab):
    with psycopg.connect(security_lab["probe_url"]) as conn:
        conn.execute("SET ROLE turnobot_metrics_business_ro")
        conn.execute("SET search_path = pg_temp, public")
        conn.execute(
            "CREATE TEMP TABLE appointments (business_id integer, phone text, appointment_date date, status text)"
        )
        conn.execute(
            "CREATE FUNCTION pg_temp.btrim(text) RETURNS text LANGUAGE sql IMMUTABLE AS 'SELECT ''spoof''::text'"
        )
        conn.execute(
            "CREATE FUNCTION pg_temp.regexp_replace(text,text,text,text) RETURNS text LANGUAGE sql IMMUTABLE AS 'SELECT ''spoof''::text'"
        )
        row = conn.execute(
            "SELECT * FROM metrica_agregada.calcular_metricas_clientes_negocio(%s,%s,%s,%s)",
            (1, "2026-01-02", "2026-01-02", "2026-04-01"),
        ).fetchone()
        assert row == (3, 1, 2, 2)


def test_untrusted_role_cannot_create_or_assume_owners(security_lab):
    with psycopg.connect(security_lab["probe_url"]) as conn:
        conn.execute("SET ROLE turnobot_metrics_business_ro")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE metrica_agregada.spoofed (id integer)")
    with psycopg.connect(security_lab["probe_url"]) as conn:
        conn.execute("SET ROLE turnobot_metrics_business_ro")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "CREATE FUNCTION public.btrim(text) RETURNS text LANGUAGE sql AS 'SELECT $1'"
            )
    with psycopg.connect(security_lab["probe_url"]) as conn:
        conn.execute("SET ROLE turnobot_metrics_business_ro")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SET ROLE {OWNER_FUNCTION}")
    with psycopg.connect(security_lab["noexec_url"]) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "SELECT * FROM metrica_agregada.calcular_metricas_clientes_negocio(%s,%s,%s,%s)",
                (1, "2026-01-02", "2026-01-02", "2026-04-01"),
            )


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("", "no puede estar vacía"),
        ("mysql://user:secret@localhost/metrics", "debe usar PostgreSQL"),
        ("postgresql:///metrics", "debe incluir host y base de datos"),
        ("postgresql://localhost", "debe incluir host y base de datos"),
        ("postgresql://localhost:notaport/metrics", "puerto inválido"),
        ("postgresql://localhost:65536/metrics", "puerto inválido"),
    ],
)
def test_business_pool_url_validation_rejects_invalid_values(url, message):
    from database import pg_pool

    with pytest.raises(pg_pool.MetricsBusinessPoolConfigError, match=message):
        pg_pool._validate_metrics_business_pg_url(url)


def test_business_pool_url_resolution_requires_a_distinct_postgres_dsn():
    from database import pg_pool

    with pytest.raises(pg_pool.MetricsBusinessPoolConfigError, match="no está definida"):
        pg_pool.resolve_metrics_business_pg_url(environ={})
    with pytest.raises(pg_pool.MetricsBusinessPoolConfigError, match="no está definida"):
        pg_pool.resolve_metrics_business_pg_url(environ={pg_pool.METRICS_BUSINESS_PG_URL_ENV: "  "})

    dsn = "postgresql://metrics:secret@localhost:5432/metrics"
    with pytest.raises(pg_pool.MetricsBusinessPoolConfigError, match="DATABASE_URL"):
        pg_pool.resolve_metrics_business_pg_url(
            environ={pg_pool.METRICS_BUSINESS_PG_URL_ENV: dsn, "DATABASE_URL": dsn}
        )
    with pytest.raises(pg_pool.MetricsBusinessPoolConfigError, match="TURNOBOT_METRICS_PG_URL"):
        pg_pool.resolve_metrics_business_pg_url(
            environ={
                pg_pool.METRICS_BUSINESS_PG_URL_ENV: dsn,
                pg_pool.METRICS_GLOBAL_PG_URL_ENV: dsn,
            }
        )

    resolved = pg_pool.resolve_metrics_business_pg_url(
        environ={pg_pool.METRICS_BUSINESS_PG_URL_ENV: dsn.replace("postgresql://", "postgres://")}
    )
    assert resolved == dsn


def test_business_pool_session_configuration_is_read_only_and_restores_autocommit():
    from database import pg_pool

    class Connection:
        autocommit = False

        def __init__(self, fail=False):
            self.calls = []
            self.fail = fail

        def execute(self, query, params=None):
            self.calls.append((query, params))
            if self.fail and len(self.calls) == 3:
                raise RuntimeError("session setup failed")

    connection = Connection()
    pg_pool.configure_metrics_business_session(connection)
    assert connection.autocommit is False
    assert len(connection.calls) == 5
    assert "default_transaction_read_only" in connection.calls[0][0]
    assert "'on'" in connection.calls[0][0]

    failing = Connection(fail=True)
    with pytest.raises(RuntimeError, match="session setup failed"):
        pg_pool.configure_metrics_business_session(failing)
    assert failing.autocommit is False


def test_business_pool_factory_uses_fixed_limits_and_session_hook(monkeypatch):
    from database import pg_pool

    received = {}
    sentinel = object()

    def make_pool(**kwargs):
        received.update(kwargs)
        return sentinel

    monkeypatch.setattr(pg_pool.psycopg_pool, "ConnectionPool", make_pool)
    dsn = "postgresql://metrics:secret@localhost:5432/metrics"
    assert pg_pool.create_metrics_business_pg_pool(dsn, open=False) is sentinel
    assert received["conninfo"] == dsn
    assert received["min_size"] == 0
    assert received["max_size"] == pg_pool.METRICS_BUSINESS_POOL_MAX_SIZE == 2
    assert received["open"] is False
    assert received["configure"] is pg_pool.configure_metrics_business_session
    assert received["kwargs"] == {
        "application_name": pg_pool.METRICS_BUSINESS_APPLICATION_NAME,
        "connect_timeout": pg_pool.METRICS_BUSINESS_CONNECT_TIMEOUT,
    }


def test_business_pool_init_is_idempotent_replaces_old_pool_and_registers_once(monkeypatch):
    from database import pg_pool

    class Pool:
        def __init__(self):
            self.close_calls = []

        def close(self, timeout=5.0):
            self.close_calls.append(timeout)

    old_pool = Pool()
    new_pool = Pool()
    created = []
    registered = []
    dsn = "postgresql://metrics:secret@localhost:5432/metrics"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv(pg_pool.METRICS_GLOBAL_PG_URL_ENV, raising=False)
    monkeypatch.setattr(pg_pool, "_metrics_business_pool", old_pool)
    monkeypatch.setattr(pg_pool, "_metrics_business_pool_conninfo", "postgresql://old/db")
    monkeypatch.setattr(pg_pool, "_metrics_business_atexit_registered", False)
    monkeypatch.setattr(
        pg_pool,
        "create_metrics_business_pg_pool",
        lambda conninfo, *, open: created.append((conninfo, open)) or new_pool,
    )
    monkeypatch.setattr(pg_pool.atexit, "register", lambda callback: registered.append(callback))

    initialized = pg_pool.init_metrics_business_pg_pool(
        dsn, app_url="postgresql://app:secret@localhost:5432/app", open=False
    )
    assert initialized is new_pool
    assert old_pool.close_calls == [5.0]
    assert created == [(dsn, False)]
    assert registered == [pg_pool._shutdown_metrics_business_pg_pool]
    assert pg_pool.get_metrics_business_pg_pool() is new_pool

    again = pg_pool.init_metrics_business_pg_pool(
        dsn, app_url="postgresql://app:secret@localhost:5432/app", open=False
    )
    assert again is new_pool
    assert len(created) == 1
    assert len(registered) == 1


def test_business_pool_close_is_safe_for_missing_external_and_broken_pools(monkeypatch):
    from database import pg_pool

    class Pool:
        def __init__(self, fail=False):
            self.calls = []
            self.fail = fail

        def close(self, timeout=5.0):
            self.calls.append(timeout)
            if self.fail:
                raise RuntimeError("temporary close failure")

    monkeypatch.setattr(pg_pool, "_metrics_business_pool", None)
    monkeypatch.setattr(pg_pool, "_metrics_business_pool_conninfo", None)
    pg_pool.close_metrics_business_pg_pool()

    global_pool = Pool()
    monkeypatch.setattr(pg_pool, "_metrics_business_pool", global_pool)
    monkeypatch.setattr(pg_pool, "_metrics_business_pool_conninfo", "postgresql://u@host/db")
    pg_pool.close_metrics_business_pg_pool(timeout=1.25)
    assert global_pool.calls == [1.25]
    assert pg_pool.get_metrics_business_pg_pool() is None

    external_pool = Pool()
    pg_pool.close_metrics_business_pg_pool(external_pool)
    assert external_pool.calls == [5.0]

    broken_pool = Pool(fail=True)
    monkeypatch.setattr(pg_pool, "_metrics_business_pool", broken_pool)
    monkeypatch.setattr(pg_pool, "_metrics_business_pool_conninfo", "postgresql://u@host/db")
    pg_pool.close_metrics_business_pg_pool(broken_pool)
    assert pg_pool.get_metrics_business_pg_pool() is None


def test_business_pool_teardown_registration_is_idempotent(monkeypatch):
    from database import pg_pool

    registered = []
    monkeypatch.setattr(pg_pool, "_metrics_business_atexit_registered", False)
    monkeypatch.setattr(pg_pool.atexit, "register", lambda callback: registered.append(callback))

    first = pg_pool.register_metrics_business_pg_pool_teardown()
    second = pg_pool.register_metrics_business_pg_pool_teardown()
    assert first is pg_pool._shutdown_metrics_business_pg_pool
    assert second is first
    assert registered == [pg_pool._shutdown_metrics_business_pg_pool]


def test_database_metrics_business_connection_fails_closed_or_checks_out(monkeypatch):
    import database.database as database
    from database import pg_pool

    monkeypatch.setattr(database, "get_backend", lambda: "postgresql")
    monkeypatch.setattr(pg_pool, "get_metrics_business_pg_pool", lambda: None)
    with pytest.raises(pg_pool.MetricsBusinessPoolConfigError, match="permanece deshabilitado"):
        database.get_metrics_business_connection()

    connection = MagicMock()
    connection.autocommit = True
    pool = MagicMock()
    pool.getconn.return_value = connection

    monkeypatch.setattr(pg_pool, "get_metrics_business_pg_pool", lambda: pool)
    proxy = database.get_metrics_business_connection()
    assert isinstance(proxy, pg_pool.PgConnectionProxy)
    proxy.close()
    pool.putconn.assert_called_once_with(connection)


def test_metrics_postgres_client_aggregation_delegates_and_returns_only_counts(monkeypatch):
    from services import metrics

    marker = object()
    start, end, today = ("start", "end", "today")
    delegated = []
    with monkeypatch.context() as context:
        context.setattr(metrics, "get_backend", lambda: "postgresql")
        context.setattr(
            metrics,
            "_clients_via_function",
            lambda business_id, got_start, got_end, got_today, *, connection: (
                delegated.append((business_id, got_start, got_end, got_today, connection))
                or {"unique_completed": 2}
            ),
        )
        result = metrics._clients(14, start, end, today, connection=marker)
    assert result == {"unique_completed": 2}
    assert delegated == [(14, start, end, today, marker)]

    class Connection:
        def __init__(self, row):
            self.row = row
            self.closed = False
            self.query = None
            self.params = None

        def execute(self, query, params):
            self.query = query
            self.params = params
            return self

        def fetchone(self):
            return self.row

        def close(self):
            self.closed = True

    empty = Connection(None)
    monkeypatch.setattr(metrics, "get_connection", lambda: empty)
    assert metrics._clients_via_function(14, start, end, today) == {
        "unique_completed": 0,
        "new": 0,
        "recurrent": 0,
        "inactive_count": 0,
        "inactive_sample": [],
    }
    assert empty.closed is True
    assert empty.params == (14, start, end, today)
    assert "metrica_agregada.calcular_metricas_clientes_negocio" in empty.query

    aggregate = Connection(
        {"unique_completed": 3, "new_clients": 1, "recurrent_clients": 2, "inactive_count": 1}
    )
    result = metrics._clients_via_function(14, start, end, today, connection=aggregate)
    assert result == {
        "unique_completed": 3,
        "new": 1,
        "recurrent": 2,
        "inactive_count": 1,
        "inactive_sample": [],
    }
    assert aggregate.closed is False


def test_metrics_business_connection_sqlite_path_and_pool_error(monkeypatch, tmp_path):
    import database.database as database
    from database import pg_pool

    monkeypatch.setattr(database, "get_backend", lambda: "sqlite")
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "metrics-business.sqlite")
    connection = database.get_metrics_business_connection()
    try:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 10000
    finally:
        connection.close()

    monkeypatch.setattr(database, "get_backend", lambda: "postgresql")
    monkeypatch.setattr(pg_pool, "get_metrics_business_pg_pool", lambda: None)
    with pytest.raises(pg_pool.MetricsBusinessPoolConfigError):
        database.get_metrics_business_connection()


def _metrics_app(app_url="postgresql://app:secret@localhost:5432/app"):
    return SimpleNamespace(config={"DATABASE_URL": app_url})


def test_startup_metrics_pool_skipped_without_dsn(monkeypatch):
    from application import _init_metrics_business_pool_if_configured
    from database import pg_pool

    monkeypatch.delenv(pg_pool.METRICS_BUSINESS_PG_URL_ENV, raising=False)
    monkeypatch.setattr(
        pg_pool,
        "init_metrics_business_pg_pool",
        lambda **kwargs: pytest.fail("no debe inicializar métricas sin DSN"),
    )

    assert _init_metrics_business_pool_if_configured(_metrics_app()) is None


def test_startup_metrics_pool_uses_existing_initializer_and_teardown(monkeypatch):
    from application import _init_metrics_business_pool_if_configured
    from database import pg_pool

    app_url = "postgresql://app:secret@localhost:5432/app"
    pool = MagicMock()
    initialized = []
    registered = []
    monkeypatch.setenv(
        pg_pool.METRICS_BUSINESS_PG_URL_ENV, "postgresql://metrics:secret@localhost:5432/metrics"
    )
    monkeypatch.setattr(
        pg_pool,
        "init_metrics_business_pg_pool",
        lambda **kwargs: initialized.append(kwargs) or pool,
    )
    monkeypatch.setattr(
        pg_pool, "register_metrics_business_pg_pool_teardown", lambda: registered.append(True)
    )

    assert _init_metrics_business_pool_if_configured(_metrics_app(app_url)) is pool
    assert initialized == [{"app_url": app_url}]
    pool.connection.return_value.__enter__.return_value.execute.assert_called_once_with("SELECT 1")
    assert registered == [True]


def test_startup_metrics_pool_config_error_is_logged_without_password(monkeypatch, caplog):
    from application import _init_metrics_business_pool_if_configured
    from database import pg_pool

    error = pg_pool.MetricsBusinessPoolConfigError(
        "DSN inválido: postgresql://metrics:supersecret@localhost/db"
    )
    monkeypatch.setenv(pg_pool.METRICS_BUSINESS_PG_URL_ENV, "postgresql://invalid")
    monkeypatch.setattr(
        pg_pool, "init_metrics_business_pg_pool", lambda **kwargs: (_ for _ in ()).throw(error)
    )

    with caplog.at_level("ERROR"):
        assert _init_metrics_business_pool_if_configured(_metrics_app()) is None

    assert "Métricas comerciales deshabilitadas" in caplog.text
    assert "supersecret" not in caplog.text


def test_startup_metrics_pool_probe_failure_closes_pool(monkeypatch):
    from application import _init_metrics_business_pool_if_configured
    from database import pg_pool

    pool = MagicMock()
    pool.connection.side_effect = RuntimeError("connection failed")
    closed = []
    monkeypatch.setenv(
        pg_pool.METRICS_BUSINESS_PG_URL_ENV, "postgresql://metrics:secret@localhost:5432/metrics"
    )
    monkeypatch.setattr(pg_pool, "init_metrics_business_pg_pool", lambda **kwargs: pool)
    monkeypatch.setattr(
        pg_pool, "close_metrics_business_pg_pool", lambda target=None: closed.append(target)
    )
    monkeypatch.setattr(
        pg_pool,
        "register_metrics_business_pg_pool_teardown",
        lambda: pytest.fail("no debe registrar teardown si falla la conexión"),
    )

    assert _init_metrics_business_pool_if_configured(_metrics_app()) is None
    assert closed == [pool]
