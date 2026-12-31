"""Tests del application factory (Bloque 6C).

Cubren los contratos arquitectónicos introducidos por create_app():
    C1 - instancia funcional, reutilizable y bien conectada a root_path/templates/static
    C2 - registro central de rutas: 242 rules / 203 endpoints + endpoints
                                       canónicos
    C3 - hooks (before_request / after_request), context processors y CSRF
    C4 - security headers inyectados por add_security_headers
    C5 - configuración por defecto/desarrollo
    C6 - guardas de seguridad en modo producción

NOTA (restricción conocida): create_app() debe invocarse SOLO después de que la
fachada `app` esté importada (routes/auth_public.py tiene 'from app import ...'
a nivel de módulo). Por eso se importa `app as application` antes de
`from application import create_app`.
"""

import datetime
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import flask
import pytest
from werkzeug.middleware.proxy_fix import ProxyFix

import app as application
import database.database as database
from application import create_app
from application.config import build_config

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

_ENV_KEYS = (
    "SECRET_KEY",
    "FLASK_ENV",
    "DATABASE_URL",
    "DB_BACKEND",
    "ADMIN_PASSWORD",
    "ADMIN_PASSWORD_HASH",
    "COOKIE_SECURE",
    "TRUSTED_PROXY_COUNT",
    "SESSION_LIFETIME_SECONDS",
    "PUBLIC_BASE_URL",
)


