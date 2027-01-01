"""Multi-message scheduling uses server state, never model-visible chat history."""

import json
import re
import time
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

import app as application
from services import ai, conversations
from services.legal_acceptance import TERMS_VERSION
from tests._ai_router_mocks import SimulatedAIProviders, provider_record
from tests.test_google_calendar_hybrid import (  # noqa: F401 - shared backend fixtures
    DAY,
    _event,
    _response,
    db_connect,
    hybrid,
    settings,
    tenant,
)

pytestmark = pytest.mark.no_pg


@pytest.fixture
def chat_env(tenant, monkeypatch):  # noqa: F811 - imported pytest fixture
    import routes.customer_identity as customer_identity
    from database import database
    from services import (
        ai_adaptive,
        ai_adaptive_store,
        conversation_flow_store,
        domicilio,
        visual_identity,
    )
    from services.identity import chat

    connect, business, resource, *_ = tenant
    monkeypatch.setattr(conversations, "get_connection", connect)
    monkeypatch.setattr(chat, "get_connection", connect)
    monkeypatch.setattr(customer_identity, "get_connection", connect)
    # Public landing configuration now loads the published presentation through
    # visual_identity; keep that read on this test's isolated tenant database.
    monkeypatch.setattr(visual_identity, "get_connection", connect)
    monkeypatch.setattr(conversation_flow_store, "get_connection", connect)
    monkeypatch.setattr(domicilio, "get_connection", connect)
    # Keep the adaptive router on the same per-test database/backend as the flow.
    # Imported connection/backend seams must not fall back to the module SQLite DB.
    monkeypatch.setattr(ai_adaptive, "get_connection", connect)
    monkeypatch.setattr(ai_adaptive_store, "get_connection", connect)
    monkeypatch.setattr(ai_adaptive_store, "get_backend", database.get_backend)

    def resolve(slug=None):
        with closing(connect()) as db:
            row = db.execute(
                "SELECT id, name, slug FROM businesses WHERE slug = ?", (slug or "hybrid",)
            ).fetchone()
            return dict(row) if row else None

    monkeypatch.setattr(application, "resolve_business", resolve)
    application.rate_limit_state.clear()
    model = MagicMock(return_value=("IA sin memoria", None, None))
    monkeypatch.setattr(application, "ask_ai", model)
    assert settings.configure_calendar_mode(business, "hybrid", resource)
    monkeypatch.setattr(
        hybrid, "_request", lambda *args, **kwargs: _response(_event("10:00", "11:00"))
    )
    assert hybrid.process_hybrid_calendar()
    return tenant, model


def say(client, message, slug="hybrid", **extra):
    response = client.post(f"/b/{slug}/chat", json={"message": message, **extra})
    assert response.status_code == 200, response.text
    return response.get_json()


def visitor_token(client, business):
    with client.session_transaction() as cookie:
        return cookie["anonymous_chat_tokens"][str(business)]


def test_booking_remembers_service_resource_and_pending_step(chat_env):
    (connect, business, resource, *_), model = chat_env
    client = application.app.test_client()
    assert "servicio" in say(client, "Quiero reservar")["response"].lower()
    token = visitor_token(client, business)
    assert "recurso" in say(client, "Consulta")["response"].lower()
    assert "fecha" in say(client, "A")["response"].lower()
    slots = say(client, DAY)["response"]
    assert "09:00" in slots
    assert "10:00" not in slots
    selected = say(client, "09:00")
    query = parse_qs(urlsplit(selected["booking_action"]["url"]).query)
    assert query["servicio"] == ["Consulta"]
    assert query["resource_id"] == [str(resource)]
    assert query["fecha"] == [DAY]
    assert query["hora"] == ["09:00"]
    assert visitor_token(client, business) == token
    assert say(client, "confirmar")["booking_action"] == selected["booking_action"]
    with closing(connect()) as db:
        state = db.execute(
            "SELECT * FROM conversation_flow_state WHERE business_id = ?", (business,)
        ).fetchone()
        assert state["intent"] == "book"
        assert state["resource_id"] == resource
        assert state["pending"] == "handoff"
        assert (
            db.execute(
                "SELECT COUNT(*) FROM appointments WHERE business_id = ?", (business,)
            ).fetchone()[0]
            == 0
        )
    model.assert_not_called()


