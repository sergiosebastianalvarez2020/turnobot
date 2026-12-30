"""Configuración de identidad comercial con controles de habilitación y CSRF."""

# ruff: noqa: F811

import pytest
from flask import g, session

import app as application
import routes.admin as admin
import routes.customer_identity_admin as identity_routes
from tests.test_superadmin_management import db_connect, management, platform_login  # noqa: F401

pytestmark = [pytest.mark.no_pg, pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)]


def test_business_identity_cannot_enable_without_global_policy(management, db_connect, monkeypatch):  # noqa: F811
    business, _ = management
    monkeypatch.setattr(identity_routes, "get_connection", db_connect)
    monkeypatch.setattr(admin, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(identity_routes.config, "load", lambda *args: {"enabled": False})
    monkeypatch.setattr(identity_routes, "render_template", lambda *args, **kwargs: kwargs)
    with application.app.test_request_context(
        method="POST", data={"csrf_token": "valid", "enabled": "1", "level": "2"}
    ):
        g.current_business = {"id": business}
        session["csrf_token"] = "valid"
        session["user_id"] = 1
        result = identity_routes.business_controls()
        assert result["error"]
        assert not result["settings"]["customer_identity_enabled"]
    with application.app.test_request_context(
        method="POST", data={"csrf_token": "wrong", "enabled": "1"}
    ):
        g.current_business = {"id": business}
        session["csrf_token"] = "valid"
        assert identity_routes.business_controls()[1] == 403


def test_platform_identity_rejects_unsafe_configuration(management, monkeypatch):  # noqa: F811
    client = application.app.test_client()
    csrf = platform_login(client)
    monkeypatch.setattr(
        identity_routes.config, "operational", lambda: {"otp_secret": False, "email": False}
    )
    response = client.post("/superadmin/clientes", data={"csrf_token": csrf, "enabled": "1"})
    assert response.status_code == 200
    assert "Revis" in response.text
    assert not identity_routes.config.load()["enabled"]


def test_business_identity_settings_are_scoped_and_invalid_updates_roll_back(
    management,
    db_connect,
    monkeypatch,  # noqa: F811
):
    business, other = management
    monkeypatch.setattr(identity_routes, "get_connection", db_connect)
    monkeypatch.setattr(admin, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(identity_routes.config, "load", lambda *args: {"enabled": True})
    monkeypatch.setattr(identity_routes, "render_template", lambda *args, **kwargs: kwargs)

    def update(level, fallback):
        with application.app.test_request_context(
            method="POST",
            data={"csrf_token": "valid", "enabled": "1", "level": level, "fallback": fallback},
        ):
            g.current_business = {"id": business}
            session["csrf_token"] = "valid"
            session["user_id"] = 1
            return identity_routes.business_controls()

    assert not update("3", "block_until_verified")["error"]
    assert update("9", "block_until_verified")["error"]
    assert update("2", "invalid")["error"]
    connection = db_connect()
    try:
        rows = connection.execute(
            "SELECT business_id, customer_identity_enabled, customer_security_level "
            "FROM business_settings WHERE business_id IN (?, ?)",
            (business, other),
        ).fetchall()
        by_business = {row["business_id"]: row for row in rows}
        assert by_business[business]["customer_identity_enabled"]
        assert by_business[business]["customer_security_level"] == 3
        assert other not in by_business
    finally:
        connection.close()


def test_platform_revoking_unknown_identity_is_audited(management):  # noqa: F811
    client = application.app.test_client()
    csrf = platform_login(client)
    response = client.post(
        "/superadmin/clientes",
        data={"csrf_token": csrf, "action": "revoke", "customer_public_id": "missing"},
    )
    assert response.status_code == 200
    assert "customer_identity_security" in response.text
