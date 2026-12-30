"""Escenarios de auditoría cruzada sobre datos sintéticos."""

# ruff: noqa: F811

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter

import pytest

from database import database as database_module
from services import appointments, billing, billing_notices
from services.billing_notice_policy import ExceptionRule
from tests.test_superadmin_management import db_connect, management  # noqa: F401

pytestmark = [pytest.mark.no_pg, pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)]
ACTOR = {"id": 1, "email": "audit@example.test", "ip": "127.0.0.1"}


def test_pending_payment_protects_from_hold_until_rejected(management):
    business, other = management
    now = datetime.now(UTC)
    charge = billing.create_manual_charge(
        business,
        12501,
        now - timedelta(days=15),
        "Deuda sintética",
        ACTOR,
        idempotency_key="a1510-charge",
        at_time=now,
    )
    payment = billing.register_payment(
        business, 1000, now, "cash", actor=ACTOR, idempotency_key="a1510-pending", at_time=now
    )
    with pytest.raises(ValueError, match="deuda|protecciones"):
        billing_notices.transition_hold(
            business,
            suspend=True,
            automatic=False,
            actor=ACTOR,
            reason="Auditoría",
            operation_key="a1510-too-early",
            now=now,
        )
    assert not billing_notices.portal_notices(business, now)["financial_suspension"]
    billing.reject_payment(payment["payment_id"], "Sin comprobante", ACTOR, "a1510-reject", now)
    event = billing_notices.transition_hold(
        business,
        suspend=True,
        automatic=False,
        actor=ACTOR,
        reason="Auditoría",
        operation_key="a1510-hold",
        now=now,
    )
    assert event
    assert billing_notices.portal_notices(business, now)["financial_suspension"]
    assert not billing_notices.portal_notices(other, now)["financial_suspension"]
    assert billing.get_charge_detail(charge["charge_id"])["outstanding_cents"] == 12501


def test_hold_blocks_booking_and_reactivation_requires_explicit_transition(management):
    business, other = management
    now = datetime.now(UTC)
    date = (now + timedelta(days=21)).date()
    while date.weekday() != 0:
        date += timedelta(days=1)
    first = appointments.create_appointment(
        "Cliente Audit",
        "3838439222",
        "Servicio Alfa",
        date.isoformat(),
        "09:00",
        business,
        idempotency_key="a1510-first",
    )
    assert first["success"], first
    billing.create_manual_charge(
        business,
        20000,
        now - timedelta(days=15),
        "Deuda sintética",
        ACTOR,
        idempotency_key="a1510-due",
        at_time=now,
    )
    billing_notices.transition_hold(
        business,
        suspend=True,
        automatic=False,
        actor=ACTOR,
        reason="Auditoría",
        operation_key="a1510-hold",
        now=now,
    )
    blocked = appointments.create_appointment(
        "Segundo Audit", "3838439333", "Servicio Alfa", date.isoformat(), "11:00", business
    )
    assert blocked["reason"] == "booking_unavailable"
    assert (
        appointments.reschedule_appointment_admin(
            first["appointment_id"], date.isoformat(), "11:00", business
        )["reason"]
        == "booking_unavailable"
    )
    assert billing_notices.business_history(business)["hold"]["active"]
    assert not billing_notices.business_history(other)["hold"]
    billing_notices.transition_hold(
        business,
        suspend=False,
        automatic=False,
        actor=ACTOR,
        reason="Auditoría",
        operation_key="a1510-release",
        now=now,
    )
    assert appointments.create_appointment(
        "Segundo Audit", "3838439333", "Servicio Alfa", date.isoformat(), "11:00", business
    )["success"]


def test_financial_dashboard_queries_are_bounded(management, db_connect, monkeypatch):
    business, _ = management
    now = datetime.now(UTC)
    counts = []

    def traced_connection():
        connection = db_connect()
        connection.set_trace_callback(lambda statement: counts.append(statement))
        return connection

    monkeypatch.setattr(billing_notices, "get_connection", traced_connection)
    created = 0
    for count in (1, 10, 50, 100):
        with db_connect() as connection:
            for index in range(created, count):
                if index == 0:
                    business_id = business
                else:
                    business_id = connection.execute(
                        "INSERT INTO businesses(name,slug,active,pending) VALUES (?,?,TRUE,FALSE)",
                        (f"Panel {index}", f"a1510-panel-{index}"),
                    ).lastrowid
                connection.execute(
                    "INSERT INTO billing_charges(business_id,charge_type,amount_cents,due_at,"
                    "reason,idempotency_key) VALUES (?,'manual_exception',1001,?,'Panel sintético',?)",
                    (business_id, now.isoformat(), f"a1510-panel-{index}"),
                )
        created = count
        counts.clear()
        start = perf_counter()
        first = billing_notices.panel_data(now)
        elapsed_ms = (perf_counter() - start) * 1000
        assert len(first["rows"]) == min(count, 50)
        assert all(row["summary"]["outstanding_cents"] == 1001 for row in first["rows"])
        query_count = len(counts)
        print(f"panel synthetic {count}: {query_count} SQL, {elapsed_ms:.1f} ms")
        assert query_count <= 10
        if count == 100:
            counts.clear()
            second = billing_notices.panel_data(now, page=2)
            assert len(second["rows"]) == 50
            assert len(counts) <= 10


