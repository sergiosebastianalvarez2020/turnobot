"""Restore a populated synthetic financial ledger into a second disposable database."""

import os
import shutil
import subprocess
from uuid import uuid4

import psycopg
import pytest

from database import pg_migrator
from tests_pg._helpers import (
    build_test_db_conninfo,
    create_test_database,
    drop_test_database,
    new_db_name,
)

pytestmark = pytest.mark.pg_live


def _tool_major(command: list[str]) -> int:
    result = subprocess.run(
        [*command, "--version"], check=True, capture_output=True, text=True, timeout=20
    )
    return int(result.stdout.strip().split()[-1].split(".")[0])


def test_populated_financial_backup_restores_in_isolated_database(pg_enabled, tmp_path):
    container = os.getenv("TURNOBOT_TEST_PG_CONTAINER")
    dump = shutil.which("pg_dump")
    restore = shutil.which("pg_restore")
    if container:
        dump_command = ["docker", "exec", container, "pg_dump"]
        restore_command = ["docker", "exec", container, "pg_restore"]
    else:
        assert dump and restore, "Se requieren pg_dump y pg_restore para el simulacro"
        dump_command = [dump]
        restore_command = [restore]
    with psycopg.connect(pg_enabled) as connection:
        server_major = connection.info.server_version // 10000
    dump_major = _tool_major(dump_command)
    restore_major = _tool_major(restore_command)
    assert (dump_major, restore_major) == (server_major, server_major), (
        f"Herramientas PostgreSQL {dump_major}/{restore_major} incompatibles "
        f"con el servidor {server_major}"
    )
    print(f"backup tools: pg_dump {dump_major}, pg_restore {restore_major}; server {server_major}")
    source_name = new_db_name()
    target_name = new_db_name()
    create_test_database(pg_enabled, source_name)
    try:
        create_test_database(pg_enabled, target_name)
        try:
            source = build_test_db_conninfo(pg_enabled, source_name)
            target = build_test_db_conninfo(pg_enabled, target_name)
            pg_migrator.run_migrations(source)
            with psycopg.connect(source) as connection:
                business = connection.execute(
                    "INSERT INTO businesses(name,slug) VALUES ('Audit restore','a1510-restore') "
                    "RETURNING id"
                ).fetchone()[0]
                charge = connection.execute(
                    "INSERT INTO billing_charges(business_id,charge_type,amount_cents,due_at,"
                    "reason,idempotency_key) VALUES (%s,'manual_exception',12501,NOW(),"
                    "'Cargo restaurado','a1510-charge') RETURNING id",
                    (business,),
                ).fetchone()[0]
                payment = connection.execute(
                    "INSERT INTO billing_payments(business_id,status,confirmation_mode,"
                    "amount_cents,paid_at,method,idempotency_key,registered_by_platform_user_id,"
                    "registered_at,confirmed_by_platform_user_id,confirmed_at) VALUES "
                    "(%s,'confirmed','one_step',1000,NOW(),'cash','a1510-payment',1,NOW(),1,NOW()) "
                    "RETURNING id",
                    (business,),
                ).fetchone()[0]
                connection.execute(
                    "INSERT INTO billing_payment_allocations(business_id,payment_id,charge_id,"
                    "amount_cents,idempotency_key) VALUES (%s,%s,%s,1000,'a1510-allocation')",
                    (business, payment, charge),
                )
            if container:
                archive = f"/tmp/a1510_{uuid4().hex}.dump"
                subprocess.run(
                    [*dump_command, "-U", "postgres", "-Fc", "-f", archive, source_name],
                    check=True,
                    timeout=120,
                )
                subprocess.run(
                    [
                        *restore_command,
                        "--exit-on-error",
                        "--no-owner",
                        "-U",
                        "postgres",
                        "-d",
                        target_name,
                        archive,
                    ],
                    check=True,
                    timeout=120,
                )
            else:
                archive = tmp_path / "a1510_populated.dump"
                subprocess.run(
                    [*dump_command, "-Fc", "-f", str(archive), source], check=True, timeout=120
                )
                subprocess.run(
                    [*restore_command, "--exit-on-error", "--no-owner", "-d", target, str(archive)],
                    check=True,
                    timeout=120,
                )
            with psycopg.connect(target) as connection:
                assert connection.execute(
                    "SELECT c.amount_cents, a.amount_cents FROM billing_charges c "
                    "JOIN billing_payment_allocations a ON a.charge_id=c.id "
                    "AND a.business_id=c.business_id WHERE c.business_id=%s",
                    (business,),
                ).fetchone() == (12501, 1000)
                assert connection.execute(
                    "SELECT status, amount_cents FROM billing_payments WHERE business_id=%s",
                    (business,),
                ).fetchone() == ("confirmed", 1000)
                assert connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone() == (
                    43,
                )
        finally:
            drop_test_database(pg_enabled, target_name)
    finally:
        drop_test_database(pg_enabled, source_name)