class _FactoryIsolationMixin:
    """Aisla la DB (temp) y el entorno del proceso para instancias del factory."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self._tmp.name) / "factory.db"
        self._orig_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        os.environ.pop("FLASK_ENV", None)
        os.environ.pop("DATABASE_URL", None)
        os.environ["DB_BACKEND"] = "sqlite"

    def tearDown(self):
        database.DATABASE_PATH = self._orig_db
        self._tmp.cleanup()
        for key, value in self._orig_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class FactoryContractTests(_FactoryIsolationMixin, unittest.TestCase):
    pytestmark = pytest.mark.no_pg

    # C1 — Factory funcional
    def test_create_app_returns_functional_flask_app(self):
        os.environ["DB_BACKEND"] = "sqlite"
        new_app = create_app()
        other = create_app()

        # Instancia Flask funcional, distinta en cada llamada
        self.assertIsInstance(new_app, flask.Flask)
        self.assertIsNot(new_app, other)
        self.assertIsNot(new_app, application.app)

        # root_path apunta a la raíz del proyecto
        self.assertEqual(os.path.normcase(new_app.root_path), os.path.normcase(str(_PROJECT_ROOT)))

        # templates/static configurados y presentes en el repo
        self.assertEqual(new_app.template_folder, "templates")
        self.assertEqual(new_app.static_url_path, "/static")
        self.assertIsNotNone(new_app.static_folder)
        self.assertTrue((_PROJECT_ROOT / "templates").is_dir())
        self.assertTrue((_PROJECT_ROOT / "static").is_dir())

        # La instancia es usable mediante test_client()
        response = new_app.test_client().get("/login")
        self.assertEqual(response.status_code, 200)

    # C2 — URL map
    def test_create_app_registers_expected_url_map(self):
        os.environ["DB_BACKEND"] = "sqlite"
        new_app = create_app()
        rules = list(new_app.url_map.iter_rules())
        endpoints = {rule.endpoint for rule in rules}

        self.assertEqual(len(rules), 324)
        self.assertTrue(any(r.rule == "/demo" for r in rules))
        self.assertTrue(any(r.rule == "/api/conversations/current/handoff" for r in rules))
        self.assertTrue(any(r.rule == "/b/<slug>/api/conversations/current/handoff" for r in rules))
        self.assertTrue(any(r.rule == "/superadmin/ia/monitoreo" for r in rules))
        self.assertEqual(len(endpoints), 285)
        self.assertIn("demo_index", endpoints)
        self.assertTrue(
            {"public_confirm_human_handoff", "business_public_confirm_human_handoff"}.issubset(
                endpoints
            )
        )
        self.assertTrue(
            any(r.rule == "/superadmin/negocios/<int:business_id>/visual" for r in rules)
        )
        self.assertTrue(any(r.rule == "/b/<slug>/admin/visual" for r in rules))
        self.assertEqual(
            [r.rule for r in rules if r.endpoint == "customer_reschedule_times"],
            ["/b/<slug>/cliente/turnos/<int:appointment_id>/horarios"],
        )

        for endpoint in (
            "health",
            "index",
            "privacy",
            "terms",
            "business_index",
            "business_reservar_wizard",
            "business_reservar_wizard_fecha",
            "business_reservar_wizard_datos",
            "business_reservar_wizard_confirmar",
            "public_verify_request",
            "business_public_verify_request",
            "public_verify_confirm",
            "business_public_verify_confirm",
            "login",
            "registro",
            "admin",
            "admin_slug",
            "agenda_config",
            "agenda_config_slug",
            "agenda_google_calendar_hybrid",
            "agenda_google_calendar_hybrid_slug",
            "agenda_google_calendar_sync",
            "agenda_google_calendar_sync_slug",
            "admin_visual_identity_media",
            "admin_metricas",
            "superadmin_panel",
            "api_reservar",
            "public_manage_turno",
            "chat",
            "business_chat",
            "business_public_current_conversation_messages",
        ):
            self.assertIn(endpoint, endpoints)

    def test_create_app_initializes_metrics_business_pool_once_for_postgresql(self):
        env = {
            "DATABASE_URL": "postgresql://app:secret@localhost:5432/turnobot",
            "DB_BACKEND": "postgresql",
            "FLASK_ENV": "development",
            "PUBLIC_BASE_URL": "http://localhost",
            "SECRET_KEY": "test-secret",
        }
        with (
            patch.dict(os.environ, env, clear=False),
            patch("database.pg_pool.init_pg_pool", return_value=object()),
            patch("database.pg_pool.register_pg_pool_teardown"),
            patch("database.database.init_database"),
            patch("application._init_metrics_business_pool_if_configured") as init_metrics,
        ):
            new_app = create_app()

        init_metrics.assert_called_once_with(new_app)

    # C3 — Hooks + CSRF
    def test_create_app_registers_hooks_and_csrf(self):
        os.environ["DB_BACKEND"] = "sqlite"
        new_app = create_app()

        before_request = [
            getattr(func, "__name__", None) for func in new_app.before_request_funcs.get(None, [])
        ]
        after_request = [
            getattr(func, "__name__", None) for func in new_app.after_request_funcs.get(None, [])
        ]
        context_processors = [
            getattr(func, "__name__", None)
            for func in new_app.template_context_processors.get(None, [])
        ]

        self.assertEqual(
            before_request, ["load_current_business", "_reject_oversized_requests", "enforce"]
        )
        self.assertEqual(
            after_request, ["add_security_headers", "private_customer_response", "audit_response"]
        )
        self.assertIn("inject_admin_prefix", context_processors)
        self.assertIn("inject_business_settings", context_processors)
        self.assertTrue(callable(new_app.jinja_env.globals.get("csrf_token")))

    # C4 — Security headers
    def test_responses_include_security_headers(self):
        os.environ["DB_BACKEND"] = "sqlite"
        new_app = create_app()
        response = new_app.test_client().get("/login")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(response.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
        self.assertEqual(
            response.headers.get("Permissions-Policy"), "camera=(), microphone=(), geolocation=()"
        )


class FactoryConfigTests(_FactoryIsolationMixin, unittest.TestCase):
    pytestmark = pytest.mark.no_pg

    # C5 — Configuración de desarrollo/default
    def test_dev_default_config(self):
        for key in _ENV_KEYS:
            os.environ.pop(key, None)
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ["COOKIE_SECURE"] = "1"

        new_app = create_app()

        self.assertTrue(new_app.secret_key)
        self.assertTrue(new_app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(new_app.config["SESSION_COOKIE_SAMESITE"], "Strict")
        self.assertTrue(new_app.config["SESSION_COOKIE_SECURE"])
        self.assertEqual(new_app.config["MAX_CONTENT_LENGTH"], 512 * 1024)
        self.assertEqual(new_app.config["PUBLIC_BASE_URL"], "http://localhost")
        self.assertEqual(
            new_app.config["PERMANENT_SESSION_LIFETIME"], datetime.timedelta(seconds=86400)
        )
        self.assertEqual(new_app.TRUSTED_PROXY_COUNT, 0)
        self.assertNotIsInstance(new_app.wsgi_app, ProxyFix)

    # C6 — Guardas de seguridad en producción
    def test_production_requires_security_config(self):
        def apply_env(replace):
            for key in _ENV_KEYS:
                os.environ.pop(key, None)
            for key, value in replace.items():
                if value is not None:
                    os.environ[key] = value

        cases = (
            ({"FLASK_ENV": "production"}, "sin SECRET_KEY"),
            (
                {"FLASK_ENV": "production", "SECRET_KEY": "x-secret", "ADMIN_PASSWORD": "x"},
                "ADMIN_PASSWORD presente en producción",
            ),
            (
                {"FLASK_ENV": "production", "SECRET_KEY": "x-secret", "COOKIE_SECURE": "1"},
                "sin ADMIN_PASSWORD_HASH",
            ),
            (
                {
                    "FLASK_ENV": "production",
                    "SECRET_KEY": "x-secret",
                    "ADMIN_PASSWORD_HASH": "hash",
                    "COOKIE_SECURE": "0",
                },
                "COOKIE_SECURE != 1",
            ),
        )

        for replace, name in cases:
            with self.subTest(name):
                apply_env(replace)
                with self.assertRaises(RuntimeError):
                    create_app()

    def test_production_requires_trusted_https_public_base_url(self):
        os.environ.update(
            {
                "FLASK_ENV": "production",
                "SECRET_KEY": "secret-for-test",
                "ADMIN_PASSWORD_HASH": "hash-for-test",
                "COOKIE_SECURE": "1",
                "DB_BACKEND": "postgresql",
                "DATABASE_URL": "postgresql://user:pass@localhost/test",
            }
        )
        os.environ.pop("PUBLIC_BASE_URL", None)
        with self.assertRaisesRegex(RuntimeError, "PUBLIC_BASE_URL es obligatoria"):
            build_config(flask.Flask("missing-public-origin"))

        os.environ["PUBLIC_BASE_URL"] = "example.test"
        with self.assertRaisesRegex(RuntimeError, r"origen HTTP\(S\) válido"):
            build_config(flask.Flask("public-origin-without-scheme"))

        os.environ["PUBLIC_BASE_URL"] = "http://example.test"
        with self.assertRaisesRegex(RuntimeError, "HTTPS en producción"):
            build_config(flask.Flask("insecure-public-origin"))

        os.environ["PUBLIC_BASE_URL"] = "https://example.test"
        config = build_config(flask.Flask("trusted-public-origin"))
        self.assertEqual(config["PUBLIC_BASE_URL"], "https://example.test")


if __name__ == "__main__":
    unittest.main()
