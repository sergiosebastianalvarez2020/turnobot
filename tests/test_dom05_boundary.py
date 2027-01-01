"""Provider egress boundary and local public-chat compatibility tests."""

from contextlib import closing

import pytest
from flask import Flask, g
from google.genai import types

from database import database as db
from services import ai, domicilio
from services.ai_data_boundary import is_safe_provider_request, safe_message
from services.ai_providers.base import ProviderError
from services.ai_router import AIProviderRouter

pytestmark = pytest.mark.no_pg


def _configure_home(monkeypatch, active):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    if active:
        domicilio.set_authorization(1, True, 1)
        with closing(db.get_connection()) as conn:
            conn.execute("UPDATE domicilio_settings SET module_active=1 WHERE business_id=1")
            conn.commit()


@pytest.mark.parametrize("home_enabled", [True, False])
@pytest.mark.parametrize(
    "private",
    [
        "Calle Falsa 123",
        "Casa verde junto al río, portón azul",
        "Vivo entre el kiosco y la escuela",
        "-28.123456,-65.987654",
        "Mi teléfono es +54 9 11 1234 5678 y mi correo es cliente@example.test",
        "Piso alto, portón rojo detrás de la plaza",
    ],
)
def test_private_or_unknown_text_never_calls_provider_or_persists_raw(
    sqlite_temp_db, monkeypatch, caplog, private, home_enabled
):
    _configure_home(monkeypatch, home_enabled)
    monkeypatch.setattr(ai, "_generate_with_router", lambda *_args: pytest.fail("provider call"))
    monkeypatch.setattr(
        ai, "_persist_user_message", lambda *_args: pytest.fail("raw text persisted")
    )

    response, _, _ = ai.ask_ai(
        private,
        conversation=[{"role": "user", "content": private}],
        business_id=1,
        customer_phone="+5491112345678",
        customer_name="Cliente de prueba",
        customer_email="cliente@example.test",
    )

    assert private not in response
    assert private not in caplog.text


@pytest.mark.parametrize("home_enabled", [True, False])
def test_contents_are_canonical_for_every_business(sqlite_temp_db, monkeypatch, home_enabled):
    _configure_home(monkeypatch, home_enabled)
    assert safe_message("¿Qué servicios ofrecen?") == "consultar servicios"
    assert safe_message("Mi casa está frente al hospital") is None
    assert ai.build_contents("Calle inventada 99", 1) == []
    assert ai.build_contents("Mi casa está frente al hospital", 1) == []
    contents = ai.build_contents("¿Reservar turno?", 1)
    assert len(contents) == 1
    assert contents[0].parts[0].text == "reservar turno"


def test_local_service_price_and_hours_queries_do_not_call_provider(sqlite_temp_db, monkeypatch):
    monkeypatch.setattr(ai, "_persist_user_message", lambda *_args: (None, None, False))
    monkeypatch.setattr(ai, "_generate_with_router", lambda *_args: pytest.fail("provider call"))
    monkeypatch.setattr(ai, "get_services_prompt", lambda _business_id: "Corte: $12.000 (30 min)")
    monkeypatch.setattr(
        ai, "get_business_hours_prompt", lambda _business_id: "Lunes: 09:00 a 18:00"
    )

    service_reply, *_ = ai.ask_ai("¿Qué servicios ofrecen?", business_id=1)
    price_reply, *_ = ai.ask_ai("¿Qué precios tienen?", business_id=1)
    hours_reply, *_ = ai.ask_ai("¿Qué horarios tienen?", business_id=1)

    assert "Corte: $12.000" in service_reply
    assert "Corte: $12.000" in price_reply
    assert "Lunes: 09:00 a 18:00" in hours_reply


def test_router_rejects_free_text_context_and_tool_payload_before_fallback(monkeypatch):
    router = AIProviderRouter()
    attempts = []
    monkeypatch.setattr(router, "_try_adaptive_generation", lambda *_args: ({}, False, None))
    monkeypatch.setattr(router, "_build_provider_list", lambda: [{"provider": "first"}])
    monkeypatch.setattr(router, "_invoke_provider", lambda *args: attempts.append(args))

    private_address = "Pasaje Privado 44, coordenadas -28.1,-65.9"
    free_contents = [types.Content(role="user", parts=[types.Part.from_text(text=private_address)])]
    dynamic_config = types.GenerateContentConfig(
        system_instruction=f"Contexto comercial: {private_address}"
    )
    response, count, error = router.generate(free_contents, dynamic_config, business_id=1)

    assert response is None and count == 0
    assert error is not None and error.code == "UnsafeOutboundPayload"
    assert not attempts
    assert not is_safe_provider_request(free_contents, dynamic_config)

    result_content = [
        types.Content(
            role="user",
            parts=[
                types.Part.from_function_response(
                    name="consultar_recursos",
                    response={
                        "result": {"reference": private_address, "email": "private@example.test"}
                    },
                )
            ],
        )
    ]
    response, count, error = router.generate(result_content, dynamic_config, business_id=1)
    assert response is None and count == 0
    assert error is not None and error.code == "UnsafeOutboundPayload"
    assert not attempts