def test_availability_followup_changes_date_and_intent_locally(chat_env):
    (connect, business, *_), model = chat_env
    client = application.app.test_client()
    say(client, "Quiero consultar disponibilidad")
    say(client, "Consulta")
    say(client, "A")
    available = say(client, DAY)
    assert "09:00" in available["response"]
    assert parse_qs(urlsplit(available["booking_action"]["url"]).query)["fecha"] == [DAY]
    response = say(
        client,
        "el primero",
        conversation=[{"role": "assistant", "content": "10:00 CALENDAR_SENTINEL"}],
        flow_state={"pending": "confirmed", "resource_id": 999},
    )
    assert response["booking_action"]["kind"] == "book"
    with closing(connect()) as db:
        state = db.execute(
            "SELECT * FROM conversation_flow_state WHERE business_id = ?", (business,)
        ).fetchone()
        assert state["local_time"] is None
    selected = say(client, "09:00")
    assert selected["booking_action"]["kind"] == "book"
    model.assert_not_called()


@pytest.mark.parametrize("intent", ["reprogramar", "cancelar"])
def test_management_flow_keeps_session_and_requires_native_authorization(chat_env, intent):
    (connect, business, *_), model = chat_env
    client = application.app.test_client()
    assert "gestión" in say(client, f"Quiero {intent} mi turno")["response"]
    token = visitor_token(client, business)
    result = say(client, "No tengo el código")
    assert result["booking_action"]["kind"] == "manage"
    assert visitor_token(client, business) == token
    with closing(connect()) as db:
        assert db.execute(
            "SELECT intent FROM conversation_flow_state WHERE business_id = ?", (business,)
        ).fetchone()[0] in {"reschedule", "cancel"}
    model.assert_not_called()


def test_native_handoff_initializes_selected_fields(chat_env):
    (_, _, resource, *_), model = chat_env
    client = application.app.test_client()
    for message in ("Quiero reservar", "Consulta", "A", DAY):
        say(client, message)
    selected = say(client, "09:00")
    response = client.get(selected["booking_action"]["url"])
    assert response.status_code == 200
    assert 'id="formServicio" value="Consulta"' in response.text
    assert f'id="formFecha" value="{DAY}"' in response.text
    assert 'id="formHora" value="09:00"' in response.text
    assert f'id="formResourceId" value="{resource}"' in response.text
    model.assert_not_called()


def test_phone_does_not_select_another_visitors_server_memory(chat_env, monkeypatch):
    (_, business, *_), _ = chat_env
    own = conversations.get_or_create_public_conversation_session_scoped(business)
    shared_phone = MagicMock(side_effect=AssertionError("Phone must not select visitor state"))
    monkeypatch.setattr(ai, "get_or_create_conversation_session_scoped", shared_phone)
    result = ai._persist_user_message(
        "Hola", business, "3834000001", None, None, own["public_token"]
    )
    assert result[:2] == (own["id"], own["public_token"])
    shared_phone.assert_not_called()


def test_pasted_management_link_is_local_even_without_prior_intent(chat_env):
    from services import appointments

    (_, business, resource, *_), model = chat_env
    booked = appointments.create_appointment(
        "Synthetic", "3834000001", "Consulta", DAY, "09:00", business, resource_id=resource
    )
    client = application.app.test_client()
    url = f"/b/hybrid/turno/{booked['management_token']}?id={booked['appointment_id']}"
    reply = say(client, url)
    assert reply["booking_action"]["url"] == url
    model.assert_not_called()


def test_expired_state_restarts_choices_but_not_visitor_session(chat_env):
    (connect, business, *_), model = chat_env
    client = application.app.test_client()
    say(client, "Quiero reservar")
    token = visitor_token(client, business)
    say(client, "Consulta")
    with closing(connect()) as db:
        db.execute(
            "UPDATE conversation_flow_state SET expires_at = 0 WHERE business_id = ?", (business,)
        )
        db.commit()
    assert "venció" in say(client, "A")["response"]
    assert visitor_token(client, business) == token
    with closing(connect()) as db:
        row = db.execute(
            "SELECT service_id, resource_id, local_time FROM conversation_flow_state WHERE business_id = ?",
            (business,),
        ).fetchone()
        assert [row[name] for name in ("service_id", "resource_id", "local_time")] == [
            None,
            None,
            None,
        ]
    model.assert_not_called()


