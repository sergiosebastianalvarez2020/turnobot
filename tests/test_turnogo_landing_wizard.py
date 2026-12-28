"""Pruebas de Etapa 12: landing page y wizard de reserva pública.

Valida que:
- La landing page se renderiza correctamente con branding y servicios.
- El wizard de reserva (4 pasos) funciona correctamente.
- Las APIs públicas responden adecuadamente.
- El POST confirmar crea la reserva vía create_appointment.
- CSRF se valida en el POST.
"""

import re
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

import app as application
from services.legal_acceptance import TERMS_VERSION

_two_weeks_out = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date() + timedelta(
    days=14
)
BOOKING_DATE = (_two_weeks_out + timedelta(days=(7 - _two_weeks_out.weekday()) % 7)).isoformat()


class TestLandingPage(unittest.TestCase):
    BUSINESS_SLUG = "el-corte"

    def setUp(self):
        application.rate_limit_state.clear()
        application.app.config["TESTING"] = True

    def _csrf_from(self, response):
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', response.text)
        return match.group(1) if match else None

    def test_landing_page_returns_200(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG)
            self.assertEqual(response.status_code, 200)

    def test_landing_page_contains_business_name(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG)
            self.assertIn("El Corte", response.text)

    def test_landing_page_contains_cta_button(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG)
            self.assertIn('data-message="Quiero reservar un turno"', response.text)

    def test_landing_page_contains_services(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG)
            self.assertIn("Servicios", response.text)

    def test_landing_page_contains_branding(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG)
            self.assertIn("#1463FF", response.text)

    def test_landing_page_with_custom_branding(self):
        business_b = {"id": 2, "name": "Business B", "slug": "business-b"}
        settings_b = {
            "business_name": "Business B",
            "business_type": "Barbería",
            "business_initials": "BB",
            "business_description": "Negocio de prueba",
            "timezone": "America/Argentina/Buenos_Aires",
            "primary_color": "#FF0000",
            "secondary_color": "#00FF00",
        }

        with patch.object(application, "resolve_business", return_value=business_b):
            with patch.object(application, "get_business_settings_scoped", return_value=settings_b):
                with patch.object(application, "get_active_services_scoped", return_value=[]):
                    with application.app.test_client() as client:
                        response = client.get("/b/business-b")
                        self.assertEqual(response.status_code, 200)
                        self.assertIn("Business B", response.text)
                        self.assertIn("#FF0000", response.text)
                        self.assertIn("#00FF00", response.text)

    def test_landing_page_inexistent_slug_404(self):
        with application.app.test_client() as client:
            response = client.get("/b/slug-inexistente")
            self.assertEqual(response.status_code, 404)

    def test_index_route_works(self):
        with application.app.test_client() as client:
            response = client.get("/")
            self.assertEqual(response.status_code, 200)


class TestWizardServiceSelection(unittest.TestCase):
    BUSINESS_SLUG = "el-corte"

    def setUp(self):
        application.rate_limit_state.clear()
        application.app.config["TESTING"] = True

    def test_wizard_step1_returns_200(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG + "/reservar")
            self.assertEqual(response.status_code, 200)

    def test_wizard_step1_contains_title(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG + "/reservar")
            self.assertIn("Seleccioná un servicio", response.text)

    def test_wizard_step1_contains_services(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG + "/reservar")
            self.assertIn("service-option", response.text)

    @pytest.mark.no_pg
    def test_wizard_step1_renders_service_prices_without_template_literal(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG + "/reservar")
        self.assertNotIn("$${ service.price }}", response.text)
        self.assertRegex(response.text, r"\$\d")

    def test_wizard_step1_csrf_token_present(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG + "/reservar")
            csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', response.text)
            self.assertIsNotNone(csrf)

    def test_wizard_inexistent_slug_404(self):
        with application.app.test_client() as client:
            response = client.get("/b/slug-inexistente/reservar")
            self.assertEqual(response.status_code, 404)


