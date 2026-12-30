import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from services import billing, billing_notices
from services import billing_notice_delivery as delivery
from services.billing_notice_policy import NoticePolicy
from tests.test_superadmin_management import db_connect, management  # noqa: F401

pytestmark = [pytest.mark.no_pg, pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)]
NOW = datetime(2027, 1, 31, 15, tzinfo=UTC)
ACTOR = {"id": 1, "email": "platform@example.test", "ip": "127.0.0.1"}


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is None else NOW.astimezone(tz)


def test_delivery_queue_retries_and_channels(management, monkeypatch):  # noqa: F811
    business, _ = management
    billing.create_manual_charge(
        business,
        1000,
        NOW - timedelta(hours=1),
        "Prueba",
        ACTOR,
        idempotency_key="charge",
        at_time=NOW,
    )
    billing_notices.update_policy(NoticePolicy(offsets=(0,), version=2), ACTOR, "Prueba")
    billing_notices.save_contact(
        business,
        "billing@example.test",
        "+5491112345678",
        "aviso",
        "es_AR",
        ACTOR,
        "Verificado",
        "contact",
    )
    monkeypatch.setattr(delivery, "datetime", Clock)
    monkeypatch.setattr(delivery, "encrypt_secret", lambda x: x)
    monkeypatch.setattr("services.whatsapp.crypto.decrypt_secret", lambda x: x)
    queued = []
    monkeypatch.setattr(
        delivery.notifications_queue,
        "enqueue_notification_task",
        lambda **kw: queued.append(kw) or (1, True),
    )
    assert delivery.plan_deliveries(business, NOW) == 2
    assert delivery.plan_deliveries(business, NOW) == 0
    assert delivery.enqueue_pending(business) == 2
    assert delivery.enqueue_pending(business) == 0
    tasks = {task["channel"]: task for task in queued}
    email = {**tasks["email"], "attempts": 1}
    send = Mock(return_value=(False, "temporary"))
    monkeypatch.setattr("services.notifications._send_email", send)
    assert delivery.dispatch(email) == (False, "email_delivery_failed")
    send.return_value = (True, None)
    assert delivery.dispatch(email) == (True, None)
    assert delivery.dispatch(email) == (True, None)
    assert send.call_count == 2
    whatsapp = tasks["whatsapp"]
    monkeypatch.setattr(
        "services.whatsapp.accounts.get_business_whatsapp_settings",
        lambda _: {"enabled": True, "account": {"id": 7, "status": "connected"}},
    )
    outbox = Mock(return_value=(1, True))
    monkeypatch.setattr("services.whatsapp.outbox.enqueue_outbox_message", outbox)
    assert delivery.dispatch(whatsapp) == (True, None)
    assert outbox.call_args.kwargs["account_id"] == 7
    assert json.loads(whatsapp["payload_encrypted"])["notice_id"]


def test_delivery_failure_and_stale_contact(management, monkeypatch):  # noqa: F811
    business, _ = management
    billing.create_manual_charge(
        business,
        1000,
        NOW - timedelta(hours=1),
        "Prueba",
        ACTOR,
        idempotency_key="charge",
        at_time=NOW,
    )
    billing_notices.update_policy(NoticePolicy(offsets=(0,), version=2), ACTOR, "Prueba")
    billing_notices.save_contact(
        business,
        "billing@example.test",
        "+5491112345678",
        "aviso",
        "es_AR",
        ACTOR,
        "Verificado",
        "contact",
    )
    monkeypatch.setattr(delivery, "datetime", Clock)
    monkeypatch.setattr(delivery, "encrypt_secret", lambda x: x)
    monkeypatch.setattr("services.whatsapp.crypto.decrypt_secret", lambda x: x)
    queued = []
    monkeypatch.setattr(
        delivery.notifications_queue,
        "enqueue_notification_task",
        lambda **kw: queued.append(kw) or (1, True),
    )
    delivery.plan_deliveries(business, NOW)
    delivery.enqueue_pending(business)
    tasks = {task["channel"]: task for task in queued}
    monkeypatch.setattr("services.notifications._send_email", lambda *a, **kw: (False, "failed"))
    assert delivery.dispatch({**tasks["email"], "attempts": 5}) == (True, None)
    monkeypatch.setattr(
        "services.whatsapp.accounts.get_business_whatsapp_settings",
        lambda _: {"enabled": False, "account": None},
    )
    assert delivery.dispatch(tasks["whatsapp"]) == (True, None)
    billing_notices.save_contact(
        business, "other@example.test", "", "", "es_AR", ACTOR, "Cambio", "contact2"
    )
    assert delivery._current_notice(business, "unknown", "email", "billing@example.test") is None


def test_policy_change_does_not_duplicate_notices(management):  # noqa: F811
    business, _ = management
    billing.create_manual_charge(
        business, 1000, NOW, "Prueba", ACTOR, idempotency_key="charge", at_time=NOW
    )
    count = billing_notices.plan_panel_notices(business, NOW + timedelta(days=8))
    billing_notices.update_policy(NoticePolicy(version=2), ACTOR, "Cambio de política")
    assert count > 0
    assert billing_notices.plan_panel_notices(business, NOW + timedelta(days=8)) == 0
    assert billing_notices.portal_notices(business, NOW + timedelta(days=8))["notices"]