def test_cas_and_foreign_session_state_are_isolated(chat_env):
    from services.conversation_flow_store import load_state, save_state

    (connect, business, *_), model = chat_env
    first, second = application.app.test_client(), application.app.test_client()
    say(first, "Quiero reservar")
    say(first, "Consulta")
    first_token = visitor_token(first, business)
    say(
        second,
        "Quiero reservar",
        customer_phone="3834000001",
        public_token=first_token,
        session_id=1,
        flow_state={"pending": "handoff"},
    )
    second_token = visitor_token(second, business)
    assert first_token != second_token
    state = load_state(business, second_token)
    assert state.service_id is None
    assert state.pending == "service"
    first_state = load_state(business, first_token)
    obsolete = load_state(business, first_token)
    first_state.pending = "resource"
    assert save_state(first_state)
    obsolete.pending = "handoff"
    assert not save_state(obsolete)
    with closing(connect()) as db:
        other = db.execute("SELECT id FROM businesses WHERE slug = 'outside'").fetchone()[0]
    assert load_state(other, first_token) is None
    say(
        first,
        "Quiero reservar",
        slug="outside",
        session_id=first_state.session_id,
        public_token=first_token,
    )
    assert visitor_token(first, other) != first_token
    assert load_state(other, visitor_token(first, other)).service_id is None
    model.assert_not_called()


@pytest.mark.parametrize("provider", ["gemini", "groq", "openrouter", "cerebras", "fallback"])
def test_multi_turn_state_never_enters_provider_retry_or_fallback(chat_env, monkeypatch, provider):
    from services import ai_adaptive_store

    (_, business, *_), _ = chat_env
    monkeypatch.setattr(application, "ask_ai", ai.ask_ai)
    monkeypatch.setattr(ai, "_business_prompt_context", lambda *args: {})
    monkeypatch.setattr(
        ai, "_build_instructions", lambda *args: "Respondé la consulta general del negocio."
    )
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    payloads = []

    def gemini_call(**kwargs):
        payloads.append(("gemini", kwargs))
        if provider == "fallback" or len(payloads) == 1:
            raise TimeoutError("synthetic retry")
        return SimpleNamespace(text="Información general", candidates=[], usage_metadata=None)

    sdk = MagicMock()
    sdk.models.generate_content.side_effect = gemini_call
    monkeypatch.setattr(ai, "get_gemini_client", lambda **kwargs: sdk)
    http_client = MagicMock()
    http_client.__enter__.return_value = http_client

    def post(url, *, json, headers):
        payloads.append((url, json))
        if (provider == "fallback" and "cerebras" not in url) or (
            provider != "fallback" and len(payloads) == 1
        ):
            return httpx.Response(503, json={"error": {"type": "server_error"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "Información general"}}]
            },
        )

    http_client.post.side_effect = post
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: http_client)
    names = ["gemini", "groq", "openrouter", "cerebras"] if provider == "fallback" else [provider]
    records = [provider_record(name, index, priority=index) for index, name in enumerate(names, 1)]
    client = application.app.test_client()
    with SimulatedAIProviders(*records):
        assert ai_adaptive_store.load_config()["enabled"] is True
        assert say(client, "Una recomendación personalizada")["response"] == "Información general"
        before = len(payloads)
        token = visitor_token(client, business)
        for message in (
            "Quiero reservar",
            "Consulta",
            "A",
            DAY,
            "09:00",
            "confirmar",
            "el primero",
        ):
            say(client, message)
        assert len(payloads) == before
        say(client, "salir")
        assert visitor_token(client, business) == token
        assert (
            say(
                client,
                "Otra recomendación personalizada",
                conversation=[{"role": "assistant", "content": "CALENDAR_HISTORY_SENTINEL 09:00"}],
            )["response"]
            == "Información general"
        )
    assert len(payloads) > before
    samples = ai_adaptive_store.samples()
    assert len(samples) == len(payloads)
    assert all(sample["business_id"] == business for sample in samples)
    assert any(sample["success"] == 1 for sample in samples)
    wire = json.dumps(payloads, default=str)
    for forbidden in (
        "CALENDAR_HISTORY_SENTINEL",
        DAY,
        "09:00",
        "local_date",
        "local_time",
        "conversation_flow_state",
    ):
        assert forbidden not in wire
    if provider == "fallback":
        assert len({name for name, _ in payloads}) == 4


