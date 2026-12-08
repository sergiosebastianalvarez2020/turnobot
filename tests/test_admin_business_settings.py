import re
import tempfile
import unittest
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

import app as application
import database.database as database

pytestmark = pytest.mark.no_pg


class TestAdminBusinessSettings(unittest.TestCase):
    def setUp(self):
        application.rate_limit_state.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"
        database.init_database()

        self.client = application.app.test_client()
        # El login ya NO acepta ADMIN_PASSWORD_HASH: se provisiona un owner real
        # con credenciales conocidas y se neutraliza la credencial estatica.
        from database.seed_auth import provision_owner_from_bootstrap

        self._owner_email = "owner@test.local"
        self._owner_password = "correcta"
        provision_owner_from_bootstrap(
            1, self._owner_email, generate_password_hash(self._owner_password)
        )

        self.original_hash = application.ADMIN_PASSWORD_HASH
        self.original_password = application.ADMIN_PASSWORD
        application.ADMIN_PASSWORD_HASH = None
        application.ADMIN_PASSWORD = None

        login_page = self.client.get("/login")
        self.csrf_token = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)
        response = self.client.post(
            "/login",
            data={
                "email": self._owner_email,
                "password": self._owner_password,
                "csrf_token": self.csrf_token,
            },
        )
        self.assertEqual(response.status_code, 302)
        # El login regenera el CSRF (anti session-fixation): se relee tras el login.
        admin_page = self.client.get("/admin")
        self.csrf_token = re.search(r'name="csrf_token" value="([^"]+)"', admin_page.text).group(1)

    def tearDown(self):
        application.ADMIN_PASSWORD_HASH = self.original_hash
        application.ADMIN_PASSWORD = self.original_password
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def _post_config(self, **overrides):
        data = {
            "csrf_token": self.csrf_token,
            "business_name": "Studio Bella",
            "business_type": "Estudio de belleza",
            "business_initials": "SB",
            "business_description": "Atención personalizada",
            "timezone": "UTC",
            "notifications_enabled": "1",
            "notification_email": "",
            "slot_duration": "30",
            "break_between_slots": "0",
        }
        data.update(overrides)
        return self.client.post("/admin/configuracion", data=data)

    def test_administrador_puede_guardar_configuracion_valida(self):
        response = self.client.post(
            "/admin/configuracion",
            data={
                "csrf_token": self.csrf_token,
                "business_name": "Studio Bella",
                "business_type": "Estudio de belleza",
                "business_initials": "SB",
                "business_description": "Atención personalizada",
                "timezone": "UTC",
            },
        )

        self.assertEqual(response.status_code, 302)
        settings = database.get_business_settings()
        self.assertEqual(settings["business_name"], "Studio Bella")
        self.assertEqual(settings["business_type"], "Estudio de belleza")
        self.assertEqual(settings["business_initials"], "SB")
        self.assertEqual(settings["business_description"], "Atención personalizada")
        self.assertEqual(settings["timezone"], "UTC")

    def test_timezone_invalido_no_se_guarda(self):
        before = dict(database.get_business_settings())

        response = self.client.post(
            "/admin/configuracion",
            data={
                "csrf_token": self.csrf_token,
                "business_name": "Cambio inválido",
                "business_type": "Negocio",
                "business_initials": "CI",
                "business_description": "No debe guardarse",
                "timezone": "Zona/NoExiste",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(dict(database.get_business_settings()), before)

    def test_campos_obligatorios_invalidos_no_se_guardan(self):
        before = dict(database.get_business_settings())

        response = self.client.post(
            "/admin/configuracion",
            data={
                "csrf_token": self.csrf_token,
                "business_name": "",
                "business_type": "",
                "business_initials": "",
                "business_description": "No debe guardarse",
                "timezone": "UTC",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(dict(database.get_business_settings()), before)

    def test_slot_duration_se_guarda_con_logo_local_sin_enviar_logo(self):
        from services import visual_identity as vi

        vi.save_identity(1, {"logo_url": "/media/business_1/logo_test.png"})

        response = self._post_config(slot_duration="30")

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("config_error", response.headers["Location"])
        settings = database.get_business_settings_scoped(1)
        self.assertEqual(settings["slot_duration"], 30)
        self.assertEqual(settings["logo_url"], "/media/business_1/logo_test.png")
        config, _locked = vi.load_identity(1)
        self.assertEqual(config["logo_url"], "/media/business_1/logo_test.png")

    def test_formulario_sin_logo_url_conserva_logo_existente(self):
        connection = database.get_connection()
        try:
            connection.execute(
                "UPDATE business_settings SET logo_url = ? WHERE business_id = ?",
                ("/media/business_1/logo_legacy.png", 1),
            )
            connection.commit()
        finally:
            connection.close()

        response = self._post_config(business_name="Studio Actualizado")

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("config_error", response.headers["Location"])
        settings = database.get_business_settings_scoped(1)
        self.assertEqual(settings["business_name"], "Studio Actualizado")
        self.assertEqual(settings["logo_url"], "/media/business_1/logo_legacy.png")

    def test_logo_local_media_aceptado_si_se_envia(self):
        response = self._post_config(logo_url="/media/business_1/logo_otro.png")

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("config_error", response.headers["Location"])
        settings = database.get_business_settings_scoped(1)
        self.assertEqual(settings["logo_url"], "/media/business_1/logo_otro.png")

    def test_sin_fila_de_settings_no_reporta_exito(self):
        connection = database.get_connection()
        try:
            connection.execute("DELETE FROM business_settings WHERE business_id = ?", (1,))
            connection.commit()
        finally:
            connection.close()

        response = self._post_config()

        self.assertEqual(response.status_code, 302)
        location = response.headers["Location"]
        self.assertIn("config_error", location)
        self.assertNotIn("config_message", location)
        self.assertIsNone(database.get_business_settings_scoped(1))

    def test_update_business_settings_scoped_devuelve_false_sin_fila(self):
        connection = database.get_connection()
        try:
            connection.execute("DELETE FROM business_settings WHERE business_id = ?", (1,))
            connection.commit()
        finally:
            connection.close()

        updated = database.update_business_settings_scoped(1, "X", "Y", "Z", "", "UTC")

        self.assertFalse(updated)

    def test_configuracion_de_un_negocio_no_afecta_a_otro(self):
        other = database.create_business_with_owner(
            "Otro Negocio", "otro@test.local", password="clave-segura-123", slug="otro-negocio"
        )
        other_id = other["business_id"]
        before = dict(database.get_business_settings_scoped(other_id))

        response = self._post_config(business_name="Studio Cambiado", slot_duration="45")

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("config_error", response.headers["Location"])
        self.assertEqual(
            database.get_business_settings_scoped(1)["business_name"], "Studio Cambiado"
        )
        self.assertEqual(dict(database.get_business_settings_scoped(other_id)), before)


if __name__ == "__main__":
    unittest.main()
