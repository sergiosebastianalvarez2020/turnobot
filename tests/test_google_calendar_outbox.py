"""Exercise the transactional Calendar queue against real SQLite storage."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from services import google_calendar_outbox as outbox

pytestmark = pytest.mark.no_pg


@pytest.fixture
def calendar_db(tmp_path, monkeypatch):
    path = tmp_path / "calendar.db"

    def connect():
        connection = sqlite3.connect(path)
        connection.row_factory = sqlite3.Row
        return connection

    with connect() as db:
        db.executescript("""
            CREATE TABLE businesses (id INTEGER PRIMARY KEY);
            CREATE TABLE business_settings (business_id INTEGER, timezone TEXT);
            CREATE TABLE resources (id INTEGER, business_id INTEGER, name TEXT);
            CREATE TABLE appointments (id INTEGER PRIMARY KEY, business_id INTEGER,
                status TEXT, appointment_date TEXT, appointment_time TEXT,
                appointment_end TEXT, duration INTEGER, resource_id INTEGER, service TEXT);
            CREATE TABLE google_calendar_connections (business_id INTEGER PRIMARY KEY,
                google_calendar_id TEXT, access_token_encrypted TEXT,
                refresh_token_encrypted TEXT, token_expires_at TEXT);
            INSERT INTO businesses VALUES (1), (2);
            INSERT INTO business_settings VALUES (1, 'America/Montevideo');
            INSERT INTO resources VALUES (5, 1, 'Profesional propio'), (5, 2, 'Otro comercio');
        """)
        db.executescript(Path("migrations/038_google_calendar_sync.sql").read_text())
        expires = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        db.executemany(
            """INSERT INTO google_calendar_connections
               (business_id, google_calendar_id, access_token_encrypted,
                refresh_token_encrypted, token_expires_at, generation)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [
                (1, "calendar-one", "token-one", "refresh-one", expires, "first"),
                (2, "calendar-two", "token-two", "refresh-two", expires, "second"),
            ],
        )
    monkeypatch.setattr(outbox, "get_connection", connect)
    monkeypatch.setattr(outbox, "decrypt_secret", lambda token: token)
    monkeypatch.setattr(outbox, "encrypt_secret", lambda token: token)
    return connect


def _book(db, business_id=1):
    db.execute(
        """INSERT INTO appointments VALUES (?, ?, 'confirmed', '2030-02-05',
           '23:30', '00:30', 60, 5, 'Consulta')""",
        (business_id, business_id),
    )


def test_create_reschedule_cancel_and_keep_calendar_id(calendar_db, monkeypatch):
    calls = []
    statuses = iter((404, 200, 200, 410))

    def request(url, method, **kwargs):
        calls.append((url, method, kwargs))
        return next(statuses), {}

    monkeypatch.setattr(outbox, "_request", request)
    with calendar_db() as db:
        _book(db)
    assert outbox.process_calendar_outbox()
    with calendar_db() as db:
        db.execute("UPDATE appointments SET appointment_time = '22:30' WHERE id = 1")
    assert outbox.process_calendar_outbox()
    with calendar_db() as db:
        db.execute("UPDATE appointments SET status = 'cancelled' WHERE id = 1")
    assert outbox.process_calendar_outbox()
    assert not outbox.process_calendar_outbox()
    assert [method for _, method, _ in calls] == ["PATCH", "POST", "PATCH", "DELETE"]
    body = calls[1][2]["body"]
    assert body["end"] == {"dateTime": "2030-02-06T00:30:00", "timeZone": "America/Montevideo"}
    assert body["summary"] == "Turno: Consulta \u00b7 Profesional propio"
    assert calls[-1][0].endswith(body["id"])
    with calendar_db() as db:
        saved = db.execute(
            "SELECT calendar_id, event_id, status FROM google_calendar_outbox"
        ).fetchone()
    assert tuple(saved) == ("calendar-one", body["id"], "sent")


def test_reconnect_drops_previous_generation_and_keeps_other_tenant(calendar_db, monkeypatch):
    calls = []

    def request(url, method, **kwargs):
        calls.append((url, kwargs["token"]))
        return 200, {}

    monkeypatch.setattr(outbox, "_request", request)
    with calendar_db() as db:
        _book(db)
        _book(db, 2)
        db.execute(
            "UPDATE google_calendar_connections SET generation = 'different' WHERE business_id = 1"
        )
    assert outbox.process_calendar_outbox()
    assert not calls
    assert outbox.process_calendar_outbox()
    assert len(calls) == 1
    assert "/calendar-two/" in calls[0][0]
    assert calls[0][1] == "token-two"


