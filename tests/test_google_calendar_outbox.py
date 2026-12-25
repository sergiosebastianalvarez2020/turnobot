"""Exercise the transactional Calendar queue against real SQLite storage."""

import sqlite3
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest

from services import google_calendar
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
                appointment_end TEXT, duration INTEGER, resource_id INTEGER, service TEXT, customer_name TEXT);
            CREATE TABLE google_calendar_connections (business_id INTEGER PRIMARY KEY,
                google_calendar_id TEXT, access_token_encrypted TEXT,
                refresh_token_encrypted TEXT, token_expires_at TEXT, scope TEXT,
                created_at TEXT, updated_at TEXT);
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
           '23:30', '00:30', 60, 5, 'Consulta', 'Fixture')""",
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


@pytest.fixture(params=("sqlite", "postgresql"))
def calendar_backend(request, monkeypatch):
    """Use the production SQL adapter and real triggers on both backends."""
    if request.param == "sqlite":
        yield request.getfixturevalue("calendar_db"), 1
    else:
        from contextlib import closing

        from database.pg_pool import PgConnectionProxy, create_pg_pool
        from tests_pg._helpers import seed_business

        url = request.getfixturevalue("pg_test_database")
        business_id = seed_business(url)
        with closing(create_pg_pool(url, min_size=1, max_size=4, timeout=5, open=True)) as pool:

            def connect():
                return PgConnectionProxy(pool.getconn(), pool)

            with closing(connect()) as db:
                db.execute(
                    """INSERT INTO google_calendar_connections
                       (business_id, google_calendar_id, access_token_encrypted,
                        refresh_token_encrypted, token_expires_at, generation)
                       VALUES (?, 'calendar-one', 'token-one', 'refresh-one', ?, 'first')""",
                    (business_id, (datetime.now(UTC) + timedelta(hours=1)).isoformat()),
                )
                db.commit()
            monkeypatch.setattr(outbox, "get_connection", connect)
            monkeypatch.setattr(outbox, "decrypt_secret", lambda token: token)
            monkeypatch.setattr(outbox, "encrypt_secret", lambda token: token)
            yield connect, business_id


def _calendar_booking(db, business_id):
    cursor = db.execute(
        """INSERT INTO appointments
           (business_id, status, appointment_date, appointment_time, appointment_end, duration, service, customer_name)
           VALUES (?, 'confirmed', '2030-02-05', '13:00', '13:30', 30, 'Consulta', 'Fixture')
           """,
        (business_id,),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _write(connect, sql, params=()):
    db = connect()
    try:
        db.execute(sql, params)
        db.commit()
    finally:
        db.close()


def _queued_row(connect, business_id):
    db = connect()
    try:
        row = db.execute(
            """SELECT status, attempts, calendar_id, event_id
               FROM google_calendar_outbox WHERE business_id = ? AND generation = 'first'""",
            (business_id,),
        ).fetchone()
        return tuple(row[k] for k in ("status", "attempts", "calendar_id", "event_id"))
    finally:
        db.close()


def _committed_booking(connect, business_id):
    db = connect()
    try:
        appointment_id = _calendar_booking(db, business_id)
        db.commit()
        return appointment_id
    finally:
        db.close()


def test_physical_delete_retries_original_event_without_appointment(calendar_backend, monkeypatch):
    connect, business_id = calendar_backend
    appointment_id = _committed_booking(connect, business_id)
    calls = []

    def provider(url, method, **kwargs):
        calls.append((method, url))
        return (503 if method == "DELETE" and len(calls) == 2 else 200), {}

    monkeypatch.setattr(outbox, "_request", provider)
    assert outbox.process_calendar_outbox()
    _, _, calendar, event = _queued_row(connect, business_id)
    _write(
        connect,
        "DELETE FROM appointments WHERE id = ? AND business_id = ?",
        (appointment_id, business_id),
    )
    assert outbox.process_calendar_outbox()
    assert not outbox.process_calendar_outbox()
    assert _queued_row(connect, business_id) == ("queued", 1, calendar, event)
    _write(
        connect,
        "UPDATE google_calendar_outbox SET due_at = 0 WHERE business_id = ?",
        (business_id,),
    )
    assert outbox.process_calendar_outbox()
    assert [method for method, _ in calls] == ["PATCH", "DELETE", "DELETE"]
    assert all(url.endswith(f"/calendars/{calendar}/events/{event}") for _, url in calls)
    assert _queued_row(connect, business_id) == ("sent", 2, calendar, event)


def test_pause_during_last_retry_does_not_discard_backlog(calendar_backend, monkeypatch):
    connect, business_id = calendar_backend
    appointment_id = _committed_booking(connect, business_id)
    _write(
        connect,
        "UPDATE google_calendar_outbox SET attempts = 5 WHERE business_id = ?",
        (business_id,),
    )
    calls = []

    def provider(url, method, **kwargs):
        calls.append((method, kwargs.get("body")))
        if len(calls) == 1:
            # A second connection pauses after dispatch has read the task, before refresh.
            _write(
                connect,
                "UPDATE google_calendar_connections SET sync_enabled = 0 WHERE business_id = ?",
                (business_id,),
            )
            return 401, {}
        return (404 if len(calls) == 2 else 200), {}

    monkeypatch.setattr(outbox, "_request", provider)
    assert outbox.process_calendar_outbox()
    assert _queued_row(connect, business_id)[:2] == ("queued", 5)
    assert not outbox.process_calendar_outbox()
    _write(
        connect,
        "UPDATE appointments SET service = ? WHERE id = ?",
        ("Consulta nueva", appointment_id),
    )
    _write(
        connect,
        "UPDATE google_calendar_connections SET sync_enabled = 1 WHERE business_id = ?",
        (business_id,),
    )
    assert outbox.process_calendar_outbox()
    assert not outbox.process_calendar_outbox()
    assert [method for method, _ in calls] == ["PATCH", "PATCH", "POST"]
    assert calls[-1][1]["summary"] == "Turno: Consulta nueva"


def test_reconnect_same_account_preserves_backlog_and_switch_retires_it(
    calendar_backend, monkeypatch
):
    connect, business_id = calendar_backend
    appointment_id = _committed_booking(connect, business_id)
    calls = []

    def provider(url, method, **kwargs):
        calls.append((method, url, kwargs["token"]))
        return 200, {}

    monkeypatch.setattr(outbox, "_request", provider)
    monkeypatch.setattr(google_calendar, "get_connection", connect)
    monkeypatch.setattr(google_calendar, "encrypt_secret", lambda token: token)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    assert outbox.process_calendar_outbox()
    _, _, calendar, event = _queued_row(connect, business_id)

    def reconnect(calendar_id, token_response):
        monkeypatch.setattr(google_calendar, "_get_primary_calendar_id", lambda token: calendar_id)
        monkeypatch.setattr(
            "urllib.request.urlopen", lambda *args, **kwargs: BytesIO(token_response)
        )
        google_calendar.exchange_google_oauth_code(business_id, code="simulated")

    _write(
        connect, "UPDATE appointments SET service = ? WHERE id = ?", ("Pendiente", appointment_id)
    )
    reconnect("calendar-one", b'{"access_token":"renewed","expires_in":3600}')
    assert outbox.process_calendar_outbox()
    assert calls[-1][2] == "renewed"
    assert calls[-1][1].endswith(f"/calendars/{calendar}/events/{event}")

    _write(
        connect,
        "UPDATE appointments SET service = ? WHERE id = ?",
        ("Otra revision", appointment_id),
    )
    reconnect(
        "other-calendar",
        b'{"access_token":"other-token","refresh_token":"other-refresh","expires_in":3600}',
    )
    assert outbox.process_calendar_outbox()
    assert len(calls) == 2
    assert _queued_row(connect, business_id)[2:] == (calendar, event)

    _write(
        connect,
        "UPDATE appointments SET service = ? WHERE id = ?",
        ("Cambio nuevo", appointment_id),
    )
    assert outbox.process_calendar_outbox()
    assert calls[-1][2] == "other-token"
    assert calls[-1][1].endswith(f"/calendars/other-calendar/events/{event}")

    _write(
        connect,
        "UPDATE appointments SET service = ? WHERE id = ?",
        ("Cambio en curso", appointment_id),
    )
    in_flight = []

    def switch_while_dispatching(url, method, **kwargs):
        in_flight.append(kwargs["token"])
        reconnect(
            "third-calendar",
            b'{"access_token":"third-token","refresh_token":"third-refresh","expires_in":3600}',
        )
        return 401, {}

    monkeypatch.setattr(outbox, "_request", switch_while_dispatching)
    assert outbox.process_calendar_outbox()
    assert not outbox.process_calendar_outbox()
    assert in_flight == ["other-token"]
