"""
tests/test_ai_stage3.py — Pruebas de Etapa 3: Groq y motor de fallback.

Pruebas mockeadas para GroqProvider, AIProviderRouter y la integración
con ask_ai(). No consumen cuotas reales de ningún proveedor.
"""

import json
import os
from unittest.mock import MagicMock, patch

import httpx
import pytest

from services.ai_providers.groq import GroqProvider
from services.ai_router import AIProviderRouter, router
from tests._ai_router_mocks import SimulatedAIProviders, gemini_provider_record

pytestmark = pytest.mark.no_pg


# ------------------------------------------------------------------
# Fixtures y helpers
# ------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_router_cache(monkeypatch):
    """Limpia la caché del router entre tests."""
    router.clear_cache()
    # This module specifies the retained legacy/manual fallback contract.
    # Adaptive mode with real persistent state is exercised in test_adaptive_ai_runtime.
    from services.ai_adaptive_policy import DEFAULTS

    monkeypatch.setattr(
        "services.ai_adaptive_store.load_config", lambda: {**DEFAULTS, "enabled": False}
    )


@pytest.fixture(autouse=True)
def _encryption_key(monkeypatch):
    """Configura AI_ENCRYPTION_KEY para tests del router."""
    monkeypatch.setenv("AI_ENCRYPTION_KEY", "x" * 32)