def test_grouped_panel_matches_individual_ledger_and_decisions(management, db_connect):
    business, other = management
    now = datetime.now(UTC)
    charge = billing.create_manual_charge(
        business,
        12501,
        now - timedelta(days=12),
        "Cargo parcial",
        ACTOR,
        idempotency_key="a1510-panel-partial",
        at_time=now,
    )
    billing.create_manual_charge(
        other,
        3000,
        now + timedelta(days=5),
        "Cargo futuro",
        ACTOR,
        idempotency_key="a1510-panel-future",
        at_time=now,
    )
    billing.register_payment(
        other, 500, now, "cash", actor=ACTOR, idempotency_key="a1510-panel-pending", at_time=now
    )
    payment = billing.register_payment(
        business,
        1000,
        now,
        "cash",
        actor=ACTOR,
        allocations=[{"charge_id": charge["charge_id"], "amount_cents": 1000}],
        idempotency_key="a1510-panel-payment",
        at_time=now,
    )
    billing.confirm_payment(payment["payment_id"], ACTOR, "a1510-panel-confirm", now)
    billing_notices.add_rule(
        business,
        ExceptionRule(
            now - timedelta(days=1),
            None,
            charge["charge_id"],
            False,
            False,
            now + timedelta(days=14),
        ),
        ACTOR,
        "Prórroga sintética",
        "a1510-panel-rule",
    )
    panel = billing_notices.panel_data(now)
    assert len(panel["rows"]) == 2
    with db_connect() as connection:
        for row in panel["rows"]:
            assert row["summary"] == billing._current_summary(connection, row["id"], now, now)
            assert row["decision"] == billing_notices._decision(connection, row["id"], now)
    assert panel["rows"][0]["summary"]["outstanding_cents"] == 11501
    assert panel["rows"][1]["summary"]["counts"]["payments_pending"] == 1


def test_failed_sqlite_migration_rolls_back_and_retries(tmp_path, monkeypatch, db_connect):
    migration_dir = tmp_path / "migrations"
    migration_dir.mkdir()
    (migration_dir / "001_failure.sql").write_text(
        "CREATE TABLE audit_partial(id INTEGER PRIMARY KEY); INSERT INTO missing_table VALUES (1);",
        encoding="utf-8",
    )
    database_path = tmp_path / "audit.sqlite"
    monkeypatch.setattr(database_module, "MIGRATIONS_DIR", migration_dir)
    monkeypatch.setattr(database_module, "DATABASE_PATH", database_path)
    with pytest.raises(sqlite3.OperationalError, match="missing_table"):
        database_module.apply_migrations()
    with sqlite3.connect(database_path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='audit_partial'"
        ).fetchone()
        version = connection.execute("SELECT version FROM schema_version WHERE id=1").fetchone()
    assert table is None
    assert version is None or version[0] == 0
    (migration_dir / "001_failure.sql").write_text(
        "CREATE TABLE audit_partial(id INTEGER PRIMARY KEY); INSERT INTO audit_partial VALUES (1);",
        encoding="utf-8",
    )
    database_module.apply_migrations()
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT id FROM audit_partial").fetchone() == (1,)
        assert connection.execute("SELECT version FROM schema_version WHERE id=1").fetchone() == (
            1,
        )
        assert connection.execute("SELECT version FROM migration_log").fetchone() == (1,)
    database_module.apply_migrations()


def test_failed_upgrade_preserves_existing_data_and_metadata(tmp_path, monkeypatch, db_connect):
    migration_dir = tmp_path / "migrations"
    migration_dir.mkdir()
    (migration_dir / "001_initial.sql").write_text(
        "CREATE TABLE audit_business(id INTEGER PRIMARY KEY, amount_cents INTEGER NOT NULL); "
        "INSERT INTO audit_business VALUES (1, 12501);",
        encoding="utf-8",
    )
    database_path = tmp_path / "upgrade.sqlite"
    monkeypatch.setattr(database_module, "MIGRATIONS_DIR", migration_dir)
    monkeypatch.setattr(database_module, "DATABASE_PATH", database_path)
    database_module.apply_migrations()
    upgrade = migration_dir / "002_upgrade.sql"
    upgrade.write_text(
        "PRAGMA foreign_keys = OFF; BEGIN; "
        "ALTER TABLE audit_business ADD COLUMN status TEXT; "
        "UPDATE audit_business SET status='kept' WHERE id=1; "
        "INSERT INTO missing_table VALUES (1); COMMIT; PRAGMA foreign_keys = ON;",
        encoding="utf-8",
    )
    with pytest.raises(sqlite3.OperationalError, match="missing_table"):
        database_module.apply_migrations()
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT * FROM audit_business").fetchone() == (1, 12501)
        assert (
            connection.execute("PRAGMA table_info(audit_business)").fetchall()[-1][1]
            == "amount_cents"
        )
        assert connection.execute("SELECT version FROM schema_version WHERE id=1").fetchone() == (
            1,
        )
        assert connection.execute("SELECT version FROM migration_log").fetchall() == [(1,)]
    upgrade.write_text(
        "PRAGMA foreign_keys = OFF; BEGIN; "
        "ALTER TABLE audit_business ADD COLUMN status TEXT; "
        "UPDATE audit_business SET status='kept' WHERE id=1; "
        "COMMIT; PRAGMA foreign_keys = ON;",
        encoding="utf-8",
    )
    database_module.apply_migrations()
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT amount_cents,status FROM audit_business").fetchone() == (
            12501,
            "kept",
        )
        assert connection.execute("SELECT version FROM schema_version WHERE id=1").fetchone() == (
            2,
        )


