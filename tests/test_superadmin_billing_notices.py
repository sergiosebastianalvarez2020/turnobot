from datetime import UTC, datetime, timedelta

import pytest

import app as application
from services import billing, billing_notices
from tests.test_superadmin_management import db_connect, management, platform_login  # noqa: F401

pytestmark = [pytest.mark.no_pg, pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)]


def test_platform_console_permissions_and_operations(management):  # noqa: F811
    business, other = management
    client = application.app.test_client()
    assert client.get("/superadmin/vencimientos").status_code == 302
    csrf = platform_login(client)
    path = f"/superadmin/vencimientos/{business}"
    assert client.get("/superadmin/vencimientos").status_code == 200
    assert client.get(f"/superadmin/vencimientos?business_id={business}").status_code == 200
    assert client.post(path + "/estado", data={}).status_code == 400
    assert (
        client.post(
            path + "/estado", headers={"Origin": "https://evil.example"}, data={"csrf_token": csrf}
        ).status_code
        == 403
    )
    policy = {
        "csrf_token": csrf,
        "offsets": "-5,0,3,7",
        "grace_days": "7",
        "version": "1",
        "reason": "Configuración",
    }
    assert client.post("/superadmin/vencimientos/politica", data=policy).status_code == 302
    assert client.post("/superadmin/vencimientos/politica", data=policy).status_code == 400
    contact = {
        "csrf_token": csrf,
        "email": "billing@example.test",
        "phone": "",
        "template": "",
        "language": "es_AR",
        "verified": "on",
        "reason": "Verificado",
        "operation_key": "contact",
    }
    assert client.post(path + "/contacto", data=contact).status_code == 302
    rule = {
        "csrf_token": csrf,
        "starts_at": "2020-01-01T09:00",
        "ends_at": "2020-02-01T09:00",
        "protect_suspension": "on",
        "reason": "Excepción",
        "operation_key": "rule",
    }
    assert client.post(path + "/excepcion", data=rule).status_code == 302
    now = datetime.now(UTC)
    actor = {"id": 1, "email": "test@example.test"}
    billing.create_manual_charge(
        business,
        1000,
        now - timedelta(days=30),
        "Cargo prueba",
        actor,
        idempotency_key="charge",
        at_time=now,
    )
    hold = {
        "csrf_token": csrf,
        "action": "suspend",
        "confirm": "on",
        "reason": "Revisión",
        "operation_key": "hold",
    }
    assert client.post(path + "/estado", data=hold).status_code == 302
    assert billing_notices.portal_notices(business, now)["financial_suspension"]
    assert not billing_notices.portal_notices(other, now)["financial_suspension"]
    hold.update(action="reactivate", operation_key="release")
    assert client.post(path + "/estado", data=hold).status_code == 302


def test_console_rejects_invalid_and_delegated_requests(management):  # noqa: F811
    business, _ = management
    client = application.app.test_client()
    csrf = platform_login(client)
    path = f"/superadmin/vencimientos/{business}"
    assert client.post(path + "/estado", data={"csrf_token": csrf}).status_code == 400
    assert client.post(path + "/contacto", data={"csrf_token": csrf}).status_code == 400
    assert (
        client.post(path + "/excepcion", data={"csrf_token": csrf, "starts_at": "bad"}).status_code
        == 400
    )
    assert (
        client.post(
            "/superadmin/vencimientos/politica", data={"csrf_token": csrf, "offsets": "999"}
        ).status_code
        == 400
    )
    assert (
        client.post(
            path + "/estado",
            data={
                "csrf_token": csrf,
                "action": "suspend",
                "confirm": "on",
                "reason": "Prueba",
                "operation_key": "empty",
            },
        ).status_code
        == 400
    )
    with client.session_transaction() as session:
        session["delegated_token"] = "invalid"
    assert client.get("/superadmin/vencimientos").status_code in (302, 403)
