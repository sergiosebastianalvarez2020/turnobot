"""Cobertura de acciones del panel admin previamente sin tests HTTP.

Cubre: cancelación de turnos, reprogramación con recurso, recálculo de
fidelización e inteligencia (preguntas frecuentes / oportunidades). Sigue el
patrón de login del admin (password + CSRF) usado por ``test_admin_panel.py``.
"""

import hashlib
import os
import re
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest import mock

import pytest
from werkzeug.security import generate_password_hash

import app as application
import database.database as database
from services import appointments, loyalty
from services.knowledge import create_knowledge_scoped

pytestmark = pytest.mark.no_pg

BUSINESS_2_SQL = "INSERT INTO businesses (id, name, slug) VALUES (2, 'Business B', 'business-b')"


def _next_open_day():
    """Primer día (desde mañana) con turno disponible a las 15:00 para negocio 1."""
    day = date.today() + timedelta(days=1)
    for _ in range(60):
        if "15:00" in appointments.get_available_slots(day.isoformat(), 1, duration=30):
            return day.isoformat()
        day += timedelta(days=1)
    raise AssertionError("No se encontró un día abierto para negocio 1")


def _iso_row(row):
    """Normaliza columnas DATE/TIME/TIMESTAMP al texto que usa el contrato.

    SQLite devuelve esas columnas como texto ('2026-10-05', '15:00'), mientras
    que PostgreSQL devuelve `datetime.date` / `datetime.time` /
    `datetime.datetime`. Sin esta normalizacion, comparar contra el string
    enviado fallaria aunque el valor almacenado sea correcto.
    """
    # sqlite3.Row no tiene .items(), convertir a dict primero
    if hasattr(row, "keys"):
        row = dict(row)
    for key, value in row.items():
        if isinstance(value, datetime):
            row[key] = value.isoformat()
        elif isinstance(value, date):
            row[key] = value.isoformat()
        elif isinstance(value, time):
            # La app guarda hora con precision HH:MM (lo que envian los forms).
            row[key] = value.strftime("%H:%M")
    return row


def _make_business_2():
    connection = database.get_connection()
    try:
        connection.execute(BUSINESS_2_SQL)
        connection.commit()
    finally:
        connection.close()


class _AdminLoginBase(unittest.TestCase):
    """Base que loguea como owner del negocio 1 vía /login (password + CSRF)."""

    def setUp(self):
        application.rate_limit_state.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self._original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self._tmp.name) / "probe.db"

        # Usar backend SQLite para esta prueba aislada
        self._original_db_backend = os.environ.get("DB_BACKEND")
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ.pop("DATABASE_URL", None)

        database.init_database()

        # Asegura que el negocio 1 (slug 'el-corte') exista antes de provisionar owner
        conn = database.get_connection()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO businesses (id, name, slug) VALUES (1, 'El Corte', 'el-corte')"
            )
            conn.commit()
        finally:
            conn.close()

        # Provisiona un owner real con credenciales conocidas en lugar de
        # depender del hash de bootstrap (ADMIN_PASSWORD_HASH).
        from database.seed_auth import provision_owner_from_bootstrap

        self._owner_email = "owner@test.local"
        self._owner_password = "testpass123"
        provision_owner_from_bootstrap(
            1, self._owner_email, generate_password_hash(self._owner_password)
        )

        self._original_hash = application.ADMIN_PASSWORD_HASH
        self._original_password = application.ADMIN_PASSWORD
        application.ADMIN_PASSWORD_HASH = None
        application.ADMIN_PASSWORD = None

        # Crear una nueva instancia de la app para aislar esta prueba
        # (evita el pool compartido del module-level app configurado por pg_isolate_module_app)
        from application import create_app

        self.app = create_app()
        self.client = self.app.test_client()
        login_page = self.client.get("/login")
        self.csrf_login = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)
        self.client.post(
            "/login",
            data={
                "email": self._owner_email,
                "password": self._owner_password,
                "csrf_token": self.csrf_login,
            },
        )

    def tearDown(self):
        application.ADMIN_PASSWORD_HASH = self._original_hash
        application.ADMIN_PASSWORD = self._original_password
        database.DATABASE_PATH = self._original_database_path
        if self._original_db_backend is not None:
            os.environ["DB_BACKEND"] = self._original_db_backend
        else:
            os.environ.pop("DB_BACKEND", None)
        self._tmp.cleanup()

    def _admin_csrf(self):
        page = self.client.get("/admin")
        match = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
        return match.group(1) if match else self.csrf_login

    def _exec(self, sql, params=()):
        connection = database.get_connection()
        try:
            result = connection.execute(sql, params)
            connection.commit()
            # PostgreSQL lanza ProgrammingError ("the last operation didn't
            # produce a result") si se pide un resultado de una sentencia que no
            # devuelve filas (UPDATE/INSERT); SQLite devolvia una lista vacia.
            return result.fetchall() if result.description else []
        finally:
            connection.close()

    def _query(self, sql, params=()):
        connection = database.get_connection()
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def _create_turno(self, time_="09:00", resource_id=None):
        result = appointments.create_appointment(
            "Ana Pérez", "3838439222", "Corte", _next_open_day(), time_, 1, resource_id=resource_id
        )
        self.assertTrue(result["success"], result)
        return result["appointment_id"]

    def _appointment_row(self, appointment_id):
        rows = self._query("SELECT * FROM appointments WHERE id = ?", (appointment_id,))
        return _iso_row(rows[0]) if rows else None