def test_worker_batch_and_reconciliation(management, monkeypatch):  # noqa: F811
    business, _ = management
    billing.create_manual_charge(
        business, 1000, NOW, "Prueba", ACTOR, idempotency_key="charge", at_time=NOW
    )
    calls = []
    with monkeypatch.context() as patch:
        patch.setattr(delivery, "plan_deliveries", lambda b, n: calls.append(("plan", b)))
        patch.setattr(delivery, "enqueue_pending", lambda b: calls.append(("queue", b)))
        patch.setattr(delivery, "reconcile_whatsapp", lambda b: calls.append(("sync", b)))
        patch.setattr(delivery, "_automatic_transition", lambda b, n: calls.append(("auto", b)))
        assert delivery.process_batch() == 0
    assert [c[0] for c in calls] == ["plan", "queue", "sync", "auto"]
    billing_notices.update_policy(
        NoticePolicy(
            version=2, grace_days=0, suspend_automatically=True, reactivate_automatically=True
        ),
        ACTOR,
        "Automatizar",
    )
    delivery._automatic_transition(business, NOW + timedelta(days=1))
    assert billing_notices.portal_notices(business, NOW + timedelta(days=1))["financial_suspension"]
    payment = billing.register_and_confirm_payment(
        business,
        1000,
        NOW,
        "cash",
        actor=ACTOR,
        idempotency_key="payment",
        allocations=[
            {
                "charge_id": billing.list_charges({"business_id": business})[0]["id"],
                "amount_cents": 1000,
            }
        ],
        at_time=NOW,
    )
    assert payment
    delivery._automatic_transition(business, NOW + timedelta(days=1))
    assert not billing_notices.portal_notices(business, NOW + timedelta(days=1))[
        "financial_suspension"
    ]


def test_delivery_unknown_and_contact_validation(management, monkeypatch):  # noqa: F811
    business, _ = management
    billing.create_manual_charge(
        business,
        1000,
        NOW - timedelta(hours=1),
        "Prueba",
        ACTOR,
        idempotency_key="charge",
        at_time=NOW,
    )
    for phone, template, language in (
        ("123", "aviso", "es_AR"),
        ("", "MALO", "es_AR"),
        ("", "", "??"),
    ):
        with pytest.raises(ValueError):
            billing_notices.save_contact(
                business, "", phone, template, language, ACTOR, "Prueba", "invalid"
            )
    billing_notices.update_policy(NoticePolicy(offsets=(0,), version=2), ACTOR, "Prueba")
    billing_notices.save_contact(
        business, "billing@example.test", "", "", "es_AR", ACTOR, "Verificado", "contact"
    )
    monkeypatch.setattr(delivery, "datetime", Clock)
    monkeypatch.setattr(delivery, "encrypt_secret", lambda x: x)
    monkeypatch.setattr("services.whatsapp.crypto.decrypt_secret", lambda x: x)
    tasks = []
    monkeypatch.setattr(
        delivery.notifications_queue,
        "enqueue_notification_task",
        lambda **kw: tasks.append(kw) or (1, True),
    )
    delivery.plan_deliveries(business, NOW)
    delivery.enqueue_pending(business)
    monkeypatch.setattr(
        "services.notifications._send_email", lambda *a, **kw: (False, "send_failed")
    )
    assert delivery.dispatch(tasks[0]) == (True, None)
    assert billing_notices.business_history(business)["notices"][0]["status"] in (
        "failed",
        "visible",
    )


def test_recovered_email_is_not_sent_twice(management, monkeypatch):  # noqa: F811
    business, _ = management
    billing.create_manual_charge(
        business,
        1000,
        NOW - timedelta(hours=1),
        "Prueba",
        ACTOR,
        idempotency_key="charge",
        at_time=NOW,
    )
    billing_notices.update_policy(NoticePolicy(offsets=(0,), version=2), ACTOR, "Prueba")
    billing_notices.save_contact(
        business, "billing@example.test", "", "", "es_AR", ACTOR, "Verificado", "contact"
    )
    monkeypatch.setattr(delivery, "datetime", Clock)
    monkeypatch.setattr(delivery, "encrypt_secret", lambda x: x)
    monkeypatch.setattr("services.whatsapp.crypto.decrypt_secret", lambda x: x)
    queued = []
    monkeypatch.setattr(
        delivery.notifications_queue,
        "enqueue_notification_task",
        lambda **kw: queued.append(kw) or (1, True),
    )
    delivery.plan_deliveries(business, NOW)
    delivery.enqueue_pending(business)
    notice = json.loads(queued[0]["payload_encrypted"])["notice_id"]
    assert delivery._claim_email(business, notice)
    send = Mock()
    monkeypatch.setattr("services.notifications._send_email", send)
    assert delivery.dispatch({**queued[0], "attempts": 2}) == (True, None)
    send.assert_not_called()
    assert any(
        n["reason"] == "delivery_unknown"
        for n in billing_notices.business_history(business)["notices"]
    )


def test_whatsapp_reconciliation_and_batch_failure(management, monkeypatch):  # noqa: F811
    business, _ = management
    billing.create_manual_charge(
        business, 1000, NOW, "Prueba", ACTOR, idempotency_key="charge", at_time=NOW
    )
    statuses = []
    connection = Mock()
    connection.execute.return_value.fetchall.return_value = [
        {"id": "one", "status": "delivered"},
        {"id": "two", "status": "ambiguous"},
        {"id": "three", "status": "queued"},
    ]
    with monkeypatch.context() as patch:
        patch.setattr(delivery, "get_connection", lambda: connection)
        patch.setattr(delivery, "_status", lambda *args: statuses.append(args))
        delivery.reconcile_whatsapp(business)
    assert [s[2] for s in statuses] == ["sent", "failed"]
    connection.close.assert_called_once()
    monkeypatch.setattr(delivery, "plan_deliveries", Mock(side_effect=ValueError("fallo")))
    assert delivery.process_batch() == 0
