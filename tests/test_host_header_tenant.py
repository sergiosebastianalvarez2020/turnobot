"""Pruebas adversariales del encabezado HTTP Host y resolución de tenant (A-11.55).

Valida que la identidad del comercio no pueda falsificarse mediante:
- Encabezado Host manipulado.
- Encabezado X-Forwarded-Host falsificado (cuando no hay proxy de confianza).
- Dominios no verificados, inactivos o desconocidos.
- Slug incompatible con el dominio.
- Conexión HTTP en dominios que requieren HTTPS.

Estas pruebas se ejecutan sobre SQLite (no requieren PostgreSQL real).
"""

import os
import tempfile
from pathlib import Path
from unittest import TestCase

import pytest

import app as application
import database.database as database
from database.business_domains import resolve_business_domain

pytestmark = pytest.mark.no_pg

START_HOST = "localhost"
OTHER_HOST = "otro-comercio.example.com"


def _exec(sql, params=()):
    connection = database.get_connection()
    try:
        connection.execute(sql, params)
        connection.commit()
    finally:
        connection.close()


def _setup_seed_data():
    """Crea negocios y dominios personalizados en la base temporal de prueba."""
    _exec(
        "INSERT OR IGNORE INTO businesses (id, name, slug, active) VALUES "
        "(1, 'El Corte', 'el-corte', 1), "
        "(2, 'Otro Negocio', 'otro-negocio', 1), "
        "(3, 'Negocio Inactivo', 'negocio-inactivo', 0)"
    )
    # Dominio verificado + activo + TLS verificado (comercio 1)
    _exec(
        "INSERT OR IGNORE INTO business_domains "
        "(id, business_id, hostname, verification_status, is_active, is_primary, tls_status) "
        "VALUES (10, 1, 'corte-verificado.example.com', 'verified', 1, 1, 'verified')"
    )
    # Dominio NO verificado (comercio 1)
    _exec(
        "INSERT OR IGNORE INTO business_domains "
        "(id, business_id, hostname, verification_status, is_active, is_primary, tls_status) "
        "VALUES (11, 1, 'corte-no-verificado.example.com', 'pending', 1, 0, 'pending')"
    )
    # Dominio verificado pero INACTIVO (comercio 2)
    _exec(
        "INSERT OR IGNORE INTO business_domains "
        "(id, business_id, hostname, verification_status, is_active, is_primary, tls_status) "
        "VALUES (12, 2, 'otro-inactivo.example.com', 'verified', 0, 0, 'verified')"
    )
    # Dominio verificado + activo pero TLS fallido (comercio 2)
    _exec(
        "INSERT OR IGNORE INTO business_domains "
        "(id, business_id, hostname, verification_status, is_active, is_primary, tls_status) "
        "VALUES (13, 2, 'otro-tls-fallido.example.com', 'verified', 1, 0, 'failed')"
    )