class TestWizardDateSelection(unittest.TestCase):
    BUSINESS_SLUG = "el-corte"

    def setUp(self):
        application.rate_limit_state.clear()
        application.app.config["TESTING"] = True

    def test_wizard_step2_returns_200_with_servicio(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG + "/reservar/fecha?servicio=Corte")
            self.assertEqual(response.status_code, 200)

    def test_wizard_step2_redirects_to_step1_without_servicio(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG + "/reservar/fecha")
            self.assertEqual(response.status_code, 200)
            self.assertIn("Seleccioná un servicio", response.text)

    def test_wizard_step2_contains_calendar(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG + "/reservar/fecha?servicio=Corte")
            self.assertIn("calendar-grid", response.text)

    def test_wizard_step2_inexistent_slug_404(self):
        with application.app.test_client() as client:
            response = client.get("/b/slug-inexistente/reservar/fecha?servicio=test")
            self.assertEqual(response.status_code, 404)


class TestWizardDatosSelection(unittest.TestCase):
    BUSINESS_SLUG = "el-corte"

    def setUp(self):
        application.rate_limit_state.clear()
        application.app.config["TESTING"] = True

    def test_wizard_step3_returns_200(self):
        with application.app.test_client() as client:
            response = client.get(
                "/b/"
                + self.BUSINESS_SLUG
                + f"/reservar/datos?servicio=Corte&fecha={BOOKING_DATE}&hora=10:00"
            )
            self.assertEqual(response.status_code, 200)

    def test_wizard_step3_contains_form(self):
        with application.app.test_client() as client:
            response = client.get(
                "/b/"
                + self.BUSINESS_SLUG
                + f"/reservar/datos?servicio=Corte&fecha={BOOKING_DATE}&hora=10:00"
            )
            self.assertIn("Nombre y apellido", response.text)
            self.assertIn("Teléfono", response.text)

    def test_wizard_step3_missing_data_shows_error(self):
        with application.app.test_client() as client:
            response = client.get("/b/" + self.BUSINESS_SLUG + "/reservar/datos")
            self.assertEqual(response.status_code, 200)


