"""Caracterización de ramas añadidas por la refactorización HIGH de Sonar."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

import database.migration_window as migration_window
import database.migrator as migrator
import services.queue_worker as queue_worker

pytestmark = pytest.mark.no_pg


def _report() -> migrator.MigrationReport:
    return migrator.MigrationReport(
        dry_run=False,
        total_tables=2,
        tables_migrated=0,
        total_rows_read=0,
        total_rows_inserted=0,
        total_rows_skipped=0,
        table_results=[],
        errors=[],
        started_at=0,
        finished_at=0,
        source_db_path="test.db",
        target_conninfo="postgresql://test",
    )


class _Pg:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.committed = False
        self.rolled_back = False

    def execute(self, sql, *args):
        self.statements.append(sql)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def test_migrator_dry_run_counts_seed_and_missing_table():
    sqlite_conn = sqlite3.connect(":memory:")
    sqlite_conn.execute("CREATE TABLE businesses (id INTEGER)")
    sqlite_conn.executemany("INSERT INTO businesses VALUES (?)", [(1,), (2,)])
    report = _report()

    migrator._run_dry_migration(sqlite_conn, ["businesses", "roles", "missing"], report)

    assert report.total_rows_read == 2
    assert report.tables_migrated == 1
    assert report.table_results[1].rows_read == 0
    assert report.table_results[2].error == "Tabla no existe en SQLite: missing"
    assert report.errors


def test_migrator_write_tables_handles_seed_and_rows(monkeypatch):
    report = _report()
    pg_conn = _Pg()
    calls = []

    def fake_migrate(sqlite_conn, pg_conn, table_name, *, batch_size):
        calls.append((table_name, batch_size))
        return migrator.TableMigrationResult(table_name, 2, 1, 1)

    monkeypatch.setattr(migrator, "_migrate_table", fake_migrate)
    migrator._write_tables(object(), pg_conn, ["roles", "users"], 7, report)

    assert calls == [("users", 7)]
    assert report.tables_migrated == 1
    assert report.total_rows_read == 2
    assert report.total_rows_inserted == 1
    assert report.total_rows_skipped == 1


def test_migrator_write_pipeline_commits_and_rolls_back(monkeypatch):
    pg_conn = _Pg()
    report = _report()
    monkeypatch.setattr(migrator, "_write_tables", lambda *args: None)
    monkeypatch.setattr(migrator, "_migrate_self_fks", lambda *args: None)
    monkeypatch.setattr(migrator, "_reset_sequences_pg", lambda *args: ["users: 2"])
    monkeypatch.setattr(migrator, "_verify_foreign_keys_pg", lambda *args: [])

    migrator._run_write_migration(object(), pg_conn, [], 10, report)
    assert pg_conn.committed is True

    failing = _Pg()
    monkeypatch.setattr(migrator, "_verify_foreign_keys_pg", lambda *args: ["bad fk"])
    with pytest.raises(migrator.MigrationError, match="integridad"):
        migrator._run_write_migration(object(), failing, [], 10, report)
    assert failing.rolled_back is True


def test_migration_window_rejects_duplicate_and_invalid_manifest_entries():
    valid = {"version": 1, "name": migration_window.EXPECTED_NAMES[1], "sha256": "a" * 64}
    with pytest.raises(migration_window.MigrationWindowError, match="duplicada"):
        migration_window._manifest_files_by_version([valid, valid])
    with pytest.raises(migration_window.MigrationWindowError, match="Checksum"):
        migration_window._manifest_files_by_version(
            [{"version": 1, "name": migration_window.EXPECTED_NAMES[1], "sha256": "bad"}]
        )


def test_queue_worker_report_branches(monkeypatch):
    connection = SimpleNamespace(execute=lambda *args: None)
    row = {
        "id": 1,
        "business_id": 2,
        "report_type": "weekly",
        "frequency": "weekly",
        "delivery_time": "09:00",
        "timezone": "UTC",
        "recipient_email": "a@example.test",
        "recipient_whatsapp": "+1000",
    }
    monkeypatch.setattr(queue_worker, "_should_send_report", lambda now, config: False)
    assert queue_worker._process_scheduled_report(connection, row, object(), "20260101") == 0

    monkeypatch.setattr(queue_worker, "_should_send_report", lambda now, config: True)
    monkeypatch.setattr(queue_worker, "_build_report_contents", lambda *args: None)
    assert queue_worker._process_scheduled_report(connection, row, object(), "20260101") == 0

    monkeypatch.setattr(queue_worker, "_build_report_contents", lambda *args: {"pdf": b"pdf"})
    monkeypatch.setattr(queue_worker, "_enqueue_report_delivery", lambda **kwargs: True)
    assert queue_worker._process_scheduled_report(connection, row, object(), "20260101") == 2
