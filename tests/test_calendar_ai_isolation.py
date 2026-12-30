"""Synthetic Calendar data must terminate locally, never enter model payloads."""

import json
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from google.genai import types

from services import ai
from services.ai_router import router
from tests._ai_router_mocks import SimulatedAIProviders, provider_record

pytestmark = pytest.mark.no_pg


def tool_response(name="consultar_disponibilidad"):
    return SimpleNamespace(
        candidates=[
            SimpleNamespace(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(
                            name=name, args={"fecha": "2031-02-05", "servicio": "Consulta"}
                        )
                    ],
                )
            )
        ],
        usage_metadata=None,
        text="",
    )


@pytest.fixture
def isolated_ai(monkeypatch, sqlite_temp_db):
    monkeypatch.setattr(
        ai, "_persist_user_message", lambda *args: (None, "synthetic-session", False)
    )
    monkeypatch.setattr(ai, "_business_prompt_context", lambda *args: {})
    monkeypatch.setattr(ai, "_build_instructions", lambda *args: "Respondé consultas del negocio.")
    monkeypatch.setattr(
        ai, "get_available_times", lambda day, business, *args: [f"{business + 10}:23"]
    )
    router.clear_cache()
    yield
    router.clear_cache()


def test_availability_tool_result_is_local():
    result = {"success": True, "horarios_disponibles": ["11:23"], "fecha": "2031-02-05"}
    outcome = ai._tool_result_response("consultar_disponibilidad", {}, result, 1, None, None, set())
    assert "return" in outcome
    assert "11:23" in outcome["return"][0]


@pytest.mark.parametrize(
    "result",
    [
        {
            "success": True,
            "turnos": [
                {
                    "service": "Consulta",
                    "appointment_date": "2031-02-05",
                    "appointment_time": "11:23",
                }
            ],
        },
        {"success": False, "error": "Token requerido"},
    ],
)
def test_appointment_lookup_never_returns_a_model_part(result):
    outcome = ai._tool_result_response("buscar_turnos_cliente", {}, result, 1, None, None, set())
    assert "return" in outcome


@pytest.mark.parametrize("provider", ["gemini", "groq", "openrouter", "cerebras"])
@pytest.mark.parametrize("business", [1, 2])
def test_every_provider_receives_no_history_or_calendar_tool_result(
    isolated_ai, monkeypatch, provider, business
):
    payloads = []

    def gemini_call(**kwargs):
        payloads.append({"contents": kwargs["contents"], "config": kwargs["config"]})
        return (
            tool_response()
            if len(payloads) == 1
            else SimpleNamespace(text="Unsafe follow-up", candidates=[])
        )

    client = MagicMock()
    client.models.generate_content.side_effect = gemini_call
    monkeypatch.setattr(ai, "get_gemini_client", lambda **kwargs: client)

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, url, *, json, headers):
            payloads.append(json)
            message: dict[str, Any] = {"role": "assistant", "content": "Unsafe follow-up"}
            if len(payloads) == 1:
                message = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "synthetic",
                            "type": "function",
                            "function": {
                                "name": "consultar_disponibilidad",
                                "arguments": '{"fecha":"2031-02-05","servicio":"Consulta"}',
                            },
                        }
                    ],
                }
            return httpx.Response(200, json={"choices": [{"message": message}]})

    monkeypatch.setattr(httpx, "Client", Client)
    with SimulatedAIProviders(provider_record(provider, 1)):
        response, *_ = ai.ask_ai(
            "Quiero consultar disponibilidad",
            [
                {"role": "assistant", "content": "CALENDAR_OLD_SENTINEL 18:47"},
                {"role": "user", "content": "El horario derivado anterior era 18:47"},
            ],
            business_id=business,
        )
    assert f"{business + 10}:23" in response
    assert len(payloads) == 1
    serialized = json.dumps(payloads, default=str)
    assert "CALENDAR_OLD_SENTINEL" not in serialized
    assert "18:47" not in serialized
    assert f"{business + 10}:23" not in serialized


@pytest.mark.parametrize("structured", [False, True])
def test_router_rejects_calendar_tool_payload_before_any_fallback(monkeypatch, structured):
    data = {
        "role": "user",
        "parts": [
            {
                "function_response": {
                    "name": "consultar_disponibilidad",
                    "response": {"result": {"horarios_disponibles": ["11:23"]}},
                }
            }
        ],
    }
    contents = [types.Content.model_validate(data) if structured else data]
    build = MagicMock(return_value=[])
    monkeypatch.setattr(router, "_build_provider_list", build)
    response, attempts, error = router.generate(contents, None, business_id=1)
    assert response is None
    assert attempts == 0
    assert error is not None
    assert error.code == "LocalAgendaData"
    build.assert_not_called()


@pytest.mark.parametrize("provider", ["gemini", "groq", "openrouter", "cerebras"])
def test_other_ai_functions_still_return_text(isolated_ai, monkeypatch, provider):
    client = MagicMock()
    client.models.generate_content.return_value = SimpleNamespace(
        text="Servicios del negocio", candidates=[]
    )
    monkeypatch.setattr(ai, "get_gemini_client", lambda **kwargs: client)
    http_client = MagicMock()
    http_client.__enter__.return_value = http_client
    http_client.post.return_value = httpx.Response(
        200,
        json={"choices": [{"message": {"role": "assistant", "content": "Servicios del negocio"}}]},
    )
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: http_client)
    with SimulatedAIProviders(provider_record(provider, 1)):
        text, *_ = ai.ask_ai("Qué servicios ofrecen", business_id=1)
    assert text == "Servicios del negocio"