def test_native_booking_revalidates_and_finishes_only_after_success(chat_env, monkeypatch):
    from application import requests as request_helpers
    from services import calendar_availability, notifications
    from services.conversation_flow_store import load_state

    (connect, business, resource, *_), model = chat_env
    monkeypatch.setattr(notifications, "send_confirmation_email", MagicMock())
    monkeypatch.setattr(notifications, "send_business_confirmation_email", MagicMock())
    client = application.app.test_client()
    for message in ("Quiero reservar", "Consulta", "A", DAY, "09:00"):
        result = say(client, message)
    token = visitor_token(client, business)
    page = client.get(result["booking_action"]["url"])
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    timestamp = re.search(
        r'name="form_rendered_at" id="formRenderedAt" value="([^"]+)"', page.text
    ).group(1)
    monkeypatch.setattr(request_helpers, "time", SimpleNamespace(time=lambda: int(timestamp) + 3))
    data = {
        "nombre": "Synthetic",
        "telefono": "3834000001",
        "email": "synthetic@example.test",
        "servicio": "Consulta",
        "fecha": DAY,
        "hora": "09:00",
        "resource_id": resource,
        "csrf_token": csrf,
        "form_rendered_at": timestamp,
        "terms_accepted": True,
        "terms_version": TERMS_VERSION,
        "idempotency_key": "conversation-native-synthetic",
    }
    # The trusted chat state does not bypass CSRF or final availability checks.
    assert (
        client.post(
            "/b/hybrid/reservar/confirmar", json={**data, "csrf_token": "forged"}
        ).status_code
        == 400
    )
    with closing(connect()) as db:
        db.execute(
            "UPDATE google_calendar_hybrid SET fresh_until = 0 WHERE business_id = ?", (business,)
        )
        db.commit()
    blocked = client.post("/b/hybrid/reservar/confirmar", json=data)
    assert not blocked.get_json()["success"]
    assert load_state(business, token).pending == "handoff"
    with closing(connect()) as db:
        db.execute(
            "UPDATE google_calendar_hybrid SET fresh_until = ? WHERE business_id = ?",
            (int(calendar_availability.time()) + 900, business),
        )
        db.commit()
    booked = client.post("/b/hybrid/reservar/confirmar", json=data)
    assert booked.status_code == 201, booked.text
    assert booked.get_json()["management_token"]
    state = load_state(business, token)
    assert state.intent == "idle"
    assert state.local_time is None
    assert visitor_token(client, business) == token
    model.assert_not_called()


