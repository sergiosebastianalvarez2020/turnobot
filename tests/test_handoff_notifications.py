import sqlite3
from unittest.mock import Mock

import pytest
from flask import Flask, session

import routes.public_api as public_api
import services.conversations as conversations

pytestmark = pytest.mark.no_pg


@pytest.fixture
def handoff_database(tmp_path, monkeypatch):
    db_path = tmp_path / "handoff.sqlite3"

    def connect():
        connection = sqlite3.connect(db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    connection = connect()
    connection.executescript(
        """
        CREATE TABLE businesses (id INTEGER PRIMARY KEY, name TEXT, slug TEXT, active INTEGER);
        CREATE TABLE business_settings (
            business_id INTEGER PRIMARY KEY, business_name TEXT, notifications_enabled INTEGER
        );
        CREATE TABLE conversation_sessions (
            id INTEGER PRIMARY KEY, business_id INTEGER, customer_name TEXT, public_token TEXT,
            status TEXT, needs_human INTEGER, human_requested_at TEXT, updated_at TEXT
        );
        CREATE TABLE conversation_messages (
            id INTEGER PRIMARY KEY, session_id INTEGER, role TEXT, content TEXT
        );
        CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT, active INTEGER);
        CREATE TABLE roles (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE business_users (business_id INTEGER, user_id INTEGER, role_id INTEGER);
        CREATE TABLE notification_queue (
            id INTEGER PRIMARY KEY, business_id INTEGER, channel TEXT, notification_type TEXT,
            destination TEXT, subject TEXT, payload_encrypted TEXT, idempotency_key TEXT,
            status TEXT, scheduled_at TEXT, created_at TEXT, updated_at TEXT,
            UNIQUE(business_id, idempotency_key)
        );
        INSERT INTO businesses VALUES (1, 'Comercio A', 'comercio-a', 1);
        INSERT INTO businesses VALUES (2, 'Comercio B', 'comercio-b', 1);
        INSERT INTO business_settings VALUES (1, 'Comercio A', 1);
        INSERT INTO business_settings VALUES (2, 'Comercio B', 1);
        INSERT INTO conversation_sessions VALUES (11, 1, 'Cliente ficticio', 'token-a', 'active', 0, NULL, NULL);
        INSERT INTO conversation_sessions VALUES (22, 2, 'Otro cliente', 'token-b', 'active', 0, NULL, NULL);
        INSERT INTO conversation_messages VALUES (1, 11, 'user', 'Necesito ayuda con mi factura');
        INSERT INTO conversation_messages VALUES (2, 22, 'user', 'Consulta privada de B');
        INSERT INTO users VALUES (1, 'owner-a@example.com', 1);
        INSERT INTO users VALUES (2, 'inactive-a@example.com', 0);
        INSERT INTO users VALUES (3, 'owner-b@example.com', 1);
        INSERT INTO users VALUES (4, 'admin-a@example.com', 1);
        INSERT INTO roles VALUES (1, 'owner');
        INSERT INTO roles VALUES (2, 'admin');
        INSERT INTO roles VALUES (3, 'staff');
        INSERT INTO business_users VALUES (1, 1, 1);
        INSERT INTO business_users VALUES (1, 2, 2);
        INSERT INTO business_users VALUES (2, 3, 1);
        INSERT INTO business_users VALUES (1, 4, 2);
        """
    )
    connection.close()
    monkeypatch.setattr(conversations, "get_connection", connect)
    monkeypatch.setattr(conversations, "get_backend", lambda: "sqlite")
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", "test-only-key-material-that-is-long-enough-123")
    return connect


def test_confirmed_request_queues_once_for_active_same_business_staff(handoff_database):
    result = conversations.confirm_human_handoff_scoped("token-a", 1, "https://turnobot.example")
    duplicate = conversations.confirm_human_handoff_scoped("token-a", 1, "https://turnobot.example")

    assert result == {"created": True, "found": True, "queued": 2}
    assert duplicate["queued"] == 0
    connection = handoff_database()
    try:
        rows = connection.execute(
            "SELECT business_id, destination, notification_type FROM notification_queue"
        ).fetchall()
        assert len(rows) == 2
        assert {row["business_id"] for row in rows} == {1}
        assert {row["destination"] for row in rows} == {
            "owner-a@example.com",
            "admin-a@example.com",
        }
        assert {row["notification_type"] for row in rows} == {"human_handoff"}
    finally:
        connection.close()


def test_preexisting_ai_handoff_still_queues_after_client_confirmation(handoff_database):
    connection = handoff_database()
    connection.execute(
        "UPDATE conversation_sessions SET status='needs_human', needs_human=1, human_requested_at=CURRENT_TIMESTAMP WHERE id=11"
    )
    connection.commit()
    connection.close()

    result = conversations.confirm_human_handoff_scoped("token-a", 1, "https://turnobot.example")
    assert result["created"] is False
    assert result["queued"] == 2


def test_disabled_notice_retains_handoff_without_queue(handoff_database):
    connection = handoff_database()
    connection.execute("UPDATE business_settings SET notifications_enabled=0 WHERE business_id=1")
    connection.commit()
    connection.close()

    result = conversations.confirm_human_handoff_scoped("token-a", 1, "https://turnobot.example")
    assert result["found"] is True
    assert result["queued"] == 0
    connection = handoff_database()
    try:
        assert (
            connection.execute("SELECT status FROM conversation_sessions WHERE id=11").fetchone()[
                "status"
            ]
            == "needs_human"
        )
        assert connection.execute("SELECT COUNT(*) FROM notification_queue").fetchone()[0] == 0
    finally:
        connection.close()


def test_cross_business_token_and_inactive_admin_are_not_used(handoff_database):
    foreign = conversations.confirm_human_handoff_scoped("token-a", 2, "https://turnobot.example")
    assert foreign["found"] is False

    connection = handoff_database()
    connection.execute("UPDATE users SET active=0 WHERE id IN (1, 4)")
    connection.execute("UPDATE business_settings SET notifications_enabled=1 WHERE business_id=1")
    connection.commit()
    connection.close()
    result = conversations.confirm_human_handoff_scoped("token-a", 1, "https://turnobot.example")
    assert result["queued"] == 0


def test_unconfirmed_public_request_does_not_call_handoff_service(monkeypatch):
    import app as application

    monkeypatch.setattr(application, "get_current_business_id", lambda: 1)
    service = Mock()
    monkeypatch.setattr(public_api, "confirm_human_handoff_scoped", service)
    flask_app = Flask(__name__)
    flask_app.secret_key = "test-secret"
    with flask_app.test_request_context(
        "/api/conversations/current/handoff", method="POST", json={"confirmed": False}
    ):
        session["anonymous_chat_tokens"] = {"1": "token-a"}
        response, status = public_api.public_confirm_human_handoff()
        assert status == 400
        assert response.get_json()["success"] is False
    service.assert_not_called()
