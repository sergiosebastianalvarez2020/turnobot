"""Pruebas SQLite para A-15.6 (Motor de suscripciones)."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

import app as application
from database import database as db
from services import commercial_plans as plans_svc
from services import subscriptions as subs
from tests.test_superadmin_management import EMAIL, PASSWORD, db_connect, management  # noqa: F401

pytestmark = pytest.mark.no_pg

ACTOR = {"id": 1, "email": EMAIL, "ip": "127.0.0.1"}
T0 = dt.datetime(2027, 1, 31, 10, 0, tzinfo=dt.UTC)
WINDOW_START = "2027-01-01T00:00:00+00:00"
WINDOW_END = "2027-12-31T00:00:00+00:00"


def _plan(code: str, *, period: str = "monthly", price: str = "10000.00", trial: str = "14"):
    return plans_svc.create_plan(
        {
            "code": code,
            "name": f"Plan {code}",
            "status": "active",
            "available_for_new": "1",
            "billing_period": period,
            "price_ars": price,
            "setup_fee_ars": "2000.00",
            "trial_days": trial,
            "service_mode": "self_service",
        },
        ACTOR,
    )


def _csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _login(client) -> str:
    resp = client.get("/superadmin/login")
    token = _csrf_from(resp.get_data(as_text=True))
    login = client.post(
        "/superadmin/login",
        data={"email": EMAIL, "password": PASSWORD, "csrf_token": token},
        follow_redirects=False,
    )
    assert login.status_code == 302
    return token


def _audit_actions() -> set[str]:
    conn = db.get_connection()
    try:
        rows = conn.execute("SELECT action FROM audit_log").fetchall()
        return {dict(r)["action"] for r in rows}
    finally:
        conn.close()


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize(
    ("start", "period", "expected"),
    [
        (dt.datetime(2027, 1, 31, 10, tzinfo=dt.UTC), "monthly", "2027-02-28T10:00:00+00:00"),
        (dt.datetime(2024, 1, 31, 10, tzinfo=dt.UTC), "monthly", "2024-02-29T10:00:00+00:00"),
        (dt.datetime(2027, 1, 31, 10, tzinfo=dt.UTC), "quarterly", "2027-04-30T10:00:00+00:00"),
        (dt.datetime(2027, 8, 31, 10, tzinfo=dt.UTC), "semiannual", "2028-02-29T10:00:00+00:00"),
        (dt.datetime(2027, 2, 28, 10, tzinfo=dt.UTC), "annual", "2028-02-28T10:00:00+00:00"),
        (dt.datetime(2024, 2, 29, 10, tzinfo=dt.UTC), "annual", "2025-02-28T10:00:00+00:00"),
    ],
)
def test_add_billing_period_calendar_edges(management, start, period, expected):  # noqa: F811
    assert subs.add_billing_period(start, period).isoformat() == expected
    # Anchor day preservation: 31st anchor stays clamped at month end.
    if start.day == 31:
        assert subs.add_billing_period(start, period, anchor_day=31).isoformat() == expected
    with pytest.raises(subs.SubscriptionError):
        subs.add_billing_period(start, "weekly")


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_create_trial_paid_promo_condition_and_frozen_snapshot(management):  # noqa: F811
    active, _pending = management
    plan = _plan("trial-plan")
    promo = plans_svc.create_promotion(
        {
            "code": "sub-promo-20",
            "name": "20% OFF",
            "plan_id": str(plan["id"]),
            "discount_type": "percentage",
            "discount_percent": "20",
            "starts_at": WINDOW_START,
            "ends_at": WINDOW_END,
        },
        ACTOR,
    )
    trial = subs.create_subscription(
        active, plan["id"], ACTOR, promotion_id=promo["id"], at_time=T0, idempotency_key="k-trial"
    )
    assert trial["commercial_status"] == "trialing"
    assert trial["effective_price_cents"] == 800000  # 20% off via calculate_effective_offer
    assert trial["current_period_start"] == "2027-01-31T10:00:00+00:00"
    assert trial["current_period_end"] == "2027-02-14T10:00:00+00:00"
    assert trial["features_snapshot"]["max_resources"] >= 1

    # One current subscription per business.
    with pytest.raises(subs.SubscriptionConflictError):
        subs.create_subscription(active, plan["id"], ACTOR, at_time=T0, idempotency_key="k-other")

    # Idempotent replay: same key returns same row.
    replay = subs.create_subscription(
        active, plan["id"], ACTOR, at_time=T0, idempotency_key="k-trial"
    )
    assert replay["id"] == trial["id"]
    assert replay["idempotent_replay"] is True

    # A later plan price version must not mutate the frozen snapshot.
    plans_svc.update_plan_and_version(
        plan["id"],
        {
            "name": "Plan trial-plan",
            "billing_period": "monthly",
            "price_ars": "99000.00",
            "setup_fee_ars": "2000.00",
            "trial_days": "14",
            "service_mode": "self_service",
            "change_reason": "Ajuste posterior",
        },
        ACTOR,
    )
    frozen = subs.get_subscription(trial["id"])
    assert frozen["effective_price_cents"] == 800000
    assert frozen["version_number_snapshot"] == 1

    # Billing contract for A-15.7 while trialing.
    contract = subs.get_billing_contract(active)
    assert contract is not None
    assert contract["subscription_id"] == trial["id"]
    assert contract["billable_now"] is False
    assert contract["next_charge_cents"] == 800000 + 200000

    assert {"subscription_created"} <= _audit_actions()


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_paid_periods_and_business_condition_priority(management):  # noqa: F811
    active, pending = management
    plan_q = _plan("quarterly-plan", period="quarterly", trial="0")
    cond = plans_svc.create_business_condition(
        {
            "business_id": str(active),
            "plan_id": str(plan_q["id"]),
            "condition_type": "special_price",
            "special_price_ars": "7000.00",
            "waive_setup_fee": "1",
            "starts_at": WINDOW_START,
            "ends_at": WINDOW_END,
        },
        ACTOR,
    )
    sub = subs.create_subscription(
        active,
        plan_q["id"],
        ACTOR,
        business_condition_id=cond["id"],
        use_trial=False,
        at_time=T0,
        idempotency_key="k-paid-q",
    )
    assert sub["commercial_status"] == "active"
    assert sub["effective_price_cents"] == 700000
    assert sub["effective_setup_fee_cents"] == 0
    assert sub["current_period_end"] == "2027-04-30T10:00:00+00:00"
    contract = subs.get_subscription_billing_contract(sub["id"])
    assert contract is not None
    assert contract["setup_fee_applicable"] is False
    assert contract["next_charge_cents"] == 700000
    assert contract["billable_now"] is True

    # Condition belongs to another business => rejected for pending.
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(
            pending,
            plan_q["id"],
            ACTOR,
            business_condition_id=cond["id"],
            use_trial=False,
            at_time=T0,
            idempotency_key="k-wrong-tenant",
        )
    assert subs.get_billing_contract(pending) is None


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_cancel_contract_b_repeat_a_without_touching_b(management):  # noqa: F811
    active, _pending = management
    plan_a = _plan("plan-a")
    plan_b = _plan("plan-b", price="20000.00")
    sub_a = subs.create_subscription(
        active, plan_a["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key="k-a"
    )
    canceled = subs.cancel_subscription(
        sub_a["id"], ACTOR, reason="Cierre A", at_time=T0, idempotency_key="k-cancel-a"
    )
    assert canceled["commercial_status"] == "canceled"
    # Cancel replay with same key is idempotent, different reason ignored.
    replay = subs.cancel_subscription(
        sub_a["id"], ACTOR, reason="Otro", at_time=T0, idempotency_key="k-cancel-a"
    )
    assert replay["idempotent_replay"] is True

    sub_b = subs.create_subscription(
        active, plan_b["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key="k-b"
    )
    b_before = subs.get_subscription(sub_b["id"])
    assert b_before["plan_code_snapshot"] == "plan-b"

    # Repeating A while B is current must conflict and leave B untouched.
    with pytest.raises(subs.SubscriptionConflictError):
        subs.create_subscription(
            active, plan_a["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key="k-a2"
        )
    b_after = subs.get_subscription(sub_b["id"])
    assert b_after["effective_price_cents"] == b_before["effective_price_cents"]
    assert b_after["commercial_status"] == b_before["commercial_status"]
    assert len(b_after["events"]) == len(b_before["events"])
    assert len(b_after["events"]) == 1

    # Cancel B, then A can be contracted again; B history stays intact.
    subs.cancel_subscription(
        sub_b["id"], ACTOR, reason="Cierre B", at_time=T0, idempotency_key="k-cancel-b"
    )
    sub_a2 = subs.create_subscription(
        active, plan_a["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key="k-a3"
    )
    assert sub_a2["plan_code_snapshot"] == "plan-a"
    assert sub_a2["id"] != sub_a["id"]
    b_hist = subs.get_subscription(sub_b["id"])
    assert b_hist["commercial_status"] == "canceled"
    assert b_hist["effective_price_cents"] == b_before["effective_price_cents"]
    assert subs.get_active_subscription(active)["id"] == sub_a2["id"]
    assert len(subs.list_business_subscriptions(active)) == 3


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_renew_change_expire_reactivate_operational(management):  # noqa: F811
    active, _pending = management
    plan_m = _plan("monthly-plan")
    plan_y = _plan("annual-plan", period="annual", price="90000.00")
    sub = subs.create_subscription(
        active, plan_m["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key="k-m"
    )
    # Renew before period end extends from current period end (anchor preserved).
    renewed = subs.renew_subscription(
        sub["id"],
        ACTOR,
        at_time=dt.datetime(2027, 2, 10, tzinfo=dt.UTC),
        idempotency_key="k-renew-1",
    )
    assert renewed["commercial_status"] == "active"
    assert renewed["renewal_count"] == 1
    assert renewed["current_period_start"] == "2027-02-28T10:00:00+00:00"
    assert renewed["current_period_end"] == "2027-03-31T10:00:00+00:00"
    replay = subs.renew_subscription(
        sub["id"],
        ACTOR,
        at_time=dt.datetime(2027, 2, 10, tzinfo=dt.UTC),
        idempotency_key="k-renew-1",
    )
    assert replay["idempotent_replay"] is True
    assert replay["renewal_count"] == 1

    # Explicit plan change requires reason and snapshots the new plan.
    with pytest.raises(subs.SubscriptionError):
        subs.change_subscription_plan(
            sub["id"], plan_y["id"], ACTOR, reason="", at_time=T0, idempotency_key="k-change-x"
        )
    changed = subs.change_subscription_plan(
        sub["id"],
        plan_y["id"],
        ACTOR,
        reason="Migración comercial",
        at_time=dt.datetime(2027, 3, 1, tzinfo=dt.UTC),
        idempotency_key="k-change-1",
    )
    assert changed["plan_code_snapshot"] == "annual-plan"
    assert changed["effective_price_cents"] == 9000000
    assert changed["current_period_end"] == "2028-03-31T00:00:00+00:00"  # anchor day 31 preserved

    # Operational status is independent from commercial status.
    op = subs.set_operational_status(
        sub["id"], "suspended", ACTOR, reason="Riesgo", idempotency_key="k-op-1"
    )
    assert op["operational_status"] == "suspended"
    assert op["commercial_status"] == "active"

    # Expire -> past_due -> expired; renewals blocked while expired.
    past = subs.expire_subscription(
        sub["id"], ACTOR, to_status="past_due", at_time=T0, idempotency_key="k-exp-1"
    )
    assert past["commercial_status"] == "past_due"
    exp = subs.expire_subscription(
        sub["id"], ACTOR, to_status="expired", at_time=T0, idempotency_key="k-exp-2"
    )
    assert exp["commercial_status"] == "expired"
    with pytest.raises(subs.SubscriptionConflictError):
        subs.renew_subscription(sub["id"], ACTOR, at_time=T0, idempotency_key="k-renew-x")

    # Reactivation preserves frozen price, clears expiration, new period.
    reactivated = subs.reactivate_subscription(
        sub["id"],
        ACTOR,
        reason="Pago regularizado",
        at_time=dt.datetime(2027, 4, 15, tzinfo=dt.UTC),
        idempotency_key="k-react-1",
    )
    assert reactivated["commercial_status"] == "active"
    assert reactivated["effective_price_cents"] == 9000000
    assert reactivated["expired_at"] is None
    assert reactivated["current_period_end"] == "2028-04-30T00:00:00+00:00"
    with pytest.raises(subs.SubscriptionConflictError):
        subs.reactivate_subscription(sub["id"], ACTOR, at_time=T0, idempotency_key="k-react-x")
    assert {
        "subscription_renewed",
        "subscription_plan_changed",
        "subscription_expired",
        "subscription_reactivated",
        "subscription_operational_status_changed",
    } <= _audit_actions()


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_validation_renew_trial_and_listing(management):  # noqa: F811
    active, pending = management
    draft = plans_svc.create_plan(
        {
            "code": "draft-plan",
            "name": "Draft",
            "status": "draft",
            "billing_period": "monthly",
            "price_ars": "1000.00",
            "service_mode": "self_service",
        },
        ACTOR,
    )
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(active, draft["id"], ACTOR, at_time=T0, idempotency_key="k-d")
    with pytest.raises(subs.SubscriptionNotFoundError):
        subs.create_subscription(999999, draft["id"], ACTOR, at_time=T0, idempotency_key="k-nb")
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(
            active, draft["id"], ACTOR, at_time="not-a-date", idempotency_key="k-bad-date"
        )
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(active, draft["id"], ACTOR, at_time=T0, idempotency_key="x" * 129)
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(
            active,
            draft["id"],
            ACTOR,
            at_time=T0,
            idempotency_key="k-bad-op",
            operational_status="bogus",
        )

    plan_no_trial = _plan("no-trial", trial="0")
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(
            active,
            plan_no_trial["id"],
            ACTOR,
            use_trial=True,
            at_time=T0,
            idempotency_key="k-no-trial",
        )

    plan = _plan("renew-trial")
    promo_old = plans_svc.create_promotion(
        {
            "code": "old-promo",
            "name": "Vieja",
            "plan_id": str(plan["id"]),
            "discount_type": "percentage",
            "discount_percent": "10",
            "starts_at": "2026-01-01T00:00:00+00:00",
            "ends_at": "2026-02-01T00:00:00+00:00",
        },
        ACTOR,
    )
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(
            active,
            plan["id"],
            ACTOR,
            promotion_id=promo_old["id"],
            at_time=T0,
            idempotency_key="k-old-promo",
        )
    with pytest.raises(subs.SubscriptionNotFoundError):
        subs.create_subscription(
            active, plan["id"], ACTOR, promotion_id=999999, at_time=T0, idempotency_key="k-np"
        )

    sub = subs.create_subscription(active, plan["id"], ACTOR, at_time=T0, idempotency_key="k-rt")
    assert sub["commercial_status"] == "trialing"
    renewed = subs.renew_subscription(
        sub["id"],
        ACTOR,
        reason="Convierte a pago",
        at_time=dt.datetime(2027, 2, 5, tzinfo=dt.UTC),
        idempotency_key="k-rt-renew",
    )
    assert renewed["commercial_status"] == "active"
    assert renewed["effective_price_cents"] == sub["effective_price_cents"]

    assert subs.get_subscription(999999) is None
    assert subs.get_active_subscription(pending) is None
    assert subs.get_subscription_billing_contract(999999) is None
    listed = subs.list_subscriptions({"business_id": active, "commercial_status": "active"})
    assert [s["id"] for s in listed] == [sub["id"]]
    assert subs.list_subscriptions({"q": "renew-trial"})
    assert subs.list_subscriptions({"operational_status": "enabled"})
    assert subs.list_business_subscriptions(pending) == []

    with pytest.raises(subs.SubscriptionNotFoundError):
        subs.renew_subscription(999999, ACTOR, at_time=T0, idempotency_key="k-missing")
    with pytest.raises(subs.SubscriptionError):
        subs.expire_subscription(sub["id"], ACTOR, to_status="active", at_time=T0)
    with pytest.raises(subs.SubscriptionError):
        subs.cancel_subscription(sub["id"], ACTOR, reason="", at_time=T0)
    with pytest.raises(subs.SubscriptionError):
        subs.set_operational_status(sub["id"], "bogus", ACTOR)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_concurrent_create_single_current(management):  # noqa: F811
    active, _pending = management
    plan = _plan("conc-plan")

    def _create(idx: int):
        try:
            return subs.create_subscription(
                active,
                plan["id"],
                ACTOR,
                use_trial=False,
                at_time=T0,
                idempotency_key=f"k-conc-{idx}",
            )["id"]
        except subs.SubscriptionConflictError:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_create, range(8)))
    winners = [r for r in results if r is not None]
    assert len(winners) == 1
    assert len(subs.list_business_subscriptions(active)) == 1


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_routes_superadmin_gate_csrf_origin_and_flow(management):  # noqa: F811
    active, _pending = management
    plan = _plan("route-plan")
    anon = application.app.test_client()
    assert anon.get("/superadmin/suscripciones").status_code in (301, 302)

    owner = application.app.test_client()
    with owner.session_transaction() as cookie:
        cookie["user_id"] = 1
        cookie["business_id"] = active
        cookie["role"] = "owner"
    denied = owner.get("/superadmin/suscripciones")
    assert denied.status_code in (301, 302)
    assert "/superadmin/login" in denied.location

    client = application.app.test_client()
    _login(client)
    page = client.get("/superadmin/suscripciones")
    assert page.status_code == 200
    assert "Nueva suscripción" in page.text
    csrf = _csrf_from(page.text)
    key = uuid.uuid4().hex

    assert (
        client.post(
            "/superadmin/suscripciones/crear",
            data={"business_id": str(active), "plan_id": str(plan["id"])},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/superadmin/suscripciones/crear",
            data={
                "csrf_token": csrf,
                "business_id": str(active),
                "plan_id": str(plan["id"]),
                "idempotency_key": key,
            },
            headers={"Origin": "https://evil.example.test"},
        ).status_code
        == 403
    )

    created = client.post(
        "/superadmin/suscripciones/crear",
        data={
            "csrf_token": csrf,
            "business_id": str(active),
            "plan_id": str(plan["id"]),
            "use_trial": "0",
            "operational_status": "enabled",
            "idempotency_key": key,
        },
        follow_redirects=False,
    )
    assert created.status_code == 302
    assert "/suscripciones/" in created.location
    sub_id = subs.list_business_subscriptions(active)[0]["id"]
    client.post(
        "/superadmin/suscripciones/crear",
        data={
            "csrf_token": csrf,
            "business_id": str(active),
            "plan_id": str(plan["id"]),
            "use_trial": "0",
            "idempotency_key": key,
        },
        follow_redirects=False,
    )
    assert len(subs.list_business_subscriptions(active)) == 1

    detail = client.get(f"/superadmin/suscripciones/{sub_id}")
    assert detail.status_code == 200
    assert "Contrato congelado y cobros manuales" in detail.text
    assert "Abrir ficha financiera del comercio" in detail.text
    assert "Los cargos se emiten y los pagos se registran manualmente" in detail.text
    assert "Cobros manuales (A-15.7)" in detail.text
    assert client.get("/superadmin/suscripciones/999999").status_code == 404

    bad = client.post(
        f"/superadmin/suscripciones/{sub_id}/cancelar",
        data={"csrf_token": csrf, "reason": "", "idempotency_key": uuid.uuid4().hex},
        follow_redirects=False,
    )
    assert bad.status_code == 302
    assert "error=" in bad.location
    assert subs.get_subscription(sub_id)["commercial_status"] == "active"

    ok = client.post(
        f"/superadmin/suscripciones/{sub_id}/cancelar",
        data={"csrf_token": csrf, "reason": "Baja", "idempotency_key": uuid.uuid4().hex},
        follow_redirects=False,
    )
    assert ok.status_code == 302
    assert subs.get_subscription(sub_id)["commercial_status"] == "canceled"
    actions = _audit_actions()
    assert "subscription_created" in actions
    assert "subscription_canceled" in actions


def test_pure_helpers_date_parsing_and_unique():
    assert subs._format_utc(None) is None
    assert subs._parse_at_time("") is not None
    assert subs._parse_at_time("2027-01-31T10:00:00Z").tzinfo is not None
    assert subs._parse_at_time("2027-01-31T10:00:00").isoformat().endswith("+00:00")
    assert subs._parse_at_time(dt.datetime(2027, 1, 31, 10)).tzinfo is not None
    assert subs._to_datetime(None) is None
    assert subs._to_datetime("") is None
    assert subs._to_datetime(dt.datetime(2027, 1, 31, 10)).day == 31
    assert subs._to_datetime("2027-01-31T10:00:00Z").day == 31
    assert subs._clean_idempotency_key(None)
    assert subs._clean_idempotency_key("  ") != "  "
    assert subs._is_unique_error(Exception("duplicate key value violates unique constraint"))
    assert not subs._is_unique_error(Exception("boom"))
    with pytest.raises(subs.SubscriptionError):
        subs._clean_text("toolongvalue", 3, "Campo")
    with pytest.raises(subs.SubscriptionError):
        subs._clean_text("", 10, "Campo", required=True)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_plan_and_condition_error_branches(management):  # noqa: F811
    active, _pending = management
    plan = _plan("branch-plan")
    conn = db.get_connection()
    try:
        conn.execute(
            "UPDATE commercial_plans SET available_for_new = 0 WHERE id = ?", (plan["id"],)
        )
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(active, plan["id"], ACTOR, at_time=T0, idempotency_key="k-na")

    conn = db.get_connection()
    try:
        conn.execute(
            "UPDATE commercial_plans SET available_for_new = 1, current_version_id = NULL WHERE id = ?",
            (plan["id"],),
        )
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(active, plan["id"], ACTOR, at_time=T0, idempotency_key="k-nv")

    conn = db.get_connection()
    try:
        conn.execute(
            "UPDATE commercial_plans SET current_version_id = 999999 WHERE id = ?", (plan["id"],)
        )
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(active, plan["id"], ACTOR, at_time=T0, idempotency_key="k-bv")
    with pytest.raises(subs.SubscriptionNotFoundError):
        subs.create_subscription(active, 999999, ACTOR, at_time=T0, idempotency_key="k-np2")

    # Version effective in the future relative to at_time.
    future = _plan("future-plan")
    conn = db.get_connection()
    try:
        conn.execute(
            "UPDATE commercial_plan_versions SET effective_from = '2099-01-01T00:00:00+00:00' WHERE plan_id = ?",
            (future["id"],),
        )
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(active, future["id"], ACTOR, at_time=T0, idempotency_key="k-fut")

    # Condition not found / not in window.
    plan2 = _plan("cond-branch")
    with pytest.raises(subs.SubscriptionNotFoundError):
        subs.create_subscription(
            active,
            plan2["id"],
            ACTOR,
            business_condition_id=999999,
            at_time=T0,
            idempotency_key="k-nc",
        )
    cond_old = plans_svc.create_business_condition(
        {
            "business_id": str(active),
            "plan_id": str(plan2["id"]),
            "condition_type": "special_price",
            "special_price_ars": "5000.00",
            "starts_at": "2026-01-01T00:00:00+00:00",
            "ends_at": "2026-02-01T00:00:00+00:00",
        },
        ACTOR,
    )
    with pytest.raises(subs.SubscriptionError):
        subs.create_subscription(
            active,
            plan2["id"],
            ACTOR,
            business_condition_id=cond_old["id"],
            at_time=T0,
            idempotency_key="k-old-cond",
        )

    conn = db.get_connection()
    try:
        with pytest.raises(subs.SubscriptionNotFoundError):
            subs._fetch_subscription_row(conn, 999999)
    finally:
        conn.close()


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_http_all_actions(management):  # noqa: F811
    active, _pending = management
    plan = _plan("http-plan")
    plan2 = _plan("http-plan-b", price="30000.00")
    sub = subs.create_subscription(
        active, plan["id"], ACTOR, use_trial=False, at_time=T0, idempotency_key="k-http"
    )
    client = application.app.test_client()
    _login(client)
    page = client.get(f"/superadmin/suscripciones/{sub['id']}")
    csrf = _csrf_from(page.text)

    def _post(suffix: str, **extra):
        data = {"csrf_token": csrf, "idempotency_key": uuid.uuid4().hex}
        data.update(extra)
        return client.post(f"/superadmin/suscripciones/{suffix}", data=data, follow_redirects=False)

    assert _post(f"{sub['id']}/renovar", reason="Pago").status_code == 302
    assert (
        _post(
            f"{sub['id']}/estado-operativo", operational_status="grace", reason="Gracia"
        ).status_code
        == 302
    )
    assert subs.get_subscription(sub["id"])["operational_status"] == "grace"
    assert _post(f"{sub['id']}/vencer", to_status="past_due", reason="Venció").status_code == 302
    assert _post(f"{sub['id']}/reactivar", reason="Pago").status_code == 302
    assert (
        _post(
            f"{sub['id']}/cambiar-plan", new_plan_id=str(plan2["id"]), reason="Upgrade"
        ).status_code
        == 302
    )
    assert subs.get_subscription(sub["id"])["plan_code_snapshot"] == "http-plan-b"
    # Invalid plan on change-plan redirects with error (no 500).
    resp = _post(f"{sub['id']}/cambiar-plan", new_plan_id="", reason="Upgrade")
    assert resp.status_code == 302
    assert "error=" in resp.location
    # Missing subscription on an action -> 404.
    assert _post("999999/renovar", reason="Pago").status_code == 404
    # Create form without business/plan -> redirected error, no row created.
    before = len(subs.list_business_subscriptions(active))
    resp = client.post(
        "/superadmin/suscripciones/crear",
        data={"csrf_token": csrf, "idempotency_key": uuid.uuid4().hex},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert "error=" in resp.location
    assert len(subs.list_business_subscriptions(active)) == before
