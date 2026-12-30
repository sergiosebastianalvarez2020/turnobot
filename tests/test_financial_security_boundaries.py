"""Regresiones de CSRF para operaciones de plataforma y formularios financieros."""

from datetime import UTC, datetime, timedelta

import pytest

import app as application
from extensions import valid_csrf_token
from services import billing, billing_notices
from tests.test_superadmin_management import db_connect, management, platform_login  # noqa: F401

pytestmark = [pytest.mark.no_pg, pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)]


def test_platform_mutations_reject_missing_csrf_before_processing(management):  # noqa: F811
    business, _ = management
    client = application.app.test_client()
    csrf = platform_login(client)
    paths = (
        "/superadmin/cobros/configuracion",
        "/superadmin/cobros/excepcion",
        "/superadmin/cobros/pagos/registrar-y-confirmar",
        "/superadmin/cobros/pagos/1/anular",
        "/superadmin/suscripciones/1/renovar",
        "/superadmin/suscripciones/1/estado-operativo",
        f"/superadmin/vencimientos/{business}/estado",
        f"/superadmin/vencimientos/{business}/excepcion",
        f"/superadmin/negocios/{business}/gestionar",
        "/superadmin/clientes",
    )
    for path in paths:
        assert client.post(path, data={"csrf_token": "incorrecto"}).status_code in (400, 403), path
    for path in paths[:9]:
        response = client.post(
            path, data={"csrf_token": csrf}, headers={"Origin": "https://evil.test"}
        )
        assert response.status_code in (400, 403), path


def test_csrf_rejects_malformed_values_without_server_error(management):  # noqa: F811
    client = application.app.test_client()
    token = platform_login(client)
    with application.app.test_request_context():
        from flask import session

        session["csrf_token"] = token
        for value in (None, "", "á", 1, [], {}, "incorrecto"):
            assert not valid_csrf_token(value)
        assert valid_csrf_token(token)


def test_notice_contacts_validate_and_replay_without_duplicate_events(management):  # noqa: F811
    business, _ = management
    actor = {"id": 1, "email": "platform@example.test"}
    args = (
        business,
        "billing@example.test",
        "+5491123456789",
        "billing_due",
        "es_AR",
        actor,
        "Validado",
    )
    event = billing_notices.save_contact(*args, "contact")
    assert billing_notices.save_contact(*args, "contact") == event
    with pytest.raises(ValueError, match="clave|Clave"):
        billing_notices.save_contact(business, "other@example.test", *args[2:], "contact")
    invalid = (
        ("bad", "", "", "es_AR"),
        ("", "+54911１２３４５６７８", "billing_due", "es_AR"),
        ("", "+5491123456789", "", "es_AR"),
        ("", "", "Invalid", "es_AR"),
        ("", "", "", "invalid"),
    )
    for contact in invalid:
        with pytest.raises(ValueError):
            billing_notices.save_contact(business, *contact, actor, "Validado", "invalid")
    with pytest.raises(ValueError, match="actor"):
        billing_notices.save_contact(business, "", "", "", "es_AR", {}, "Validado", "invalid")


def test_financial_hold_replay_is_scoped_and_revalidates_state(management):  # noqa: F811
    business, other = management
    now = datetime.now(UTC)
    actor = {"id": 1, "email": "platform@example.test"}
    billing.create_manual_charge(
        business,
        1000,
        now - timedelta(days=30),
        "Deuda",
        actor,
        idempotency_key="charge-hold",
        at_time=now,
    )
    options = dict(automatic=False, actor=actor, reason="Revisión", operation_key="hold", now=now)
    event = billing_notices.transition_hold(business, suspend=True, **options)
    assert billing_notices.transition_hold(business, suspend=True, **options) == event
    with pytest.raises(ValueError):
        billing_notices.transition_hold(business, suspend=False, **options)
    assert billing_notices.portal_notices(business, now)["financial_suspension"]
    assert not billing_notices.portal_notices(other, now)["financial_suspension"]


def test_billing_http_changes_require_valid_amounts_and_replay(management):  # noqa: F811
    business, _ = management
    client = application.app.test_client()
    csrf = platform_login(client)
    now = datetime.now(UTC)
    actor = {"id": 1, "email": "platform@example.test"}
    charge = billing.create_manual_charge(
        business,
        10000,
        now + timedelta(days=2),
        "Cargo",
        actor,
        idempotency_key="charge-route",
        at_time=now,
    )["charge_id"]
    path = f"/superadmin/cobros/{charge}"
    data = {"csrf_token": csrf, "reason": "Bonificación", "idempotency_key": "write-route"}
    invalid = client.post(path + "/condonar", data={**data, "amount_ars": "１２.００"})
    assert invalid.status_code == 302
    assert billing.get_charge_detail(charge)["outstanding_cents"] == 10000
    valid = {**data, "amount_ars": "10.00"}
    assert client.post(path + "/condonar", data=valid).status_code == 302
    assert client.post(path + "/condonar", data=valid).status_code == 302
    assert billing.get_charge_detail(charge)["outstanding_cents"] == 9000
    rejected = client.post(path + "/anular", data={**data, "idempotency_key": "void-route"})
    assert rejected.status_code == 302
    assert billing.get_charge_detail(charge)["outstanding_cents"] == 9000
