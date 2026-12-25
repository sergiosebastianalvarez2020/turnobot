"""Tests de comportamiento de services/google_calendar.py (OAuth y sync)."""

import json

import pytest

import services.google_calendar as gc

pytestmark = pytest.mark.no_pg

GOOGLE_ENV = {
    "GOOGLE_CLIENT_ID": "cid-test",
    "GOOGLE_CLIENT_SECRET": "csecret-test",
    "GOOGLE_REDIRECT_URI": "https://turnobot.test",
    "WHATSAPP_ENCRYPTION_KEY": "test-encryption-key-32-bytes-long!!",
}


def _set_google_env(monkeypatch):
    for name, value in GOOGLE_ENV.items():
        monkeypatch.setenv(name, value)


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    def read(self):
        if isinstance(self._payload, (bytes, str)):
            return self._payload.encode() if isinstance(self._payload, str) else self._payload
        return json.dumps(self._payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeConn:
    def __init__(self, row=None, rowcount=1):
        self.row = row
        self.rowcount = rowcount
        self.sql = []
        self.committed = False
        self.closed = False

    def execute(self, sql, params=None):
        self.sql.append((sql, params))
        return self

    def fetchone(self):
        return self.row

    def commit(self):
        self.committed = True

    def close(self):
        self.closed = True


# ---------------------------------------------------------------------------
# exchange_google_oauth_code
# ---------------------------------------------------------------------------


def test_exchange_code_requires_oauth_config(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="no est"):
        gc.exchange_google_oauth_code(1, code="abc")


def test_exchange_code_inserts_new_connection(monkeypatch):
    _set_google_env(monkeypatch)
    conn = _FakeConn(row=None)
    monkeypatch.setattr(gc, "get_connection", lambda: conn)
    monkeypatch.setattr(gc, "_get_primary_calendar_id", lambda token: "cal-1")
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=None: _Resp(
            {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600}
        ),
    )

    result = gc.exchange_google_oauth_code(5, code="auth-code")

    assert result["connected"] is True
    assert result["business_id"] == 5
    assert result["google_calendar_id"] == "cal-1"
    assert result["token_expires_at"] is not None
    assert conn.committed
    assert conn.closed
    insert_sql = [s for s, _ in conn.sql if "INSERT INTO google_calendar_connections" in s]
    assert len(insert_sql) == 1


def test_exchange_code_updates_existing_connection(monkeypatch):
    _set_google_env(monkeypatch)
    conn = _FakeConn(row={"id": 9})
    monkeypatch.setattr(gc, "get_connection", lambda: conn)
    monkeypatch.setattr(gc, "_get_primary_calendar_id", lambda token: "cal-2")
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=None: _Resp({"access_token": "at-2", "expires_in": 60}),
    )

    result = gc.exchange_google_oauth_code(7, code="auth-code")

    assert result["connected"] is True
    update_sql = [s for s, _ in conn.sql if "UPDATE google_calendar_connections" in s]
    assert len(update_sql) == 1
    assert conn.committed
    assert conn.closed


def test_exchange_code_http_error(monkeypatch):
    _set_google_env(monkeypatch)

    def _raise(req, timeout=None):
        raise OSError("red caida")

    monkeypatch.setattr("urllib.request.urlopen", _raise)
    with pytest.raises(RuntimeError, match="Error intercambiando"):
        gc.exchange_google_oauth_code(1, code="auth-code")


def test_exchange_code_without_access_token(monkeypatch):
    _set_google_env(monkeypatch)
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda req, timeout=None: _Resp({"expires_in": 10})
    )
    with pytest.raises(RuntimeError, match="access_token"):
        gc.exchange_google_oauth_code(1, code="auth-code")


# ---------------------------------------------------------------------------
# _get_primary_calendar_id
# ---------------------------------------------------------------------------


def test_primary_calendar_resolves_id(monkeypatch):
    def respond(request, timeout):
        assert request.full_url.endswith("/calendars/primary")
        return _Resp({"id": "primary-cal"})

    monkeypatch.setattr("urllib.request.urlopen", respond)
    assert gc._get_primary_calendar_id("tok") == "primary-cal"


def test_primary_calendar_fails_closed_on_error(monkeypatch):
    def fail(request, timeout):
        raise OSError("timeout")

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with pytest.raises(RuntimeError, match="identificar"):
        gc._get_primary_calendar_id("tok")


def test_primary_calendar_rejects_empty_id(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _Resp({}))
    with pytest.raises(RuntimeError, match="identificador"):
        gc._get_primary_calendar_id("tok")


@pytest.mark.parametrize(
    "configured",
    [
        "https://turnobot.test",
        "https://turnobot.test/admin",
        "https://turnobot.test/admin/agenda/google-calendar/callback",
    ],
)
def test_google_redirect_uri_is_canonical(monkeypatch, configured):
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", configured)
    assert (
        gc._google_redirect_uri() == "https://turnobot.test/admin/agenda/google-calendar/callback"
    )


# ---------------------------------------------------------------------------
# _get_access_token / is_google_calendar_connected / _get_calendar_id
# ---------------------------------------------------------------------------


def test_get_access_token_missing_row(monkeypatch):
    monkeypatch.setattr(gc, "get_connection", lambda: _FakeConn(row=None))
    assert gc._get_access_token(1) is None


def test_get_access_token_blank_token(monkeypatch):
    monkeypatch.setattr(
        gc, "get_connection", lambda: _FakeConn(row={"access_token_encrypted": None})
    )
    assert gc._get_access_token(1) is None


