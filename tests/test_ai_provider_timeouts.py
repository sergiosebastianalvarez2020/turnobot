"""Provider limits and the actual installed SDK transport, without external calls."""

from __future__ import annotations

import httpx
import pytest
from google import genai
from google.genai import types

from services import ai
from services import ai_adaptive_policy as policy
from services import ai_adaptive_store as store
from services.ai_router import AIProviderRouter
from services.ai_timeouts import attempt_timeout
from tests._ai_router_mocks import SimulatedAIProviders, gemini_provider_record

pytestmark = pytest.mark.no_pg


def sdk_response(request: httpx.Request) -> httpx.Response:
    """Reproduce the server constraint observed in A-15.14, without the API."""
    if float(request.headers["X-Server-Timeout"]) < 10:
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "message": "Minimum allowed deadline is 10s.",
                }
            },
        )
    return httpx.Response(
        200,
        json={
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": "OK"}]}, "finishReason": "STOP"}
            ],
            "modelVersion": "gemini-3.5-flash-lite",
        },
    )


@pytest.mark.parametrize(
    "milliseconds,header,seconds,status",
    [(7000, "7", 7.0, 400), (10000, "10", 10.0, 200), (12500, "13", 12.5, 200)],
)
def test_installed_sdk_converts_milliseconds_and_server_hint(milliseconds, header, seconds, status):
    captured = []

    def handle(request):
        captured.append(request)
        return sdk_response(request)

    client = genai.Client(
        api_key="synthetic-sdk-key",
        http_options=types.HttpOptions(
            timeout=milliseconds,
            client_args={"transport": httpx.MockTransport(handle)},
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    try:
        if status == 400:
            with pytest.raises(genai.errors.ClientError) as error:
                client.models.generate_content(
                    model="gemini-3.5-flash-lite", contents="Responde OK."
                )
            assert error.value.code == 400
        else:
            assert (
                client.models.generate_content(
                    model="gemini-3.5-flash-lite", contents="Responde OK."
                ).text
                == "OK"
            )
        assert len(captured) == 1
        assert captured[0].headers["X-Server-Timeout"] == header
        assert captured[0].extensions["timeout"]["read"] == seconds
    finally:
        client.close()


def test_router_uses_gemini_minimum_with_installed_sdk(sqlite_temp_db, monkeypatch):
    captured = []
    clients = []
    native_client = genai.Client

    def handle(request):
        captured.append(request)
        return sdk_response(request)

    def make_client(*, api_key, http_options):
        http_options.client_args = {"transport": httpx.MockTransport(handle)}
        client = native_client(api_key=api_key, http_options=http_options)
        clients.append(client)
        return client

    monkeypatch.setattr(ai.genai, "Client", make_client)
    monkeypatch.setattr(ai, "_clients", {})
    try:
        with SimulatedAIProviders(gemini_provider_record(model="gemini-3.5-flash-lite")):
            response, attempts, error = AIProviderRouter().generate(
                [
                    types.Content(
                        role="user", parts=[types.Part.from_text(text="Responde solamente OK.")]
                    )
                ],
                types.GenerateContentConfig(max_output_tokens=64),
                business_id=1,
            )
        assert response is not None
        assert response.text == "OK"
        assert attempts == 1
        assert error is None
        assert captured[0].headers["X-Server-Timeout"] == "10"
    finally:
        for client in clients:
            client.close()


@pytest.mark.parametrize(
    "provider,low", [("groq", 0.1), ("gemini", 10), ("openrouter", 0.1), ("cerebras", 0.1)]
)
@pytest.mark.parametrize(
    "boundary", ["below", "minimum", "maximum", "above", "nan", "infinity", "bool", "text"]
)
def test_provider_configuration_boundaries(provider, low, boundary):
    value = {
        "below": low - 0.001,
        "minimum": low,
        "maximum": 30,
        "above": 30.001,
        "nan": float("nan"),
        "infinity": float("inf"),
        "bool": True,
        "text": "10",
    }[boundary]
    document = {"provider_timeouts": {provider: value}}
    if boundary in {"minimum", "maximum"}:
        assert policy.validate_config(document)["provider_timeouts"][provider] == value
    else:
        with pytest.raises(ValueError):
            policy.validate_config(document)


@pytest.mark.parametrize(
    "remaining,expected", [(0, None), (9.999, None), (10, 10), (10.001, 10.001), (30, 12.5)]
)
def test_gemini_remaining_budget_never_inflates(remaining, expected):
    assert attempt_timeout("gemini", {"provider_timeouts": {"gemini": 12.5}}, remaining) == expected
    if remaining > 0:
        assert attempt_timeout("groq", {}, remaining) == min(7, remaining)


@pytest.mark.parametrize("legacy", [3, 7, 12.5])
def test_legacy_configuration_read_preserves_document_and_other_settings(sqlite_temp_db, legacy):
    import json

    document = {
        "individual_timeout": legacy,
        "mode": "manual",
        "hysteresis": 8,
        "alerts": ["CRITICO"],
    }
    original = json.dumps(document)
    with store.transaction() as db:
        db.execute("INSERT INTO ai_router_config(id,document) VALUES (1,?)", (original,))
    cfg = store.load_config()
    assert cfg["provider_timeouts"] == {
        "groq": legacy,
        "gemini": max(10, legacy),
        "openrouter": legacy,
        "cerebras": legacy,
    }
    assert cfg["mode"] == "manual"
    assert cfg["hysteresis"] == 8
    assert cfg["alerts"] == ["CRITICO"]
    with store.transaction() as db:
        assert (
            db.execute("SELECT document FROM ai_router_config WHERE id=1").fetchone()[0] == original
        )


@pytest.mark.parametrize("invalid", [0, 7, 9.999, 30.001, float("nan"), float("inf"), True, "10"])
def test_invalid_gemini_timeout_never_creates_client(monkeypatch, invalid):
    from unittest.mock import Mock

    client = Mock()
    monkeypatch.setattr(ai, "get_gemini_client", client)
    response, attempts, error = ai._call_gemini_with_retry(
        [], None, api_key="synthetic", timeout_s=invalid
    )
    assert response is None
    assert attempts == 0
    assert error.category == "configuration"
    assert error.fallback_next_provider
    assert not error.retry_same_provider
    client.assert_not_called()


@pytest.mark.parametrize("remaining", [0, 9.999, 10])
def test_adapter_minimum_budget_and_preparation_race(monkeypatch, remaining):
    from unittest.mock import Mock

    clock = [100.0]
    monkeypatch.setattr(ai, "monotonic", lambda: clock[0])
    client = Mock()

    def prepare(**kwargs):
        clock[0] += 0.001
        return client

    monkeypatch.setattr(ai, "get_gemini_client", prepare)
    response, attempts, error = ai._call_gemini_with_retry(
        [], None, api_key="synthetic", timeout_s=10, deadline_s=100 + remaining
    )
    assert response is None
    assert attempts == 0
    assert error.category == "budget"
    client.models.generate_content.assert_not_called()


@pytest.mark.parametrize("as_dictionary", [False, True])
def test_installed_sdk_request_cap_accounts_for_client_preparation(monkeypatch, as_dictionary):
    clock = [100.0]
    captured = []
    clients = []
    monkeypatch.setattr(ai, "monotonic", lambda: clock[0])
    monkeypatch.setattr(ai, "_clients", {})
    native_client = genai.Client

    def handle(request):
        captured.append(request)
        return sdk_response(request)

    def make_client(*, api_key, http_options):
        http_options.client_args = {"transport": httpx.MockTransport(handle)}
        client = native_client(api_key=api_key, http_options=http_options)
        clients.append(client)
        clock[0] += 0.25
        return client

    monkeypatch.setattr(ai.genai, "Client", make_client)
    config = types.GenerateContentConfig(
        max_output_tokens=64,
        http_options=types.HttpOptions(headers={"X-Diagnostic": "synthetic"}, timeout=24000),
    )
    supplied = config.model_dump(exclude_none=True) if as_dictionary else config
    try:
        result, attempts, error = ai._call_gemini_with_retry(
            "Responde OK.", supplied, api_key="synthetic-sdk", timeout_s=12.5, deadline_s=112
        )
        assert result.text == "OK"
        assert attempts == 1
        assert error is None
        assert captured[0].extensions["timeout"]["read"] == 11.75
        assert captured[0].headers["X-Server-Timeout"] == "12"
        assert captured[0].headers["X-Diagnostic"] == "synthetic"
        assert config.http_options.timeout == 24000
        assert config.max_output_tokens == 64
    finally:
        for client in clients:
            client.close()


def test_gemini_late_response_rejected_even_if_transport_returns_success(monkeypatch):
    from unittest.mock import Mock

    clock = [100.0]
    monkeypatch.setattr(ai, "monotonic", lambda: clock[0])
    client = Mock()

    def late(**kwargs):
        clock[0] = 110.001
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(content=types.Content(parts=[types.Part.from_text(text="OK")]))
            ]
        )

    client.models.generate_content.side_effect = late
    monkeypatch.setattr(ai, "get_gemini_client", lambda **kwargs: client)
    result, attempts, error = ai._call_gemini_with_retry(
        "Responde OK.", None, api_key="synthetic", timeout_s=10, deadline_s=130
    )
    assert result is None
    assert attempts == 1
    assert error.category == "timeout"
    assert error.fallback_next_provider


@pytest.mark.parametrize("name", ["groq", "openrouter"])
def test_explicit_http_adapter_cap_overrides_legacy_default(monkeypatch, name):
    from services.ai_providers import openai_compatible as compatible

    captured = []
    native_client = httpx.Client

    def handle(request):
        captured.append(request)
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "OK"}}]}
        )

    monkeypatch.setattr(
        compatible.httpx,
        "Client",
        lambda **kwargs: native_client(**kwargs, transport=httpx.MockTransport(handle)),
    )
    provider = (compatible.GroqProvider if name == "groq" else compatible.OpenRouterProvider)()
    result, attempts, error = provider.generate([], None, api_key="synthetic-http", timeout_s=12.5)
    assert result.text == "OK"
    assert attempts == 1
    assert error is None
    assert captured[0].extensions["timeout"]["read"] == 12.5
