"""Pruebas de Etapa 11: configuración del modelo de IA."""

import os
import unittest
from importlib import reload
from unittest import mock

import pytest


@pytest.fixture(autouse=True)
def _isolate_sqlite_when_postgres_is_unconfigured(request):
    # The existing PG harness already creates a separate database for each case.
    if not os.environ.get("TURNOBOT_PG_URL"):
        request.getfixturevalue("sqlite_temp_db")


class TestAIModelConfiguration(unittest.TestCase):
    def setUp(self):
        self._original = os.environ.pop("AI_MODEL", None)
        import services.ai as ai

        reload(ai)

    def tearDown(self):
        if self._original is not None:
            os.environ["AI_MODEL"] = self._original
        elif "AI_MODEL" in os.environ:
            del os.environ["AI_MODEL"]
        import services.ai as ai

        reload(ai)

    def test_default_model_es_valido(self):

        import services.ai as ai
        from services.ai import MODEL

        self.assertEqual(ai.MODEL, "gemini-3.5-flash-lite")
        self.assertIn("gemini", MODEL)

    def test_model_overridable_via_env(self):
        with mock.patch.dict("os.environ", {"AI_MODEL": "gemini-2.0-flash"}):
            import services.ai as ai

            reload(ai)
            self.assertEqual(ai.MODEL, "gemini-2.0-flash")

    def test_obsolete_default_transitions_to_flash_lite(self):
        with mock.patch.dict("os.environ", {"AI_MODEL": "gemini-3.5-flash"}):
            import services.ai as ai

            reload(ai)
            self.assertEqual(ai.MODEL, "gemini-3.5-flash-lite")

    def test_model_not_empty(self):
        from services.ai import MODEL

        self.assertTrue(MODEL)
        self.assertGreater(len(MODEL), 5)


class TestAIResourcePrompts(unittest.TestCase):
    """Regresión: prompts de contexto no deben lanzar NameError."""

    def setUp(self):
        import app as application

        application.rate_limit_state.clear()

    def test_get_resources_prompt_sin_recursos_devuelve_string(self):
        from services.ai import get_resources_prompt

        result = get_resources_prompt(1)
        self.assertIsInstance(result, str)
        self.assertEqual(result, "No hay recursos reservables en este momento.")

    def test_get_resources_prompt_con_recursos_lista_nombres(self):
        from database.database import create_resource_scoped
        from services.ai import get_resources_prompt

        create_resource_scoped(1, "Cancha 1")
        result = get_resources_prompt(1)
        self.assertIsInstance(result, str)
        self.assertIn("Cancha 1", result)
        self.assertIn("ID:", result)

    def test_get_services_prompt_devuelve_string(self):
        from services.ai import get_services_prompt

        result = get_services_prompt(1)
        self.assertIsInstance(result, str)
        self.assertTrue(result)


if __name__ == "__main__":
    unittest.main()
