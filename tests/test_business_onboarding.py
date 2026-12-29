"""Assisted onboarding contracts across SQLite and disposable PostgreSQL."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

import app as application
import application.tenant as tenant
from database import database
from services import business_onboarding
from tests.test_superadmin_management import db_connect, management, platform_login  # noqa: F401

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize(
    "field,value",
    [
        ("name", "X"),
        ("slug", "bad/slug"),
        ("owner_email", "invalid"),
        ("contact_email", "invalid"),
        ("business_type", ""),
        ("responsible_name", ""),
        ("address", "x" * 241),
    ],
)
def test_commercial_validation_rejects_invalid_input(field, value):
    valid = {
        "name": "Comercio válido",
        "slug": "comercio-valido",
        "owner_email": "owner@example.test",
        "business_type": "Peluquería",
        "responsible_name": "Responsable",
    }
    valid[field] = value
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.validate_commercial(valid)


@pytest.mark.parametrize("slot,pause", [("invalid", "0"), ("0", "0"), ("30", "-1")])
def test_booking_minutes_reject_invalid_values(slot, pause):
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding._booking_minutes(slot, pause)


def test_invalid_operations_reject_before_mutating_business(management):  # noqa: F811
    business_id, _ = management
    actor = {"id": 1, "email": "platform-a151@example.test"}
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.load(999999)
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.save_preference(business_id, actor, mode="unknown")
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.save_preference(business_id, actor, step=8)
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.assign_owner(
            business_id, actor, "invalid", "Responsable", invite_on_publish=True
        )
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.save_service(
            business_id,
            actor,
            service_id=None,
            name="Corte",
            price="invalid",
            duration="30",
            description="",
            active=True,
        )
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.save_service(
            business_id,
            actor,
            service_id=None,
            name="Corte",
            price="100",
            duration="2",
            description="",
            active=True,
        )
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.save_service(
            business_id,
            actor,
            service_id=None,
            name="",
            price="",
            duration="",
            description="",
            active=False,
            remove=True,
        )
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.save_resource(
            business_id, actor, resource_id=None, name="", active=False, remove=True
        )


def test_duplicate_draft_with_new_key_is_rejected_without_second_business(management):  # noqa: F811
    suffix = uuid4().hex[:12]
    actor = {"id": 1, "email": "platform-a151@example.test"}
    data = {
        "name": "Comercio único",
        "slug": f"unico-{suffix}",
        "owner_email": f"unico-{suffix}@example.test",
        "business_type": "Peluquería",
        "responsible_name": "Responsable",
    }
    first = business_onboarding.create_draft(data, uuid4().hex, actor)
    with pytest.raises(business_onboarding.OnboardingError):
        business_onboarding.create_draft(data, uuid4().hex, actor)
    with closing(database.get_connection()) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM businesses WHERE slug=?", (data["slug"],)
        ).fetchone()[0]
    assert count == 1
    assert first["business_id"]


@pytest.mark.parametrize("unique", [True, False])
def test_draft_distinguishes_uniqueness_race_from_persistence_failure(
    management,  # noqa: F811
    monkeypatch,
    unique,
):
    suffix = uuid4().hex[:12]
    data = {
        "name": "Borrador de carrera",
        "slug": f"carrera-{suffix}",
        "owner_email": f"carrera-{suffix}@example.test",
        "business_type": "Peluquería",
        "responsible_name": "Responsable",
    }

    def fail_provision(*_args, **_kwargs):
        reason = "UNIQUE constraint failed: businesses.slug" if unique else "disk I/O error"
        raise sqlite3.IntegrityError(reason)

    monkeypatch.setattr(business_onboarding.platform, "provision_business", fail_provision)
    expected = business_onboarding.OnboardingError if unique else sqlite3.IntegrityError
    with pytest.raises(expected):
        business_onboarding.create_draft(
            data, uuid4().hex, {"id": 1, "email": "platform-a151@example.test"}
        )


def test_assisted_publication_rejects_missing_requirements(management):  # noqa: F811
    suffix = uuid4().hex[:12]
    actor = {"id": 1, "email": "platform-a151@example.test"}
    draft = business_onboarding.create_draft(
        {
            "name": "Borrador incompleto",
            "slug": f"incompleto-{suffix}",
            "owner_email": f"incompleto-{suffix}@example.test",
            "business_type": "Peluquería",
            "responsible_name": "Responsable",
        },
        uuid4().hex,
        actor,
    )
    business_id = draft["business_id"]
    with pytest.raises(business_onboarding.OnboardingError, match="horarios"):
        business_onboarding.publish(business_id, actor)
    closed_days = [{"day_of_week": day, "is_open": False} for day in range(7)]
    business_onboarding.save_hours(business_id, actor, closed_days)
    with pytest.raises(business_onboarding.OnboardingError, match="servicio"):
        business_onboarding.publish(business_id, actor)
    business_onboarding.save_service(
        business_id,
        actor,
        service_id=None,
        name="Corte",
        price="100",
        duration="30",
        description="",
        active=True,
    )
    with pytest.raises(business_onboarding.OnboardingError, match="día"):
        business_onboarding.publish(business_id, actor)
    with closing(database.get_connection()) as conn:
        row = conn.execute(
            "SELECT active,pending FROM businesses WHERE id=?", (business_id,)
        ).fetchone()
    assert not row["active"]
    assert row["pending"]


def test_assisted_draft_review_publish_and_isolation(management, monkeypatch):  # noqa: F811
    client = application.app.test_client()
    csrf = platform_login(client)
    sent = []
    monkeypatch.setattr(
        application, "send_approved_invitation_email", lambda *args: sent.append(args)
    )

    form = {
        "csrf_token": csrf,
        "name": "A152 Comercio",
        "slug": "a152-comercio",
        "business_type": "Peluquería",
        "description": "Atención de prueba",
        "locality": "Córdoba",
        "address": "Calle de prueba 123",
        "contact_email": "contacto-a152@example.test",
        "contact_phone": "+54 351 555 0101",
        "responsible_name": "Responsable de prueba",
        "owner_email": "owner-a152@example.test",
    }
    new = client.get("/superadmin/negocios/nuevo")
    assert new.status_code == 200
    with client.session_transaction() as cookie:
        form["creation_key"] = cookie["onboarding_creation_key"]
    invalid = client.post("/superadmin/negocios/nuevo", data={**form, "csrf_token": "bad"})
    assert invalid.status_code == 400
    created = client.post("/superadmin/negocios/nuevo", data=form)
    assert created.status_code == 302
    with closing(database.get_connection()) as conn:
        row = conn.execute(
            "SELECT id,active,pending FROM businesses WHERE slug='a152-comercio'"
        ).fetchone()
        bid = row["id"]
        assert not row["active"]
        assert row["pending"]
        assert (
            conn.execute("SELECT COUNT(*) FROM businesses WHERE slug='a152-comercio'").fetchone()[0]
            == 1
        )
    repeated = client.post("/superadmin/negocios/nuevo", data=form)
    assert repeated.status_code == 302
    assert repeated.location == created.location
    assert client.get("/b/a152-comercio").status_code == 404
    assert not sent

    state = business_onboarding.load(bid)
    assert state["contact_phone"] == form["contact_phone"]
    assert state["responsible_name"] == form["responsible_name"]
    assert state["mode"] == "assisted"
    assert not business_onboarding.checklist(state)["ready"]

    route = f"/superadmin/negocios/{bid}/configurar"
    saved_commercial = client.post(
        route + "/guardar", data={**form, "step": "1", "name": "A152 Comercio actualizado"}
    )
    assert saved_commercial.status_code == 302
    assert "error=" not in saved_commercial.location
    assert business_onboarding.load(bid)["name"] == "A152 Comercio actualizado"
    assert client.post(route + "/guardar", data={"step": "2", "mode": "self"}).status_code == 400
    foreign_origin = client.post(
        route + "/guardar",
        data={"csrf_token": csrf, "step": "2", "mode": "assisted"},
        headers={"Origin": "https://foreign.example"},
    )
    assert foreign_origin.status_code == 403
    assert (
        client.post(
            route + "/guardar", data={"csrf_token": csrf, "step": "2", "mode": "self"}
        ).status_code
        == 302
    )
    assert business_onboarding.load(bid)["mode"] == "self"
    assert client.get(route + "?step=4").status_code == 200

    active, _ = management
    with closing(database.get_connection()) as conn:
        foreign = conn.execute(
            "SELECT id FROM services WHERE business_id=? LIMIT 1", (active,)
        ).fetchone()["id"]
    response = client.post(
        route + "/servicio",
        data={
            "csrf_token": csrf,
            "service_id": foreign,
            "name": "Intruso",
            "price": 1,
            "duration": 30,
        },
    )
    assert response.status_code == 302
    assert "error=" in response.location
    with closing(database.get_connection()) as conn:
        assert (
            conn.execute("SELECT name FROM services WHERE id=?", (foreign,)).fetchone()[0]
            != "Intruso"
        )
    assert (
        client.post(
            route + "/servicio",
            data={
                "csrf_token": csrf,
                "name": "Corte",
                "price": "1000",
                "duration": "30",
                "active": "on",
            },
        ).status_code
        == 302
    )
    with closing(database.get_connection()) as conn:
        own_service = conn.execute(
            "SELECT id FROM services WHERE business_id=? AND name='Corte'", (bid,)
        ).fetchone()[0]
    assert (
        client.post(
            route + "/servicio",
            data={
                "csrf_token": csrf,
                "service_id": own_service,
                "name": "Corte completo",
                "price": "1200.50",
                "duration": "45",
                "description": "Con lavado",
                "active": "on",
            },
        ).status_code
        == 302
    )
    with closing(database.get_connection()) as conn:
        service = conn.execute(
            "SELECT name,price,duration,description FROM services WHERE id=?", (own_service,)
        ).fetchone()
        assert service["name"] == "Corte completo"
        assert float(service["price"]) == 1200.50
        assert service["duration"] == 45
        assert service["description"] == "Con lavado"
    assert (
        client.post(
            route + "/recurso",
            data={"csrf_token": csrf, "name": "Profesional de prueba", "active": "on"},
        ).status_code
        == 302
    )
    with closing(database.get_connection()) as conn:
        resource_id = conn.execute(
            "SELECT id FROM resources WHERE business_id=? AND name='Profesional de prueba'", (bid,)
        ).fetchone()[0]
    assert (
        client.post(
            route + "/recurso",
            data={
                "csrf_token": csrf,
                "resource_id": resource_id,
                "name": "Profesional actualizado",
                "active": "on",
            },
        ).status_code
        == 302
    )
    assert (
        client.post(
            route + "/recurso",
            data={"csrf_token": csrf, "resource_id": resource_id, "action": "remove"},
        ).status_code
        == 302
    )
    with closing(database.get_connection()) as conn:
        assert conn.execute("SELECT 1 FROM resources WHERE id=?", (resource_id,)).fetchone() is None
    assert (
        client.post(
            route + "/servicio",
            data={
                "csrf_token": csrf,
                "name": "Temporal",
                "price": "1",
                "duration": "15",
                "active": "on",
            },
        ).status_code
        == 302
    )
    with closing(database.get_connection()) as conn:
        temporary = conn.execute(
            "SELECT id FROM services WHERE business_id=? AND name='Temporal'", (bid,)
        ).fetchone()[0]
    assert (
        client.post(
            route + "/servicio",
            data={"csrf_token": csrf, "service_id": temporary, "action": "remove"},
        ).status_code
        == 302
    )
    with closing(database.get_connection()) as conn:
        assert conn.execute("SELECT 1 FROM services WHERE id=?", (temporary,)).fetchone() is None

    schedules = {"csrf_token": csrf, "step": "5"}
    for day in range(7):
        if day == 0:
            schedules.update({"open_0": "on", "morning_start_0": "09:00", "morning_end_0": "13:00"})
    assert client.post(route + "/guardar", data=schedules).status_code == 302
    state = business_onboarding.load(bid)
    assert business_onboarding.checklist(state)["ready"]
    assert sum(bool(d["is_open"]) for d in state["schedules"]) == 1
    assert (
        client.post(
            route + "/guardar",
            data={
                "csrf_token": csrf,
                "step": "6",
                "invitation": "later",
                "owner_email": form["owner_email"],
                "responsible_name": form["responsible_name"],
            },
        ).status_code
        == 302
    )
    assert client.post(route + "/publicar", data={"csrf_token": csrf}).status_code == 302
    assert (
        client.post(
            route + "/publicar", data={"csrf_token": csrf, "confirm": "publish"}
        ).status_code
        == 302
    )
    assert not sent
    with closing(database.get_connection()) as conn:
        published = conn.execute(
            "SELECT active,pending FROM businesses WHERE id=?", (bid,)
        ).fetchone()
        assert published["active"]
        assert not published["pending"]
        assert (
            conn.execute("SELECT COUNT(*) FROM invitations WHERE business_id=?", (bid,)).fetchone()[
                0
            ]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE business_id=? AND action='onboarding_published'",
                (bid,),
            ).fetchone()[0]
            == 1
        )
    assert tenant.resolve_business("a152-comercio")["id"] == bid
    review = client.get(route + "?step=7")
    assert review.status_code == 200
    assert b"wizard-qr" in review.data
    second = client.post(route + "/publicar", data={"csrf_token": csrf, "confirm": "publish"})
    assert "error=" in second.location


def test_onboarding_rejects_invalid_hours_and_preserves_state(management):  # noqa: F811
    client = application.app.test_client()
    csrf = platform_login(client)
    active, _ = management
    before = business_onboarding.load(active)
    route = f"/superadmin/negocios/{active}/configurar"
    data = {
        "csrf_token": csrf,
        "step": "5",
        "open_0": "on",
        "morning_start_0": "18:00",
        "morning_end_0": "09:00",
    }
    response = client.post(route + "/guardar", data=data)
    assert response.status_code == 302
    assert "error=" in response.location
    after = business_onboarding.load(active)
    assert before["schedules"] == after["schedules"]
    business_onboarding.save_preference(
        active, {"id": 1, "email": "platform-a151@example.test"}, mode="self"
    )
    with closing(database.get_connection()) as conn:
        unchanged = conn.execute(
            "SELECT active,pending FROM businesses WHERE id=?", (active,)
        ).fetchone()
        assert unchanged["active"]
        assert not unchanged["pending"]


def test_onboarding_write_rolls_back_when_audit_fails(management, monkeypatch):  # noqa: F811
    business_id, _ = management
    actor = {"id": 1, "email": "platform-a151@example.test"}

    def reject_audit(*_args):
        raise RuntimeError("synthetic audit failure")

    monkeypatch.setattr(business_onboarding, "_audit", reject_audit)
    with pytest.raises(RuntimeError, match="synthetic audit failure"):
        business_onboarding.save_preference(business_id, actor, mode="self")
    with closing(database.get_connection()) as conn:
        state = conn.execute(
            "SELECT mode FROM business_onboarding WHERE business_id=?", (business_id,)
        ).fetchone()
    assert state is None


def test_existing_business_can_assign_owner_without_changing_status(management, monkeypatch):  # noqa: F811
    client = application.app.test_client()
    csrf = platform_login(client)
    business_id, _ = management
    email = f"existing-{uuid4().hex[:12]}@example.test"
    delivered = []
    monkeypatch.setattr(
        application,
        "send_approved_invitation_email",
        lambda *args: delivered.append(args) or (True, None),
    )
    before = business_onboarding.load(business_id)
    response = client.post(
        f"/superadmin/negocios/{business_id}/configurar/guardar",
        data={
            "csrf_token": csrf,
            "step": "6",
            "owner_email": email,
            "responsible_name": "Responsable existente",
            "invitation": "send",
        },
    )
    assert response.status_code == 302
    assert "error=" not in response.location
    after = business_onboarding.load(business_id)
    assert after["active"] == before["active"]
    assert after["pending"] == before["pending"]
    assert after["owner_email"] == email
    assert len(delivered) == 1
    with closing(database.get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM invitations WHERE business_id=? AND email=?",
                (business_id, email),
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE business_id=? AND action='onboarding_owner_assigned'",
                (business_id,),
            ).fetchone()[0]
            == 1
        )


def test_self_managed_publish_keeps_bookings_closed_until_owner_configures(management):  # noqa: F811
    suffix = uuid4().hex[:12]
    with closing(database.get_connection()) as conn:
        actor_id = conn.execute(
            "SELECT id FROM platform_users WHERE email=?", ("platform-a151@example.test",)
        ).fetchone()[0]
    actor = {"id": actor_id, "email": "platform-a151@example.test"}
    draft = business_onboarding.create_draft(
        {
            "name": "A152 Autogestión",
            "slug": f"a152-self-{suffix}",
            "owner_email": f"self-{suffix}@example.test",
            "business_type": "Cancha",
            "responsible_name": "Responsable de prueba",
        },
        uuid4().hex,
        actor,
    )
    bid = draft["business_id"]
    with closing(database.get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM weekly_schedules WHERE business_id=? AND is_open", (bid,)
            ).fetchone()[0]
            == 0
        )
    business_onboarding.save_preference(bid, actor, mode="self")
    state = business_onboarding.load(bid)
    assert business_onboarding.checklist(state)["ready"]
    assert not business_onboarding.checklist(state)["operational"]
    result = business_onboarding.publish(bid, actor)
    assert result["invitation"]
    with closing(database.get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM services WHERE business_id=? AND active", (bid,)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM weekly_schedules WHERE business_id=? AND is_open", (bid,)
            ).fetchone()[0]
            == 0
        )


def test_concurrent_draft_requests_reuse_one_business(management):  # noqa: F811
    suffix = uuid4().hex[:12]
    key = uuid4().hex
    data = {
        "name": "Concurrent A152",
        "slug": f"a152-{suffix}",
        "owner_email": f"a152-{suffix}@example.test",
        "business_type": "Peluquería",
        "responsible_name": "Responsable de prueba",
    }
    with closing(database.get_connection()) as conn:
        actor_id = conn.execute(
            "SELECT id FROM platform_users WHERE email=?", ("platform-a151@example.test",)
        ).fetchone()[0]
    actor = {"id": actor_id, "email": "platform-a151@example.test"}
    barrier = Barrier(2)

    def create():
        barrier.wait()
        return business_onboarding.create_draft(data, key, actor)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(create)
        second = executor.submit(create)
        results = [first.result(), second.result()]
    assert results[0]["business_id"] == results[1]["business_id"]
    with closing(database.get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM businesses WHERE slug=?", (data["slug"],)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE business_id=? AND action='onboarding_draft_created'",
                (results[0]["business_id"],),
            ).fetchone()[0]
            == 1
        )


@pytest.mark.parametrize("delivery_ok", [True, False])
def test_invitation_is_created_atomically_and_sent_after_publication(
    management,  # noqa: F811
    monkeypatch,
    delivery_ok,
):
    client = application.app.test_client()
    csrf = platform_login(client)
    suffix = uuid4().hex[:12]
    email = f"owner-{suffix}@example.test"
    with closing(database.get_connection()) as conn:
        actor_id = conn.execute(
            "SELECT id FROM platform_users WHERE email=?", ("platform-a151@example.test",)
        ).fetchone()[0]
    actor = {"id": actor_id, "email": "platform-a151@example.test"}
    draft = business_onboarding.create_draft(
        {
            "name": "A152 Invitación",
            "slug": f"a152-{suffix}",
            "owner_email": email,
            "business_type": "Peluquería",
            "responsible_name": "Responsable de prueba",
        },
        uuid4().hex,
        actor,
    )
    bid = draft["business_id"]
    business_onboarding.save_service(
        bid,
        actor,
        service_id=None,
        name="Corte",
        price="1000",
        duration="30",
        description="Servicio de prueba",
        active=True,
    )
    business_onboarding.save_hours(
        bid,
        actor,
        [
            {
                "day_of_week": day,
                "is_open": day == 0,
                "morning_start": "09:00" if day == 0 else None,
                "morning_end": "13:00" if day == 0 else None,
            }
            for day in range(7)
        ],
    )
    delivery_calls = []

    def deliver(*args):
        with closing(database.get_connection()) as conn:
            row = conn.execute(
                "SELECT active,pending FROM businesses WHERE id=?", (bid,)
            ).fetchone()
            count = conn.execute(
                "SELECT COUNT(*) FROM invitations WHERE business_id=?", (bid,)
            ).fetchone()[0]
        assert row["active"]
        assert not row["pending"]
        assert count == 1
        delivery_calls.append(args)
        return delivery_ok, None if delivery_ok else "send_failed"

    monkeypatch.setattr(application, "send_approved_invitation_email", deliver)
    response = client.post(
        f"/superadmin/negocios/{bid}/configurar/publicar",
        data={"csrf_token": csrf, "confirm": "publish"},
    )
    assert response.status_code == 302
    assert ("error=" in response.location) is not delivery_ok
    assert len(delivery_calls) == 1
    from services.platform import hash_token

    token = urlsplit(delivery_calls[0][2]).path.rsplit("/", 1)[-1]
    with closing(database.get_connection()) as conn:
        invitation = conn.execute(
            "SELECT token_hash,email FROM invitations WHERE business_id=?", (bid,)
        ).fetchone()
        assert invitation["email"] == email
        assert invitation["token_hash"] == hash_token(token)
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE business_id=? AND action='onboarding_published'",
                (bid,),
            ).fetchone()[0]
            == 1
        )


def test_onboarding_requires_platform_session_and_known_business():
    client = application.app.test_client()
    assert client.get("/superadmin/negocios/nuevo").status_code == 302
    assert client.get("/superadmin/negocios/999999/configurar").status_code == 302