def test_fallback_retries_receive_only_canonical_structured_intent(monkeypatch):
    router = AIProviderRouter()
    seen = []
    monkeypatch.setattr(router, "_try_adaptive_generation", lambda *_args: ({}, False, None))
    monkeypatch.setattr(
        router, "_build_provider_list", lambda: [{"provider": "first"}, {"provider": "second"}]
    )
    monkeypatch.setattr(
        router,
        "_prepare_bounded_attempt",
        lambda entry, *_args: (entry["provider"], "synthetic-key", None, 5, float("inf")),
    )

    def invoke(provider, _name, _key, _model, contents, config, *_args):
        seen.append((provider, contents, config))
        if provider == "first":
            return None, 1, ProviderError("server", "Synthetic", fallback_next_provider=True)
        return object(), 1, None

    monkeypatch.setattr(router, "_invoke_provider", invoke)
    contents = ai.build_contents("Reservar turno", 1)
    config = ai._build_generate_config("Contexto privado del comercio COMMERCE_PRIVATE_SENTINEL")

    response, count, error = router.generate(contents, config, business_id=1)

    assert response is not None and count == 2 and error is None
    assert [item[0] for item in seen] == ["first", "second"]
    assert all(item[1][0].parts[0].text == "reservar turno" for item in seen)
    assert all(is_safe_provider_request(item[1], item[2]) for item in seen)
    assert all(item[2].system_instruction == ai._build_instructions() for item in seen)
    assert "COMMERCE_PRIVATE_SENTINEL" not in repr(seen)


def test_boundary_rejects_extra_content_part_and_configuration_fields():
    intent = "reservar turno"
    base_config = ai._build_generate_config()
    assert is_safe_provider_request(ai.build_contents(intent, 1), base_config)

    extra_part = [{"role": "user", "parts": [{"text": intent, "inlineData": "private"}]}]
    extra_content = [{"role": "user", "parts": [{"text": intent}], "metadata": "private"}]
    unsafe_config = types.GenerateContentConfig(
        system_instruction="Prompt dinámico con datos del comercio",
        temperature=0.2,
        max_output_tokens=128,
    )

    assert not is_safe_provider_request(extra_part, base_config)
    assert not is_safe_provider_request(extra_content, base_config)
    assert not is_safe_provider_request(ai.build_contents(intent, 1), unsafe_config)


def test_fixed_admin_provider_probe_uses_the_same_boundary():
    from services.ai_data_boundary import SAFE_PROVIDER_PROBE

    probe = [{"role": "user", "parts": [{"text": SAFE_PROVIDER_PROBE}]}]
    assert is_safe_provider_request(probe, None)
    assert not is_safe_provider_request(
        [{"role": "user", "parts": [{"text": SAFE_PROVIDER_PROBE + " Pasaje 90"}]}], None
    )


@pytest.mark.parametrize("home_enabled", [True, False])
def test_public_chat_route_never_forwards_message_or_browser_history(
    sqlite_temp_db, monkeypatch, home_enabled
):
    _configure_home(monkeypatch, home_enabled)
    from routes import public_api

    raw_message = "Mi domicilio es Calle Falsa 123, portón verde, email vecina@example.test"
    raw_history = "HISTORY_PRIVATE_SENTINEL -28.1,-65.9"
    monkeypatch.setattr("app.is_chat_phone_request_allowed", lambda *_args: True)
    monkeypatch.setattr(public_api, "_chat_customer_identity", lambda _data: (None, None, None))
    monkeypatch.setattr(public_api, "_anonymous_chat_tokens", lambda: {})
    monkeypatch.setattr(public_api, "_private_identity_chat_response", lambda *_args: None)
    monkeypatch.setattr(ai, "_sanitize_customer_location", lambda value: value)
    monkeypatch.setattr(public_api, "_local_chat_response", lambda *_args: None)
    monkeypatch.setattr(
        "services.ai_router.router.generate", lambda *_args, **_kwargs: pytest.fail("provider call")
    )

    app = Flask(__name__)
    with app.test_request_context("/chat", method="POST"):
        g.current_business = {"slug": "comercio-prueba"}
        response = public_api._process_chat_message(
            {}, raw_message, [{"role": "assistant", "content": raw_history}], 1
        )
        payload = response.get_json()

    assert payload["success"] is True
    assert raw_message not in payload["response"]
    assert raw_history not in payload["response"]
    assert payload["booking_action"]["url"].endswith("?modalidad=domicilio")


@pytest.mark.parametrize("home_enabled", [True, False])
def test_unknown_public_question_uses_local_safe_reply(sqlite_temp_db, monkeypatch, home_enabled):
    _configure_home(monkeypatch, home_enabled)
    monkeypatch.setattr(ai, "_generate_with_router", lambda *_args: pytest.fail("provider call"))
    monkeypatch.setattr(
        ai, "_persist_user_message", lambda *_args: pytest.fail("unknown text persisted")
    )

    reply, *_ = ai.ask_ai("¿Me podés ayudar con una consulta especial?", business_id=1)

    assert "Puedo ayudarte" in reply
    assert "¿Me podés ayudar" not in reply
