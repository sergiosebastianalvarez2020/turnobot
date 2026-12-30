"""Contrato de escritura de dominios y aislamiento durante la verificación."""

# ruff: noqa: F811

import sqlite3

import pytest
from flask import g, session
from werkzeug.exceptions import Forbidden, NotFound

import app as application
import database.business_domains as repository
import routes.business_domains as routes
from tests.test_superadmin_management import db_connect, management  # noqa: F401

pytestmark = [pytest.mark.no_pg, pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)]


def test_domain_verification_lifecycle_and_csrf(management, db_connect, monkeypatch):  # noqa: F811
    business, other = management
    monkeypatch.setattr(repository, "get_connection", db_connect)
    monkeypatch.setattr(routes, "_authorize_owner", lambda: None)
    monkeypatch.setattr(routes, "_render_domains", lambda **kwargs: kwargs)
    monkeypatch.setattr(routes, "_allow_domain_action", lambda: True)

    def invoke(handler, *args, tenant=business, token="valid", **form):
        with application.app.test_request_context(
            method="POST", data={"csrf_token": token, **form}
        ):
            g.current_business = {"id": tenant, "slug": "a151-alfa"}
            session["csrf_token"] = "valid"
            return handler(*args)

    assert invoke(routes.add_business_domain, token="wrong", hostname="shop.example.com")[1] == 400
    created = invoke(routes.add_business_domain, hostname="shop.example.com")
    assert created["verification"]["hostname"] == "shop.example.com"
    domain = repository.list_business_domains(business)[0]["id"]
    rotated = invoke(routes.rotate_business_domain_verification, domain)
    assert rotated["verification"]["token"] != created["verification"]["token"]
    assert invoke(routes.activate_business_domain, domain)[1] == 400
    assert invoke(routes.verify_business_domain_tls, domain)[1] == 400

    def dns_failure(*args):
        raise routes.DomainVerificationError("DNS pendiente")

    monkeypatch.setattr(routes, "check_dns_txt_verification", dns_failure)
    assert invoke(routes.verify_business_domain_dns, domain)[1] == 400
    monkeypatch.setattr(routes, "check_dns_txt_verification", lambda *args: None)
    invoke(routes.verify_business_domain_dns, domain)
    assert repository.get_business_domain(business, domain)["verification_status"] == "verified"

    monkeypatch.setattr(routes, "check_public_tls", dns_failure)
    assert invoke(routes.verify_business_domain_tls, domain)[1] == 400
    assert repository.get_business_domain(business, domain)["tls_status"] == "failed"
    monkeypatch.setattr(routes, "check_public_tls", lambda *args: None)
    invoke(routes.verify_business_domain_tls, domain)
    invoke(routes.activate_business_domain, domain)
    invoke(routes.set_primary_business_domain_route, domain)
    assert repository.get_business_domain(business, domain)["is_primary"]
    assert invoke(routes.deactivate_business_domain, domain, token="wrong")[1] == 400
    invoke(routes.deactivate_business_domain, domain)
    assert not repository.get_business_domain(business, domain)["is_active"]
    with pytest.raises(NotFound) as missing:
        invoke(routes.revoke_business_domain_route, domain, tenant=other)
    assert missing.value.code == 404
    invoke(routes.revoke_business_domain_route, domain)
    assert repository.get_business_domain(business, domain)["verification_status"] == "revoked"


def test_domain_changes_roll_back_if_audit_cannot_be_written(
    management,
    db_connect,
    monkeypatch,  # noqa: F811
):
    business, _ = management
    monkeypatch.setattr(repository, "get_connection", db_connect)
    domain = repository.create_business_domain(business, "shop.example.com", "hash")
    assert repository.verify_business_domain(business, domain, "hash")
    assert repository.set_business_domain_tls_status(business, domain, "verified")
    assert repository.set_business_domain_active(business, domain, True)
    assert repository.set_primary_business_domain(business, domain)
    before = dict(repository.get_business_domain(business, domain))

    def audit_failure(*args):
        raise sqlite3.IntegrityError("audit unavailable")

    monkeypatch.setattr(repository, "_record_audit", audit_failure)
    operations = (
        lambda: repository.create_business_domain(business, "other.example.com", "other"),
        lambda: repository.rotate_business_domain_token(business, domain, "new"),
        lambda: repository.set_business_domain_tls_status(business, domain, "failed"),
        lambda: repository.set_business_domain_active(business, domain, False),
        lambda: repository.revoke_business_domain(business, domain),
        lambda: repository.set_primary_business_domain(business, domain),
    )
    for operation in operations:
        with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
            operation()
        assert dict(repository.get_business_domain(business, domain)) == before
    assert len(repository.list_business_domains(business)) == 1


def test_domain_verification_audit_failure_preserves_pending_token(
    management,
    db_connect,
    monkeypatch,  # noqa: F811
):
    business, _ = management
    monkeypatch.setattr(repository, "get_connection", db_connect)
    domain = repository.create_business_domain(business, "pending.example.com", "hash")

    def audit_failure(*args):
        raise sqlite3.IntegrityError("audit unavailable")

    monkeypatch.setattr(repository, "_record_audit", audit_failure)
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        repository.verify_business_domain(business, domain, "hash")
    record = repository.get_business_domain(business, domain)
    assert record["verification_status"] == "pending"
    assert record["verification_token_hash"] == "hash"


def test_domain_routes_reject_nonowners_and_foreign_slug(management, monkeypatch):  # noqa: F811
    business, _ = management
    monkeypatch.setattr(routes, "_require_admin_membership", lambda: None)
    monkeypatch.setattr(routes, "get_membership_scoped", lambda *args: {"role_name": "admin"})
    with application.app.test_request_context(method="POST"):
        g.current_business = {"id": business, "slug": "a151-alfa"}
        session["user_id"] = 123
        with pytest.raises(Forbidden):
            routes.add_business_domain()
        with pytest.raises(NotFound):
            routes.add_business_domain(slug="other-business")


def test_domain_creation_errors_and_stale_verification(management, db_connect, monkeypatch):  # noqa: F811
    business, _ = management
    monkeypatch.setattr(repository, "get_connection", db_connect)
    monkeypatch.setattr(routes, "_authorize_owner", lambda: None)
    monkeypatch.setattr(routes, "_render_domains", lambda **kwargs: kwargs)
    monkeypatch.setattr(routes, "_allow_domain_action", lambda: True)
    with application.app.test_request_context(method="POST", data={"csrf_token": "valid"}):
        g.current_business = {"id": business, "slug": "a151-alfa"}
        session["csrf_token"] = "valid"
        with application.app.test_request_context(
            method="POST", data={"csrf_token": "valid", "hostname": "invalid"}
        ):
            g.current_business = {"id": business, "slug": "a151-alfa"}
            session["csrf_token"] = "valid"
            assert routes.add_business_domain()[1] == 400
        domain = repository.create_business_domain(business, "shop.example.com", "hash")
        monkeypatch.setattr(routes, "check_dns_txt_verification", lambda *args: None)
        monkeypatch.setattr(routes, "verify_business_domain", lambda *args: False)
        assert routes.verify_business_domain_dns(domain)[1] == 409
        monkeypatch.setattr(routes, "_render_domains", lambda **kwargs: kwargs)
        monkeypatch.setattr(routes, "set_primary_business_domain", lambda *args: False)
        assert routes.set_primary_business_domain_route(domain)[1] == 400
