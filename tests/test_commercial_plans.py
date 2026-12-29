"""Pruebas unitarias e integración SQLite para A-15.5 (Planes y precios)."""

from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

import app as application
from database import database as db
from services import commercial_plans as plans_svc
from services import platform as platform_service
from tests.test_superadmin_management import EMAIL, PASSWORD, db_connect, management  # noqa: F401

pytestmark = pytest.mark.no_pg

ACTOR = {"id": 1, "email": EMAIL, "ip": "127.0.0.1"}


def _csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _login_superadmin(client) -> None:
    resp = client.get("/superadmin/login")
    token = _csrf_from(resp.get_data(as_text=True))
    login = client.post(
        "/superadmin/login",
        data={"email": EMAIL, "password": PASSWORD, "csrf_token": token},
        follow_redirects=False,
    )
    assert login.status_code == 302


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_exact_money_and_percent_parsing(management):  # noqa: F811
    assert plans_svc.parse_ars_to_cents("15000.50") == 1500050
    assert plans_svc.parse_ars_to_cents("15000,555") == 1500056
    assert plans_svc.format_cents_ars(1500050) == "$ 15.000,50 ARS"
    assert plans_svc.parse_percent_to_bps("12.5") == 1250
    assert plans_svc.bps_to_percent_str(1250) == "12.5"

    with pytest.raises(plans_svc.CommercialError):
        plans_svc.parse_ars_to_cents("-10.00")
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.parse_ars_to_cents("0", allow_zero=False)
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.parse_percent_to_bps("101")
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.parse_percent_to_bps("0")


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_plan_creation_versioning_and_immutability(management):  # noqa: F811
    plan = plans_svc.create_plan(
        {
            "code": "plan-inicial",
            "name": "Inicial",
            "description": "Plan base",
            "status": "active",
            "available_for_new": "1",
            "display_order": "1",
            "billing_period": "monthly",
            "price_ars": "25000.00",
            "setup_fee_ars": "5000.00",
            "trial_days": "14",
            "service_mode": "self_service",
            "feature_max_resources": "3",
            "feature_max_admins": "2",
            "feature_google_calendar": "1",
            "feature_whatsapp": "",
        },
        ACTOR,
    )
    assert plan["current_version"]["version_number"] == 1
    assert plan["current_version"]["price_cents"] == 2500000
    assert plan["current_version"]["features"]["google_calendar"] is True
    assert plan["current_version"]["features"]["whatsapp"] is False

    # Metadata-only update does not bump version
    meta_upd = plans_svc.update_plan_and_version(
        plan["id"],
        {
            "name": "Inicial Plus",
            "description": "Desc actualizada",
            "available_for_new": "1",
            "display_order": "2",
            "billing_period": "monthly",
            "price_ars": "25000.00",
            "setup_fee_ars": "5000.00",
            "trial_days": "14",
            "service_mode": "self_service",
            "feature_max_resources": "3",
            "feature_max_admins": "2",
            "feature_google_calendar": "1",
        },
        ACTOR,
    )
    assert meta_upd["version_created"] is False
    assert len(meta_upd["versions"]) == 1

    # Price change without reason fails
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.update_plan_and_version(
            plan["id"],
            {
                "name": "Inicial Plus",
                "billing_period": "monthly",
                "price_ars": "30000.00",
                "setup_fee_ars": "5000.00",
                "trial_days": "14",
                "service_mode": "self_service",
                "feature_max_resources": "3",
                "feature_max_admins": "2",
            },
            ACTOR,
        )

    # Price change with reason creates v2 and keeps v1 immutable
    v2 = plans_svc.update_plan_and_version(
        plan["id"],
        {
            "name": "Inicial Plus",
            "billing_period": "monthly",
            "price_ars": "30000.00",
            "setup_fee_ars": "5000.00",
            "trial_days": "21",
            "service_mode": "assisted",
            "feature_max_resources": "5",
            "feature_max_admins": "2",
            "change_reason": "Ajuste trimestral",
        },
        ACTOR,
    )
    assert v2["version_created"] is True
    assert v2["current_version"]["version_number"] == 2
    assert v2["current_version"]["price_cents"] == 3000000
    assert len(v2["versions"]) == 2
    v1_hist = next(v for v in v2["versions"] if v["version_number"] == 1)
    assert v1_hist["price_cents"] == 2500000
    assert v1_hist["effective_until"] is not None

    # Archive and ensure archived plan cannot be edited
    archived = plans_svc.set_plan_status(plan["id"], "archived", ACTOR, reason="Fin de ciclo")
    assert archived["status"] == "archived"
    assert archived["available_for_new"] is False
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.update_plan_and_version(
            plan["id"],
            {
                "name": "X",
                "price_ars": "100",
                "billing_period": "monthly",
                "service_mode": "self_service",
            },
            ACTOR,
        )


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_promotions_conditions_priority_and_tenant_isolation(management):  # noqa: F811
    plan = plans_svc.create_plan(
        {
            "code": "pro",
            "name": "Pro",
            "status": "active",
            "billing_period": "monthly",
            "price_ars": "40000.00",
            "setup_fee_ars": "10000.00",
            "trial_days": "14",
            "service_mode": "hybrid",
        },
        ACTOR,
    )
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    starts = (now - dt.timedelta(days=1)).isoformat()
    ends = (now + dt.timedelta(days=10)).isoformat()

    promo_pct = plans_svc.create_promotion(
        {
            "code": "promo-20",
            "name": "20% OFF",
            "plan_id": str(plan["id"]),
            "discount_type": "percentage",
            "discount_percent": "20",
            "stackable": "1",
            "priority": "10",
            "starts_at": starts,
            "ends_at": ends,
        },
        ACTOR,
    )
    # Fixed amount promo cannot be stackable
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.create_promotion(
            {
                "code": "bad-stack",
                "name": "Bad",
                "discount_type": "fixed_amount",
                "discount_ars": "5000",
                "stackable": "1",
                "starts_at": starts,
            },
            ACTOR,
        )

    # Create two businesses for multi-tenant isolation check
    biz_a = platform_service.provision_business("Comercio A", "comercio-a", "a@example.test")
    biz_b = platform_service.provision_business("Comercio B", "comercio-b", "b@example.test")

    cond_special = plans_svc.create_business_condition(
        {
            "business_id": str(biz_a["business_id"]),
            "plan_id": str(plan["id"]),
            "condition_type": "special_price",
            "special_price_ars": "28000.00",
            "waive_setup_fee": "1",
            "starts_at": starts,
            "ends_at": ends,
        },
        ACTOR,
    )
    cond_fixed = plans_svc.create_business_condition(
        {
            "business_id": str(biz_b["business_id"]),
            "plan_id": str(plan["id"]),
            "condition_type": "fixed_discount",
            "discount_ars": "10000.00",
            "starts_at": starts,
            "ends_at": ends,
        },
        ACTOR,
    )

    # Tenant isolation
    list_a = plans_svc.list_business_conditions(business_id=biz_a["business_id"])
    assert [c["id"] for c in list_a] == [cond_special["id"]]

    # Rule: special_price overrides promo and never stacks
    offer_a = plans_svc.calculate_effective_offer(
        plan["current_version"], promotion=promo_pct, business_condition=cond_special, at_time=now
    )
    assert offer_a["final_price_cents"] == 2800000
    assert offer_a["final_setup_fee_cents"] == 0
    assert len(offer_a["applied_rules"]) == 1

    # Rule: stackable percentage promo stacks after fixed_discount condition
    offer_b = plans_svc.calculate_effective_offer(
        plan["current_version"], promotion=promo_pct, business_condition=cond_fixed, at_time=now
    )
    # 40000 - 10000 = 30000; 20% off 30000 = 24000
    assert offer_b["final_price_cents"] == 2400000
    assert len(offer_b["applied_rules"]) == 2

    # Expired promo is ignored
    expired_offer = plans_svc.calculate_effective_offer(
        plan["current_version"], promotion=promo_pct, at_time=now + dt.timedelta(days=30)
    )
    assert expired_offer["final_price_cents"] == 4000000


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_concurrent_version_updates_and_rollback(management):  # noqa: F811
    plan = plans_svc.create_plan(
        {
            "code": "conc-plan",
            "name": "Conc",
            "status": "active",
            "billing_period": "monthly",
            "price_ars": "10000.00",
            "service_mode": "self_service",
        },
        ACTOR,
    )

    def _bump(idx: int) -> int:
        res = plans_svc.update_plan_and_version(
            plan["id"],
            {
                "name": "Conc",
                "billing_period": "monthly",
                "price_ars": f"{10000 + idx * 100}.00",
                "service_mode": "self_service",
                "change_reason": f"Update {idx}",
            },
            ACTOR,
        )
        return res["current_version"]["version_number"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        versions = list(pool.map(_bump, range(1, 5)))
    assert sorted(versions) == [2, 3, 4, 5]

    # Rollback on invalid update preserves v5
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.update_plan_and_version(
            plan["id"],
            {
                "name": "Conc",
                "billing_period": "invalid_period",
                "price_ars": "99999.00",
                "service_mode": "self_service",
                "change_reason": "Should rollback",
            },
            ACTOR,
        )
    detail = plans_svc.get_plan_detail(plan["id"])
    assert detail is not None
    assert detail["current_version"]["version_number"] == 5


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_superadmin_routes_permissions_csrf_and_audit(management):  # noqa: F811
    client = application.app.test_client()

    # Unauthenticated is redirected to /superadmin/login
    assert client.get("/superadmin/planes").status_code == 302

    # Business session is denied
    with client.session_transaction() as sess:
        sess["user_id"] = 999
        sess["business_id"] = 1
    assert client.get("/superadmin/planes").status_code == 302

    with client.session_transaction() as sess:
        sess.clear()

    _login_superadmin(client)

    page = client.get("/superadmin/planes")
    assert page.status_code == 200
    csrf = _csrf_from(page.get_data(as_text=True))

    # Missing CSRF fails
    bad_csrf = client.post(
        "/superadmin/planes/crear", data={"code": "x", "name": "X", "price_ars": "100"}
    )
    assert bad_csrf.status_code == 400

    # Create via route
    created = client.post(
        "/superadmin/planes/crear",
        data={
            "csrf_token": csrf,
            "code": "ruta-plan",
            "name": "Plan Ruta",
            "price_ars": "15000.00",
            "setup_fee_ars": "2500.00",
            "billing_period": "monthly",
            "service_mode": "self_service",
            "trial_days": "7",
            "status": "active",
            "available_for_new": "1",
        },
        follow_redirects=True,
    )
    assert created.status_code == 200
    assert "Plan Ruta" in created.get_data(as_text=True)

    plan_id = plans_svc.list_plans({"q": "ruta-plan"})[0]["id"]
    # Archive requires confirm_archive=1
    no_confirm = client.post(
        f"/superadmin/planes/{plan_id}/estado",
        data={"csrf_token": csrf, "status": "archived"},
        follow_redirects=True,
    )
    assert "Confirmá el archivado" in no_confirm.get_data(as_text=True)

    # Audit log recorded
    logs = db.list_audit_log(20)
    assert any(entry["action"] == "commercial_plan_created" for entry in logs)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_routes_full_flow_filters_promotions_conditions_and_errors(management):  # noqa: F811
    client = application.app.test_client()
    _login_superadmin(client)

    # Create plan with invalid code -> redirects with error
    page = client.get("/superadmin/planes")
    csrf = _csrf_from(page.get_data(as_text=True))
    bad_plan = client.post(
        "/superadmin/planes/crear",
        data={"csrf_token": csrf, "code": "INVALID CODE", "name": "Bad", "price_ars": "100"},
        follow_redirects=True,
    )
    assert "minúsculas" in bad_plan.get_data(as_text=True)

    # Create valid plan
    client.post(
        "/superadmin/planes/crear",
        data={
            "csrf_token": csrf,
            "code": "full-flow",
            "name": "Full Flow",
            "price_ars": "20000.00",
            "setup_fee_ars": "3000.00",
            "billing_period": "annual",
            "service_mode": "assisted",
            "trial_days": "30",
            "status": "draft",
            "available_for_new": "1",
        },
        follow_redirects=True,
    )
    plan_id = plans_svc.list_plans({"q": "full-flow"})[0]["id"]

    # Filters on plans_index
    filtered = client.get(
        "/superadmin/planes?q=full&status=draft&billing_period=annual&service_mode=assisted"
    )
    assert filtered.status_code == 200
    assert "Full Flow" in filtered.get_data(as_text=True)
    assert client.get("/superadmin/planes?available_only=1").status_code == 200

    # Detail 404
    assert client.get("/superadmin/planes/999999").status_code == 404

    # Update plan via route (both validation error and success)
    upd_err = client.post(
        f"/superadmin/planes/{plan_id}/guardar",
        data={
            "csrf_token": csrf,
            "name": "Full Flow",
            "price_ars": "22000.00",
            "billing_period": "annual",
            "service_mode": "assisted",
        },
        follow_redirects=True,
    )
    assert "motivo" in upd_err.get_data(as_text=True).lower()

    upd_ok = client.post(
        f"/superadmin/planes/{plan_id}/guardar",
        data={
            "csrf_token": csrf,
            "name": "Full Flow v2",
            "price_ars": "22000.00",
            "setup_fee_ars": "3000.00",
            "billing_period": "annual",
            "service_mode": "assisted",
            "trial_days": "30",
            "available_for_new": "1",
            "change_reason": "Ajuste anual",
        },
        follow_redirects=True,
    )
    assert "nueva versión v2" in upd_ok.get_data(as_text=True)

    # Activate and archive via route
    act = client.post(
        f"/superadmin/planes/{plan_id}/estado",
        data={"csrf_token": csrf, "status": "active"},
        follow_redirects=True,
    )
    assert "Activo" in act.get_data(as_text=True)

    # Promotions routes
    promos_page = client.get("/superadmin/planes/promociones")
    assert promos_page.status_code == 200
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    starts = (now - dt.timedelta(hours=2)).isoformat()
    ends = (now + dt.timedelta(days=5)).isoformat()
    client.post(
        "/superadmin/planes/promociones/crear",
        data={
            "csrf_token": csrf,
            "code": "promo-ruta",
            "name": "Promo Ruta",
            "plan_id": str(plan_id),
            "discount_type": "fixed_amount",
            "discount_ars": "2000.00",
            "starts_at": starts,
            "ends_at": ends,
        },
        follow_redirects=True,
    )
    promo_id = plans_svc.list_promotions()[0]["id"]
    client.post(
        f"/superadmin/planes/promociones/{promo_id}/estado",
        data={"csrf_token": csrf, "status": "inactive"},
        follow_redirects=True,
    )
    client.post(
        f"/superadmin/planes/promociones/{promo_id}/estado",
        data={"csrf_token": csrf, "status": "active"},
        follow_redirects=True,
    )

    # Business conditions + simulator routes
    biz = platform_service.provision_business("Ruta Biz", "ruta-biz", "rutabiz@example.test")
    client.post(
        "/superadmin/planes/condiciones/crear",
        data={
            "csrf_token": csrf,
            "business_id": str(biz["business_id"]),
            "plan_id": str(plan_id),
            "condition_type": "percentage_discount",
            "discount_percent": "15",
            "starts_at": starts,
            "ends_at": ends,
        },
        follow_redirects=True,
    )
    cond_id = plans_svc.list_business_conditions(business_id=biz["business_id"])[0]["id"]
    sim_page = client.get(
        f"/superadmin/planes/condiciones?business_id={biz['business_id']}"
        f"&sim_plan_id={plan_id}&sim_promo_id={promo_id}&sim_cond_id={cond_id}"
    )
    assert sim_page.status_code == 200
    assert "Resultado:" in sim_page.get_data(as_text=True)

    client.post(
        f"/superadmin/planes/condiciones/{cond_id}/estado",
        data={"csrf_token": csrf, "status": "archived"},
        follow_redirects=True,
    )

    # Archive plan with confirmation
    arch = client.post(
        f"/superadmin/planes/{plan_id}/estado",
        data={"csrf_token": csrf, "status": "archived", "confirm_archive": "1"},
        follow_redirects=True,
    )
    assert "Archivado" in arch.get_data(as_text=True)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_validation_edge_cases(management):  # noqa: F811
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    starts = now.isoformat()
    earlier = (now - dt.timedelta(days=1)).isoformat()

    # Invalid date format and inverted date window
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.create_promotion(
            {
                "code": "bad-date",
                "name": "Bad",
                "discount_type": "setup_fee_waiver",
                "starts_at": "not-a-date",
            },
            ACTOR,
        )
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.create_promotion(
            {
                "code": "bad-window",
                "name": "Bad",
                "discount_type": "custom_trial",
                "bonus_trial_days": "30",
                "starts_at": starts,
                "ends_at": earlier,
            },
            ACTOR,
        )

    # Duplicate plan code
    plans_svc.create_plan({"code": "dup-code", "name": "Dup", "price_ars": "1000"}, ACTOR)
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.create_plan({"code": "dup-code", "name": "Dup 2", "price_ars": "1000"}, ACTOR)

    # Not found errors
    with pytest.raises(plans_svc.CommercialNotFoundError):
        plans_svc.set_plan_status(999999, "active", ACTOR)
    with pytest.raises(plans_svc.CommercialNotFoundError):
        plans_svc.set_promotion_status(999999, "archived", ACTOR)
    with pytest.raises(plans_svc.CommercialNotFoundError):
        plans_svc.set_business_condition_status(999999, "archived", ACTOR)
    assert plans_svc.get_plan_version(999999) is None


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_additional_coverage_branches(management):  # noqa: F811
    assert plans_svc.cents_to_decimal_input(None) == ""
    assert plans_svc.bps_to_percent_str(None) == ""

    with pytest.raises(plans_svc.CommercialError):
        plans_svc.validate_features({"feature_max_resources": "abc"})
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.validate_features({"feature_max_resources": "9999"})
    with pytest.raises(plans_svc.CommercialError):
        plans_svc.validate_features({"feature_support_level": "invalid"})

    plan = plans_svc.create_plan(
        {
            "code": "cov-plan",
            "name": "Cov Plan",
            "status": "active",
            "billing_period": "semiannual",
            "price_ars": "50000.00",
            "setup_fee_ars": "8000.00",
            "trial_days": "10",
            "service_mode": "self_service",
        },
        ACTOR,
    )
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    starts = (now - dt.timedelta(days=1)).isoformat()
    promo_trial = plans_svc.create_promotion(
        {
            "code": "cov-trial",
            "name": "Trial 45",
            "discount_type": "custom_trial",
            "bonus_trial_days": "45",
            "waive_setup_fee": "1",
            "starts_at": starts,
        },
        ACTOR,
    )
    offer = plans_svc.calculate_effective_offer(
        plan["current_version"], promotion=promo_trial, at_time=now
    )
    assert offer["effective_trial_days"] == 45
    assert offer["final_setup_fee_cents"] == 0

    biz = platform_service.provision_business("Cov Biz", "cov-biz", "covbiz@example.test")
    cond_pct = plans_svc.create_business_condition(
        {
            "business_id": str(biz["business_id"]),
            "condition_type": "percentage_discount",
            "discount_percent": "10",
            "starts_at": starts,
        },
        ACTOR,
    )
    offer_pct = plans_svc.calculate_effective_offer(
        plan["current_version"], business_condition=cond_pct, at_time=now
    )
    assert offer_pct["final_price_cents"] == 4500000

    cond_trial = plans_svc.create_business_condition(
        {
            "business_id": str(biz["business_id"]),
            "condition_type": "custom_trial",
            "custom_trial_days": "60",
            "waive_setup_fee": "1",
            "starts_at": starts,
        },
        ACTOR,
    )
    offer_trial = plans_svc.calculate_effective_offer(
        plan["current_version"], business_condition=cond_trial, at_time=now
    )
    assert offer_trial["effective_trial_days"] == 60
    assert offer_trial["final_setup_fee_cents"] == 0

    client = application.app.test_client()
    _login_superadmin(client)
    page = client.get("/superadmin/planes")
    csrf = _csrf_from(page.get_data(as_text=True))

    assert (
        client.post(
            "/superadmin/planes/999999/guardar",
            data={"csrf_token": csrf, "name": "X", "price_ars": "100"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/superadmin/planes/999999/estado", data={"csrf_token": csrf, "status": "active"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/superadmin/planes/promociones/999999/estado",
            data={"csrf_token": csrf, "status": "archived"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/superadmin/planes/condiciones/999999/estado",
            data={"csrf_token": csrf, "status": "archived"},
        ).status_code
        == 404
    )