class TestWizardConfirmation(unittest.TestCase):
    BUSINESS_SLUG = "el-corte"

    def setUp(self):
        application.rate_limit_state.clear()
        application.app.config["TESTING"] = True

    def test_wizard_step4_get_returns_200(self):
        with application.app.test_client() as client:
            response = client.get(
                "/b/"
                + self.BUSINESS_SLUG
                + f"/reservar/confirmar?servicio=Corte&fecha={BOOKING_DATE}&hora=10:00"
            )
            self.assertEqual(response.status_code, 200)

    def test_wizard_step4_get_contains_confirmation(self):
        with application.app.test_client() as client:
            response = client.get(
                "/b/"
                + self.BUSINESS_SLUG
                + f"/reservar/confirmar?servicio=Corte&fecha={BOOKING_DATE}&hora=10:00"
            )
            self.assertIn("Confirmá tu reserva", response.text)

    def test_wizard_step4_post_creates_appointment(self):
        with patch(
            "services.appointments.create_appointment",
            return_value={"success": True, "appointment_id": 99},
        ):
            with application.app.test_client() as client:
                page = client.get("/b/" + self.BUSINESS_SLUG + "/reservar?servicio=Corte")
                csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', page.text)
                csrf_token = csrf.group(1) if csrf else None

                response = client.post(
                    "/b/" + self.BUSINESS_SLUG + "/reservar/confirmar",
                    json={
                        "csrf_token": csrf_token,
                        "nombre": "Juan Perez",
                        "telefono": "12345678",
                        "email": "juan@test.com",
                        "servicio": "Corte",
                        "fecha": BOOKING_DATE,
                        "hora": "10:00",
                        "terms_accepted": True,
                        "terms_version": TERMS_VERSION,
                    },
                )
                self.assertEqual(response.status_code, 201)
                data = response.get_json()
                self.assertTrue(data["success"])

    def test_wizard_step4_post_without_csrf_returns_400(self):
        with application.app.test_client() as client:
            response = client.post(
                "/b/" + self.BUSINESS_SLUG + "/reservar/confirmar",
                data={
                    "nombre": "Juan Perez",
                    "telefono": "12345678",
                    "servicio": "Corte",
                    "fecha": BOOKING_DATE,
                    "hora": "10:00",
                },
            )
            self.assertEqual(response.status_code, 400)

    def test_wizard_step4_post_missing_name_returns_400(self):
        with application.app.test_client() as client:
            page = client.get("/b/" + self.BUSINESS_SLUG + "/reservar")
            csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', page.text)
            csrf_token = csrf.group(1) if csrf else None

            response = client.post(
                "/b/" + self.BUSINESS_SLUG + "/reservar/confirmar",
                json={
                    "csrf_token": csrf_token,
                    "nombre": "J",
                    "telefono": "12345678",
                    "servicio": "Corte",
                    "fecha": BOOKING_DATE,
                    "hora": "10:00",
                },
            )
            self.assertEqual(response.status_code, 400)

    # ------------------------------------------------------------------
    # Cobertura de ramas verificables de routes/public.py
    # ------------------------------------------------------------------

    def _csrf(self, client):
        page = client.get("/b/" + self.BUSINESS_SLUG + "/reservar")
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', page.text)
        return match.group(1) if match else None

    def _valid_payload(self, csrf_token, **overrides):
        payload = {
            "csrf_token": csrf_token,
            "nombre": "Juan Perez",
            "telefono": "12345678",
            "email": "juan@test.com",
            "servicio": "Corte",
            "fecha": BOOKING_DATE,
            "hora": "10:00",
            "terms_accepted": True,
            "terms_version": TERMS_VERSION,
        }
        payload.update(overrides)
        return payload

    def _post_confirm(self, client, payload):
        return client.post("/b/" + self.BUSINESS_SLUG + "/reservar/confirmar", json=payload)

    def test_wizard_step4_post_missing_phone_returns_400(self):
        with application.app.test_client() as client:
            response = self._post_confirm(
                client, self._valid_payload(self._csrf(client), telefono="")
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El teléfono es obligatorio.")

    def test_wizard_step4_post_invalid_phone_returns_400(self):
        with application.app.test_client() as client:
            response = self._post_confirm(
                client, self._valid_payload(self._csrf(client), telefono="abc")
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El teléfono debe tener al menos 7 dígitos.")

    def test_wizard_step4_post_invalid_email_returns_400(self):
        with application.app.test_client() as client:
            response = self._post_confirm(
                client, self._valid_payload(self._csrf(client), email="no-es-email")
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El email no es válido.")

    def test_wizard_step4_post_missing_service_returns_400(self):
        with application.app.test_client() as client:
            response = self._post_confirm(
                client, self._valid_payload(self._csrf(client), servicio="")
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El servicio es obligatorio.")

    def test_wizard_step4_post_missing_date_returns_400(self):
        with application.app.test_client() as client:
            response = self._post_confirm(client, self._valid_payload(self._csrf(client), fecha=""))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "La fecha es obligatoria.")

    def test_wizard_step4_post_missing_time_returns_400(self):
        with application.app.test_client() as client:
            response = self._post_confirm(client, self._valid_payload(self._csrf(client), hora=""))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "La hora es obligatoria.")

    def test_wizard_step4_post_unknown_service_returns_400(self):
        with application.app.test_client() as client:
            response = self._post_confirm(
                client, self._valid_payload(self._csrf(client), servicio="NoExiste")
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "El servicio seleccionado no es válido.")

    def test_wizard_step4_post_requires_email_when_notifications_enabled(self):
        with patch("services.notifications.notifications_enabled", return_value=True):
            with application.app.test_client() as client:
                response = self._post_confirm(
                    client, self._valid_payload(self._csrf(client), email="")
                )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["code"], "email_required")

    def test_wizard_step4_post_resource_id_no_positivo_se_ignora(self):
        with patch(
            "services.appointments.create_appointment",
            return_value={"success": True, "appointment_id": 99},
        ):
            with application.app.test_client() as client:
                response = self._post_confirm(
                    client, self._valid_payload(self._csrf(client), resource_id=0)
                )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["success"])

    def test_wizard_step4_post_resource_id_invalido_returns_400(self):
        with application.app.test_client() as client:
            response = self._post_confirm(
                client, self._valid_payload(self._csrf(client), resource_id="abc")
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "resource_id inválido.")

    def test_wizard_step4_post_invalid_csrf_returns_400(self):
        with application.app.test_client() as client:
            response = self._post_confirm(client, self._valid_payload("token-invalido"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "Solicitud no válida")

    def test_wizard_step4_post_reenvia_verification_id_de_sesion(self):
        mock_create = MagicMock(return_value={"success": True, "appointment_id": 99})
        with patch("services.appointments.create_appointment", mock_create):
            with application.app.test_client() as client:
                with client.session_transaction() as sess:
                    sess["verified_identity"] = {"business_id": 1, "verification_id": 4242}
                response = self._post_confirm(client, self._valid_payload(self._csrf(client)))
        self.assertEqual(response.status_code, 201)
        self.assertEqual(mock_create.call_args.kwargs["verification_id"], 4242)

    def test_wizard_step4_falla_de_email_no_rompe_la_reserva(self):
        with (
            patch(
                "services.appointments.create_appointment",
                return_value={"success": True, "appointment_id": 99},
            ),
            patch(
                "services.notifications.send_confirmation_email",
                side_effect=RuntimeError("smtp caído"),
            ),
        ):
            with application.app.test_client() as client:
                response = self._post_confirm(client, self._valid_payload(self._csrf(client)))
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["success"])

    def test_wizard_step4_post_idempotent_replay_returns_200(self):
        with patch(
            "services.appointments.create_appointment",
            return_value={"success": True, "appointment_id": 99, "idempotent_replay": True},
        ):
            with application.app.test_client() as client:
                response = self._post_confirm(client, self._valid_payload(self._csrf(client)))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["idempotent_replay"])

    def test_wizard_step4_post_expone_nombre_del_recurso(self):
        with (
            patch(
                "services.appointments.create_appointment",
                return_value={"success": True, "appointment_id": 99, "resource_id": 7},
            ),
            patch("database.database.get_resource_scoped", return_value={"name": "Sala 1"}),
        ):
            with application.app.test_client() as client:
                response = self._post_confirm(client, self._valid_payload(self._csrf(client)))
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["resource_nombre"], "Sala 1")

    def test_wizard_step4_post_contact_limit_returns_429(self):
        with patch(
            "services.appointments.create_appointment",
            return_value={
                "success": False,
                "reason": "contact_limit",
                "contact_limit_kind": "phone",
            },
        ):
            with application.app.test_client() as client:
                response = self._post_confirm(client, self._valid_payload(self._csrf(client)))
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["code"], "CONTACT_LIMIT")


