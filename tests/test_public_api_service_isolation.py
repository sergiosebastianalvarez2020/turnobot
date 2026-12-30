"""Aislamiento multi-tenant de la API publica (negocio A vs negocio B).

Ejecuta contra PostgreSQL mediante `tests._pg_compat.PostgreSQLTestCase`: cada test
recibe una base `turnobot_test_<uuid>` desechable con la semilla estandar. No hay swap
de `DATABASE_PATH` ni SQLite; el aislamiento entre tests es el de la base temporal.
El `INSERT OR REPLACE` de SQLite se portó a `INSERT ... ON CONFLICT (id) DO UPDATE`
(su equivalente exacto), y las asignaciones booleanas `active = 1` / `is_open = 0`
se conservan tal cual para cubrir la adaptacion del seam a `TRUE` / `FALSE`.
"""

import hashlib
import secrets
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import app as application
import database.database as database
from services.legal_acceptance import TERMS_VERSION
from tests._pg_compat import PostgreSQLTestCase

ZONA_HORARIA = ZoneInfo("America/Argentina/Buenos_Aires")


def next_open_day():
    date = datetime.now(ZONA_HORARIA).date() + timedelta(days=1)
    while date.weekday() == 6:
        date += timedelta(days=1)
    return date.isoformat()


def fmt_time(value):
    """Normaliza la columna TIME a 'HH:MM' para la asercion.

    SQLite la devuelve como TEXT y PostgreSQL como `datetime.time`; la comparacion
    es la misma en ambos backends una vez normalizada.
    """
    if isinstance(value, str):
        return value
    return value.strftime("%H:%M")