def test_migration_metadata_failure_rolls_back_schema_and_version(
    tmp_path, monkeypatch, db_connect
):
    staged = tmp_path / "migrations"
    staged.mkdir()
    path = tmp_path / "metadata.sqlite"
    monkeypatch.setattr(database_module, "MIGRATIONS_DIR", staged)
    monkeypatch.setattr(database_module, "DATABASE_PATH", path)
    database_module.apply_migrations()
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO migration_log(version,name) VALUES (1,'conflicting_migration.sql')"
        )
    (staged / "001_new.sql").write_text(
        "CREATE TABLE uncommitted_table(id INTEGER);", encoding="utf-8"
    )
    with pytest.raises(sqlite3.IntegrityError):
        database_module.apply_migrations()
    with sqlite3.connect(path) as connection:
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name='uncommitted_table'"
            ).fetchone()
            is None
        )
        assert connection.execute("SELECT version FROM schema_version").fetchone() is None
        assert connection.execute("SELECT name FROM migration_log").fetchone() == (
            "conflicting_migration.sql",
        )


def test_migration_rejects_script_rollback_before_changing_schema(
    tmp_path, monkeypatch, db_connect
):
    staged = tmp_path / "migrations"
    staged.mkdir()
    (staged / "001_bad.sql").write_text(
        "CREATE TABLE should_not_exist(id INTEGER); ROLLBACK;", encoding="utf-8"
    )
    path = tmp_path / "rollback.sqlite"
    monkeypatch.setattr(database_module, "MIGRATIONS_DIR", staged)
    monkeypatch.setattr(database_module, "DATABASE_PATH", path)
    with pytest.raises(ValueError, match="Control transaccional"):
        database_module.apply_migrations()
    with sqlite3.connect(path) as connection:
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name='should_not_exist'"
            ).fetchone()
            is None
        )
        assert connection.execute("SELECT version FROM schema_version").fetchone() is None


def test_real_sqlite_upgrade_and_populated_backup_restore(tmp_path, monkeypatch, db_connect):
    source = Path(database_module.__file__).resolve().parent.parent / "migrations"
    staged = tmp_path / "migrations"
    staged.mkdir()
    for migration in source.glob("*.sql"):
        if int(migration.name.split("_")[0]) <= 51:
            (staged / migration.name).write_bytes(migration.read_bytes())
    path = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(database_module, "MIGRATIONS_DIR", staged)
    monkeypatch.setattr(database_module, "DATABASE_PATH", path)
    database_module.apply_migrations()
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES ('Auditoría','audit',1,0)"
        )
        business = connection.execute("SELECT id FROM businesses WHERE slug='audit'").fetchone()[0]
        connection.execute(
            "INSERT INTO billing_charges(business_id,charge_type,amount_cents,due_at,"
            "reason,idempotency_key) VALUES (?,'manual_exception',12501,?,'Cargo conservado','a1510')",
            (business, datetime.now(UTC).isoformat()),
        )
    newest = source / "052_billing_notices.sql"
    (staged / newest.name).write_bytes(newest.read_bytes())
    database_module.apply_migrations()
    database_module.apply_migrations()
    restore = tmp_path / "restored.sqlite"
    with sqlite3.connect(path) as original, sqlite3.connect(restore) as target:
        original.backup(target)
    with sqlite3.connect(restore) as connection:
        assert connection.execute("SELECT version FROM schema_version").fetchone() == (52,)
        assert connection.execute("SELECT COUNT(*) FROM migration_log").fetchone() == (52,)
        assert connection.execute(
            "SELECT amount_cents FROM billing_charges WHERE business_id=?", (business,)
        ).fetchone() == (12501,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_concurrent_sqlite_migration_retry_has_one_version_record(
    tmp_path, monkeypatch, db_connect
):
    staged = tmp_path / "migrations"
    staged.mkdir()
    path = tmp_path / "concurrent.sqlite"
    monkeypatch.setattr(database_module, "MIGRATIONS_DIR", staged)
    monkeypatch.setattr(database_module, "DATABASE_PATH", path)
    database_module.apply_migrations()
    (staged / "001_test.sql").write_text(
        "CREATE TABLE concurrent_test(value INTEGER);", encoding="utf-8"
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: database_module.apply_migrations(), range(2)))
    assert results == [None, None]
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT version FROM schema_version").fetchone() == (1,)
        assert connection.execute("SELECT COUNT(*) FROM migration_log").fetchone() == (1,)