@pytest.mark.parametrize("provider", ["gemini", "groq", "openrouter", "cerebras"])
def test_provider_retries_do_not_reintroduce_history(isolated_ai, monkeypatch, provider):
    payloads = []
    monkeypatch.setattr(time, "sleep", lambda seconds: None)

    def gemini_call(**kwargs):
        payloads.append({"contents": kwargs["contents"], "config": kwargs["config"]})
        if len(payloads) == 1:
            raise TimeoutError("synthetic transient failure")
        return tool_response()

    client = MagicMock()
    client.models.generate_content.side_effect = gemini_call
    monkeypatch.setattr(ai, "get_gemini_client", lambda **kwargs: client)
    http_client = MagicMock()
    http_client.__enter__.return_value = http_client

    def post(url, *, json, headers):
        payloads.append(json)
        if len(payloads) == 1:
            return httpx.Response(503, json={"error": {"type": "server_error"}})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "retry",
                                    "type": "function",
                                    "function": {
                                        "name": "consultar_disponibilidad",
                                        "arguments": '{"fecha":"2031-02-05"}',
                                    },
                                }
                            ],
                        }
                    }
                ]
            },
        )

    http_client.post.side_effect = post
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: http_client)
    with SimulatedAIProviders(provider_record(provider, 1)):
        result, *_ = ai.ask_ai(
            "Disponibilidad",
            [{"role": "assistant", "content": "CALENDAR_RETRY_SENTINEL 18:47"}],
            business_id=1,
        )
    assert "11:23" in result
    assert len(payloads) == 2
    wire = json.dumps(payloads, default=str)
    assert "CALENDAR_RETRY_SENTINEL" not in wire
    assert "18:47" not in wire
    assert "11:23" not in wire


def test_fallback_chain_only_receives_current_query(isolated_ai, monkeypatch):
    from services.ai_providers.groq import CerebrasProvider, GroqProvider, OpenRouterProvider

    payloads = []
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    client = MagicMock()

    def gemini_call(**kwargs):
        payloads.append(("gemini", {"contents": kwargs["contents"], "config": kwargs["config"]}))
        raise TimeoutError("synthetic")

    client.models.generate_content.side_effect = gemini_call
    monkeypatch.setattr(ai, "get_gemini_client", lambda **kwargs: client)
    http_client = MagicMock()
    http_client.__enter__.return_value = http_client

    def post(url, *, json, headers):
        payloads.append((url, json))
        if url == CerebrasProvider()._chat_endpoint:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "id": "fallback",
                                        "type": "function",
                                        "function": {
                                            "name": "consultar_disponibilidad",
                                            "arguments": '{"fecha":"2031-02-05"}',
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(503, json={"error": {"type": "server_error"}})

    http_client.post.side_effect = post
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: http_client)
    records = [
        provider_record(name, index, priority=index)
        for index, name in enumerate(["gemini", "groq", "openrouter", "cerebras"], 1)
    ]
    with SimulatedAIProviders(*records):
        result, *_ = ai.ask_ai(
            "Disponibilidad",
            [{"role": "assistant", "content": "CALENDAR_FALLBACK_SENTINEL 18:47"}],
            business_id=1,
        )
    assert "11:23" in result
    endpoints = {name for name, payload in payloads}
    assert {
        "gemini",
        GroqProvider()._chat_endpoint,
        OpenRouterProvider()._chat_endpoint,
        CerebrasProvider()._chat_endpoint,
    } <= endpoints
    assert all(
        "CALENDAR_FALLBACK_SENTINEL" not in json.dumps(payload, default=str)
        and "11:23" not in json.dumps(payload, default=str)
        for _, payload in payloads
    )


@pytest.mark.parametrize("tool", ["reservar_turno", "reprogramar_turno", "cancelar_turno"])
@pytest.mark.parametrize("success", [True, False, None])
def test_mutation_results_are_terminal_local_for_all_outcomes(
    isolated_ai, monkeypatch, tool, success
):
    monkeypatch.setattr(
        ai, "format_reservation_confirmation", lambda **kwargs: "Confirmación local"
    )
    monkeypatch.setattr(ai, "format_reschedule_confirmation", lambda **kwargs: "Confirmación local")
    arguments = {
        "nombre": "Synthetic",
        "servicio": "Consulta",
        "fecha": "2031-02-05",
        "hora": "11:23",
    }
    result = {
        "success": success,
        "nueva_fecha": "2031-02-05",
        "nueva_hora": "11:23",
        "reason": "missing_management_token",
    }
    outcome = ai._tool_result_response(tool, arguments, result, 1, None, None, set())
    assert "return" in outcome
    assert "part" not in outcome


def test_tool_batch_terminates_before_provider_can_receive_partial_results(
    isolated_ai, monkeypatch
):
    calls = [
        types.FunctionCall(name="consultar_recursos", args={}),
        types.FunctionCall(name="consultar_disponibilidad", args={"fecha": "2031-02-05"}),
    ]
    monkeypatch.setattr(ai, "get_resources_scoped", lambda business_id: [])
    result, parts = ai._execute_function_calls(calls, 1, None, None, None, set())
    assert "11:23" in result[0]
    assert parts is None