def test_get_access_token_decrypts(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", GOOGLE_ENV["WHATSAPP_ENCRYPTION_KEY"])
    encrypted = gc.encrypt_secret("plain-token")
    monkeypatch.setattr(
        gc, "get_connection", lambda: _FakeConn(row={"access_token_encrypted": encrypted})
    )
    assert gc._get_access_token(1) == "plain-token"


def test_is_google_calendar_connected(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    assert gc.is_google_calendar_connected(1) is True
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: None)
    assert gc.is_google_calendar_connected(1) is False


def test_get_calendar_id(monkeypatch):
    monkeypatch.setattr(
        gc, "get_connection", lambda: _FakeConn(row={"google_calendar_id": "cal-9"})
    )
    assert gc._get_calendar_id(1) == "cal-9"

    monkeypatch.setattr(gc, "get_connection", lambda: _FakeConn(row=None))
    assert gc._get_calendar_id(1) is None


# ---------------------------------------------------------------------------
# sync_appointment_to_google_calendar
# ---------------------------------------------------------------------------

SYNC_KWARGS = {
    "appointment_id": 42,
    "customer_name": "Ana",
    "service": "Corte",
    "appointment_date": "2026-12-20",
    "appointment_time": "10:00",
    "appointment_end": "10:30",
    "professional": "Leo",
}


def test_sync_not_configured(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: None)
    result = gc.sync_appointment_to_google_calendar(1, **SYNC_KWARGS)
    assert result["success"] is False
    assert result["reason"] == "not_configured"


def test_sync_create_success(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: None)
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _Resp({"id": "ev-1"}))

    result = gc.sync_appointment_to_google_calendar(1, action="create", **SYNC_KWARGS)

    assert result == {"success": True, "google_event_id": "ev-1"}


def test_sync_create_http_error(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: "cal-1")

    def _raise(req, timeout=None):
        raise OSError("google caido")

    monkeypatch.setattr("urllib.request.urlopen", _raise)
    result = gc.sync_appointment_to_google_calendar(1, action="create", **SYNC_KWARGS)
    assert result["success"] is False
    assert "google caido" in result["reason"]


def test_sync_update_requires_event_id(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: "cal-1")
    result = gc.sync_appointment_to_google_calendar(
        1, action="update", google_calendar_event_id=None, **SYNC_KWARGS
    )
    assert result == {"success": False, "reason": "missing_event_id"}


def test_sync_update_success(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: "cal-1")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _Resp({"id": "ev-2"}))

    result = gc.sync_appointment_to_google_calendar(
        1, action="update", google_calendar_event_id="ev-2", **SYNC_KWARGS
    )

    assert result == {"success": True, "google_event_id": "ev-2"}


def test_sync_update_http_error(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: "cal-1")

    def _raise(req, timeout=None):
        raise OSError("put fallo")

    monkeypatch.setattr("urllib.request.urlopen", _raise)
    result = gc.sync_appointment_to_google_calendar(
        1, action="update", google_calendar_event_id="ev-3", **SYNC_KWARGS
    )
    assert result["success"] is False
    assert "put fallo" in result["reason"]


def test_sync_delete_requires_event_id(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: "cal-1")
    result = gc.sync_appointment_to_google_calendar(
        1, action="delete", google_calendar_event_id=None, **SYNC_KWARGS
    )
    assert result == {"success": False, "reason": "missing_event_id"}


def test_sync_delete_success(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: "cal-1")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _Resp("", status=204))

    result = gc.sync_appointment_to_google_calendar(
        1, action="delete", google_calendar_event_id="ev-4", **SYNC_KWARGS
    )

    assert result == {"success": True, "google_event_id": "ev-4"}


def test_sync_delete_http_status_error(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: "cal-1")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _Resp("", status=404))

    result = gc.sync_appointment_to_google_calendar(
        1, action="delete", google_calendar_event_id="ev-5", **SYNC_KWARGS
    )

    assert result == {"success": False, "reason": "http_404"}


def test_sync_delete_transport_error(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: "cal-1")

    def _raise(req, timeout=None):
        raise OSError("sin red")

    monkeypatch.setattr("urllib.request.urlopen", _raise)
    result = gc.sync_appointment_to_google_calendar(
        1, action="delete", google_calendar_event_id="ev-6", **SYNC_KWARGS
    )
    assert result["success"] is False
    assert "sin red" in result["reason"]


def test_sync_unknown_action(monkeypatch):
    monkeypatch.setattr(gc, "_get_access_token", lambda bid: "tok")
    monkeypatch.setattr(gc, "_get_calendar_id", lambda bid: "cal-1")
    result = gc.sync_appointment_to_google_calendar(1, action="archive", **SYNC_KWARGS)
    assert result["success"] is False
    assert "desconocida" in result["reason"]


# ---------------------------------------------------------------------------
# disconnect_google_calendar / validación de business_id
# ---------------------------------------------------------------------------


def test_disconnect_returns_rowcount_truth(monkeypatch):
    conn = _FakeConn(rowcount=1)
    monkeypatch.setattr(gc, "get_connection", lambda: conn)
    assert gc.disconnect_google_calendar(1) is True
    assert conn.committed
    assert conn.closed

    conn2 = _FakeConn(rowcount=0)
    monkeypatch.setattr(gc, "get_connection", lambda: conn2)
    assert gc.disconnect_google_calendar(1) is False


def test_positive_business_id_rejects_invalid():
    with pytest.raises(ValueError):
        gc._positive_business_id(0)
    with pytest.raises(ValueError):
        gc._positive_business_id("abc")


def test_generate_oauth_url_requires_config(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="no est"):
        gc.generate_google_oauth_url(1)


def test_parse_state_rejects_wrong_signature(monkeypatch):
    import base64

    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csecret-test")
    tampered = base64.urlsafe_b64encode(b"42:nonce16:0000000000000000").rstrip(b"=").decode()
    assert gc.parse_google_oauth_state(tampered) is None
