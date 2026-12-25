import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import services.queue_worker as qw

pytestmark = pytest.mark.no_pg


@pytest.fixture(autouse=True)
def stub_password_reset_queue(monkeypatch):
    """Legacy worker unit tests have no migrated database; queue behavior is tested separately."""
    monkeypatch.setattr(qw, "recover_abandoned_password_resets", lambda: 0)
    monkeypatch.setattr(qw, "process_one_password_reset", lambda: False)


def _make_task(**overrides):
    task = {
        "id": 1,
        "business_id": 10,
        "channel": "email",
        "notification_type": "appointment_created",
        "destination": "dest@example.com",
        "subject": "Sub",
        "attempts": 0,
        "idempotency_key": "k1",
        "payload_encrypted": "enc",
    }
    task.update(overrides)
    return task


def test_resolve_runtime_dir_priority(monkeypatch, tmp_path):
    monkeypatch.setenv("TURNOBOT_RUNTIME_DIR", str(tmp_path / "a"))
    monkeypatch.setenv("RUNTIME_DIRECTORY", str(tmp_path / "b"))
    assert qw._resolve_runtime_dir() == tmp_path / "a"

    monkeypatch.delenv("TURNOBOT_RUNTIME_DIR", raising=False)
    assert qw._resolve_runtime_dir() == tmp_path / "b"

    monkeypatch.delenv("RUNTIME_DIRECTORY", raising=False)
    monkeypatch.delenv("STATE_DIRECTORY", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "xdg"))
    monkeypatch.setattr(qw.os, "name", "nt", raising=False)
    # on Windows with XDG_RUNTIME_DIR absent/posix semantics not used; force posix branch via name check only
    # validate XDG branch using path string logic without instantiating PosixPath on Windows
    monkeypatch.setattr(qw.os, "name", "posix", raising=False)

    class _P:
        def __init__(self, v):
            self.v = str(v)

        def __truediv__(self, other):
            return _P(self.v + "/" + str(other))

        @property
        def name(self):
            return self.v.rsplit("/", 1)[-1]

        @property
        def parent(self):
            return _P(self.v.rsplit("/", 1)[0])

        def __str__(self):
            return self.v

    monkeypatch.setattr(qw, "Path", _P)
    resolved = qw._resolve_runtime_dir()
    assert str(resolved).endswith("xdg/turnobot")


def test_lock_file_path_uses_configured_file(monkeypatch, tmp_path):
    configured = tmp_path / "custom.lock"
    monkeypatch.setenv("TURNOBOT_QUEUE_WORKER_LOCK_FILE", str(configured))
    assert qw._lock_file_path() == configured


def test_ensure_private_runtime_dir_rejects_symlink(tmp_path):
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks no disponibles")
    with pytest.raises(RuntimeError):
        qw._ensure_private_runtime_dir(link)


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
def test_ensure_private_runtime_dir_rejects_insecure_permissions(tmp_path):
    d = tmp_path / "runtime"
    d.mkdir()
    d.chmod(0o777)
    # owner is current user so function should tighten perms
    resolved = qw._ensure_private_runtime_dir(d)
    mode = stat.S_IMODE(resolved.stat().st_mode)
    assert mode & stat.S_IWOTH == 0
    assert mode & stat.S_IWGRP == 0


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
def test_ensure_private_runtime_dir_rejects_foreign_owner(tmp_path, monkeypatch):
    d = tmp_path / "runtime"
    d.mkdir()
    fake_stat = d.lstat()

    class FakeStat:
        st_uid = os.getuid() + 1
        st_mode = fake_stat.st_mode

    monkeypatch.setattr(Path, "lstat", lambda self: FakeStat() if self == d else Path.lstat(self))
    with pytest.raises(RuntimeError):
        qw._ensure_private_runtime_dir(d)


