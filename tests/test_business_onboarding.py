"""Assisted onboarding contracts across SQLite and disposable PostgreSQL."""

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
        assert not row["active"] and row["pending"]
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
    assert response.status_code == 302 and "error=" in response.location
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
        assert service["duration"] == 45 and service["description"] == "Con lavado"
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
        assert published["active"] and not published["pending"]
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
    assert response.status_code == 302 and "error=" in response.location
    after = business_onboarding.load(active)
    assert before["schedules"] == after["schedules"]
    business_onboarding.save_preference(
        active, {"id": 1, "email": "platform-a151@example.test"}, mode="self"
    )
    with closing(database.get_connection()) as conn:
        unchanged = conn.execute(
            "SELECT active,pending FROM businesses WHERE id=?", (active,)
        ).fetchone()
        assert unchanged["active"] and not unchanged["pending"]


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
    assert response.status_code == 302 and "error=" not in response.location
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
        assert row["active"] and not row["pending"] and count == 1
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