class TestWizardEndpointsConsistency(unittest.TestCase):
    def test_all_wizard_endpoints_exist(self):
        with application.app.test_client() as client:
            endpoints = [
                "/b/el-corte",
                "/b/el-corte/reservar",
                "/b/el-corte/reservar/fecha?servicio=Corte",
                f"/b/el-corte/reservar/datos?servicio=Corte&fecha={BOOKING_DATE}&hora=10:00",
                f"/b/el-corte/reservar/confirmar?servicio=Corte&fecha={BOOKING_DATE}&hora=10:00",
            ]
            for endpoint in endpoints:
                response = client.get(endpoint)
                self.assertEqual(
                    response.status_code,
                    200,
                    "Endpoint " + endpoint + " returned " + str(response.status_code),
                )

    def test_url_map_has_expected_endpoints(self):
        rules = {rule.endpoint for rule in application.app.url_map.iter_rules()}
        expected = {
            "index",
            "business_index",
            "business_reservar_wizard",
            "business_reservar_wizard_fecha",
            "business_reservar_wizard_datos",
            "business_reservar_wizard_confirmar",
        }
        missing = expected - rules
        self.assertEqual(missing, set(), "Missing endpoints: " + str(missing))

    def test_url_map_rule_count_unchanged(self):
        rules = list(application.app.url_map.iter_rules())
        self.assertGreaterEqual(len(rules), 109)