class TestAdminCancelAppointment(_AdminLoginBase):
    """Cancelación de turnos desde el admin (endpoint con slug)."""

    SLUG_PREFIX = "/b/el-corte/admin"

    def test_cancel_redirects_and_cancels_appointment(self):
        apt = self._create_turno()
        response = self.client.post(
            f"{self.SLUG_PREFIX}/turnos/{apt}/cancelar", data={"csrf_token": self._admin_csrf()}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._appointment_row(apt)["status"], "cancelled")

    def test_cancel_json_returns_json_and_cancels(self):
        apt = self._create_turno()
        response = self.client.post(
            f"{self.SLUG_PREFIX}/turnos/{apt}/cancelar",
            data={"csrf_token": self._admin_csrf()},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(self._appointment_row(apt)["status"], "cancelled")

    def test_cancel_without_csrf_rejected(self):
        apt = self._create_turno()
        response = self.client.post(f"{self.SLUG_PREFIX}/turnos/{apt}/cancelar", data={})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self._appointment_row(apt)["status"], "confirmed")


class TestAdminRescheduleWithResource(_AdminLoginBase):
    """Reprogramación de turnos indicando recurso objetivo."""

    def test_reschedule_with_resource_assigns_resource(self):
        resource = database.create_resource_scoped(1, "Silla 1")
        apt = self._create_turno()
        new_date = _next_open_day()
        response = self.client.post(
            f"/admin/turnos/{apt}/reprogramar/con-recurso",
            data={
                "csrf_token": self._admin_csrf(),
                "new_date": new_date,
                "new_time": "15:00",
                "resource_id": str(resource),
            },
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])
        row = self._appointment_row(apt)
        self.assertEqual(row["resource_id"], resource)
        self.assertEqual(row["appointment_date"], new_date)
        self.assertEqual(row["appointment_time"], "15:00")

    def test_reschedule_without_resource_keeps_existing(self):
        resource = database.create_resource_scoped(1, "Silla 1")
        apt = self._create_turno(resource_id=resource)
        new_date = _next_open_day()
        response = self.client.post(
            f"/admin/turnos/{apt}/reprogramar/con-recurso",
            data={"csrf_token": self._admin_csrf(), "new_date": new_date, "new_time": "15:00"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(self._appointment_row(apt)["resource_id"], resource)

    def test_reschedule_with_foreign_resource_rejected(self):
        _make_business_2()
        foreign_resource = database.create_resource_scoped(2, "Silla de Business B")
        apt = self._create_turno()
        new_date = _next_open_day()
        response = self.client.post(
            f"/admin/turnos/{apt}/reprogramar/con-recurso",
            data={
                "csrf_token": self._admin_csrf(),
                "new_date": new_date,
                "new_time": "15:00",
                "resource_id": str(foreign_resource),
            },
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["success"])
        row = self._appointment_row(apt)
        self.assertEqual(row["appointment_date"], _next_open_day())
        self.assertEqual(row["appointment_time"], "09:00")
        self.assertIsNone(row["resource_id"])


class TestAdminFidelizacionRecalcular(_AdminLoginBase):
    """Recálculo de saldos de fidelización desde el admin."""

    def _complete_turno(self):
        apt = self._create_turno()
        response = self.client.post(
            f"/admin/turnos/{apt}/estado",
            data={"csrf_token": self._admin_csrf(), "status": "completed"},
        )
        self.assertEqual(response.status_code, 302)
        return apt

    def _account_row(self):
        rows = self._query("SELECT * FROM loyalty_accounts WHERE business_id = 1")
        return rows[0] if rows else None

    def test_recalculate_restores_balance_from_ledger(self):
        database.update_loyalty_settings_scoped(1, True, 10)
        self._complete_turno()
        account = self._account_row()
        self.assertIsNotNone(account)
        self.assertEqual(account["points_balance"], 10)

        self._exec(
            "UPDATE loyalty_accounts SET points_balance = 999 WHERE id = ?", (account["id"],)
        )

        response = self.client.post(
            "/admin/fidelizacion/recalcular", data={"csrf_token": self._admin_csrf()}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._account_row()["points_balance"], 10)

    def test_rebalance_service_rebuilds_all_accounts(self):
        database.update_loyalty_settings_scoped(1, True, 10)
        self._complete_turno()
        apt2 = self._create_turno(time_="10:00")
        self.client.post(
            f"/admin/turnos/{apt2}/estado",
            data={"csrf_token": self._admin_csrf(), "status": "completed"},
        )
        account_ids = [
            r["id"] for r in self._query("SELECT id FROM loyalty_accounts WHERE business_id = 1")
        ]
        for account_id in account_ids:
            self._exec(
                "UPDATE loyalty_accounts SET points_balance = 42 WHERE id = ?", (account_id,)
            )

        result = loyalty.rebalance(1)
        self.assertTrue(result)
        for account_id in account_ids:
            expected = self._query(
                "SELECT COALESCE(SUM(delta), 0) AS total FROM points_ledger WHERE account_id = ?",
                (account_id,),
            )[0]["total"]
            self.assertNotEqual(
                self._query(
                    "SELECT points_balance FROM loyalty_accounts WHERE id = ?", (account_id,)
                )[0]["points_balance"],
                42,
            )
            self.assertEqual(
                self._query(
                    "SELECT points_balance FROM loyalty_accounts WHERE id = ?", (account_id,)
                )[0]["points_balance"],
                expected,
            )


class TestAdminInteligenciaPages(_AdminLoginBase):
    """Páginas de inteligencia: preguntas frecuentes y oportunidades."""

    def _seed_analytics(self, question, count=5, needs_human=2):
        self._exec(
            """
            INSERT INTO conversation_analytics
                (business_id, question_hash, question_text, count, needs_human_count)
            VALUES (1, ?, ?, ?, ?)
            """,
            (hashlib.sha1(question.encode()).hexdigest(), question, count, needs_human),
        )

    def test_inteligencia_shows_frequent_questions(self):
        self._seed_analytics("¿Cuánto cuesta el corte?")
        response = self.client.get("/admin/inteligencia")
        self.assertEqual(response.status_code, 200)
        self.assertIn("¿Cuánto cuesta el corte?", response.text)
        self.assertIn("needs-human-badge", response.text)

    def test_oportunidades_shows_question_without_knowledge(self):
        self._seed_analytics("¿Hacen cortes a domicilio?")
        response = self.client.get("/admin/inteligencia/oportunidades")
        self.assertEqual(response.status_code, 200)
        self.assertIn("¿Hacen cortes a domicilio?", response.text)

    def test_oportunidad_hidden_when_knowledge_exists(self):
        self._seed_analytics("¿Cuánto cuesta el corte?")
        create_knowledge_scoped(1, "faq", "¿Cuánto cuesta el corte?", "1000", "", None)
        response = self.client.get("/admin/inteligencia/oportunidades")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("¿Cuánto cuesta el corte?", response.text)


class TestAdminSlugRoutes(_AdminLoginBase):
    """Rutas ``/b/<slug>/admin/...`` ejecutan ``_check_route_slug(slug)``."""

    def test_slug_pages_cover_route_slug_check(self):
        for path in (
            "/b/el-corte/admin/recursos",
            "/b/el-corte/admin/conocimiento",
            "/b/el-corte/admin/conversaciones",
            "/b/el-corte/admin/conversaciones/1",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertIn(response.status_code, (200, 302), path)

    def test_slug_mismatch_aborts_404(self):
        """Si el negocio resuelto no coincide con el slug de la URL, 404."""
        import app as application

        fake_business = {"id": 1, "name": "El Corte", "slug": "otro-slug"}
        with mock.patch.object(application, "resolve_business", lambda slug=None: fake_business):
            response = self.client.get("/b/el-corte/admin/recursos")
        self.assertEqual(response.status_code, 404)

    def test_slug_settings_requires_login(self):
        """Sin sesión, la ruta con slug redirige al login (no filtra datos)."""
        anonymous = self.app.test_client()
        response = anonymous.post("/b/el-corte/admin/configuracion", data={})
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])


class TestAdminCsrfRejections(_AdminLoginBase):
    """Cada acción admin rechaza un POST sin CSRF antes de tocar datos."""

    def _post_without_csrf(self, path, *, json_request=False):
        headers = {"Accept": "application/json"} if json_request else {}
        return self.client.post(path, data={}, headers=headers)

    def test_post_endpoints_reject_missing_csrf(self):
        cases = [
            ("/admin/servicios/guardar", False),
            ("/admin/servicios/1/estado", False),
            ("/admin/horarios/guardar", False),
            ("/b/el-corte/admin/turnos/1/cancelar", True),
            ("/admin/turnos/1/estado", True),
            ("/admin/turnos/1/reprogramar", True),
            ("/admin/turnos/1/reprogramar", False),
            ("/admin/turnos/1/reprogramar/con-recurso", True),
            ("/admin/turnos/1/reprogramar/con-recurso", False),
            ("/admin/turnos/crear", False),
            ("/admin/usuarios/1/rol", False),
            ("/admin/usuarios/1/revocar", False),
            ("/admin/usuarios/invitar-enlace", False),
            ("/admin/fidelizacion/configuracion", False),
            ("/b/el-corte/admin/fidelizacion/1/ajustar", False),
            ("/admin/fidelizacion/recalcular", False),
            ("/admin/fidelizacion/recompensas/1/estado", False),
            ("/admin/recursos/crear", False),
            ("/admin/recursos/1/estado", False),
            ("/admin/conocimiento/crear", False),
            ("/admin/conocimiento/1/editar", False),
            ("/admin/conocimiento/1/eliminar", False),
            ("/admin/conversaciones/1/resolver", False),
            ("/admin/conversaciones/1/estado", False),
            ("/admin/dominios/agregar", False),
            ("/admin/dominios/1/rotar-token", False),
            ("/admin/dominios/1/verificar", False),
            ("/admin/dominios/1/tls", False),
            ("/admin/dominios/1/activar", False),
            ("/admin/dominios/1/desactivar", False),
            ("/admin/dominios/1/revocar", False),
            ("/admin/dominios/1/principal", False),
        ]
        for path, json_request in cases:
            with self.subTest(path=path, json=json_request):
                response = self._post_without_csrf(path, json_request=json_request)
                self.assertEqual(response.status_code, 400, path)

    def test_domain_actions_rate_limited(self):
        """Con CSRF válido pero límite agotado, las acciones devuelven 429."""
        csrf = self._admin_csrf()
        with mock.patch("routes.business_domains._is_request_allowed", return_value=False):
            for path in (
                "/admin/dominios/1/rotar-token",
                "/admin/dominios/1/verificar",
                "/admin/dominios/1/tls",
            ):
                with self.subTest(path=path):
                    response = self.client.post(path, data={"csrf_token": csrf})
                    self.assertEqual(response.status_code, 429, path)


class TestAdminBusinessSettingsValidation(_AdminLoginBase):
    """Validaciones numéricas del formulario de configuración general."""

    def _post_settings(self, **overrides):
        data = {
            "csrf_token": self._admin_csrf(),
            "business_name": "El Corte",
            "business_type": "Peluquería",
            "business_initials": "EC",
            "timezone": "UTC",
            "slot_duration": "30",
            "break_between_slots": "0",
        }
        data.update(overrides)
        return self.client.post("/admin/configuracion", data=data)

    def _assert_config_error(self, response):
        self.assertEqual(response.status_code, 302)
        self.assertIn("config_error", response.headers["Location"])

    def test_slot_duration_non_numeric_reports_error(self):
        self._assert_config_error(self._post_settings(slot_duration="abc"))

    def test_slot_duration_below_minimum_reports_error(self):
        self._assert_config_error(self._post_settings(slot_duration="0"))

    def test_break_between_slots_non_numeric_reports_error(self):
        self._assert_config_error(self._post_settings(break_between_slots="x"))


class TestAdminManualAppointmentValidation(_AdminLoginBase):
    """Validaciones del alta manual de turnos desde el panel."""

    def _create(self, *, json_request=False, **overrides):
        data = {
            "csrf_token": self._admin_csrf(),
            "customer_name": "Cliente Manual",
            "phone": "3838439001",
            "service_name": "Corte",
            "appointment_date": _next_open_day(),
            "appointment_time": "09:00",
        }
        data.update(overrides)
        headers = {"Accept": "application/json"} if json_request else {}
        return self.client.post("/admin/turnos/crear", data=data, headers=headers)

    def test_missing_required_fields_are_rejected(self):
        for field in (
            "customer_name",
            "phone",
            "service_name",
            "appointment_date",
            "appointment_time",
        ):
            with self.subTest(field=field):
                response = self._create(json_request=True, **{field: ""})
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.get_json()["success"])

    def test_html_error_redirects_with_message(self):
        response = self._create(customer_name="")
        self.assertEqual(response.status_code, 302)
        self.assertIn("error_message", response.headers["Location"])

    def test_unknown_service_is_rejected(self):
        response = self._create(service_name="Servicio inexistente")
        self.assertEqual(response.status_code, 302)
        self.assertIn("error_message", response.headers["Location"])

    def test_unknown_resource_is_rejected(self):
        response = self._create(resource_id="999999")
        self.assertEqual(response.status_code, 302)
        self.assertIn("error_message", response.headers["Location"])

    def test_inactive_resource_is_rejected(self):
        resource_id = database.create_resource_scoped(1, "Silla inactiva")
        database.set_resource_active_scoped(resource_id, 1, False)
        response = self._create(resource_id=str(resource_id))
        self.assertEqual(response.status_code, 302)
        self.assertIn("error_message", response.headers["Location"])

    def test_non_numeric_resource_id_is_ignored(self):
        response = self._create(resource_id="no-es-un-id")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])


if __name__ == "__main__":
    unittest.main()