class TestPublicApiServiceIsolation(unittest.TestCase, PostgreSQLTestCase):
    def setUp(self):
        application.rate_limit_state.clear()
        # `self.client` lo aporta la fixture `client`: app y base temporal propias
        # de este test. Sin ella los 84 tests comparten la base de sesion y el
        # aislamiento entre clases (y entre tests) es inexistente, que es justo
        # lo que este archivo verifica por otra via.
        self._app_context = self.app.app_context()
        self._app_context.push()
        self.addCleanup(self._app_context.pop)

        self._execute("UPDATE businesses SET name = 'Business A', slug = 'business-a' WHERE id = 1")
        self._execute(
            "INSERT INTO businesses (id, name, slug) VALUES (2, 'Business B', 'business-b')"
        )
        self._execute(
            "INSERT INTO services (business_id, name, price, duration, active) "
            "VALUES (2, 'Servicio B', 15000, 30, 1)"
        )
        self._execute(
            "INSERT INTO weekly_schedules "
            "(business_id, day_of_week, is_open, morning_start, morning_end, afternoon_start, afternoon_end) "
            "VALUES (2, 0, 1, '09:00', '13:00', '15:00', '19:00')"
        )
        self._execute(
            "INSERT INTO weekly_schedules "
            "(business_id, day_of_week, is_open, morning_start, morning_end, afternoon_start, afternoon_end) "
            "VALUES (2, 1, 1, '09:00', '13:00', '15:00', '19:00')"
        )
        self._execute(
            "INSERT INTO weekly_schedules "
            "(business_id, day_of_week, is_open, morning_start, morning_end, afternoon_start, afternoon_end) "
            "VALUES (2, 2, 1, '09:00', '13:00', '15:00', '19:00')"
        )
        self._execute(
            "INSERT INTO weekly_schedules "
            "(business_id, day_of_week, is_open, morning_start, morning_end, afternoon_start, afternoon_end) "
            "VALUES (2, 3, 1, '09:00', '13:00', '15:00', '19:00')"
        )
        self._execute(
            "INSERT INTO weekly_schedules "
            "(business_id, day_of_week, is_open, morning_start, morning_end, afternoon_start, afternoon_end) "
            "VALUES (2, 4, 1, '09:00', '13:00', '15:00', '19:00')"
        )
        self._execute(
            "INSERT INTO weekly_schedules "
            "(business_id, day_of_week, is_open, morning_start, morning_end, afternoon_start, afternoon_end) "
            "VALUES (2, 5, 1, '09:00', '13:00', '15:00', '19:00')"
        )
        self._execute(
            "INSERT INTO weekly_schedules "
            "(business_id, day_of_week, is_open, morning_start, morning_end, afternoon_start, afternoon_end) "
            "VALUES (2, 6, 1, '09:00', '13:00', '15:00', '19:00')"
        )

        self.valid_date = next_open_day()
        self._management_tokens = {}

    @staticmethod
    def _execute(sql, params=None):
        connection = database.get_connection()
        try:
            connection.execute(sql, params or ())
            connection.commit()
        finally:
            connection.close()

    @staticmethod
    def _query(sql, params=None):
        connection = database.get_connection()
        try:
            return connection.execute(sql, params or ()).fetchall()
        finally:
            connection.close()

    def _insert_confirmed_appointment(
        self, name, phone, business_id, appointment_time="09:00", duration=30
    ):
        hours, minutes = map(int, appointment_time.split(":"))
        end_minutes = (hours * 60 + minutes + duration) % (24 * 60)
        appointment_end = f"{end_minutes // 60:02d}:{end_minutes % 60:02d}"
        management_token = secrets.token_urlsafe(32)
        management_token_hash = hashlib.sha256(management_token.encode("utf-8")).hexdigest()
        self._execute(
            "INSERT INTO appointments (customer_name, phone, service, appointment_date, appointment_time, appointment_end, duration, status, business_id, management_token_hash) VALUES (%s, %s, %s, %s, %s, %s, %s, 'confirmed', %s, %s)",
            (
                name,
                phone,
                "Servicio",
                self.valid_date,
                appointment_time,
                appointment_end,
                duration,
                business_id,
                management_token_hash,
            ),
        )
        appointment_id = self._query(
            "SELECT id FROM appointments WHERE customer_name = %s AND phone = %s AND business_id = %s ORDER BY id DESC LIMIT 1",
            (name, phone, business_id),
        )[0]["id"]
        self._management_tokens[appointment_id] = management_token
        return appointment_id

    def _token(self, appointment_id):
        return self._management_tokens[appointment_id]

    @staticmethod
    def _foreign_token():
        return secrets.token_urlsafe(32)

    def _business(self, business_id):
        return {
            1: {"id": 1, "name": "El Corte", "slug": "el-corte"},
            2: {"id": 2, "name": "Business B", "slug": "business-b"},
        }[business_id]

    def test_api_servicios_business_a_ve_solo_sus_servicios(self):
        with patch.object(application, "resolve_business", return_value=self._business(1)):
            response = self.client.get("/api/servicios")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        nombres = {item["nombre"] for item in data["servicios"]}
        self.assertEqual(nombres, {"Corte", "Corte + barba", "Barba"})

    def test_api_servicios_business_b_ve_solo_sus_servicios(self):
        with patch.object(application, "resolve_business", return_value=self._business(2)):
            response = self.client.get("/api/servicios")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        nombres = {item["nombre"] for item in data["servicios"]}
        self.assertEqual(nombres, {"Servicio B"})

    def test_api_servicios_business_a_no_recibe_servicios_de_b(self):
        with patch.object(application, "resolve_business", return_value=self._business(1)):
            response = self.client.get("/api/servicios")
        data = response.get_json()
        self.assertNotIn("Servicio B", {item["nombre"] for item in data["servicios"]})

    def test_api_servicios_business_b_no_recibe_servicios_de_a(self):
        with patch.object(application, "resolve_business", return_value=self._business(2)):
            response = self.client.get("/api/servicios")
        data = response.get_json()
        self.assertNotIn("Corte", {item["nombre"] for item in data["servicios"]})
        self.assertNotIn("Corte + barba", {item["nombre"] for item in data["servicios"]})
        self.assertNotIn("Barba", {item["nombre"] for item in data["servicios"]})

    def test_api_turnos_business_a_ve_solo_sus_turnos(self):
        app_a = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.get(
            "/b/business-a/api/turnos?nombre=Cliente+A&telefono=111111111"
            f"&management_token={self._token(app_a)}"
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(len(data["turnos"]), 1)
        self.assertEqual(data["turnos"][0]["customer_name"], "Cliente A")

    def test_api_turnos_business_b_ve_solo_sus_turnos(self):
        self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        app_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.get(
            "/b/business-b/api/turnos?nombre=Cliente+B&telefono=222222222"
            f"&management_token={self._token(app_b)}"
        )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(len(data["turnos"]), 1)
        self.assertEqual(data["turnos"][0]["customer_name"], "Cliente B")

    def test_api_turnos_no_cruza_de_a_a_b(self):
        """Con su token, B no es visible desde el tenant de A (P2-01)."""
        app_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.get(
            "/b/business-a/api/turnos?nombre=Cliente+B&telefono=222222222"
            f"&management_token={self._token(app_b)}"
        )

        # El tenant lo resuelve el slug (A, id=1): el token de B no autoriza.
        self.assertEqual(response.status_code, 401)
        data = response.get_json()
        self.assertEqual(data.get("code"), "verification_required")
        body = response.get_data(as_text=True)
        self.assertNotIn("Cliente B", body)
        self.assertNotIn("222222222", body)

    def test_api_turnos_no_cruza_de_b_a_a(self):
        """Con su token, A no es visible desde el tenant de B (P2-01)."""
        app_a = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.get(
            "/b/business-b/api/turnos?nombre=Cliente+A&telefono=111111111"
            f"&management_token={self._token(app_a)}"
        )

        # El tenant lo resuelve el slug (B, id=2): el token de A no autoriza.
        self.assertEqual(response.status_code, 401)
        data = response.get_json()
        self.assertEqual(data.get("code"), "verification_required")
        body = response.get_data(as_text=True)
        self.assertNotIn("Cliente A", body)
        self.assertNotIn("111111111", body)

    def test_api_turnos_cambiar_telefono_no_cruza_de_business(self):
        """Cambiar el teléfono no cruza de negocio: el token de B no autoriza en A."""
        app_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.get(
            "/b/business-a/api/turnos?nombre=Cliente+B&telefono=222222222"
            f"&management_token={self._token(app_b)}"
        )

        # El tenant es el del slug (A, id=1): el token de B (negocio 2) no
        # autoriza y no se expone el turno de B.
        self.assertEqual(response.status_code, 401)
        data = response.get_json()
        self.assertEqual(data.get("code"), "verification_required")
        body = response.get_data(as_text=True)
        self.assertNotIn("Cliente B", body)
        self.assertNotIn("222222222", body)

    def test_api_turnos_cambiar_nombre_no_cruza_de_business(self):
        """Cambiar el nombre no cruza de negocio: el token de B no autoriza en A."""
        app_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.get(
            "/b/business-a/api/turnos?nombre=Cliente+B&telefono=222222222"
            f"&management_token={self._token(app_b)}"
        )

        # El tenant es el del slug (A, id=1): el token de B (negocio 2) no
        # autoriza y no se expone el turno de B.
        self.assertEqual(response.status_code, 401)
        data = response.get_json()
        self.assertEqual(data.get("code"), "verification_required")
        body = response.get_data(as_text=True)
        self.assertNotIn("Cliente B", body)
        self.assertNotIn("222222222", body)

    def test_api_turnos_business_id_artificial_no_cambia_el_tenant(self):
        """El business_id de la query no cambia el tenant del slug (P2-01)."""
        app_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.get(
            "/b/business-a/api/turnos?nombre=Cliente+B&telefono=222222222&business_id=2"
            f"&management_token={self._token(app_b)}"
        )

        # Si el business_id artificial sí cambiara el tenant, el token de B
        # autorizaría y expondría el turno: la 401 prueba que no escala.
        self.assertEqual(response.status_code, 401)
        data = response.get_json()
        self.assertEqual(data.get("code"), "verification_required")
        body = response.get_data(as_text=True)
        self.assertNotIn("Cliente B", body)
        self.assertNotIn("222222222", body)

    def test_api_turnos_slug_inexistente_devuelve_404_sin_fallback(self):
        self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.get(
            "/b/slug-inexistente/api/turnos?nombre=Cliente+A&telefono=111111111"
        )

        self.assertEqual(response.status_code, 404)

    def test_api_turnos_legacy_continua_funcionando(self):
        """El endpoint legacy exige el management_token (P2-01)."""
        app_a = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.get(
            f"/api/turnos?nombre=Cliente+A&telefono=111111111&management_token={self._token(app_a)}"
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(len(response.get_json()["turnos"]), 1)

    def test_api_turnos_el_corte_continua_funcionando(self):
        """El slug 'el-corte' sigue exigiendo token y respondiendo 200 (P2-01)."""
        app_a = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        self._execute("UPDATE businesses SET name = 'El Corte', slug = 'el-corte' WHERE id = 1")

        response = self.client.get(
            "/b/el-corte/api/turnos?nombre=Cliente+A&telefono=111111111"
            f"&management_token={self._token(app_a)}"
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])

    def test_api_turnos_dos_requests_consecutivos_mantienen_tenant(self):
        """Cada request usa su token; el tenant se mantiene por slug (P2-01)."""
        app_a = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        app_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response_a = self.client.get(
            "/b/business-a/api/turnos?nombre=Cliente+A&telefono=111111111"
            f"&management_token={self._token(app_a)}"
        )
        response_b = self.client.get(
            "/b/business-b/api/turnos?nombre=Cliente+B&telefono=222222222"
            f"&management_token={self._token(app_b)}"
        )

        self.assertEqual(response_a.status_code, 200)
        self.assertEqual(response_b.status_code, 200)
        self.assertEqual(response_a.get_json()["turnos"][0]["customer_name"], "Cliente A")
        self.assertEqual(response_b.get_json()["turnos"][0]["customer_name"], "Cliente B")

    def test_api_turnos_mantiene_estructura_json_y_validaciones(self):
        response = self.client.get("/b/business-a/api/turnos")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El nombre es obligatorio.")

        response = self.client.get("/b/business-a/api/turnos?nombre=Cliente+A")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.get_json()["error"], "El teléfono es obligatorio para consultar tus turnos."
        )

    def _reservation_payload(self, service, name="Cliente", phone="123456789", **extra):
        payload = {
            "nombre": name,
            "telefono": phone,
            "servicio": service,
            "fecha": self.valid_date,
            "hora": "09:00",
            "terms_accepted": True,
            "terms_version": TERMS_VERSION,
        }
        payload.update(extra)
        return payload

    def test_api_reservar_scoped_business_a_crea_turno_propio(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", name="Cliente A")
        )

        self.assertEqual(response.status_code, 201)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertIn("appointment_id", data)
        self.assertEqual(
            self._query(
                "SELECT business_id FROM appointments WHERE id = %s", (data["appointment_id"],)
            )[0][0],
            1,
        )

    def test_api_reservar_scoped_business_b_crea_turno_propio(self):
        response = self.client.post(
            "/b/business-b/api/reservar",
            json=self._reservation_payload("Servicio B", name="Cliente B", phone="987654321"),
        )

        self.assertEqual(response.status_code, 201)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(
            self._query(
                "SELECT business_id FROM appointments WHERE id = %s", (data["appointment_id"],)
            )[0][0],
            2,
        )

    def test_api_reservar_scoped_rechaza_servicio_de_otro_business(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Servicio B")
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El servicio seleccionado no es válido.")
        self.assertEqual(self._query("SELECT COUNT(*) FROM appointments")[0][0], 0)

    def test_api_reservar_scoped_business_b_rechaza_servicio_de_a(self):
        response = self.client.post(
            "/b/business-b/api/reservar", json=self._reservation_payload("Corte")
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El servicio seleccionado no es válido.")
        self.assertEqual(self._query("SELECT COUNT(*) FROM appointments")[0][0], 0)

    def test_api_reservar_business_id_json_no_cambia_el_tenant(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", business_id=2)
        )

        self.assertEqual(response.status_code, 201)
        data = response.get_json()
        self.assertEqual(
            self._query(
                "SELECT business_id FROM appointments WHERE id = %s", (data["appointment_id"],)
            )[0][0],
            1,
        )

    def test_api_reservar_precio_del_cliente_no_controla_backend(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", precio=0)
        )

        self.assertEqual(response.status_code, 201)
        data = response.get_json()
        appointment = self._query(
            "SELECT business_id, service FROM appointments WHERE id = %s", (data["appointment_id"],)
        )[0]
        self.assertEqual(appointment["business_id"], 1)
        self.assertEqual(appointment["service"], "Corte")

    def test_api_reservar_duracion_del_cliente_no_controla_backend(self):
        response = self.client.post(
            "/b/business-b/api/reservar", json=self._reservation_payload("Servicio B", duracion=1)
        )

        self.assertEqual(response.status_code, 201)
        data = response.get_json()
        appointment = self._query(
            "SELECT business_id, service FROM appointments WHERE id = %s", (data["appointment_id"],)
        )[0]
        self.assertEqual(appointment["business_id"], 2)
        self.assertEqual(appointment["service"], "Servicio B")

    def test_api_reservar_misma_hora_permitida_entre_businesses(self):
        response_a = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", name="Cliente A")
        )
        response_b = self.client.post(
            "/b/business-b/api/reservar",
            json=self._reservation_payload("Servicio B", name="Cliente B"),
        )

        self.assertEqual(response_a.status_code, 201)
        self.assertEqual(response_b.status_code, 201)

    def test_api_reservar_doble_reserva_mismo_business_continua_bloqueada(self):
        payload_a = self._reservation_payload("Corte", name="Cliente A")
        response_first = self.client.post("/b/business-a/api/reservar", json=payload_a)
        response_second = self.client.post(
            "/b/business-a/api/reservar",
            json=self._reservation_payload("Corte", name="Cliente A 2", phone="987654321"),
        )

        self.assertEqual(response_first.status_code, 201)
        self.assertEqual(response_second.status_code, 400)
        self.assertEqual(response_second.get_json()["reason"], "occupied")

    def test_api_reservar_slug_inexistente_devuelve_404_y_no_crea_turno(self):
        response = self.client.post(
            "/b/slug-inexistente/api/reservar", json=self._reservation_payload("Corte")
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self._query("SELECT COUNT(*) FROM appointments")[0][0], 0)

    def test_api_reservar_el_corte_scoped_continua_funcionando(self):
        self._execute("UPDATE businesses SET name = 'El Corte', slug = 'el-corte' WHERE id = 1")
        response = self.client.post(
            "/b/el-corte/api/reservar", json=self._reservation_payload("Corte")
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["success"])

    def test_api_reservar_dos_requests_consecutivos_no_contaminan_tenant(self):
        response_a = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", name="Cliente A")
        )
        response_b = self.client.post(
            "/b/business-b/api/reservar",
            json=self._reservation_payload("Servicio B", name="Cliente B"),
        )

        self.assertEqual(response_a.status_code, 201)
        self.assertEqual(response_b.status_code, 201)
        rows = self._query("SELECT customer_name, business_id FROM appointments ORDER BY id")
        self.assertEqual(
            [(row["customer_name"], row["business_id"]) for row in rows],
            [("Cliente A", 1), ("Cliente B", 2)],
        )

    def test_api_reservar_estructura_y_razones_de_error_compatibles(self):
        response = self.client.post(
            "/b/business-a/api/reservar",
            json=self._reservation_payload("Corte", fecha="fecha-invalida"),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["reason"], "invalid_date")

        response = self.client.post(
            "/b/business-a/api/reservar",
            json=self._reservation_payload("Corte", hora="hora-invalida"),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["reason"], "invalid_time")

    def test_api_reservar_nombre_corto_devuelve_error_de_validacion(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", name="A")
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["reason"], "invalid_name")
        self.assertEqual(self._query("SELECT COUNT(*) FROM appointments")[0][0], 0)

    def test_api_reservar_telefono_corto_devuelve_error_de_validacion(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", phone="123")
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["reason"], "invalid_phone")
        self.assertEqual(self._query("SELECT COUNT(*) FROM appointments")[0][0], 0)

    def test_api_cancelar_business_a_cancela_su_turno(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-a/api/cancelar",
            json={
                "appointment_id": appointment_id,
                "telefono": "111111111",
                "management_token": self._token(appointment_id),
                "customer_name": "Cliente A",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "cancelled",
        )

    def test_api_cancelar_business_b_cancela_su_turno(self):
        appointment_id = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.post(
            "/b/business-b/api/cancelar",
            json={
                "appointment_id": appointment_id,
                "telefono": "222222222",
                "management_token": self._token(appointment_id),
                "customer_name": "Cliente B",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "cancelled",
        )

    def test_api_cancelar_business_a_no_cancela_turno_de_b(self):
        appointment_id = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.post(
            "/b/business-a/api/cancelar",
            json={
                "appointment_id": appointment_id,
                "telefono": "222222222",
                "management_token": self._token(appointment_id),
                "customer_name": "Cliente B",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "confirmed",
        )

    def test_api_cancelar_business_b_no_cancela_turno_de_a(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-b/api/cancelar",
            json={
                "appointment_id": appointment_id,
                "telefono": "111111111",
                "management_token": self._token(appointment_id),
                "customer_name": "Cliente A",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "confirmed",
        )

    def test_api_cancelar_business_id_artificial_no_cambia_tenant(self):
        appointment_id = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.post(
            "/b/business-a/api/cancelar",
            json={
                "appointment_id": appointment_id,
                "telefono": "222222222",
                "management_token": self._token(appointment_id),
                "business_id": 2,
                "customer_name": "Cliente B",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "confirmed",
        )

    def test_api_cancelar_token_incorrecto_no_cancela(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-a/api/cancelar",
            json={
                "appointment_id": appointment_id,
                "telefono": "111111111",
                "management_token": self._foreign_token(),
                "customer_name": "Cliente A",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "confirmed",
        )

    def test_api_cancelar_appointment_id_incorrecto_no_cancela_otro(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-a/api/cancelar",
            json={
                "appointment_id": appointment_id + 999,
                "telefono": "111111111",
                "management_token": self._token(appointment_id),
                "customer_name": "Cliente A",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "confirmed",
        )

    def test_api_cancelar_turno_ya_cancelado_conserva_comportamiento(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        payload = {
            "appointment_id": appointment_id,
            "telefono": "111111111",
            "management_token": self._token(appointment_id),
            "customer_name": "Cliente A",
        }

        first_response = self.client.post("/b/business-a/api/cancelar", json=payload)
        second_response = self.client.post("/b/business-a/api/cancelar", json=payload)

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 400)
        self.assertFalse(second_response.get_json()["success"])

    def test_api_cancelar_slug_inexistente_devuelve_404_y_no_modifica(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/slug-inexistente/api/cancelar",
            json={
                "appointment_id": appointment_id,
                "telefono": "111111111",
                "customer_name": "Cliente A",
            },
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "confirmed",
        )

    def test_api_cancelar_legacy_continua_funcionando(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/api/cancelar",
            json={
                "appointment_id": appointment_id,
                "telefono": "111111111",
                "management_token": self._token(appointment_id),
                "customer_name": "Cliente A",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])

    def test_api_cancelar_el_corte_scoped_continua_funcionando(self):
        self._execute("UPDATE businesses SET name = 'El Corte', slug = 'el-corte' WHERE id = 1")
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/el-corte/api/cancelar",
            json={
                "appointment_id": appointment_id,
                "telefono": "111111111",
                "management_token": self._token(appointment_id),
                "customer_name": "Cliente A",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])

    def test_api_cancelar_dos_requests_consecutivos_mantienen_tenants(self):
        appointment_a = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        appointment_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response_a = self.client.post(
            "/b/business-a/api/cancelar",
            json={
                "appointment_id": appointment_a,
                "telefono": "111111111",
                "management_token": self._token(appointment_a),
                "customer_name": "Cliente A",
            },
        )
        response_b = self.client.post(
            "/b/business-b/api/cancelar",
            json={
                "appointment_id": appointment_b,
                "telefono": "222222222",
                "management_token": self._token(appointment_b),
                "customer_name": "Cliente B",
            },
        )

        self.assertEqual(response_a.status_code, 200)
        self.assertEqual(response_b.status_code, 200)
        rows = self._query(
            "SELECT business_id, status FROM appointments WHERE id IN (%s, %s) ORDER BY business_id",
            (appointment_a, appointment_b),
        )
        self.assertEqual(
            [(row["business_id"], row["status"]) for row in rows],
            [(1, "cancelled"), (2, "cancelled")],
        )

    def _reschedule_payload(
        self, appointment_id, phone, new_date=None, new_time="10:00", customer_name="", **extra
    ):
        payload = {
            "appointment_id": appointment_id,
            "telefono": phone,
            "nueva_fecha": new_date or self.valid_date,
            "nueva_hora": new_time,
            "customer_name": customer_name,
        }
        payload.update(extra)
        return payload

    def test_api_reprogramar_business_a_mueve_su_turno(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])
        appointment = self._query(
            "SELECT appointment_date, appointment_time, business_id FROM appointments WHERE id = %s",
            (appointment_id,),
        )[0]
        self.assertEqual(fmt_time(appointment["appointment_time"]), "10:00")
        self.assertEqual(appointment["business_id"], 1)

    def test_api_reprogramar_business_b_mueve_su_turno(self):
        appointment_id = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.post(
            "/b/business-b/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "222222222",
                customer_name="Cliente B",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])
        appointment = self._query(
            "SELECT appointment_time, business_id FROM appointments WHERE id = %s",
            (appointment_id,),
        )[0]
        self.assertEqual(fmt_time(appointment["appointment_time"]), "10:00")
        self.assertEqual(appointment["business_id"], 2)

    def test_api_reprogramar_business_a_no_mueve_turno_de_b(self):
        appointment_id = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "222222222",
                customer_name="Cliente B",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reason"], "not_found")
        self.assertEqual(
            fmt_time(
                self._query(
                    "SELECT appointment_time FROM appointments WHERE id = %s", (appointment_id,)
                )[0]["appointment_time"]
            ),
            "09:00",
        )

    def test_api_reprogramar_business_b_no_mueve_turno_de_a(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-b/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reason"], "not_found")

    def test_api_reprogramar_business_id_artificial_no_cambia_tenant(self):
        appointment_id = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "222222222",
                customer_name="Cliente B",
                management_token=self._token(appointment_id),
                business_id=2,
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reason"], "not_found")

    def test_api_reprogramar_appointment_id_ajeno_no_cruza_tenant(self):
        appointment_a = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        appointment_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_b,
                "222222222",
                customer_name="Cliente B",
                management_token=self._token(appointment_b),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reason"], "not_found")
        self.assertEqual(
            fmt_time(
                self._query(
                    "SELECT appointment_time FROM appointments WHERE id = %s", (appointment_a,)
                )[0]["appointment_time"]
            ),
            "09:00",
        )

    def test_api_reprogramar_token_ajeno_no_cruza_tenant(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "222222222",
                customer_name="Cliente A",
                management_token=self._foreign_token(),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reason"], "not_found")

    def test_api_reprogramar_horario_ocupado_en_a_bloquea_a(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        self._insert_confirmed_appointment("Otro A", "333333333", 1, appointment_time="10:00")

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reason"], "occupied")

    def test_api_reprogramar_horario_ocupado_en_b_no_bloquea_a(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])

    def test_api_reprogramar_misma_hora_permitida_entre_businesses(self):
        appointment_a = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        appointment_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response_a = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_a,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_a),
            ),
        )
        response_b = self.client.post(
            "/b/business-b/api/reprogramar",
            json=self._reschedule_payload(
                appointment_b,
                "222222222",
                customer_name="Cliente B",
                management_token=self._token(appointment_b),
            ),
        )

        self.assertTrue(response_a.get_json()["success"])
        self.assertTrue(response_b.get_json()["success"])

    def test_api_reprogramar_turno_cancelado_no_se_mueve(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        self._execute(
            "UPDATE appointments SET status = 'cancelled' WHERE id = %s", (appointment_id,)
        )

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reason"], "not_found")

    def test_api_reprogramar_appointment_inexistente_conserva_razon(self):
        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                999999, "111111111", customer_name="Test", management_token=self._foreign_token()
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reason"], "not_found")

    def test_api_reprogramar_appointment_id_invalido_no_confirma_exito(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                "abc",
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["reason"], "invalid_appointment_id")
        self.assertFalse(response.get_json()["success"])
        self.assertEqual(
            fmt_time(
                self._query(
                    "SELECT appointment_time FROM appointments WHERE id = %s", (appointment_id,)
                )[0]["appointment_time"]
            ),
            "09:00",
        )

    def test_api_reprogramar_slug_inexistente_no_modifica_turno(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/slug-inexistente/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            fmt_time(
                self._query(
                    "SELECT appointment_time FROM appointments WHERE id = %s", (appointment_id,)
                )[0]["appointment_time"]
            ),
            "09:00",
        )

    def test_api_reprogramar_fecha_pasada_conserva_razon(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
                new_date=(datetime.now(ZONA_HORARIA) - timedelta(days=1)).date().isoformat(),
            ),
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["reason"], "past_date")

    def test_api_reprogramar_dia_cerrado_conserva_razon(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        sunday = datetime.now(ZONA_HORARIA).date()
        while sunday.weekday() != 6:
            sunday += timedelta(days=1)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
                new_date=sunday.isoformat(),
            ),
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["reason"], "closed_day")

    def test_api_reprogramar_horario_fuera_de_jornada_conserva_razon(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
                new_time="22:00",
            ),
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["reason"], "invalid_time")

    def test_api_reprogramar_legacy_continua_funcionando(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])

    def test_api_reprogramar_el_corte_scoped_continua_funcionando(self):
        self._execute("UPDATE businesses SET name = 'El Corte', slug = 'el-corte' WHERE id = 1")
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)

        response = self.client.post(
            "/b/el-corte/api/reprogramar",
            json=self._reschedule_payload(
                appointment_id,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_id),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])

    def test_api_reprogramar_dos_requests_consecutivos_mantienen_tenants(self):
        appointment_a = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        appointment_b = self._insert_confirmed_appointment("Cliente B", "222222222", 2)

        response_a = self.client.post(
            "/b/business-a/api/reprogramar",
            json=self._reschedule_payload(
                appointment_a,
                "111111111",
                customer_name="Cliente A",
                management_token=self._token(appointment_a),
            ),
        )
        response_b = self.client.post(
            "/b/business-b/api/reprogramar",
            json=self._reschedule_payload(
                appointment_b,
                "222222222",
                customer_name="Cliente B",
                management_token=self._token(appointment_b),
            ),
        )

        self.assertTrue(response_a.get_json()["success"])
        self.assertTrue(response_b.get_json()["success"])
        rows = self._query(
            "SELECT business_id, appointment_time FROM appointments WHERE id IN (%s, %s) ORDER BY business_id",
            (appointment_a, appointment_b),
        )
        self.assertEqual(
            [(row["business_id"], fmt_time(row["appointment_time"])) for row in rows],
            [(1, "10:00"), (2, "10:00")],
        )

    def test_api_reservar_business_a_puede_reservar_servicio_de_a(self):
        payload = {
            "nombre": "Cliente A",
            "telefono": "123456789",
            "servicio": "Corte",
            "fecha": self.valid_date,
            "hora": "09:00",
            "terms_accepted": True,
            "terms_version": TERMS_VERSION,
        }
        with patch.object(application, "resolve_business", return_value=self._business(1)):
            response = self.client.post("/api/reservar", json=payload)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            self._query("SELECT COUNT(*) FROM appointments WHERE business_id = 1")[0][0], 1
        )

    def test_api_reservar_business_b_puede_reservar_servicio_de_b(self):
        payload = {
            "nombre": "Cliente B",
            "telefono": "987654321",
            "servicio": "Servicio B",
            "fecha": self.valid_date,
            "hora": "09:00",
            "terms_accepted": True,
            "terms_version": TERMS_VERSION,
        }
        with patch.object(application, "resolve_business", return_value=self._business(2)):
            response = self.client.post("/api/reservar", json=payload)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            self._query("SELECT COUNT(*) FROM appointments WHERE business_id = 2")[0][0], 1
        )

    def test_api_reservar_business_a_no_puede_usar_servicio_de_b(self):
        payload = {
            "nombre": "Cliente A",
            "telefono": "123456789",
            "servicio": "Servicio B",
            "fecha": self.valid_date,
            "hora": "09:00",
        }
        with patch.object(application, "resolve_business", return_value=self._business(1)):
            response = self.client.post("/api/reservar", json=payload)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self._query("SELECT COUNT(*) FROM appointments WHERE business_id = 1")[0][0], 0
        )

    def test_api_reservar_business_b_no_puede_usar_servicio_de_a(self):
        payload = {
            "nombre": "Cliente B",
            "telefono": "987654321",
            "servicio": "Corte",
            "fecha": self.valid_date,
            "hora": "09:00",
        }
        with patch.object(application, "resolve_business", return_value=self._business(2)):
            response = self.client.post("/api/reservar", json=payload)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self._query("SELECT COUNT(*) FROM appointments WHERE business_id = 2")[0][0], 0
        )

    def test_business_id_inyectado_por_cliente_no_cambia_el_tenant(self):
        payload = {
            "nombre": "Cliente A",
            "telefono": "123456789",
            "servicio": "Corte",
            "fecha": self.valid_date,
            "hora": "09:00",
            "business_id": 2,
            "terms_accepted": True,
            "terms_version": TERMS_VERSION,
        }
        with patch.object(application, "resolve_business", return_value=self._business(1)):
            response = self.client.post("/api/reservar", json=payload)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            self._query("SELECT COUNT(*) FROM appointments WHERE business_id = 1")[0][0], 1
        )
        self.assertEqual(
            self._query("SELECT COUNT(*) FROM appointments WHERE business_id = 2")[0][0], 0
        )

    def test_reserva_valida_sigue_creando_appointment_en_el_business_correcto(self):
        payload = {
            "nombre": "Cliente A",
            "telefono": "123456789",
            "servicio": "Corte",
            "fecha": self.valid_date,
            "hora": "09:00",
            "terms_accepted": True,
            "terms_version": TERMS_VERSION,
        }
        with patch.object(application, "resolve_business", return_value=self._business(1)):
            response = self.client.post("/api/reservar", json=payload)
        data = response.get_json()
        self.assertTrue(data["success"])
        appointment = self._query(
            "SELECT business_id, customer_name, service FROM appointments WHERE customer_name = %s",
            ("Cliente A",),
        )[0]
        self.assertEqual(appointment["business_id"], 1)
        self.assertEqual(appointment["service"], "Corte")

    def test_root_continua_funcionando(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)

    def test_b_el_corte_continua_funcionando(self):
        with patch.object(application, "resolve_business", return_value=self._business(1)):
            response = self.client.get("/b/el-corte")
        self.assertEqual(response.status_code, 200)

    def test_servicios_de_el_corte_sigue_igual(self):
        with patch.object(application, "resolve_business", return_value=self._business(1)):
            response = self.client.get("/api/servicios")
        data = response.get_json()
        nombres = [item["nombre"] for item in data["servicios"]]
        self.assertEqual(nombres, ["Corte", "Corte + barba", "Barba"])

    # ------------------------------------------------------------------
    # Cobertura de ramas verificables de routes/public_api.py
    # ------------------------------------------------------------------

    def _chat_post(self, payload):
        return self.client.post("/b/business-a/chat", json=payload)

    def test_chat_rechaza_mensaje_no_texto(self):
        response = self._chat_post({"message": 123})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El mensaje debe ser texto.")

    def test_chat_rechaza_historial_que_no_es_lista(self):
        response = self._chat_post({"message": "hola", "conversation": "no-es-lista"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El historial no es válido.")

    def test_chat_rechaza_item_de_historial_invalido(self):
        response = self._chat_post(
            {"message": "hola", "conversation": [{"role": "system", "content": "x"}]}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El historial no es válido.")

    def test_chat_rechaza_mensaje_vacio(self):
        response = self._chat_post({"message": "   "})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "No se recibió ningún mensaje.")

    def test_chat_rechaza_mensaje_demasiado_largo(self):
        response = self._chat_post({"message": "x" * (application.MAX_MESSAGE_LENGTH + 1)})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El mensaje es demasiado largo.")

    def test_chat_rechaza_json_invalido(self):
        response = self.client.post(
            "/b/business-a/chat", data="{no es json", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El cuerpo JSON no es válido.")

    def test_chat_rate_limit_responde_429(self):
        with patch.object(application, "is_chat_request_allowed", return_value=False):
            response = self._chat_post({"message": "hola"})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["code"], "RATE_LIMITED")

    def test_chat_phone_rate_limit_responde_429(self):
        with (
            patch.object(application, "is_chat_request_allowed", return_value=True),
            patch.object(application, "is_chat_phone_request_allowed", return_value=False),
        ):
            response = self._chat_post({"message": "hola", "customer_phone": "123456789"})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["code"], "RATE_LIMITED")

    def test_api_reservar_rechaza_nombre_o_telefono_no_texto(self):
        response = self.client.post(
            "/b/business-a/api/reservar",
            json={
                "nombre": 123,
                "telefono": "123456789",
                "servicio": "Corte",
                "fecha": self.valid_date,
                "hora": "09:00",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "Nombre y teléfono deben ser texto.")

    def test_api_reservar_email_no_texto_se_ignora_y_reserva(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", email=123)
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["success"])

    def test_api_reservar_rechaza_nombre_vacio(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", name="   ")
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El nombre y apellido son obligatorios.")

    def test_api_reservar_rechaza_telefono_vacio(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", phone="   ")
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El teléfono es obligatorio.")

    def test_api_reservar_rechaza_email_invalido(self):
        response = self.client.post(
            "/b/business-a/api/reservar",
            json=self._reservation_payload("Corte", email="no-es-email"),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El email no es válido.")

    def test_api_reservar_rechaza_fecha_u_hora_faltante(self):
        payload = self._reservation_payload("Corte")
        payload.pop("fecha")
        response = self.client.post("/b/business-a/api/reservar", json=payload)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "La fecha y el horario son obligatorios.")

    def test_api_reservar_resource_id_no_positivo_se_ignora(self):
        response = self.client.post(
            "/b/business-a/api/reservar", json=self._reservation_payload("Corte", resource_id=0)
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["success"])
        self.assertNotIn("resource_id", response.get_json())

    def test_api_reservar_idempotency_key_no_texto_se_ignora(self):
        response = self.client.post(
            "/b/business-a/api/reservar",
            json=self._reservation_payload("Corte", idempotency_key=123),
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["success"])

    def test_api_reservar_rechaza_json_invalido(self):
        response = self.client.post(
            "/b/business-a/api/reservar", data="{no es json", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El cuerpo JSON no es válido.")

    def test_api_reservar_rate_limit_responde_429(self):
        with patch.object(application, "is_api_request_allowed", return_value=False):
            response = self.client.post(
                "/b/business-a/api/reservar", json=self._reservation_payload("Corte")
            )
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["code"], "RATE_LIMITED")

    def test_api_reservar_error_interno_desconocido_responde_500(self):
        with patch(
            "routes.public_api.create_appointment",
            return_value={"success": False, "reason": "reason-desconocido"},
        ):
            response = self.client.post(
                "/b/business-a/api/reservar", json=self._reservation_payload("Corte")
            )
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json()["code"], "INTERNAL_ERROR")

    def test_api_reservar_falla_de_email_no_rompe_la_reserva(self):
        with patch.object(
            application, "send_confirmation_email", side_effect=RuntimeError("smtp caído")
        ):
            response = self.client.post(
                "/b/business-a/api/reservar", json=self._reservation_payload("Corte")
            )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["success"])

    def test_api_cancelar_rate_limit_responde_429(self):
        with patch.object(application, "is_api_request_allowed", return_value=False):
            response = self.client.post("/b/business-a/api/cancelar", json={})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["code"], "RATE_LIMITED")

    def test_api_cancelar_rechaza_json_invalido(self):
        response = self.client.post(
            "/b/business-a/api/cancelar", data="{no es json", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El cuerpo JSON no es válido.")

    def test_api_cancelar_rechaza_telefono_faltante(self):
        response = self.client.post(
            "/b/business-a/api/cancelar",
            json={"appointment_id": 1, "management_token": "tok", "customer_name": "A"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El teléfono es obligatorio.")

    def test_api_reprogramar_rechaza_appointment_id_faltante(self):
        response = self.client.post("/b/business-a/api/reprogramar", json={})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "Falta el ID del turno.")

    def test_api_reprogramar_rechaza_fecha_u_hora_faltante(self):
        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json={
                "appointment_id": 1,
                "telefono": "111111111",
                "customer_name": "A",
                "management_token": "tok",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "La nueva fecha y hora son obligatorias.")

    def test_api_reprogramar_rechaza_telefono_faltante(self):
        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json={
                "appointment_id": 1,
                "nueva_fecha": self.valid_date,
                "nueva_hora": "10:00",
                "customer_name": "A",
                "management_token": "tok",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El teléfono es obligatorio.")

    def test_api_reprogramar_rechaza_nombre_cliente_faltante(self):
        response = self.client.post(
            "/b/business-a/api/reprogramar",
            json={
                "appointment_id": 1,
                "nueva_fecha": self.valid_date,
                "nueva_hora": "10:00",
                "telefono": "111111111",
                "management_token": "tok",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El nombre del cliente es obligatorio.")

    def test_api_reprogramar_rate_limit_responde_429(self):
        with patch.object(application, "is_api_request_allowed", return_value=False):
            response = self.client.post("/b/business-a/api/reprogramar", json={})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["code"], "RATE_LIMITED")

    def test_api_reprogramar_rechaza_json_invalido(self):
        response = self.client.post(
            "/b/business-a/api/reprogramar", data="{no es json", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El cuerpo JSON no es válido.")

    def test_api_puntos_rate_limit_responde_429(self):
        with patch.object(application, "is_api_request_allowed", return_value=False):
            response = self.client.get("/b/business-a/api/puntos")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["code"], "RATE_LIMITED")

    def test_api_disponibilidad_rate_limit_responde_429(self):
        with patch.object(application, "is_api_request_allowed", return_value=False):
            response = self.client.get(f"/b/business-a/api/disponibilidad/{self.valid_date}")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["code"], "RATE_LIMITED")

    def _manage_url(self, appointment_id):
        return f"/b/business-a/turno/{self._token(appointment_id)}?id={appointment_id}"

    def _manage_post(self, url, *, data):
        self.client.get(url)
        with self.client.session_transaction() as session:
            token = session["csrf_token"]
        return self.client.post(url, data={**data, "csrf_token": token})

    def test_manage_turno_rejects_missing_and_invalid_csrf(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        url = self._manage_url(appointment_id)
        self.client.get(url)
        for token in (None, "incorrecto", "á"):
            data = {"action": "cancelar", "id": appointment_id}
            if token is not None:
                data["csrf_token"] = token
            self.assertEqual(self.client.post(url, data=data).status_code, 403)
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "confirmed",
        )

    def test_manage_turno_get_renderiza_turno(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        response = self.client.get(self._manage_url(appointment_id))
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("Cliente A", body)
        self.assertIn('value="cancelar"', body)

    def test_manage_turno_post_cancela_el_turno(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        response = self._manage_post(
            self._manage_url(appointment_id), data={"action": "cancelar", "id": appointment_id}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("cancelado correctamente", response.get_data(as_text=True))
        self.assertEqual(
            self._query("SELECT status FROM appointments WHERE id = %s", (appointment_id,))[0][
                "status"
            ],
            "cancelled",
        )

    def test_manage_turno_post_cancelar_dos_veces_reporta_error(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        self._manage_post(
            self._manage_url(appointment_id), data={"action": "cancelar", "id": appointment_id}
        )
        second = self._manage_post(
            self._manage_url(appointment_id), data={"action": "cancelar", "id": appointment_id}
        )
        self.assertEqual(second.status_code, 200)
        self.assertIn("No se pudo cancelar el turno", second.get_data(as_text=True))

    def test_manage_turno_post_reprograma_el_turno(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        response = self._manage_post(
            self._manage_url(appointment_id),
            data={
                "action": "reprogramar",
                "id": appointment_id,
                "fecha": self.valid_date,
                "hora": "10:00",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("reprogramado correctamente", response.get_data(as_text=True))
        self.assertEqual(
            fmt_time(
                self._query(
                    "SELECT appointment_time FROM appointments WHERE id = %s", (appointment_id,)
                )[0]["appointment_time"]
            ),
            "10:00",
        )

    def test_manage_turno_post_canje_sin_fidelizacion_informa_error(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        response = self._manage_post(
            self._manage_url(appointment_id), data={"action": "canjear", "id": appointment_id}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("No se pudo realizar el canje", response.get_data(as_text=True))

    def test_manage_turno_post_accion_desconocida_no_falla(self):
        appointment_id = self._insert_confirmed_appointment("Cliente A", "111111111", 1)
        response = self._manage_post(
            self._manage_url(appointment_id), data={"action": "otra", "id": appointment_id}
        )
        self.assertEqual(response.status_code, 200)


class TestPublicApiAvailabilityIsolation(unittest.TestCase, PostgreSQLTestCase):
    def setUp(self):
        application.rate_limit_state.clear()
        self._app_context = self.app.app_context()
        self._app_context.push()
        self.addCleanup(self._app_context.pop)

        weekday = next_open_day()
        day_index = datetime.fromisoformat(weekday).weekday()

        self._execute("UPDATE businesses SET name = 'Business A', slug = 'business-a' WHERE id = 1")
        self._execute(
            "UPDATE business_settings SET business_name = 'Business A', business_type = 'Barbería', business_initials = 'BA', business_description = 'Negocio A', timezone = 'America/Argentina/Buenos_Aires', slot_duration = 30, break_between_slots = 0, business_id = 1 WHERE id = 1"
        )
        self._execute(
            "UPDATE services SET name = 'Corte A', price = 20000, duration = 30, active = 1, business_id = 1 WHERE id = 1"
        )
        self._execute(
            "UPDATE services SET name = 'Barba A', price = 15000, duration = 20, active = 1, business_id = 1 WHERE id = 2"
        )
        self._execute(
            "UPDATE weekly_schedules SET is_open = 1, morning_start = '09:00', morning_end = '10:30', afternoon_start = NULL, afternoon_end = NULL WHERE business_id = 1 AND day_of_week = %s",
            (day_index,),
        )

        # `INSERT OR REPLACE` es dialecto SQLite. Su equivalente exacto en
        # PostgreSQL es `ON CONFLICT (id) DO UPDATE`, que ademas REEMPLAZA de
        # verdad. La alternativa `ON CONFLICT DO NOTHING` que aplica el seam
        # para tablas no contempladas no serviria: ante conflicto ignoraria el
        # INSERT en silencio y el test pasaria con los datos viejos.
        self._execute(
            "INSERT INTO businesses (id, name, slug) VALUES (2, 'Business B', 'business-b') "
            "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, slug = EXCLUDED.slug"
        )
        self._execute(
            "INSERT INTO services (id, name, price, duration, active, business_id) "
            "VALUES (4, 'Corte B', 22000, 60, 1, 2) "
            "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, price = EXCLUDED.price, "
            "duration = EXCLUDED.duration, active = EXCLUDED.active, "
            "business_id = EXCLUDED.business_id"
        )
        self._execute(
            "INSERT INTO weekly_schedules (id, day_of_week, is_open, morning_start, morning_end, "
            "afternoon_start, afternoon_end, business_id) VALUES (10, %s, 1, '11:00', '12:00', "
            "NULL, NULL, 2) "
            "ON CONFLICT (id) DO UPDATE SET day_of_week = EXCLUDED.day_of_week, "
            "is_open = EXCLUDED.is_open, morning_start = EXCLUDED.morning_start, "
            "morning_end = EXCLUDED.morning_end, afternoon_start = EXCLUDED.afternoon_start, "
            "afternoon_end = EXCLUDED.afternoon_end, business_id = EXCLUDED.business_id",
            (day_index,),
        )

        self.valid_date = weekday

    @staticmethod
    def _execute(sql, params=None):
        connection = database.get_connection()
        try:
            connection.execute(sql, params or ())
            connection.commit()
        finally:
            connection.close()

    def test_api_disponibilidad_uses_business_a_when_route_is_business_a(self):
        api_response = self.client.get(f"/b/business-a/api/disponibilidad/{self.valid_date}")
        self.assertEqual(api_response.status_code, 200)
        data = api_response.get_json()
        self.assertIn("09:00", data["horarios_disponibles"])
        self.assertIn("09:30", data["horarios_disponibles"])
        self.assertIn("10:00", data["horarios_disponibles"])
        self.assertNotIn("11:00", data["horarios_disponibles"])

    def test_api_disponibilidad_uses_business_b_when_route_is_business_b(self):
        api_response = self.client.get(f"/b/business-b/api/disponibilidad/{self.valid_date}")
        self.assertEqual(api_response.status_code, 200)
        data = api_response.get_json()
        self.assertIn("11:00", data["horarios_disponibles"])
        self.assertNotIn("09:00", data["horarios_disponibles"])

    def test_business_a_slots_do_not_appear_for_business_b(self):
        a_response = self.client.get(f"/b/business-a/api/disponibilidad/{self.valid_date}")
        slots_a = set(a_response.get_json()["horarios_disponibles"])

        b_response = self.client.get(f"/b/business-b/api/disponibilidad/{self.valid_date}")
        slots_b = set(b_response.get_json()["horarios_disponibles"])

        self.assertTrue(slots_a.isdisjoint(slots_b))
        self.assertNotIn("11:00", slots_a)
        self.assertNotIn("09:00", slots_b)

    def test_business_b_slots_do_not_appear_for_business_a(self):
        b_response = self.client.get(f"/b/business-b/api/disponibilidad/{self.valid_date}")
        slots_b = set(b_response.get_json()["horarios_disponibles"])

        a_response = self.client.get(f"/b/business-a/api/disponibilidad/{self.valid_date}")
        slots_a = set(a_response.get_json()["horarios_disponibles"])

        self.assertTrue(slots_a.isdisjoint(slots_b))
        self.assertNotIn("11:00", slots_a)
        self.assertNotIn("09:00", slots_b)

    def test_confirmed_appointment_in_a_blocks_only_a(self):
        self._execute(
            "INSERT INTO appointments (customer_name, phone, service, appointment_date, appointment_time, appointment_end, duration, status, business_id) VALUES (%s, %s, %s, %s, %s, %s, %s, 'confirmed', 1)",
            ("Cliente A", "123456789", "Corte A", self.valid_date, "09:00", "09:30", 30),
        )

        a_response = self.client.get(f"/b/business-a/api/disponibilidad/{self.valid_date}")
        self.assertNotIn("09:00", a_response.get_json()["horarios_disponibles"])

        b_response = self.client.get(f"/b/business-b/api/disponibilidad/{self.valid_date}")
        self.assertIn("11:00", b_response.get_json()["horarios_disponibles"])

    def test_confirmed_appointment_in_b_blocks_only_b(self):
        self._execute(
            "INSERT INTO appointments (customer_name, phone, service, appointment_date, appointment_time, appointment_end, duration, status, business_id) VALUES (%s, %s, %s, %s, %s, %s, %s, 'confirmed', 2)",
            ("Cliente B", "987654321", "Corte B", self.valid_date, "11:00", "12:00", 60),
        )

        b_response = self.client.get(f"/b/business-b/api/disponibilidad/{self.valid_date}")
        self.assertNotIn("11:00", b_response.get_json()["horarios_disponibles"])

        a_response = self.client.get(f"/b/business-a/api/disponibilidad/{self.valid_date}")
        self.assertIn("09:00", a_response.get_json()["horarios_disponibles"])

    def test_closed_day_for_a_does_not_return_business_b_slots(self):
        self._execute(
            "UPDATE weekly_schedules SET is_open = 0, morning_start = NULL, morning_end = NULL, afternoon_start = NULL, afternoon_end = NULL WHERE business_id = 1 AND day_of_week = %s",
            (datetime.fromisoformat(self.valid_date).weekday(),),
        )

        a_response = self.client.get(f"/b/business-a/api/disponibilidad/{self.valid_date}")
        self.assertEqual(a_response.get_json()["horarios_disponibles"], [])

        b_response = self.client.get(f"/b/business-b/api/disponibilidad/{self.valid_date}")
        self.assertIn("11:00", b_response.get_json()["horarios_disponibles"])

    def test_slot_duration_does_not_mix_between_businesses(self):
        a_response = self.client.get(f"/b/business-a/api/disponibilidad/{self.valid_date}")
        a_slots = set(a_response.get_json()["horarios_disponibles"])

        b_response = self.client.get(f"/b/business-b/api/disponibilidad/{self.valid_date}")
        b_slots = set(b_response.get_json()["horarios_disponibles"])

        self.assertIn("09:00", a_slots)
        self.assertIn("09:30", a_slots)
        self.assertIn("11:00", b_slots)
        self.assertNotIn("09:00", b_slots)

    def test_business_id_from_client_is_ignored(self):
        response = self.client.get(
            f"/b/business-a/api/disponibilidad/{self.valid_date}?business_id=2"
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("09:00", data["horarios_disponibles"])
        self.assertNotIn("11:00", data["horarios_disponibles"])

    def test_legacy_api_disponibilidad_still_works(self):
        response = self.client.get(f"/api/disponibilidad/{self.valid_date}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("horarios_disponibles", response.get_json())

    def test_business_el_corte_api_disponibilidad_still_works(self):
        self._execute("UPDATE businesses SET name = 'El Corte', slug = 'el-corte' WHERE id = 1")
        self._execute(
            "UPDATE business_settings SET business_name = 'El Corte', business_type = 'Barbería', business_initials = 'EC', business_description = 'Negocio principal', timezone = 'America/Argentina/Buenos_Aires', slot_duration = 30, break_between_slots = 0, business_id = 1 WHERE id = 1"
        )
        response = self.client.get(f"/b/el-corte/api/disponibilidad/{self.valid_date}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("horarios_disponibles", response.get_json())

    def test_slug_inexistente_deve_devolver_404(self):
        response = self.client.get(f"/b/slug-inexistente/api/disponibilidad/{self.valid_date}")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