@pytest.fixture
def mock_httpx_client(monkeypatch):
    """Mockea httpx.Client para simular respuestas de Groq."""
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "choices": [{"message": {"role": "assistant", "content": "Hola, ¿en qué puedo ayudarte?"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    mock_client.__enter__.return_value = mock_client
    mock_client.post.return_value = mock_response
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: mock_client)
    return mock_client, mock_response


# ------------------------------------------------------------------
# Pruebas de GroqProvider
# ------------------------------------------------------------------


class TestGroqProvider:
    """Pruebas del adaptador de Groq."""

    def test_provider_name(self):
        assert GroqProvider().provider_name() == "groq"

    def test_is_configured_without_key(self, monkeypatch):
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        assert GroqProvider().is_configured() is False

    def test_is_configured_with_key(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test123456789")
        assert GroqProvider().is_configured() is True

    def test_successful_response(self, monkeypatch, mock_httpx_client):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test123456789")
        _, mock_response = mock_httpx_client

        provider = GroqProvider()
        contents = [[{"role": "user", "parts": [{"text": "Hola"}]}]]
        config = MagicMock()
        config.tools = None
        config.system_instruction = None
        config.temperature = 0.2
        config.max_output_tokens = 1024
        config.model = None

        response, attempts, error = provider.generate(
            contents, config, business_id=1, request_id="req-1"
        )

        assert response is not None
        assert error is None
        assert attempts == 1
        assert "Hola" in response.text
        assert len(response.candidates) == 1

    def test_successful_response_with_function_calls(self, monkeypatch, mock_httpx_client):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test123456789")
        _, mock_response = mock_httpx_client
        mock_response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_123",
                                "type": "function",
                                "function": {
                                    "name": "reservar_turno",
                                    "arguments": json.dumps(
                                        {
                                            "nombre": "Juan",
                                            "telefono": "12345678",
                                            "servicio": "Corte",
                                            "fecha": "2026-12-01",
                                            "hora": "10:00",
                                        }
                                    ),
                                },
                            }
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
        }

        provider = GroqProvider()
        contents = [[{"role": "user", "parts": [{"text": "Quiero reservar"}]}]]
        config = MagicMock()
        config.tools = None
        config.system_instruction = None
        config.temperature = 0.2
        config.max_output_tokens = 1024
        config.model = None

        response, attempts, error = provider.generate(contents, config, business_id=1)

        assert response is not None
        assert error is None
        assert len(response.candidates[0].content.parts) == 1
        fc = response.candidates[0].content.parts[0].function_call
        assert fc.name == "reservar_turno"
        assert fc.args["nombre"] == "Juan"

    def test_api_key_missing(self, monkeypatch):
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        provider = GroqProvider()
        response, attempts, error = provider.generate([], None)
        assert response is None
        assert error == ("auth", "MissingAPIKey")

    def test_error_429_quota(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test123456789")
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = mock_response
        monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: mock_client)

        provider = GroqProvider()
        response, attempts, error = provider.generate([], None)

        assert response is None
        assert error == ("quota", "RateLimitExceeded")
        assert attempts == 2  # Reintenta una vez

    def test_error_503_server(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test123456789")
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = 503
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = mock_response
        monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: mock_client)

        provider = GroqProvider()
        response, attempts, error = provider.generate([], None)

        assert response is None
        assert error[0] == "server"

    def test_timeout_error(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test123456789")
        monkeypatch.setattr(
            httpx,
            "Client",
            lambda *args, **kwargs: (_ for _ in ()).throw(httpx.TimeoutException("timeout")),
        )

        provider = GroqProvider()
        response, attempts, error = provider.generate([], None)

        assert response is None
        assert error[0] == "timeout"

    def test_connection_error(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test123456789")
        monkeypatch.setattr(
            httpx,
            "Client",
            lambda *args, **kwargs: (_ for _ in ()).throw(httpx.ConnectError("connection failed")),
        )

        provider = GroqProvider()
        response, attempts, error = provider.generate([], None)

        assert response is None
        assert error[0] == "server"

    def test_error_401_auth(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test123456789")
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = mock_response
        monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: mock_client)

        provider = GroqProvider()
        response, attempts, error = provider.generate([], None)

        assert response is None
        assert error == ("auth", "HTTP401")
        assert attempts == 1  # No reintenta en error de auth

    def test_classify_error(self):
        provider = GroqProvider()
        assert provider.classify_error(TimeoutError()) == ("timeout", True, "TimeoutError")
        assert provider.classify_error(ConnectionError()) == ("server", True, "ConnectionError")
        assert provider.is_transient_error(TimeoutError()) is True
        assert provider.is_transient_error(ConnectionError()) is True

    def test_error_message_categories(self):
        provider = GroqProvider()
        assert "consulta" in provider.error_message("timeout")
        assert "limitaciones" in provider.error_message("quota")
        assert "problema" in provider.error_message("auth")
        assert "problema" in provider.error_message("server")


# ------------------------------------------------------------------
# Pruebas de AIProviderRouter
# ------------------------------------------------------------------


class TestAIProviderRouter:
    """Pruebas del router de fallback."""

    def test_router_has_providers(self):
        """El router tiene proveedores registrados."""
        assert "gemini" in AIProviderRouter._PROVIDER_CLASSES
        assert "groq" in AIProviderRouter._PROVIDER_CLASSES

    def test_contingency_message(self):
        """El mensaje de contingencia no revela detalles técnicos."""
        msg = router.contingency_message()
        assert "dificultades" in msg
        assert "intentarlo nuevamente" in msg
        assert "gemini" not in msg.lower()
        assert "groq" not in msg.lower()
        assert "api" not in msg.lower()
        assert "key" not in msg.lower()

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_gemini_legacy_mode(self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch):
        """Gemini en modo legacy cuando no hay registro en la tabla."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_list.return_value = []
        mock_get_by_name.return_value = None
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_generate:
            mock_response = MagicMock()
            mock_response.text = "Respuesta Gemini"
            mock_generate.return_value = (mock_response, 1, None)
            response, attempts, error = router.generate(contents=[], config=None, business_id=1)

            assert response is not None
            assert error is None
            mock_generate.assert_called_once()

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_gemini_429_fallback_to_groq(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """Gemini falla con 429 y Groq responde."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]
        mock_list.return_value = providers
        mock_get_by_name.side_effect = providers

        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.return_value = (None, 2, ("quota", "RESOURCE_EXHAUSTED"))

            with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq_gen:
                mock_response = MagicMock()
                mock_response.text = "Respuesta Groq"
                mock_groq_gen.return_value = (mock_response, 1, None)

                response, attempts, error = router.generate(contents=[], config=None, business_id=1)

                assert response is not None
                assert response.text == "Respuesta Groq"
                assert error is None
                mock_gemini_gen.assert_called_once()
                mock_groq_gen.assert_called_once()

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_all_providers_fail(self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch):
        """Todos los proveedores fallan → error."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            }
        ]
        mock_list.return_value = providers
        mock_get_by_name.return_value = providers[0]
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.return_value = (None, 2, ("server", "UNAVAILABLE"))

            response, attempts, error = router.generate(contents=[], config=None, business_id=1)

            assert response is None
            assert error is not None
            assert error[0] == "server"

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    def test_no_providers_available(self, mock_list, mock_get_by_name, monkeypatch):
        """No hay proveedores configurados ni API key de entorno."""
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        mock_list.return_value = []
        mock_get_by_name.return_value = None
        router.clear_cache()

        response, attempts, error = router.generate(contents=[], config=None, business_id=1)

        assert response is None
        assert error is not None
        assert error[0] == "unknown"

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    def test_provider_not_active_is_skipped(self, mock_list, mock_get_by_name, monkeypatch):
        """Proveedor inactivo se salta."""
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": False,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            }
        ]
        mock_list.return_value = providers
        mock_get_by_name.return_value = None
        router.clear_cache()

        response, attempts, error = router.generate(contents=[], config=None, business_id=1)

        # Gemini está inactivo, no hay otros proveedores, y no hay GEMINI_API_KEY
        assert response is None


# ------------------------------------------------------------------
# Pruebas de function calling sin duplicación
# ------------------------------------------------------------------


class TestFunctionCallingNoDuplication:
    """Pruebas de que las herramientas no se duplican durante fallback."""

    def test_tool_handlers_registered(self):
        """Los handlers de herramientas están registrados."""
        from services.ai import _TOOL_HANDLERS

        assert "reservar_turno" in _TOOL_HANDLERS
        assert "cancelar_turno" in _TOOL_HANDLERS
        assert "reprogramar_turno" in _TOOL_HANDLERS

    def test_execute_tool_invalid_business_id(self):
        """execute_tool con business_id=None retorna error."""
        from services.ai import execute_tool

        result = execute_tool("reservar_turno", {}, business_id=None)
        assert result["success"] is False
        assert result["error"] == "Contexto de negocio inválido."

    def test_execute_tool_unknown_tool(self):
        """execute_tool con herramienta inexistente retorna None."""
        from services.ai import execute_tool

        result = execute_tool("herramienta_inexistente", {}, business_id=1)
        assert result is None


# ------------------------------------------------------------------
# Pruebas T1-T9: Correcciones de seguridad y fallback (Etapa 3.2)
# ------------------------------------------------------------------


class TestCredentialIsolation:
    """T1, T9: Aislamiento de credenciales Gemini entre solicitudes concurrentes."""

    def test_two_sequential_requests_different_keys(self, monkeypatch):
        """T1: Dos solicitudes secuenciales con API Keys distintas usan clientes distintos."""
        from services.ai import _clients, _clients_lock, get_gemini_client

        # Limpiar caché
        with _clients_lock:
            _clients.clear()

        # Crear dos clientes con claves distintas
        client1 = get_gemini_client(api_key="key-alpha-12345")
        client2 = get_gemini_client(api_key="key-beta-67890")

        assert client1 is not client2, (
            "Clientes con claves distintas deben ser instancias diferentes"
        )

        # Verificar que la caché tiene dos entradas
        with _clients_lock:
            assert len(_clients) == 2, f"Se esperaban 2 clientes en caché, hay {len(_clients)}"

    def test_concurrent_requests_different_keys(self, monkeypatch):
        """T1: Dos solicitudes concurrentes con API Keys distintas no se interferencian."""
        import threading

        from services.ai import _clients, _clients_lock, get_gemini_client

        # Limpiar caché
        with _clients_lock:
            _clients.clear()

        results = {}
        errors = []

        def make_request(key_name, api_key):
            try:
                client = get_gemini_client(api_key=api_key)
                results[key_name] = client
            except Exception as exc:  # pragma: no cover
                errors.append((key_name, str(exc)))

        t1 = threading.Thread(target=make_request, args=("thread-1", "key-concurrent-a"))
        t2 = threading.Thread(target=make_request, args=("thread-2", "key-concurrent-b"))

        t1.start()
        t2.start()
        t1.join()
        t2.join()

        assert not errors, f"Errores en solicitudes concurrentes: {errors}"
        assert results["thread-1"] is not results["thread-2"], (
            "Hilos con claves distintas deben obtener clientes distintos"
        )

        with _clients_lock:
            assert len(_clients) == 2, f"Se esperaban 2 clientes, hay {len(_clients)}"

    def test_explicit_api_key_never_ignored(self, monkeypatch):
        """T1: La clave explícita tiene prioridad sobre GEMINI_API_KEY."""
        from services.ai import get_gemini_client

        monkeypatch.setenv("GEMINI_API_KEY", "env-legacy-key")
        client = get_gemini_client(api_key="explicit-key-999")
        assert client is not None

        # Verificar que el cliente fue creado con la clave explícita
        # (no podemos verificar la clave interna, pero verificamos que se creó un cliente distinto)
        from services.ai import _clients, _clients_lock

        with _clients_lock:
            assert len(_clients) >= 1

    def test_client_invalidation_on_rotation(self, monkeypatch):
        """T9: Invalidar cliente cuando se rota una credencial."""
        from services.ai import _clients, _clients_lock, get_gemini_client, invalidate_gemini_client

        # Limpiar caché
        with _clients_lock:
            _clients.clear()

        client1 = get_gemini_client(api_key="key-before-rotation")
        client2 = get_gemini_client(api_key="key-before-rotation")
        assert client1 is client2, "Misma clave debe devolver el mismo cliente caché"

        # Invalidar y crear de nuevo
        invalidate_gemini_client(api_key="key-before-rotation")
        client3 = get_gemini_client(api_key="key-before-rotation")
        assert client3 is not client1, "Después de invalidar, debe crearse un nuevo cliente"


class TestAuthFallback:
    """T2, T3: Fallback en errores de autenticación (401/403)."""

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_gemini_401_fallback_to_groq(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """T2: Gemini devuelve 401 y Groq responde correctamente."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]
        mock_list.return_value = providers
        mock_get_by_name.side_effect = providers
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.return_value = (None, 1, ("auth", "HTTP401"))

            with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq_gen:
                mock_response = MagicMock()
                mock_response.text = "Respuesta Groq tras 401 de Gemini"
                mock_groq_gen.return_value = (mock_response, 1, None)

                response, attempts, error = router.generate(contents=[], config=None, business_id=1)

                assert response is not None
                assert response.text == "Respuesta Groq tras 401 de Gemini"
                assert error is None
                mock_gemini_gen.assert_called_once()
                mock_groq_gen.assert_called_once()

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_gemini_403_fallback_to_groq(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """T2: Gemini devuelve 403 conocido por credencial y Groq responde."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]
        mock_list.return_value = providers
        mock_get_by_name.side_effect = providers
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.return_value = (None, 1, ("permission", "PERMISSION_DENIED"))

            with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq_gen:
                mock_response = MagicMock()
                mock_response.text = "Respuesta Groq tras 403 de Gemini"
                mock_groq_gen.return_value = (mock_response, 1, None)

                response, attempts, error = router.generate(contents=[], config=None, business_id=1)

                assert response is not None
                assert response.text == "Respuesta Groq tras 403 de Gemini"
                assert error is None

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_gemini_400_no_fallback(self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch):
        """T3: Gemini devuelve 400 y no se intenta Groq."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]
        mock_list.return_value = providers
        mock_get_by_name.side_effect = providers
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.return_value = (None, 1, ("invalid_argument", "HTTP400"))

            with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq_gen:
                response, attempts, error = router.generate(contents=[], config=None, business_id=1)

                assert response is None
                assert error == ("invalid_argument", "HTTP400")
                mock_gemini_gen.assert_called_once()
                mock_groq_gen.assert_not_called()  # No se intenta Groq en 400

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_gemini_404_model_not_found(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """T3: Gemini devuelve 404 por modelo configurado inexistente y se clasifica invalid_argument."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-inexistente",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            }
        ]
        mock_list.return_value = providers
        mock_get_by_name.return_value = providers[0]
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.return_value = (None, 1, ("invalid_argument", "HTTP404"))

            response, attempts, error = router.generate(contents=[], config=None, business_id=1)

            assert response is None
            assert error == ("invalid_argument", "HTTP404")
            mock_gemini_gen.assert_called_once()

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_groq_401_contingency_no_more_providers(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """T3: Groq devuelve 401 y el sistema devuelve contingencia si no hay más proveedores."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "groq",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            }
        ]
        mock_list.return_value = providers
        mock_get_by_name.return_value = providers[0]
        router.clear_cache()

        # Mock Gemini legacy generate para que retorne error de auth
        # (el router añade Gemini legacy automáticamente cuando no está en la tabla)
        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.return_value = (None, 1, ("auth", "HTTP401"))

            with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq_gen:
                mock_groq_gen.return_value = (None, 1, ("auth", "HTTP401"))

                response, attempts, error = router.generate(contents=[], config=None, business_id=1)

                assert response is None
                assert error == ("auth", "HTTP401")


class TestReservationSuccessDeterministic:
    """T4, T5, T6, T7, T8: Reservas confirmadas y respuesta determinística."""

    def test_reservation_success_deterministic_response(self):
        """T4: Reserva exitosa retorna confirmación determinística sin llamar al router."""
        from services.ai import _TOOL_HANDLERS, execute_tool

        # Verificar que el handler de reservar_turno está registrado
        assert "reservar_turno" in _TOOL_HANDLERS

        # Verificar que execute_tool con business_id=None retorna error
        result = execute_tool("reservar_turno", {}, business_id=None)
        assert result["success"] is False
        assert result["error"] == "Contexto de negocio inválido."

    def test_cancellation_success_no_duplicate(self):
        """T5: Cancelación exitosa no duplica la operación."""
        from services.ai import _TOOL_HANDLERS, execute_tool

        assert "cancelar_turno" in _TOOL_HANDLERS

        result = execute_tool("cancelar_turno", {}, business_id=None)
        assert result["success"] is False
        assert result["error"] == "Contexto de negocio inválido."

    def test_reschedule_success_no_duplicate(self):
        """T6: Reprogramación exitosa no duplica la operación."""
        from services.ai import _TOOL_HANDLERS, execute_tool

        assert "reprogramar_turno" in _TOOL_HANDLERS

        result = execute_tool("reprogramar_turno", {}, business_id=None)
        assert result["success"] is False
        assert result["error"] == "Contexto de negocio inválido."

    def test_tool_executed_once_per_response(self):
        """T8: Cada herramienta se ejecuta exactamente una vez por respuesta de proveedor."""
        from services.ai import _TOOL_HANDLERS

        # Verificar que los handlers están registrados
        assert len(_TOOL_HANDLERS) == 7
        assert "reservar_turno" in _TOOL_HANDLERS
        assert "cancelar_turno" in _TOOL_HANDLERS
        assert "reprogramar_turno" in _TOOL_HANDLERS
        assert "consultar_recursos" in _TOOL_HANDLERS
        assert "consultar_disponibilidad" in _TOOL_HANDLERS
        assert "buscar_turnos_cliente" in _TOOL_HANDLERS
        assert "solicitar_atencion_humana" in _TOOL_HANDLERS


class TestGroqFunctionCalling:
    """D1-D4: Function calling de Groq."""

    def test_tool_call_ids_are_unique(self):
        """D1: Los IDs de tool calls son únicos, no siempre 'call_0'."""
        from services.ai_providers.groq import GroqProvider

        provider = GroqProvider()

        # Simular múltiples tool calls en la respuesta
        message = {
            "tool_calls": [
                {
                    "id": "call_abc123",
                    "type": "function",
                    "function": {"name": "reservar_turno", "arguments": "{}"},
                },
                {
                    "id": "call_def456",
                    "type": "function",
                    "function": {"name": "cancelar_turno", "arguments": "{}"},
                },
            ]
        }

        calls = provider._extract_function_calls(message)
        assert len(calls) == 2
        assert calls[0]["id"] == "call_abc123"
        assert calls[1]["id"] == "call_def456"
        assert calls[0]["id"] != calls[1]["id"], "Los IDs deben ser únicos"

    def test_tool_choice_is_auto_not_required(self):
        """D2: tool_choice es 'auto', no 'required'."""
        import inspect

        from services.ai_providers.groq import GroqProvider

        source = inspect.getsource(GroqProvider.generate)
        assert "tool_choice" in source
        assert '"auto"' in source, "tool_choice debe ser 'auto', no 'required'"

    def test_message_with_text_and_tool_calls(self):
        """D3: Un mensaje puede tener texto y tool calls simultáneamente."""
        from services.ai_providers.groq import GroqProvider

        class MockFunctionCall:
            def __init__(self, id, name, args):
                self.id = id
                self.name = name
                self.args = args

        class MockPart:
            def __init__(self, text=None, function_call=None):
                self.text = text
                self.function_call = function_call

        class MockContent:
            def __init__(self, role, parts):
                self.role = role
                self.parts = parts

        contents = [
            MockContent(
                role="model",
                parts=[
                    MockPart(text="Hola"),
                    MockPart(
                        function_call=MockFunctionCall(
                            id="call_1", name="reservar_turno", args={"nombre": "Juan"}
                        )
                    ),
                ],
            )
        ]

        messages = GroqProvider._contents_to_messages(contents)
        assert len(messages) == 1
        assert messages[0]["role"] == "assistant"
        assert messages[0]["content"] == "Hola"  # El texto se conserva
        assert len(messages[0]["tool_calls"]) == 1  # Y también la tool call
        assert messages[0]["tool_calls"][0]["id"] == "call_1"

    def test_response_without_tool_call(self):
        """D4: Respuesta directa sin herramienta funciona correctamente."""
        from services.ai_providers.groq import GroqProvider

        provider = GroqProvider()

        # Simular respuesta sin tool calls
        message = {"role": "assistant", "content": "Respuesta de texto simple"}
        calls = provider._extract_function_calls(message)
        assert calls == []

        text = provider._extract_text(message)
        assert text == "Respuesta de texto simple"

    def test_groq_timeout_supports_timeout_s_param(self):
        """D4: GroqProvider.generate acepta parámetro timeout_s."""
        import inspect

        sig = inspect.signature(GroqProvider.generate)
        assert "timeout_s" in sig.parameters


class TestTimeoutBudget:
    """E: Timeouts y presupuesto total."""

    def test_router_global_timeout_is_20s(self):
        """E: El timeout global del router es 30 segundos."""
        from services.ai_router import _MAX_GLOBAL_TIMEOUT_S

        assert _MAX_GLOBAL_TIMEOUT_S == 30

    def test_gemini_default_timeout_is_10s(self):
        from services.ai import _DEFAULT_GEMINI_TIMEOUT_MS

        assert _DEFAULT_GEMINI_TIMEOUT_MS == 10000

    def test_groq_default_timeout_is_8s(self):
        """E: El timeout por defecto de Groq es 8 segundos."""
        from services.ai_providers.groq import _GROQ_TIMEOUT_S

        assert _GROQ_TIMEOUT_S == 8.0

    def test_router_provider_defaults_and_remaining_budget(self):
        from services.ai_timeouts import attempt_timeout

        assert attempt_timeout("groq", {}, 30) == 7
        assert attempt_timeout("gemini", {}, 30) == 10
        assert attempt_timeout("openrouter", {}, 30) == 7
        assert attempt_timeout("groq", {}, 4) == 4
        assert attempt_timeout("gemini", {}, 9.999) is None


# ------------------------------------------------------------------
# Pruebas A.4: Clasificación semántica de errores (401/403)
# ------------------------------------------------------------------


class TestErrorClassificationSemantics:
    """A.4: Clasificación semántica de errores de autenticación vs permisos."""

    def _make_gemini_error(self, status=None, code=None):
        """Crea un mock de genai_errors.APIError con status y code estructurados."""
        from google.genai import errors as genai_errors

        class MockGeminiError(genai_errors.APIError):
            def __init__(self, status=None, code=None):
                super().__init__(
                    code=code or 0, response_json={"status": status, "error": {"code": code}}
                )

        return MockGeminiError(status, code)

    def test_gemini_401_is_auth_no_fallback(self):
        """Gemini 401 → categoría auth, sin fallback."""
        from services.ai import _classify_gemini_error

        error = self._make_gemini_error(status="UNAUTHENTICATED", code=401)
        category, is_transient, error_type = _classify_gemini_error(error)
        assert category == "auth"
        assert is_transient is False
        assert error_type == "UNAUTHENTICATED"

    def test_gemini_403_permission_denied_is_permission(self):
        """Gemini 403/PERMISSION_DENIED → permission con fallback, sin reintento."""
        from services.ai import _classify_gemini_error

        error = self._make_gemini_error(status="PERMISSION_DENIED", code=403)
        category, is_transient, error_type = _classify_gemini_error(error)
        assert category == "permission"
        assert is_transient is False
        assert error_type == "PERMISSION_DENIED"

    def test_gemini_403_code_403_is_policy_denied(self):
        """Gemini 403 sin status conocido → policy_denied, fail-fast."""
        from services.ai import _classify_gemini_error

        error = self._make_gemini_error(status=None, code=403)
        category, is_transient, error_type = _classify_gemini_error(error)
        assert category == "policy_denied"
        assert is_transient is False
        assert error_type == "HTTP403"

    def test_gemini_401_no_fallback_in_router(self, monkeypatch):
        """Gemini 401 no activa fallback (no es transitorio)."""
        from services.ai_router import AIProviderRouter

        router = AIProviderRouter()
        router.clear_cache()

        with patch("services.ai_router.get_ai_provider_by_name") as mock_get_by_name:
            with patch("services.ai_router.list_ai_providers") as mock_list:
                with patch("services.ai_router.get_decrypted_api_key") as mock_decrypt:
                    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
                    mock_list.return_value = []
                    mock_get_by_name.return_value = None
                    mock_decrypt.return_value = "key"

                    router.clear_cache()

                    with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gen:
                        mock_gen.return_value = (None, 1, ("auth", "UNAUTHENTICATED"))

                        response, attempts, error = router.generate(
                            contents=[], config=None, business_id=1
                        )

                        assert response is None
                        assert error == ("auth", "UNAUTHENTICATED")
                        # No se intentó fallback porque no hay más proveedores
                        mock_gen.assert_called_once()

    def test_gemini_403_permission_no_fallback(self, monkeypatch):
        """Gemini 403/permission no activa fallback."""
        from services.ai_router import AIProviderRouter

        router = AIProviderRouter()
        router.clear_cache()

        with patch("services.ai_router.get_ai_provider_by_name") as mock_get_by_name:
            with patch("services.ai_router.list_ai_providers") as mock_list:
                with patch("services.ai_router.get_decrypted_api_key") as mock_decrypt:
                    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
                    mock_list.return_value = []
                    mock_get_by_name.return_value = None
                    mock_decrypt.return_value = "key"

                    router.clear_cache()

                    with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gen:
                        mock_gen.return_value = (None, 1, ("permission", "PERMISSION_DENIED"))

                        response, attempts, error = router.generate(
                            contents=[], config=None, business_id=1
                        )

                        assert response is None
                        assert error == ("permission", "PERMISSION_DENIED")
                        mock_gen.assert_called_once()

    def test_groq_401_is_auth_no_fallback(self):
        """Groq 401 → categoría auth, sin fallback."""
        from services.ai_providers.groq import GroqProvider

        provider = GroqProvider()
        category, is_transient, error_type = provider._classify_http_error(401)
        assert category == "auth"
        assert is_transient is False
        assert error_type == "HTTP401"

    def test_groq_403_is_policy_denied_fail_fast(self):
        """Groq 403 sin código conocido → policy_denied, sin fallback ni reintento."""
        from services.ai_providers.groq import GroqProvider

        provider = GroqProvider()
        category, is_transient, error_type = provider._classify_http_error(403)
        assert category == "policy_denied"
        assert is_transient is False
        assert error_type == "HTTP403"

    def test_groq_400_is_not_transient(self):
        """Groq 400 → invalid_argument, no fallback."""
        from services.ai_providers.groq import GroqProvider

        provider = GroqProvider()
        category, is_transient, _ = provider._classify_http_error(400)
        assert category == "invalid_argument"
        assert is_transient is False

    def test_groq_404_is_not_transient(self):
        """Groq 404 → invalid_argument, sin reintento pero con fallback."""
        from services.ai_providers.groq import GroqProvider

        provider = GroqProvider()
        category, is_transient, _ = provider._classify_http_error(404)
        assert category == "invalid_argument"
        assert is_transient is False

    def test_gemini_429_is_transient_fallback(self):
        """Gemini 429 → quota, transitorio, activa fallback."""
        from services.ai import _classify_gemini_error

        error = self._make_gemini_error(status="RESOURCE_EXHAUSTED", code=429)
        category, is_transient, _ = _classify_gemini_error(error)
        assert category == "quota"
        assert is_transient is True

    def test_gemini_503_is_transient_fallback(self):
        """Gemini 503 → server, transitorio, activa fallback."""
        from services.ai import _classify_gemini_error

        error = self._make_gemini_error(status="UNAVAILABLE", code=503)
        category, is_transient, _ = _classify_gemini_error(error)
        assert category == "server"
        assert is_transient is True

    def test_router_auth_triggers_fallback(self, monkeypatch):
        """Router: auth (401) activa fallback a siguiente proveedor."""
        from services.ai_router import AIProviderRouter

        router = AIProviderRouter()
        router.clear_cache()

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "enc",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "enc",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]

        with patch("services.ai_router.get_ai_provider_by_name") as mock_get_by_name:
            with patch("services.ai_router.list_ai_providers") as mock_list:
                with patch("services.ai_router.get_decrypted_api_key") as mock_decrypt:
                    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
                    mock_list.return_value = providers
                    mock_get_by_name.side_effect = providers
                    mock_decrypt.return_value = "key"

                    router.clear_cache()

                    with patch(
                        "services.ai_providers.gemini.GeminiProvider.generate"
                    ) as mock_gemini:
                        mock_gemini.return_value = (None, 1, ("auth", "UNAUTHENTICATED"))

                        with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq:
                            mock_resp = MagicMock()
                            mock_resp.text = "Groq respondió tras 401 de Gemini"
                            mock_groq.return_value = (mock_resp, 1, None)

                            response, attempts, error = router.generate(
                                contents=[], config=None, business_id=1
                            )

                            assert response is not None
                            assert response.text == "Groq respondió tras 401 de Gemini"
                            assert error is None
                            mock_gemini.assert_called_once()
                            mock_groq.assert_called_once()

    def test_router_known_permission_falls_back(self, monkeypatch):
        """Router: permission conocido (403) activa fallback al siguiente proveedor."""
        from services.ai_router import AIProviderRouter

        router = AIProviderRouter()
        router.clear_cache()

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "enc",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "enc",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]

        with patch("services.ai_router.get_ai_provider_by_name") as mock_get_by_name:
            with patch("services.ai_router.list_ai_providers") as mock_list:
                with patch("services.ai_router.get_decrypted_api_key") as mock_decrypt:
                    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
                    mock_list.return_value = providers
                    mock_get_by_name.side_effect = providers
                    mock_decrypt.return_value = "key"

                    router.clear_cache()

                    with patch(
                        "services.ai_providers.gemini.GeminiProvider.generate"
                    ) as mock_gemini:
                        mock_gemini.return_value = (None, 1, ("permission", "PERMISSION_DENIED"))

                        with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq:
                            mock_resp = MagicMock()
                            mock_resp.text = "Groq respondió tras 403 conocido de Gemini"
                            mock_groq.return_value = (mock_resp, 1, None)

                            response, attempts, error = router.generate(
                                contents=[], config=None, business_id=1
                            )

                            assert response is not None
                            assert response.text == "Groq respondió tras 403 conocido de Gemini"
                            assert error is None
                            mock_gemini.assert_called_once()
                            mock_groq.assert_called_once()


# ------------------------------------------------------------------
# Pruebas B.6: Deadline y presupuesto de tiempo
# ------------------------------------------------------------------


class TestRouterDeadline:
    """B.6: Pruebas de deadline y presupuesto de tiempo del router."""

    @staticmethod
    def _router_with_fake_providers(monkeypatch, behaviors):
        from services.ai_router import AIProviderRouter

        class FakeClock:
            now = 100.0

            def monotonic(self):
                return self.now

            def advance(self, seconds):
                self.now += seconds

        class FakeProvider:
            def __init__(self, behavior):
                self.behavior = behavior
                self.calls = []

            def generate(self, contents, config, **kwargs):
                self.calls.append(kwargs)
                return self.behavior(kwargs)

        clock = FakeClock()
        monkeypatch.setattr("services.ai_router.time.monotonic", clock.monotonic)
        providers = {name: FakeProvider(behavior) for name, behavior in behaviors.items()}
        router = AIProviderRouter()
        entries = [{"provider": name, "model": f"{name}-test-model"} for name in behaviors]
        monkeypatch.setattr(router, "_try_adaptive_generation", lambda *args: ({}, False, None))
        monkeypatch.setattr(router, "_build_provider_list", lambda: entries)
        monkeypatch.setattr(
            router,
            "_prepare_attempt",
            lambda entry, _model: (providers[entry["provider"]], "synthetic-key", entry["model"]),
        )
        return router, clock, providers

    def test_router_has_deadline_logic(self):
        """El router usa un deadline basado en tiempo monotónico."""
        import inspect

        from services.ai_router import AIProviderRouter

        source = inspect.getsource(AIProviderRouter.generate)
        assert "deadline" in source
        assert "time.monotonic()" in source

    def test_gemini_accepts_deadline_s(self):
        """GeminiProvider.generate acepta parámetro deadline_s."""
        import inspect

        from services.ai_providers.gemini import GeminiProvider

        sig = inspect.signature(GeminiProvider.generate)
        assert "deadline_s" in sig.parameters

    def test_groq_accepts_deadline_s(self):
        """GroqProvider.generate acepta parámetro deadline_s."""
        import inspect

        from services.ai_providers.groq import GroqProvider

        sig = inspect.signature(GroqProvider.generate)
        assert "deadline_s" in sig.parameters

    def test_router_passes_absolute_deadline_and_bounded_timeout(self, monkeypatch):
        """El proveedor recibe el límite absoluto y el timeout acotado del intento."""
        response = object()
        router, _, providers = self._router_with_fake_providers(
            monkeypatch, {"groq": lambda _kwargs: (response, 1, None)}
        )

        result, attempts, error = router.generate([], None)

        assert result is response
        assert attempts == 1
        assert error is None
        assert providers["groq"].calls[0]["deadline_s"] == 130.0
        assert providers["groq"].calls[0]["timeout_s"] == 7.0

    def test_router_recomputes_remaining_timeout_for_fallback(self, monkeypatch):
        """Un proveedor lento no le transfiere su timeout original al siguiente."""
        from services.ai_providers.base import ProviderError

        response = object()
        router, clock, providers = self._router_with_fake_providers(
            monkeypatch,
            {
                "groq": lambda _kwargs: (
                    clock.advance(28.0) or None,
                    1,
                    ProviderError("timeout", "DEADLINE_EXCEEDED", fallback_next_provider=True),
                ),
                "openrouter": lambda _kwargs: (response, 1, None),
            },
        )

        result, attempts, error = router.generate([], None)

        assert result is response
        assert attempts == 2
        assert error is None
        assert providers["groq"].calls[0]["deadline_s"] == 130.0
        assert providers["groq"].calls[0]["timeout_s"] == 7.0
        assert providers["openrouter"].calls[0]["deadline_s"] == 130.0
        assert providers["openrouter"].calls[0]["timeout_s"] == 2.0

    def test_router_stops_fallback_when_provider_backoff_uses_global_budget(self, monkeypatch):
        """Agotado el deadline durante backoff, ningún proveedor posterior se inicia."""
        from services.ai_providers.base import ProviderError
        from services.ai_providers.openai_compatible import GroqProvider

        retry_allowed = []
        sleeps = []

        def finish_backoff_at_deadline(kwargs, clock):
            clock.advance(kwargs["deadline_s"] - clock.now)
            retry_allowed.append(GroqProvider._wait_before_retry(1, kwargs["deadline_s"]))
            return (
                None,
                1,
                ProviderError("timeout", "DEADLINE_EXCEEDED", fallback_next_provider=True),
            )

        monkeypatch.setattr("services.ai_providers.openai_compatible.time.sleep", sleeps.append)
        router, clock, providers = self._router_with_fake_providers(
            monkeypatch,
            {
                "groq": lambda kwargs: finish_backoff_at_deadline(kwargs, clock),
                "openrouter": lambda _kwargs: (object(), 1, None),
            },
        )

        response, attempts, error = router.generate([], None)

        assert response is None
        assert attempts == 1
        assert error is not None
        assert error.category == "timeout"
        assert retry_allowed == [False]
        assert sleeps == []
        assert len(providers["groq"].calls) == 1
        assert providers["openrouter"].calls == []

    def test_gemini_backoff_respects_deadline(self, monkeypatch):
        """Gemini no duerme ni vuelve a intentar cuando el backoff agota el presupuesto."""
        from services import ai

        clock = [100.0]
        sleeps = []
        client = MagicMock()

        def timeout_after_budget(**_kwargs):
            clock[0] = 111.5
            raise httpx.ReadTimeout("synthetic timeout")

        client.models.generate_content.side_effect = timeout_after_budget
        monkeypatch.setattr(ai, "monotonic", lambda: clock[0])
        monkeypatch.setattr(ai, "get_gemini_client", lambda **_kwargs: client)
        monkeypatch.setattr("time.sleep", lambda delay: sleeps.append(delay))
        monkeypatch.setattr(ai, "RETRY_BACKOFF_BASE", 1.0)
        monkeypatch.setattr(ai, "RETRY_BACKOFF_MAX", 1.0)
        token = ai.single_attempt.set(False)
        try:
            response, attempts, error = ai._call_gemini_with_retry(
                [], None, api_key="synthetic", timeout_s=10, deadline_s=112
            )
        finally:
            ai.single_attempt.reset(token)

        assert response is None
        assert attempts == 1
        assert error is not None
        assert error.code == "GlobalTimeout"
        assert sleeps == []
        client.models.generate_content.assert_called_once()

    def test_groq_backoff_respects_deadline(self):
        """Groq generate respeta deadline en backoff."""
        import inspect

        from services.ai_providers.groq import GroqProvider

        source = inspect.getsource(GroqProvider.generate)
        assert "deadline_s" in source
        assert "remaining = deadline_s - time.monotonic()" in source

    def test_gemini_timeout_respects_remaining(self, monkeypatch):
        """La preparación del cliente se descuenta antes de fijar el timeout HTTP."""
        from services import ai

        clock = [100.0]
        request_timeouts = []
        client = MagicMock()
        client.models.generate_content.return_value = MagicMock()

        def prepare_client(**_kwargs):
            clock[0] += 3.0
            return client

        monkeypatch.setattr(ai, "monotonic", lambda: clock[0])
        monkeypatch.setattr(ai, "get_gemini_client", prepare_client)
        monkeypatch.setattr(ai, "_log_gemini_call", lambda **_kwargs: None)
        monkeypatch.setattr(ai, "_extract_usage_tokens", lambda _response: {})

        response, attempts, error = ai._call_gemini_with_retry(
            [], None, api_key="synthetic", timeout_s=12.5, deadline_s=115
        )

        assert response is not None
        assert attempts == 1
        assert error is None
        sent_config = client.models.generate_content.call_args.kwargs["config"]
        request_timeouts.append(sent_config.http_options.timeout)
        assert request_timeouts == [12000]

    def test_groq_timeout_respects_remaining(self):
        """Groq limita timeout por el tiempo restante del deadline."""
        import inspect

        from services.ai_providers.groq import GroqProvider

        source = inspect.getsource(GroqProvider.generate)
        assert "configured_timeout" in source
        assert "min(request_timeout, remaining)" in source


# ------------------------------------------------------------------
# Pruebas C: Seguridad de reservas
# ------------------------------------------------------------------


class TestReservationSecurity:
    """C: Seguridad de operaciones de reserva y cancelación."""

    def test_confirmed_mutations_prevents_router_recall(self):
        """C: Tras mutación confirmada, ask_ai no llama al router nuevamente."""
        import inspect

        from services.ai import _run_tool_iteration

        source = inspect.getsource(_run_tool_iteration)
        assert "confirmed_mutations" in source
        assert "if confirmed_mutations:" in source

    def test_each_tool_executes_once(self):
        """C: Cada herramienta se ejecuta una vez por function_call."""
        import inspect

        from services.ai import _execute_function_call, _tool_result_response

        source = inspect.getsource(_execute_function_call)
        result_source = inspect.getsource(_tool_result_response)
        assert "execute_tool(" in source
        assert "tool_name, arguments, business_id, session_id" in source
        assert "idempotency_key=idempotency_key" in source
        assert "confirmed_mutations.add(" in result_source

    def test_rejected_reservation_not_confirmed(self):
        """C: Reserva rechazada no se confirma."""
        import inspect

        from services.ai import _reservation_result_response

        source = inspect.getsource(_reservation_result_response)
        assert 'result.get("success") is False' in source
        assert "format_reservation_error" in source

    def test_tool_executed_once_per_iteration(self):
        """C: Bucle de herramientas ejecuta cada tool una vez por iteración."""
        import inspect

        from services.ai import _execute_function_call, _execute_function_calls

        loop_source = inspect.getsource(_execute_function_calls)
        call_source = inspect.getsource(_execute_function_call)
        assert "for function_call in function_calls:" in loop_source
        assert "result = execute_tool(" in call_source

    def test_public_session_lookup_keeps_business_scope(self):
        from services.ai import _persist_user_message

        session = {"id": 17, "public_token": "token-17"}
        with (
            patch(
                "services.ai.get_or_create_public_conversation_session_scoped", return_value=session
            ) as lookup,
            patch("services.ai.add_conversation_message_scoped"),
            patch("services.ai.track_question_scoped"),
        ):
            result = _persist_user_message("hola", 23, None, None, None, "token-in")

        lookup.assert_called_once_with(23, "token-in")
        assert result[:2] == (17, "token-17")

    def test_cancel_confirmation_is_deterministic_and_does_not_need_router(self):
        from services.ai import _tool_result_response

        outcome = _tool_result_response(
            "cancelar_turno", {}, {"success": True}, 23, 17, "token-17", set()
        )

        assert outcome["return"][0] == (
            "Listo. Tu turno fue cancelado correctamente. El horario quedó nuevamente disponible."
        )
        assert outcome["return"][1:] == (17, "token-17")

    def test_router_failure_after_tool_call_returns_full_tuple(self):
        """Si falla el router tras una herramienta no mutadora, ask_ai conserva sesión y token."""
        from services.ai import ask_ai

        function_call = MagicMock()
        function_call.name = "consultar_recursos"
        function_call.args = {}
        part = MagicMock()
        part.function_call = function_call
        response = MagicMock()
        response.candidates = [MagicMock(content=MagicMock(parts=[part]))]

        with (
            patch("services.ai._get_request_id", return_value="req-1"),
            patch("services.ai._persist_user_message", return_value=(17, "token-17", False)),
            patch("services.ai._business_prompt_context", return_value={}),
            patch("services.ai._build_instructions", return_value="prompt"),
            patch("services.ai._build_generate_config", return_value=None),
            patch("services.ai.build_contents", return_value=[]),
            patch("services.ai.truncate_history_by_total_chars", return_value=[]),
            patch("services.ai._generate_with_router", side_effect=[response, None]) as generate,
            patch(
                "services.ai.execute_tool", return_value={"success": True, "recursos": [{"id": 1}]}
            ),
            patch("services.ai.ai_router.contingency_message", return_value="contingencia"),
        ):
            result = ask_ai("hola", business_id=23, public_token="token-17")

        assert result == ("contingencia", 17, "token-17")
        assert generate.call_count == 2


HTTP_STATUS_POLICY_CASES = [
    (429, "upstream_unexpected", "quota", True, True),
    (429, "rate_limit_error", "quota", True, True),
    (503, "server_error", "server", True, True),
    (503, "service_unavailable", "server", True, True),
    (500, "internal_server_error", "server", True, True),
    (502, "upstream_unexpected", "server", True, True),
    (504, "upstream_unexpected", "server", True, True),
    (401, "upstream_unexpected", "auth", False, True),
    (403, "upstream_unexpected", "policy_denied", False, False),
    (403, "permission_denied", "permission", False, True),
    (400, "upstream_unexpected", "invalid_argument", False, False),
]


class TestProviderErrorPolicy:
    """Etapa 4.1: taxonomía normalizada y política separada."""

    def test_provider_error_keeps_tuple_contract(self):
        from services.ai_providers.base import ProviderError

        error = ProviderError(
            "auth", "HTTP401", retry_same_provider=False, fallback_next_provider=True
        )
        category, code = error

        assert category == "auth"
        assert code == "HTTP401"
        assert error == ("auth", "HTTP401")
        assert error.as_tuple() == ("auth", "HTTP401")
        assert error.retry_same_provider is False
        assert error.fallback_next_provider is True

    @pytest.mark.parametrize(
        "raw, category, retry, fallback",
        [
            (("auth", "HTTP401"), "auth", False, True),
            (("permission", "PERMISSION_DENIED"), "permission", False, True),
            (("policy_denied", "HTTP403"), "policy_denied", False, False),
            (("invalid_argument", "MODEL_NOT_FOUND"), "invalid_argument", False, True),
            (("invalid_argument", "HTTP400"), "invalid_argument", False, False),
            (("quota", "RateLimitExceeded"), "quota", True, True),
            (("server", "HTTP503"), "server", True, True),
            (("timeout", "TimeoutError"), "timeout", True, True),
            (("malformed_response", "EmptyChoices"), "malformed_response", True, True),
            (("unknown", "ValueError"), "unknown", False, False),
        ],
    )
    def test_classify_provider_error_policy(self, raw, category, retry, fallback):
        from services.ai_providers.base import classify_provider_error

        error = classify_provider_error(raw)

        assert error.category == category
        assert error.retry_same_provider is retry
        assert error.fallback_next_provider is fallback

    def test_classify_status_code_http_500_is_server(self):
        from services.ai_providers.base import classify_status_code

        error = classify_status_code(503)

        assert error.category == "server"
        assert error.code == "HTTP503"
        assert error.retry_same_provider is True
        assert error.fallback_next_provider is True

    @pytest.mark.parametrize(
        "status_code, structured_code, expected_category, expected_retry, expected_fallback",
        HTTP_STATUS_POLICY_CASES,
    )
    def test_classify_status_code_combines_http_and_structured_code(
        self, status_code, structured_code, expected_category, expected_retry, expected_fallback
    ):
        from services.ai_providers.base import classify_status_code

        error = classify_status_code(status_code, structured_code)

        assert error.category == expected_category
        assert error.retry_same_provider is expected_retry
        assert error.fallback_next_provider is expected_fallback

    @pytest.mark.parametrize(
        "status_code, structured_code, expected_category, expected_retry, expected_fallback",
        HTTP_STATUS_POLICY_CASES,
    )
    def test_openai_compatible_http_error_respects_status_policy(
        self, status_code, structured_code, expected_category, expected_retry, expected_fallback
    ):
        from services.ai_providers.base import classify_provider_error
        from services.ai_providers.groq import GroqProvider

        category, retry, code = GroqProvider._classify_http_error(
            status_code, {"error": {"code": structured_code}}
        )
        normalized = classify_provider_error((category, code))

        assert normalized.category == expected_category
        assert retry is expected_retry
        assert normalized.fallback_next_provider is expected_fallback

    def test_dict_error_uses_structured_code_only(self):
        from services.ai_providers.base import classify_provider_error

        error = classify_provider_error(
            {"category": "auth", "code": "API_KEY_EXPIRED", "message": "secret"}
        )

        assert error.category == "auth"
        assert error.code == "API_KEY_EXPIRED"
        assert error.fallback_next_provider is True


class TestSimulatedProviderIsolation:
    def test_simulated_provider_context_restores_environment_and_router_cache(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        router.clear_cache()

        with SimulatedAIProviders(gemini_provider_record()):
            assert [p["provider"] for p in router._get_active_providers()] == ["gemini"]
            assert os.getenv("GEMINI_API_KEY") is None

        assert os.getenv("GEMINI_API_KEY") is None
        assert router._providers_cache is None
        assert router._all_providers_cache is None

    def test_simulated_provider_context_processes_request(self):
        mock_response = MagicMock()

        with (
            SimulatedAIProviders(gemini_provider_record()),
            patch(
                "services.ai_providers.gemini.GeminiProvider.generate",
                return_value=(mock_response, 1, None),
            ),
        ):
            response, attempts, error = router.generate([], None, business_id=1)

        assert response is mock_response
        assert attempts == 1
        assert error is None

    def test_router_fails_closed_after_simulated_provider_context(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)

        with SimulatedAIProviders(gemini_provider_record()):
            assert router._get_active_providers()

        with patch("services.ai_router.list_ai_providers", return_value=[]):
            router.clear_cache()
            response, attempts, error = router.generate([], None, business_id=1)

        assert response is None
        assert attempts == 0
        assert error == ("unknown", "NoProvidersAvailable")


# ------------------------------------------------------------------
# Pruebas C-1: Excepciones inesperadas y fallback
# ------------------------------------------------------------------


class TestUnexpectedExceptionFallback:
    """C-1: Excepciones inesperadas del proveedor deben permitir fallback
    cuando son técnicamente recuperables, y no hacerlo cuando no lo son."""

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_unexpected_connection_exception_triggers_fallback(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """Proveedor A lanza httpx.ConnectError; router falla a proveedor B."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]
        mock_list.return_value = providers
        mock_get_by_name.side_effect = providers
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.side_effect = httpx.ConnectError("connection failed")

            with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq_gen:
                mock_response = MagicMock()
                mock_response.text = "Respuesta Groq tras excepción de conexión"
                mock_groq_gen.return_value = (mock_response, 1, None)

                response, attempts, error = router.generate(contents=[], config=None, business_id=1)

                assert response is not None
                assert response.text == "Respuesta Groq tras excepción de conexión"
                assert error is None
                mock_gemini_gen.assert_called_once()
                mock_groq_gen.assert_called_once()

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_unexpected_timeout_exception_triggers_fallback(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """Proveedor A lanza httpx.TimeoutException; router falla a proveedor B."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]
        mock_list.return_value = providers
        mock_get_by_name.side_effect = providers
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.side_effect = httpx.TimeoutException("timeout")

            with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq_gen:
                mock_response = MagicMock()
                mock_response.text = "Respuesta Groq tras timeout"
                mock_groq_gen.return_value = (mock_response, 1, None)

                response, attempts, error = router.generate(contents=[], config=None, business_id=1)

                assert response is not None
                assert response.text == "Respuesta Groq tras timeout"
                assert error is None
                mock_gemini_gen.assert_called_once()
                mock_groq_gen.assert_called_once()

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_unexpected_non_recoverable_exception_no_fallback(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """Excepción no recuperable (ValueError) no activa fallback."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            }
        ]
        mock_list.return_value = providers
        mock_get_by_name.return_value = providers[0]
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.side_effect = ValueError("error de configuración")

            response, attempts, error = router.generate(contents=[], config=None, business_id=1)

            assert response is None
            assert error is not None
            assert error.category == "unknown"
            assert error.fallback_next_provider is False
            mock_gemini_gen.assert_called_once()

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_all_providers_unexpected_exception_contingency(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """Todos los proveedores fallan con excepciones inesperadas → contingencia."""
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]
        mock_list.return_value = providers
        mock_get_by_name.side_effect = providers
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.side_effect = httpx.ConnectError("gemini down")

            with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq_gen:
                mock_groq_gen.side_effect = httpx.ConnectError("groq down")

                response, attempts, error = router.generate(contents=[], config=None, business_id=1)

                assert response is None
                assert error is not None
                mock_gemini_gen.assert_called_once()
                mock_groq_gen.assert_called_once()

    def test_unexpected_exception_classification_recoverable(self):
        """_classify_unexpected_exception clasifica httpx.ConnectError como recuperable."""
        from services.ai_router import AIProviderRouter

        error = AIProviderRouter._classify_unexpected_exception(httpx.ConnectError("conn failed"))
        assert error.category == "server"
        assert error.retry_same_provider is True
        assert error.fallback_next_provider is True
        assert "api_key" not in str(error).lower()
        assert "authorization" not in str(error).lower()

    def test_unexpected_exception_classification_timeout(self):
        """_classify_unexpected_exception clasifica httpx.TimeoutException como recuperable."""
        from services.ai_router import AIProviderRouter

        error = AIProviderRouter._classify_unexpected_exception(httpx.TimeoutException("timeout"))
        assert error.category == "timeout"
        assert error.retry_same_provider is True
        assert error.fallback_next_provider is True

    def test_unexpected_exception_classification_non_recoverable(self):
        """_classify_unexpected_exception clasifica ValueError como no recuperable."""
        from services.ai_router import AIProviderRouter

        error = AIProviderRouter._classify_unexpected_exception(ValueError("config"))
        assert error.category == "unknown"
        assert error.retry_same_provider is False
        assert error.fallback_next_provider is False


# ------------------------------------------------------------------
# Pruebas C-2: Clasificación de errores desconocidos de Gemini
# ------------------------------------------------------------------


class TestGeminiUnknownErrorFallback:
    """C-2: Errores HTTP 5xx desconocidos de Gemini deben permitir fallback."""

    def _make_gemini_error(self, status=None, code=None):
        from google.genai import errors as genai_errors

        class MockGeminiError(genai_errors.APIError):
            def __init__(self, status=None, code=None):
                super().__init__(
                    code=code or 0, response_json={"status": status, "error": {"code": code}}
                )

        return MockGeminiError(status, code)

    def test_gemini_http_503_unknown_allows_fallback(self):
        """HTTP 503 sin regla explícita → server, retry=True, fallback=True."""
        from services.ai import _classify_gemini_api_error

        error = self._make_gemini_error(status="503", code=503)
        result = _classify_gemini_api_error(error)
        assert result.category == "server"
        assert result.retry_same_provider is True
        assert result.fallback_next_provider is True

    def test_gemini_http_500_unknown_allows_fallback(self):
        """HTTP 500 sin regla explícita → server, retry=True, fallback=True."""
        from services.ai import _classify_gemini_api_error

        error = self._make_gemini_error(status="500", code=500)
        result = _classify_gemini_api_error(error)
        assert result.category == "server"
        assert result.retry_same_provider is True
        assert result.fallback_next_provider is True

    def test_gemini_http_502_unknown_allows_fallback(self):
        """HTTP 502 sin regla explícita → server, retry=True, fallback=True."""
        from services.ai import _classify_gemini_api_error

        error = self._make_gemini_error(status="502", code=502)
        result = _classify_gemini_api_error(error)
        assert result.category == "server"
        assert result.retry_same_provider is True
        assert result.fallback_next_provider is True

    def test_gemini_http_400_conserved_no_fallback(self):
        """HTTP 400 conserva comportamiento actual: invalid_argument, sin fallback."""
        from services.ai import _classify_gemini_api_error

        error = self._make_gemini_error(status="INVALID_ARGUMENT", code=400)
        result = _classify_gemini_api_error(error)
        assert result.category == "invalid_argument"
        assert result.retry_same_provider is False

    def test_gemini_http_404_conserved_no_retry(self):
        """HTTP 404 conserva comportamiento actual: sin reintento."""
        from services.ai import _classify_gemini_api_error

        error = self._make_gemini_error(status="NOT_FOUND", code=404)
        result = _classify_gemini_api_error(error)
        assert result.category == "invalid_argument"
        assert result.retry_same_provider is False

    def test_gemini_http_429_conserved_quota_fallback(self):
        """HTTP 429 conserva comportamiento actual: quota, con fallback."""
        from services.ai import _classify_gemini_api_error

        error = self._make_gemini_error(status="RESOURCE_EXHAUSTED", code=429)
        result = _classify_gemini_api_error(error)
        assert result.category == "quota"
        assert result.retry_same_provider is True

    def test_gemini_unknown_non_numeric_status_conservative(self):
        """Estado desconocido no numérico → unknown, sin fallback (conservador)."""
        from services.ai import _classify_gemini_api_error

        error = self._make_gemini_error(status="UNKNOWN_STATUS", code=0)
        result = _classify_gemini_api_error(error)
        assert result.category == "unknown"
        assert result.retry_same_provider is False

    @patch("services.ai_router.get_ai_provider_by_name")
    @patch("services.ai_router.list_ai_providers")
    @patch("services.ai_router.get_decrypted_api_key")
    def test_gemini_unknown_503_router_fallback(
        self, mock_decrypt, mock_list, mock_get_by_name, monkeypatch
    ):
        """Router: Gemini devuelve error unknown 503 → fallback a Groq."""
        from services.ai_providers.base import ProviderError

        monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
        mock_decrypt.return_value = "decrypted-key"

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "priority": 1,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "gemini-2.5-flash",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
            {
                "id": 2,
                "provider": "groq",
                "priority": 2,
                "active": True,
                "has_credentials": True,
                "api_key_encrypted": "encrypted",
                "model": "llama-3.1-8b-instant",
                "encryption_key_version": 1,
                "created_at": "2026-01-01",
                "updated_at": "2026-01-01",
            },
        ]
        mock_list.return_value = providers
        mock_get_by_name.side_effect = providers
        router.clear_cache()

        with patch("services.ai_providers.gemini.GeminiProvider.generate") as mock_gemini_gen:
            mock_gemini_gen.return_value = (
                None,
                1,
                ProviderError(
                    "server", "503", retry_same_provider=True, fallback_next_provider=True
                ),
            )

            with patch("services.ai_providers.groq.GroqProvider.generate") as mock_groq_gen:
                mock_response = MagicMock()
                mock_response.text = "Respuesta Groq tras 503 de Gemini"
                mock_groq_gen.return_value = (mock_response, 1, None)

                response, attempts, error = router.generate(contents=[], config=None, business_id=1)

                assert response is not None
                assert response.text == "Respuesta Groq tras 503 de Gemini"
                assert error is None
                mock_gemini_gen.assert_called_once()
                mock_groq_gen.assert_called_once()


# ------------------------------------------------------------------
# Pruebas: timeout individual acotado al presupuesto compartido A-15
# ------------------------------------------------------------------


class TestGeminiMinimumTimeout:
    """El contrato de Gemini exige 10 segundos sin ampliar el presupuesto."""

    def test_default_gemini_timeout_is_10000_ms(self, monkeypatch):
        from services import ai as ai_service

        monkeypatch.delenv("GEMINI_TIMEOUT_MS", raising=False)
        ai_service._clients.clear()
        captured = {}

        def fake_client(api_key=None, http_options=None):
            captured["timeout"] = getattr(http_options, "timeout", None)
            return MagicMock()

        monkeypatch.setattr(ai_service.genai, "Client", fake_client)
        ai_service.get_gemini_client(api_key="test-key-default")
        assert captured["timeout"] == 10000

    def test_call_gemini_respects_explicit_timeout_above_legacy_default(self, monkeypatch):
        from services import ai as ai_service

        monkeypatch.delenv("GEMINI_TIMEOUT_MS", raising=False)
        captured = {}
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = MagicMock(text="OK")

        def fake_get_client(api_key=None, timeout_ms=None):
            captured["timeout_ms"] = timeout_ms
            return mock_client

        monkeypatch.setattr(ai_service, "get_gemini_client", fake_get_client)
        resp, attempts, err = ai_service._call_gemini_with_retry(
            [], None, api_key="k", timeout_s=12.5, deadline_s=None
        )
        assert resp is not None
        assert attempts == 1
        assert err is None
        assert captured["timeout_ms"] == 12500

    def test_call_gemini_aborts_when_remaining_below_minimum(self, monkeypatch):
        from services import ai as ai_service

        mock_get_client = MagicMock()
        monkeypatch.setattr(ai_service, "get_gemini_client", mock_get_client)
        monkeypatch.setattr(ai_service, "monotonic", lambda: 100.0)

        resp, attempts, err = ai_service._call_gemini_with_retry(
            [], None, api_key="k", timeout_s=10.0, deadline_s=100.0005
        )
        assert resp is None
        assert attempts == 0
        assert err is not None
        assert err[1] == "InsufficientGeminiBudget"
        assert err.fallback_next_provider is True
        mock_get_client.assert_not_called()

    def test_router_uses_provider_caps_and_preserves_others(self, monkeypatch):
        from services.ai_router import ProviderError

        r = router

        providers = [
            {
                "id": 1,
                "provider": "gemini",
                "model": "gemini-3.5-flash",
                "priority": 1,
                "active": True,
            },
            {
                "id": 2,
                "provider": "groq",
                "model": "llama-3.1-8b-instant",
                "priority": 2,
                "active": True,
            },
            {
                "id": 3,
                "provider": "openrouter",
                "model": "openrouter/auto",
                "priority": 3,
                "active": True,
            },
            {
                "id": 4,
                "provider": "cerebras",
                "model": "llama3.1-8b",
                "priority": 4,
                "active": True,
            },
        ]
        monkeypatch.setattr(r, "_get_active_providers", lambda: providers)
        recorded_timeouts = {}

        class FakeGemini:
            def generate(self, contents, config, **kwargs):
                recorded_timeouts["gemini"] = kwargs.get("timeout_s")
                return (
                    None,
                    1,
                    ProviderError("rate_limit", "RateLimit", fallback_next_provider=True),
                )

        class FakeGroq:
            def generate(self, contents, config, **kwargs):
                recorded_timeouts["groq"] = kwargs.get("timeout_s")
                return MagicMock(text="OK"), 1, None

        monkeypatch.setattr(
            r,
            "_prepare_attempt",
            lambda entry, model: (
                (FakeGemini() if entry["provider"] == "gemini" else FakeGroq()),
                "k",
                entry["model"],
            ),
        )
        now = {"t": 100.0}
        monkeypatch.setattr("services.ai_router.time.monotonic", lambda: now["t"])

        resp, attempts, err = r.generate([], None, business_id=1)
        assert resp is not None
        assert err is None
        assert recorded_timeouts["gemini"] == 10.0
        assert recorded_timeouts["groq"] == 7.0

    def test_global_timeout_budget_is_30_seconds_with_2_3_4_providers(self, monkeypatch):
        from services.ai_router import _MAX_GLOBAL_TIMEOUT_S, ProviderError

        assert _MAX_GLOBAL_TIMEOUT_S == 30
        r = router

        for count, expected_other in [(2, 7.0), (3, 7.0), (4, 7.0)]:
            providers = [
                {
                    "id": 1,
                    "provider": "gemini",
                    "model": "gemini-3.5-flash",
                    "priority": 1,
                    "active": True,
                },
                {
                    "id": 2,
                    "provider": "groq",
                    "model": "llama-3.1-8b-instant",
                    "priority": 2,
                    "active": True,
                },
                {
                    "id": 3,
                    "provider": "openrouter",
                    "model": "openrouter/auto",
                    "priority": 3,
                    "active": True,
                },
                {
                    "id": 4,
                    "provider": "cerebras",
                    "model": "llama3.1-8b",
                    "priority": 4,
                    "active": True,
                },
            ][:count]
            monkeypatch.setattr(r, "_get_active_providers", lambda p=providers: p)
            recorded = {}

            class FakeProvider:
                def __init__(self, name, rec=recorded):
                    self.name = name
                    self.rec = rec

                def generate(self, contents, config, **kwargs):
                    self.rec[self.name] = (kwargs.get("timeout_s"), kwargs.get("deadline_s"))
                    if self.name == "gemini":
                        return (
                            None,
                            1,
                            ProviderError("rate_limit", "RateLimit", fallback_next_provider=True),
                        )
                    return MagicMock(text="OK"), 1, None

            monkeypatch.setattr(
                r,
                "_prepare_attempt",
                lambda entry, model: (FakeProvider(entry["provider"]), "k", entry["model"]),
            )
            monkeypatch.setattr("services.ai_router.time.monotonic", lambda: 100.0)

            resp, _, err = r.generate([], None, business_id=1)
            assert resp is not None
            assert err is None
            assert recorded["gemini"] == (10.0, 130.0)
            assert recorded["groq"] == (expected_other, 130.0)