class TestWizardRateLimiting(unittest.TestCase):
    BUSINESS_SLUG = "el-corte"

    def setUp(self):
        application.rate_limit_state.clear()
        application.app.config["TESTING"] = True

    def _get_csrf(self, client):
        page = client.get("/b/" + self.BUSINESS_SLUG + "/reservar")
        csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', page.text)
        return csrf.group(1) if csrf else None

    def _post_confirmation(self, client, csrf_token):
        return client.post(
            "/b/" + self.BUSINESS_SLUG + "/reservar/confirmar",
            json={
                "csrf_token": csrf_token,
                "nombre": "Juan Perez",
                "telefono": "12345678",
                "email": "juan@test.com",
                "servicio": "Corte",
                "fecha": BOOKING_DATE,
                "hora": "10:00",
                "terms_accepted": True,
                "terms_version": TERMS_VERSION,
            },
        )

    def test_wizard_post_allowed_under_limit(self):
        with patch(
            "services.appointments.create_appointment",
            return_value={"success": True, "appointment_id": 99},
        ):
            with application.app.test_client() as client:
                csrf_token = self._get_csrf(client)
                response = self._post_confirmation(client, csrf_token)
                self.assertEqual(response.status_code, 201)

    def test_wizard_post_rate_limited_after_60_requests(self):
        with patch(
            "services.appointments.create_appointment",
            return_value={"success": True, "appointment_id": 99},
        ):
            with application.app.test_client() as client:
                csrf_token = self._get_csrf(client)
                for _i in range(application.API_REQUEST_LIMIT):
                    response = self._post_confirmation(client, csrf_token)
                    self.assertIn(response.status_code, (201, 400))
                blocked = self._post_confirmation(client, csrf_token)
                self.assertEqual(blocked.status_code, 429)
                data = blocked.get_json()
                self.assertFalse(data["success"])
                self.assertEqual(data["code"], "RATE_LIMITED")
                self.assertEqual(data["error"], "rate_limit_exceeded")
                self.assertIn("Retry-After", blocked.headers)

    def test_rate_limited_post_does_not_create_appointment(self):
        mock_create = MagicMock(return_value={"success": True, "appointment_id": 99})
        with patch("services.appointments.create_appointment", mock_create):
            with application.app.test_client() as client:
                csrf_token = self._get_csrf(client)
                for _i in range(application.API_REQUEST_LIMIT):
                    self._post_confirmation(client, csrf_token)
                mock_create.reset_mock()
                blocked = self._post_confirmation(client, csrf_token)
                self.assertEqual(blocked.status_code, 429)
                mock_create.assert_not_called()

    def test_rate_limited_post_does_not_send_notifications(self):
        mock_send = MagicMock()
        mock_create = MagicMock(return_value={"success": True, "appointment_id": 99})
        with (
            patch("services.notifications.send_confirmation_email", mock_send),
            patch("services.appointments.create_appointment", mock_create),
        ):
            with application.app.test_client() as client:
                csrf_token = self._get_csrf(client)
                for _i in range(application.API_REQUEST_LIMIT):
                    self._post_confirmation(client, csrf_token)
                mock_send.reset_mock()
                blocked = self._post_confirmation(client, csrf_token)
                self.assertEqual(blocked.status_code, 429)
                mock_send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