def test_revision_written_while_dispatching_remains_queued(calendar_db, monkeypatch):
    with calendar_db() as db:
        _book(db)

    def request(url, method, **kwargs):
        with calendar_db() as db:
            db.execute("UPDATE appointments SET appointment_time = '22:30' WHERE id = 1")
        return 200, {}

    monkeypatch.setattr(outbox, "_request", request)
    assert outbox.process_calendar_outbox()
    with calendar_db() as db:
        assert tuple(
            db.execute("SELECT revision, status FROM google_calendar_outbox").fetchone()
        ) == (2, "queued")


def test_expired_token_refresh_and_revocation(calendar_db, monkeypatch):
    with calendar_db() as db:
        _book(db)
        db.execute(
            "UPDATE google_calendar_connections SET token_expires_at = '2000-01-01T00:00:00+00:00'"
        )
    calls = []

    def request(url, method, **kwargs):
        calls.append(url)
        if url == outbox.GOOGLE_TOKEN_URL:
            return 200, {"access_token": "renewed", "expires_in": 3600}
        assert kwargs["token"] == "renewed"
        return 200, {}

    monkeypatch.setattr(outbox, "_request", request)
    assert outbox.process_calendar_outbox()
    assert calls[0] == outbox.GOOGLE_TOKEN_URL
    with calendar_db() as db:
        db.execute("UPDATE appointments SET appointment_time = '22:30' WHERE id = 1")
        db.execute(
            "UPDATE google_calendar_connections SET token_expires_at = '2000-01-01T00:00:00+00:00'"
        )
    monkeypatch.setattr(
        outbox, "_request", lambda *args, **kwargs: (400, {"error": "invalid_grant"})
    )
    assert outbox.process_calendar_outbox()
    with calendar_db() as db:
        assert db.execute("SELECT status FROM google_calendar_outbox").fetchone()[0] == "failed"
        assert (
            db.execute(
                "SELECT sync_error FROM google_calendar_connections WHERE business_id = 1"
            ).fetchone()[0]
            == "reconnect_required"
        )


def test_retry_after_ambiguous_insert_uses_same_event(calendar_db, monkeypatch):
    with calendar_db() as db:
        _book(db)
    requests = []
    statuses = iter((404, 503, 404, 409, 200))

    def request(url, method, **kwargs):
        requests.append((url, method, kwargs.get("body")))
        return next(statuses), {}

    monkeypatch.setattr(outbox, "_request", request)
    assert outbox.process_calendar_outbox()
    assert not outbox.process_calendar_outbox()
    with calendar_db() as db:
        assert db.execute("SELECT attempts FROM google_calendar_outbox").fetchone()[0] == 1
        db.execute("UPDATE google_calendar_outbox SET due_at = 0")
    assert outbox.process_calendar_outbox()
    assert requests[1][2]["id"] == requests[3][2]["id"]
    assert requests[-1][0].endswith(requests[1][2]["id"])


def test_rollback_pause_and_resume(calendar_db, monkeypatch):
    with calendar_db() as db:
        _book(db)
        db.rollback()
        assert db.execute("SELECT COUNT(*) FROM google_calendar_outbox").fetchone()[0] == 0
        db.execute("UPDATE google_calendar_connections SET sync_enabled = 0 WHERE business_id = 1")
        _book(db)
    assert not outbox.process_calendar_outbox()
    with calendar_db() as db:
        db.execute("UPDATE google_calendar_connections SET sync_enabled = 1 WHERE business_id = 1")
    monkeypatch.setattr(outbox, "_request", lambda *args, **kwargs: (200, {}))
    assert outbox.process_calendar_outbox()


def test_http_errors_are_classified_without_reading_diagnostics(monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError, URLError

    def denied(request, timeout):
        raise HTTPError(request.full_url, 400, "ignored", {}, BytesIO(b'{"error":"invalid_grant"}'))

    monkeypatch.setattr(outbox, "urlopen", denied)
    assert outbox._request(outbox.GOOGLE_TOKEN_URL, "POST", body=b"abc") == (
        400,
        {"error": "invalid_grant"},
    )

    def offline(request, timeout):
        raise URLError("unavailable")

    monkeypatch.setattr(outbox, "urlopen", offline)
    assert outbox._request(outbox.GOOGLE_CALENDAR_API, "POST", token="test", body={}) == (503, {})


def test_unauthorized_event_refreshes_once(calendar_db, monkeypatch):
    with calendar_db() as db:
        _book(db)
    calls = []

    def request(url, method, **kwargs):
        calls.append((method, kwargs.get("token")))
        if url == outbox.GOOGLE_TOKEN_URL:
            return 200, {"access_token": "new-access", "expires_in": 3600}
        return (200 if kwargs["token"] == "new-access" else 401), {}

    monkeypatch.setattr(outbox, "_request", request)
    assert outbox.process_calendar_outbox()
    assert calls == [("PATCH", "token-one"), ("POST", None), ("PATCH", "new-access")]