@pytest.mark.parametrize("intent", ["cancel", "reschedule"])
@pytest.mark.parametrize("via_api", [False, True])
def test_management_native_confirmation_preserves_token_checks_and_closes_flow(
    chat_env, intent, via_api
):
    from services import appointments
    from services.conversation_flow_store import load_state

    (connect, business, resource, *_), model = chat_env
    booked = appointments.create_appointment(
        "Synthetic", "3834000001", "Consulta", DAY, "09:00", business, resource_id=resource
    )
    client = application.app.test_client()
    say(client, "Quiero cancelar" if intent == "cancel" else "Quiero reprogramar")
    token = visitor_token(client, business)
    invalid = say(client, f"/b/hybrid/turno/{'x' * 43}?id={booked['appointment_id']}")
    assert "url" not in invalid["booking_action"]
    url = f"/b/hybrid/turno/{booked['management_token']}?id={booked['appointment_id']}"
    reply = say(client, url)
    assert reply["booking_action"]["url"] == url
    assert load_state(business, token).intent == intent

    def manage(action, hora=None, management_token=None):
        if via_api:
            return client.post(
                "/b/hybrid/api/" + action,
                json={
                    "appointment_id": booked["appointment_id"],
                    "management_token": management_token or booked["management_token"],
                    "customer_name": "Synthetic",
                    "nombre": "Synthetic",
                    "telefono": "3834000001",
                    "nueva_fecha": DAY,
                    "nueva_hora": hora,
                },
            )
        target = (
            url
            if management_token is None
            else url.replace(booked["management_token"], management_token)
        )
        client.get(url)
        with client.session_transaction() as session:
            csrf = session["csrf_token"]
        return client.post(
            target, data={"action": action, "fecha": DAY, "hora": hora, "csrf_token": csrf}
        )

    assert manage("cancelar", management_token="x" * 43).status_code == (400 if via_api else 404)
    if intent == "reschedule":
        manage("reprogramar", "10:00")
        assert load_state(business, token).intent == "reschedule"
        manage("reprogramar", "12:00")
    else:
        manage("cancelar")
    assert load_state(business, token).intent == "idle"
    with closing(connect()) as db:
        appointment = db.execute(
            "SELECT status, appointment_time FROM appointments WHERE id = ?",
            (booked["appointment_id"],),
        ).fetchone()
        assert appointment["status"] == ("cancelled" if intent == "cancel" else "confirmed")
        raw_time = appointment["appointment_time"]
        appointment_time = (
            raw_time.strftime("%H:%M") if hasattr(raw_time, "strftime") else str(raw_time)[:5]
        )
        assert appointment_time == ("09:00" if intent == "cancel" else "12:00")
        messages = db.execute("SELECT content FROM conversation_messages").fetchall()
        assert all(booked["management_token"] not in row["content"] for row in messages)
    assert visitor_token(client, business) == token
    model.assert_not_called()


def test_lookup_uses_native_authorized_management_without_models(chat_env):
    (_, business, *_), model = chat_env
    client = application.app.test_client()
    first = say(client, "Quiero consultar mis turnos")
    assert first["booking_action"]["kind"] == "manage"
    token = visitor_token(client, business)
    assert say(client, "No recuerdo el código")["booking_action"]["kind"] == "manage"
    assert visitor_token(client, business) == token
    model.assert_not_called()


def test_deactivated_resource_requires_a_new_explicit_choice(chat_env):
    from services.conversation_flow_store import load_state

    (connect, business, resource, second, *_), model = chat_env
    client = application.app.test_client()
    for message in ("Quiero reservar", "Consulta", "A", DAY, "09:00"):
        say(client, message)
    token = visitor_token(client, business)
    with closing(connect()) as db:
        db.execute("UPDATE resources SET active = FALSE WHERE id = ?", (resource,))
        db.commit()
    reply = say(client, "confirmar")
    state = load_state(business, token)
    assert state.resource_id is None
    assert state.local_time is None
    assert state.pending == "resource"
    assert "recurso" in reply["response"]
    say(client, "confirmar")
    assert load_state(business, token).resource_id is None
    say(client, "B")
    assert load_state(business, token).resource_id == second
    model.assert_not_called()


def test_storage_failure_falls_back_without_losing_new_visitor_session(chat_env, monkeypatch):
    from services import conversation_flow as flow
    from services.conversation_flow_store import save_state

    (_, business, *_), model = chat_env
    client = application.app.test_client()

    def unavailable(state):
        raise RuntimeError("CALENDAR_FAILURE_SENTINEL")

    monkeypatch.setattr(flow, "save_state", unavailable)
    first = say(client, "Quiero reservar")
    assert "booking_action" in first
    token = visitor_token(client, business)
    monkeypatch.setattr(flow, "save_state", save_state)
    assert "servicio" in say(client, "Quiero reservar")["response"]
    assert visitor_token(client, business) == token
    monkeypatch.setattr(
        flow, "load_state", lambda *args: (_ for _ in ()).throw(RuntimeError("synthetic"))
    )
    assert "booking_action" in say(client, "09:00")
    assert visitor_token(client, business) == token
    model.assert_not_called()