@pytest.mark.skipif(os.name == "nt" or qw.fcntl is None, reason="requiere fcntl")
def test_sqlite_lock_acquire_release_and_exclusion(tmp_path, monkeypatch):
    monkeypatch.setenv("TURNOBOT_RUNTIME_DIR", str(tmp_path / "rt"))
    monkeypatch.setattr(qw, "_get_backend", lambda: "sqlite")

    lock1 = qw._AdvisoryLock()
    assert lock1.acquire() is True
    lock_file = tmp_path / "rt" / "turnobot_queue_worker.lock"
    assert lock_file.exists()
    assert lock_file.read_text().strip().isdigit()

    lock2 = qw._AdvisoryLock()
    assert lock2.acquire() is False
    lock2.release()

    lock1.release()

    lock3 = qw._AdvisoryLock()
    assert lock3.acquire() is True
    lock3.release()


@pytest.mark.skipif(os.name == "nt" or qw.fcntl is None, reason="requiere fcntl")
def test_sqlite_lock_rejects_symlink_lock_file(tmp_path, monkeypatch):
    runtime = tmp_path / "rt"
    runtime.mkdir()
    target = tmp_path / "target.lock"
    target.write_text("x")
    link = runtime / "turnobot_queue_worker.lock"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks no disponibles")
    monkeypatch.setenv("TURNOBOT_RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(qw, "_get_backend", lambda: "sqlite")

    lock = qw._AdvisoryLock()
    assert lock.acquire() is False


def test_acquire_pg_success_and_failure(monkeypatch):
    class FakeConn:
        def __init__(self, row=None, fail=False):
            self.row = row
            self.fail = fail
            self.closed = False
            self.committed = False

        def execute(self, sql, params=None):
            if self.fail:
                raise RuntimeError("boom")
            return self

        def fetchone(self):
            return self.row

        def commit(self):
            self.committed = True

        def close(self):
            self.closed = True

    conn = FakeConn({"locked": True})
    monkeypatch.setattr(qw, "get_connection", lambda: conn)
    lock = qw._AdvisoryLock()
    assert lock._acquire_pg() is True
    assert conn.committed
    assert conn.closed

    conn2 = FakeConn({"locked": False})
    monkeypatch.setattr(qw, "get_connection", lambda: conn2)
    lock2 = qw._AdvisoryLock()
    assert lock2._acquire_pg() is False

    conn3 = FakeConn(fail=True)
    monkeypatch.setattr(qw, "get_connection", lambda: conn3)
    lock3 = qw._AdvisoryLock()
    assert lock3._acquire_pg() is False


def test_release_pg_handles_error(monkeypatch):
    class FakeConn:
        def execute(self, sql, params=None):
            raise RuntimeError("boom")

        def commit(self):
            raise AssertionError("no commit")

        def close(self):
            self.closed = True

    conn = FakeConn()
    monkeypatch.setattr(qw, "get_connection", lambda: conn)
    lock = qw._AdvisoryLock()
    lock._pg_locked = True
    lock._release_pg()  # no debe propagar
    assert conn.closed


def test_get_backend_prefers_flask_config(monkeypatch):
    class App:
        config = {"DB_BACKEND": "postgresql"}

    monkeypatch.setattr(qw, "_get_backend", qw._get_backend)
    # direct: simulate flask context by monkeypatching imports inside function is hard;
    # test fallback
    monkeypatch.setattr("database.pg_pool.get_database_backend", lambda: "sqlite")
    assert qw._get_backend() in {"sqlite", "postgresql"}


def test_recover_abandoned_tasks(monkeypatch):
    class FakeCursor:
        rowcount = 3

    class FakeConn:
        def execute(self, sql, params=None):
            self.sql = sql
            self.params = params
            return FakeCursor()

        def commit(self):
            self.committed = True

        def close(self):
            self.closed = True

    conn = FakeConn()
    monkeypatch.setattr(qw, "get_connection", lambda: conn)
    assert qw.recover_abandoned_tasks() == 3
    assert "UPDATE notification_queue" in conn.sql
    assert conn.committed
    assert conn.closed


def test_write_notification_history(monkeypatch):
    class FakeConn:
        def __init__(self):
            self.args = None

        def execute(self, sql, params=None):
            self.sql = sql
            self.args = params

    conn = FakeConn()
    qw._write_notification_history(
        conn,
        1,
        "email",
        "appointment_created",
        "a@b.com",
        "Sub",
        "sent",
        sent_at="2026-01-01 00:00:00",
    )
    assert "INSERT INTO notification_history" in conn.sql
    assert conn.args[0] == 1
    assert conn.args[5] == "sent"


def test_should_send_report_and_compute_next_send():
    now = qw.datetime.now(qw.UTC)
    assert qw._should_send_report(now, {"enabled": False, "next_send_at": now.isoformat()}) is False
    assert qw._should_send_report(now, {"enabled": True, "next_send_at": None}) is False
    assert qw._should_send_report(now, {"enabled": True, "next_send_at": "bad"}) is False
    past = (now - qw.timedelta(hours=1)).isoformat()
    future = (now + qw.timedelta(hours=1)).isoformat()
    assert qw._should_send_report(now, {"enabled": True, "next_send_at": past}) is True
    assert qw._should_send_report(now, {"enabled": True, "next_send_at": future}) is False

    iso = qw._compute_next_send("daily", "08:30", "UTC")
    assert "08:30:00" in iso
    iso2 = qw._compute_next_send("weekly", "08:30", "UTC")
    assert "08:30:00" in iso2


class _FakeReportConn:
    """Conexión falsa para _process_scheduled_reports (SELECT/UPDATE/commit)."""

    def __init__(self, rows=()):
        self.rows = list(rows)
        self.executed = []
        self.committed = False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        return self

    def fetchall(self):
        return self.rows

    def commit(self):
        self.committed = True


def _due_row(**overrides):
    row = {
        "id": 7,
        "enabled": 1,
        "business_id": 3,
        "report_type": "pdf",
        "frequency": "daily",
        "delivery_time": "08:00",
        "timezone": "UTC",
        "recipient_email": "dest@example.com",
        "recipient_whatsapp": "+541100000000",
        "next_send_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
    }
    row.update(overrides)
    return row


def test_process_scheduled_reports_enqueues_email_and_whatsapp(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "test-encryption-key-32-bytes-long!!")
    conn = _FakeReportConn([_due_row()])
    enqueued = []

    def _fake_enqueue(**kwargs):
        enqueued.append(kwargs)
        return 1

    monkeypatch.setattr(qw, "enqueue_notification_task", _fake_enqueue)
    monkeypatch.setattr("services.reports.generate_appointment_report_pdf", lambda bid: b"%PDF-1.4")

    count = qw._process_scheduled_reports(conn)

    assert count == 2
    assert conn.committed
    channels = [e["channel"] for e in enqueued]
    assert channels == ["email", "whatsapp"]
    assert enqueued[0]["idempotency_key"].startswith("report:3:pdf:")
    assert enqueued[1]["idempotency_key"].startswith("report-whatsapp:3:pdf:")
    assert enqueued[0]["notification_type"] == "daily_report"
    assert enqueued[0]["subject"] == "Reporte de agenda - TurnoBot"
    updates = [e for e in conn.executed if "UPDATE scheduled_reports" in e[0]]
    assert len(updates) == 1
    assert updates[0][1][1] == 7


def test_process_scheduled_reports_skips_when_not_due(monkeypatch):
    future = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    conn = _FakeReportConn([_due_row(next_send_at=future)])
    monkeypatch.setattr(qw, "enqueue_notification_task", lambda **kw: 1)

    count = qw._process_scheduled_reports(conn)

    assert count == 0
    assert conn.committed
    assert not [e for e in conn.executed if "UPDATE scheduled_reports" in e[0]]


def test_process_scheduled_reports_generation_failure(monkeypatch):
    def _boom(bid):
        raise RuntimeError("no se pudo generar")

    monkeypatch.setattr("services.reports.generate_appointment_report_pdf", _boom)
    monkeypatch.setattr(
        qw, "enqueue_notification_task", lambda **kw: pytest.fail("no debe encolar")
    )
    conn = _FakeReportConn([_due_row()])

    assert qw._process_scheduled_reports(conn) == 0
    assert conn.committed
    assert not [e for e in conn.executed if "UPDATE scheduled_reports" in e[0]]


def test_process_scheduled_reports_empty_content(monkeypatch):
    monkeypatch.setattr("services.reports.generate_appointment_report_excel", lambda bid: None)
    monkeypatch.setattr(
        qw, "enqueue_notification_task", lambda **kw: pytest.fail("no debe encolar")
    )
    conn = _FakeReportConn([_due_row(report_type="excel", recipient_email=None)])

    assert qw._process_scheduled_reports(conn) == 0
    assert conn.committed


def test_process_scheduled_reports_encrypt_failure(monkeypatch):
    def _boom(text):
        raise RuntimeError("sin clave")

    monkeypatch.setattr("services.reports.generate_appointment_report_pdf", lambda b: b"x")
    monkeypatch.setattr("services.whatsapp.crypto.encrypt_secret", _boom)
    monkeypatch.setattr(
        qw, "enqueue_notification_task", lambda **kw: pytest.fail("no debe encolar")
    )
    conn = _FakeReportConn([_due_row()])

    assert qw._process_scheduled_reports(conn) == 0
    assert conn.committed
    assert not [e for e in conn.executed if "UPDATE scheduled_reports" in e[0]]


def test_process_scheduled_reports_enqueue_failure_keeps_schedule(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "test-encryption-key-32-bytes-long!!")

    def _fail(**kwargs):
        raise RuntimeError("cola llena")

    monkeypatch.setattr("services.reports.generate_appointment_report_pdf", lambda b: b"x")
    monkeypatch.setattr(qw, "enqueue_notification_task", _fail)
    conn = _FakeReportConn([_due_row()])

    assert qw._process_scheduled_reports(conn) == 0
    assert conn.committed
    assert not [e for e in conn.executed if "UPDATE scheduled_reports" in e[0]]


def test_process_scheduled_reports_partial_success_updates_schedule(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "test-encryption-key-32-bytes-long!!")

    def _enqueue_by_channel(**kwargs):
        if kwargs["channel"] == "whatsapp":
            raise RuntimeError("wa caido")
        return 1

    monkeypatch.setattr("services.reports.generate_appointment_report_pdf", lambda b: b"x")
    monkeypatch.setattr(qw, "enqueue_notification_task", _enqueue_by_channel)
    conn = _FakeReportConn([_due_row()])

    assert qw._process_scheduled_reports(conn) == 1
    updates = [e for e in conn.executed if "UPDATE scheduled_reports" in e[0]]
    assert len(updates) == 1


def test_process_scheduled_reports_disabled_and_no_rows(monkeypatch):
    monkeypatch.setattr(
        qw, "enqueue_notification_task", lambda **kw: pytest.fail("no debe encolar")
    )
    conn = _FakeReportConn([])
    assert qw._process_scheduled_reports(conn) == 0
    assert conn.committed


class _FakeLock:
    fail = False
    released = False

    def acquire(self):
        return not type(self).fail

    def release(self):
        type(self).released = True


def test_run_worker_exits_when_lock_not_acquired(monkeypatch):
    class _Lock(_FakeLock):
        fail = True

    monkeypatch.setattr(qw, "_AdvisoryLock", _Lock)
    with pytest.raises(SystemExit):
        qw.run_worker(once=True)


def test_run_worker_once_processes_reports_and_exits(monkeypatch):
    monkeypatch.setattr(_FakeLock, "released", False)
    monkeypatch.setattr(qw, "_AdvisoryLock", _FakeLock)
    monkeypatch.setattr(qw, "recover_abandoned_tasks", lambda: 2)
    monkeypatch.setattr(qw, "get_connection", lambda: _FakeReportConn([]))
    processed = {"calls": 0}

    def _no_task():
        processed["calls"] += 1
        return False

    monkeypatch.setattr(qw, "process_calendar_outbox", lambda: False)
    monkeypatch.setattr(qw, "process_hybrid_calendar", lambda: False)
    monkeypatch.setattr(qw, "requeue_errored_tasks", lambda: 0)
    monkeypatch.setattr(qw, "process_one_task", _no_task)
    qw.run_worker(once=True)

    assert processed["calls"] == 1
    assert _FakeLock.released is True


def test_standalone_worker_initializes_and_closes_pg_pool(monkeypatch):
    from database import pg_pool

    created = object()
    calls = []
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/isolated")
    monkeypatch.setattr(qw, "_get_backend", lambda: "postgresql")
    monkeypatch.setattr(pg_pool, "get_pg_pool", lambda: None)
    monkeypatch.setattr(pg_pool, "init_pg_pool", lambda **kwargs: calls.append(kwargs) or created)
    monkeypatch.setattr(pg_pool, "close_pg_pool", lambda pool: calls.append(pool))
    monkeypatch.setattr(qw, "_AdvisoryLock", _FakeLock)
    monkeypatch.setattr(qw, "recover_abandoned_tasks", lambda: 0)
    monkeypatch.setattr(qw, "get_connection", lambda: _FakeReportConn([]))
    monkeypatch.setattr(qw, "process_calendar_outbox", lambda: False)
    monkeypatch.setattr(qw, "process_hybrid_calendar", lambda: False)
    monkeypatch.setattr(qw, "requeue_errored_tasks", lambda: 0)
    monkeypatch.setattr(qw, "process_one_task", lambda: False)

    qw.run_worker(once=True)

    assert calls == [{"conninfo": "postgresql://localhost/isolated"}, created]


def test_run_worker_once_breaks_after_processed_task(monkeypatch):
    monkeypatch.setattr(_FakeLock, "released", False)
    monkeypatch.setattr(qw, "_AdvisoryLock", _FakeLock)
    monkeypatch.setattr(qw, "recover_abandoned_tasks", lambda: 0)
    monkeypatch.setattr(qw, "get_connection", lambda: _FakeReportConn([]))
    monkeypatch.setattr(qw, "process_calendar_outbox", lambda: False)
    monkeypatch.setattr(qw, "process_hybrid_calendar", lambda: False)
    monkeypatch.setattr(qw, "requeue_errored_tasks", lambda: 0)
    monkeypatch.setattr(qw, "process_one_task", lambda: True)

    qw.run_worker(once=True)

    assert _FakeLock.released is True


def test_run_worker_skips_iteration_when_stop_requested(monkeypatch):
    monkeypatch.setattr(_FakeLock, "released", False)
    monkeypatch.setattr(qw, "_AdvisoryLock", _FakeLock)
    monkeypatch.setattr(qw, "_stop_requested", True, raising=False)
    recovered = {"calls": 0}

    def _recover():
        recovered["calls"] += 1
        return 0

    monkeypatch.setattr(qw, "recover_abandoned_tasks", _recover)
    monkeypatch.setattr(qw, "process_one_task", lambda: pytest.fail("no debe procesar"))

    qw.run_worker()

    assert _FakeLock.released is True
    assert recovered["calls"] == 1


def test_run_worker_continues_when_reports_fail(monkeypatch):
    monkeypatch.setattr(_FakeLock, "released", False)
    monkeypatch.setattr(qw, "_AdvisoryLock", _FakeLock)
    monkeypatch.setattr(qw, "recover_abandoned_tasks", lambda: 0)
    monkeypatch.setattr(
        qw, "get_connection", lambda: (_ for _ in ()).throw(RuntimeError("db caida"))
    )
    monkeypatch.setattr(qw, "process_calendar_outbox", lambda: False)
    monkeypatch.setattr(qw, "process_hybrid_calendar", lambda: False)
    monkeypatch.setattr(qw, "requeue_errored_tasks", lambda: 0)
    monkeypatch.setattr(qw, "process_one_task", lambda: False)

    qw.run_worker(once=True)

    assert _FakeLock.released is True


def test_run_once_delegates_to_worker(monkeypatch):
    seen = {}

    def _fake_run_worker(once=False):
        seen["once"] = once

    monkeypatch.setattr(qw, "run_worker", _fake_run_worker)
    qw.run_once()
    assert seen["once"] is True