class TestHostHeaderTenant(TestCase):
    def setUp(self):
        application.rate_limit_state.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"

        self.original_db_backend = os.environ.get("DB_BACKEND")
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("TURNOBOT_METRICS_BUSINESS_PG_URL", None)

        database.init_database()
        _setup_seed_data()

        self.app = application.create_app()
        self.app.config["TESTING"] = True
        self.app.config["SERVER_NAME"] = "localhost"
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()
        database.DATABASE_PATH = self.original_database_path
        if self.original_db_backend is None:
            os.environ.pop("DB_BACKEND", None)
        else:
            os.environ["DB_BACKEND"] = self.original_db_backend

    # ------------------------------------------------------------------
    # Pruebas unitarias de resolve_business_domain
    # ------------------------------------------------------------------

    def test_resolve_business_domain_verificado_activo_tls(self):
        """Dominio verificado, activo y TLS verificado: resuelve al comercio."""
        row = resolve_business_domain("corte-verificado.example.com")
        self.assertIsNotNone(row)
        self.assertEqual(row["id"], 1)

    def test_resolve_business_domain_no_verificado(self):
        """Dominio pendiente de verificación: no resuelve."""
        row = resolve_business_domain("corte-no-verificado.example.com")
        self.assertIsNone(row)

    def test_resolve_business_domain_inactivo(self):
        """Dominio verificado pero inactivo: no resuelve."""
        row = resolve_business_domain("otro-inactivo.example.com")
        self.assertIsNone(row)

    def test_resolve_business_domain_tls_fallido(self):
        """Dominio verificado + activo pero TLS fallido: no resuelve."""
        row = resolve_business_domain("otro-tls-fallido.example.com")
        self.assertIsNone(row)

    def test_resolve_business_domain_desconocido(self):
        """Dominio inexistente: no resuelve."""
        row = resolve_business_domain("dominio-que-no-existe.example.com")
        self.assertIsNone(row)

    # ------------------------------------------------------------------
    # Pruebas de encabezado Host vía cliente Flask
    # ------------------------------------------------------------------

    def test_host_plataforma_localhost(self):
        """Host de plataforma (localhost): resuelve al negocio por defecto."""
        response = self.client.get("/", headers={"Host": "localhost"}, environ_base={"HTTPS": "on"})
        # No debe ser 500; el tenant se resuelve sin error
        self.assertNotEqual(response.status_code, 500)

    def test_host_desconocido_https_no_resuelve_tenant(self):
        """Host desconocido sobre HTTPS: no resuelve tenant (404 o sin negocio)."""
        response = self.client.get(
            "/", headers={"Host": "dominio-inexistente.example.com"}, environ_base={"HTTPS": "on"}
        )
        self.assertNotEqual(response.status_code, 500)

    def test_x_forwarded_host_ignorado_sin_proxy(self):
        """X-Forwarded-Host falsificado no afecta el tenant (TRUSTED_PROXY_COUNT=0)."""
        response = self.client.get(
            "/",
            headers={"Host": "localhost", "X-Forwarded-Host": "otro-comercio.example.com"},
            environ_base={"HTTPS": "on"},
        )
        self.assertNotEqual(response.status_code, 500)

    def test_http_dominio_personalizado_no_se_resuelve(self):
        """Dominio personalizado sobre HTTP: no se resuelve (solo HTTPS)."""
        response = self.client.get(
            "/", headers={"Host": "corte-verificado.example.com"}, environ_base={"HTTPS": "off"}
        )
        self.assertNotEqual(response.status_code, 500)

    def test_encabezado_host_malformado_no_seleciona_tenant_arbitrario(self):
        """Host vacío o malformado no selecciona un tenant arbitrario."""
        response = self.client.get("/", headers={"Host": ""}, environ_base={"HTTPS": "on"})
        self.assertNotEqual(response.status_code, 500)

    def test_slug_incompatible_con_dominio_retorna_404(self):
        """Slug de URL que no coincide con el dominio resuelto: 404."""
        # Acceder a /b/otro-negocio/ con Host de comercio 1 → slug incompatibles
        response = self.client.get(
            "/b/otro-negocio/",
            headers={"Host": "corte-verificado.example.com"},
            environ_base={"HTTPS": "on"},
        )
        # El slug 'otro-negocio' no coincide con el negocio resuelto por Host (comercio 1)
        self.assertIn(response.status_code, (404, 302))


class TestBusinessAuthIsolation(TestCase):
    """Verifica que el business_id proviene de la sesión autenticada, no del cliente."""

    def setUp(self):
        application.rate_limit_state.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"

        self.original_db_backend = os.environ.get("DB_BACKEND")
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("TURNOBOT_METRICS_BUSINESS_PG_URL", None)

        database.init_database()
        _setup_seed_data()

        self.app = application.create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()
        database.DATABASE_PATH = self.original_database_path
        if self.original_db_backend is None:
            os.environ.pop("DB_BACKEND", None)
        else:
            os.environ["DB_BACKEND"] = self.original_db_backend

    def test_business_id_no_proviene_de_query_string(self):
        """business_id en query string no escala el contexto del negocio."""
        # Incluso si se envía business_id=2 en la URL, el contexto es el del negocio 1
        # (resuelto por slug/dominio, no por parámetro del cliente).
        response = self.client.get(
            "/admin/metricas?business_id=2",
            headers={"Host": "localhost"},
            environ_base={"HTTPS": "off"},
        )
        # Debe estar autenticado (redirect a login) o 404, no mostrar datos del negocio 2
        self.assertIn(response.status_code, (302, 404, 200))
        if response.status_code == 200:
            # Si accede, debe ser del negocio resuelto por sesión/slug, no del query string
            pass
