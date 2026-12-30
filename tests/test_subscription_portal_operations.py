"""Commercial portal requests and published payment instructions on both engines."""

from contextlib import closing
from datetime import UTC, datetime

import pytest

import app as application
from routes import admin, customer_identity
from routes import business_subscription_portal as portal
from services import billing, subscription_portal, subscriptions
from tests.test_superadmin_management import db_connect, management, platform_login  # noqa: F401

pytestmark = pytest.mark.no_pg


def test_payment_publication_and_human_review(management, db_connect, monkeypatch):  # noqa: F811
    monkeypatch.setattr(customer_identity, "get_connection", db_connect)
    business_id, other_id = management
    with closing(db_connect()) as conn:
        owner = conn.execute(
            "SELECT id FROM users WHERE email = ?", ("owner-a151@example.test",)
        ).fetchone()["id"]
        conn.execute(
            """INSERT INTO business_users (user_id, business_id, role_id)
               SELECT ?, ?, id FROM roles WHERE name = 'owner'""",
            (owner, business_id),
        )
        conn.commit()
        operator_id = conn.execute("SELECT id FROM platform_users").fetchone()["id"]

    current_business = business_id
    monkeypatch.setattr(admin, "_is_authenticated", lambda: True)
    monkeypatch.setattr(admin, "get_current_business_id", lambda: current_business)
    monkeypatch.setattr(portal, "get_current_business_id", lambda: current_business)
    tenant = application.app.test_client()
    operator = application.app.test_client()
    platform_csrf = platform_login(operator)
    tenant.get("/login")
    with tenant.session_transaction() as cookie:
        cookie["user_id"] = owner
        tenant_csrf = cookie["csrf_token"]

    settings = "/superadmin/cobros/configuracion"
    methods = settings + "/medios"
    instructions = {"method": "bank_transfer", "instructions": "Alias de prueba <b>seguro</b>"}
    platform_form = {**instructions, "csrf_token": platform_csrf}
    assert tenant.post(methods, data={**instructions, "csrf_token": tenant_csrf}).status_code == 302
    assert operator.post(methods, data=instructions).status_code == 400
    assert operator.post(methods, data=platform_form).status_code == 302
    assert operator.post(methods, data={**platform_form, "method": "unknown"}).status_code == 302
    assert list(subscription_portal.payment_instructions()) == ["bank_transfer"]
    portal_url = "/admin/suscripcion"
    page = tenant.get(portal_url)
    assert page.status_code == 200
    assert "Alias de prueba &lt;b&gt;seguro&lt;/b&gt;" in page.text

    payment = billing.register_and_confirm_payment(
        business_id,
        15000,
        datetime(2026, 1, 1, tzinfo=UTC),
        "bank_transfer",
        notes="Nota interna de prueba",
        actor={"id": operator_id, "email": "internal-operator@example.test", "ip": "192.0.2.10"},
    )
    receipt_url = f"{portal_url}/constancias/{payment['payment_id']}"
    receipt = tenant.get(receipt_url)
    assert receipt.status_code == 200
    assert receipt.headers["Content-Disposition"].startswith("attachment;")
    assert receipt.headers["Cache-Control"] == "private, no-store"
    assert "Nota interna de prueba" not in receipt.text
    assert "internal-operator@example.test" not in receipt.text
    assert "192.0.2.10" not in receipt.text

    endpoint = portal_url + "/solicitudes"
    form = {"kind": "renewal", "details": "Detalle sintético", "csrf_token": tenant_csrf}
    assert tenant.post(endpoint, data={"kind": "renewal"}).status_code == 400
    foreign = tenant.post(endpoint, data=form, headers={"Origin": "https://foreign.example.test"})
    assert foreign.status_code == 403
    invalid = tenant.post(endpoint, data={**form, "details": "x" * 1001})
    assert invalid.location.endswith("solicitud=invalida")
    for kind in subscription_portal.REQUEST_LABELS:
        created = tenant.post(endpoint, data={**form, "kind": kind, "business_id": other_id})
        assert created.status_code == 303
        assert created.location.endswith("solicitud=enviada")
    assert tenant.post(endpoint, data=form).location.endswith("solicitud=pendiente")
    assert subscription_portal.list_requests(other_id) == []
    assert len(subscription_portal.list_requests(business_id)) == 3
    assert subscriptions.get_active_subscription(business_id) is None

    inbox = operator.get(settings)
    assert "Detalle sintético" in inbox.text
    item = subscription_portal.list_requests()[0]
    review = f"/superadmin/cobros/solicitudes/{item['id']}/revisar"
    assert operator.post(review).status_code == 400
    assert operator.post(review, data={"csrf_token": platform_csrf}).status_code == 302
    assert operator.post(review, data={"csrf_token": platform_csrf}).status_code == 404
    assert "Revisada" in tenant.get(portal_url).text
    assert tenant.post(endpoint, data=form).location.endswith("solicitud=enviada")
    assert subscriptions.get_active_subscription(business_id) is None

    current_business = other_id
    assert tenant.post(endpoint, data=form).status_code == 302
    assert subscription_portal.list_requests(other_id) == []
    with closing(db_connect()) as conn:
        conn.execute(
            """INSERT INTO business_users (user_id, business_id, role_id)
               SELECT ?, ?, id FROM roles WHERE name = 'owner'""",
            (owner, other_id),
        )
        conn.commit()
    with tenant.session_transaction() as cookie:
        cookie["user_id"] = owner
    assert tenant.get(receipt_url).status_code == 404
    assert operator.post(methods, data={**platform_form, "instructions": ""}).status_code == 302
    assert subscription_portal.payment_instructions() == {}
