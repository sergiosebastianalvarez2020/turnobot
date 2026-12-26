"""Multi-message scheduling uses server state, never model-visible chat history."""

from contextlib import closing
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest

import app as application
from services import conversations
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
    from services import conversation_flow_store

    connect, business, resource, *_ = tenant
    monkeypatch.setattr(conversations, "get_connection", connect)
    monkeypatch.setattr(conversation_flow_store, "get_connection", connect)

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
    assert "09:00" in slots and "10:00" not in slots
    selected = say(client, "09:00")
    query = parse_qs(urlsplit(selected["booking_action"]["url"]).query)
    assert query["servicio"] == ["Consulta"]
    assert query["resource_id"] == [str(resource)]
    assert query["fecha"] == [DAY] and query["hora"] == ["09:00"]
    assert visitor_token(client, business) == token
    assert say(client, "confirmar")["booking_action"] == selected["booking_action"]
    with closing(connect()) as db:
        state = db.execute(
            "SELECT * FROM conversation_flow_state WHERE business_id = ?", (business,)
        ).fetchone()
        assert state["intent"] == "book" and state["resource_id"] == resource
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
    assert "09:00" in say(client, DAY)["response"]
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
