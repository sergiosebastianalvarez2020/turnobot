"""Pruebas del acceso temporal sin contraseña para capturas del manual.

El mecanismo debe permanecer deshabilitado por defecto y solo habilitarse en
el entorno local autorizado. Ninguna prueba toca el comercio real.
"""

import os
import unittest
from unittest.mock import patch

import pytest
from flask import g
from werkzeug.exceptions import NotFound

import app as application
from routes import auth

pytestmark = pytest.mark.no_pg


class ManualCaptureAccessTests(unittest.TestCase):
    def setUp(self):
        self.app = application.app
        self.app.config["TESTING"] = True
        self._original_config = {
            key: self.app.config.get(key)
            for key in ("DATABASE_URL", "DB_BACKEND", "PUBLIC_BASE_URL")
        }
        self.addCleanup(self._restore_config)
        self.app.config.update(
            DATABASE_URL="postgresql://turnobot_test@127.0.0.1:55432/turnobot_manual_test",
            DB_BACKEND="postgresql",
            PUBLIC_BASE_URL="http://127.0.0.1:5000",
        )
        env_patch = patch.dict(
            os.environ,
            {"FLASK_ENV": "development", auth.MANUAL_CAPTURE_ENV_VAR: auth.MANUAL_CAPTURE_SLUG},
            clear=False,
        )
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def _restore_config(self):
        for key, value in self._original_config.items():
            if value is None:
                self.app.config.pop(key, None)
            else:
                self.app.config[key] = value

    def _request_context(self, remote_addr="127.0.0.1", host="127.0.0.1:5000"):
        return self.app.test_request_context(
            f"/b/{auth.MANUAL_CAPTURE_SLUG}/manual-access",
            environ_base={"REMOTE_ADDR": remote_addr},
            headers={"Host": host},
        )

    def test_disabled_by_default(self):
        with (
            patch.dict(os.environ, {"FLASK_ENV": "development"}, clear=True),
            self._request_context(),
        ):
            self.assertFalse(auth._manual_capture_access_allowed())

    def test_rejected_in_production_even_with_environment_variable(self):
        with (
            patch.dict(
                os.environ,
                {"FLASK_ENV": "production", auth.MANUAL_CAPTURE_ENV_VAR: auth.MANUAL_CAPTURE_SLUG},
                clear=True,
            ),
            self._request_context(),
        ):
            self.assertFalse(auth._manual_capture_access_allowed())

    def test_rejected_when_public_base_url_is_not_loopback(self):
        with (
            self._request_context(),
            patch.dict(self.app.config, {"PUBLIC_BASE_URL": "https://turnobot.example"}),
        ):
            self.assertFalse(auth._manual_capture_access_allowed())

    def test_rejected_when_database_is_not_the_manual_database(self):
        for database_url in (
            "postgresql://turnobot_test@127.0.0.1:5432/turnobot_manual_test",
            "postgresql://turnobot_test@127.0.0.1:55432/turnobot",
        ):
            with (
                self.subTest(database_url=database_url),
                self._request_context(),
                patch.dict(self.app.config, {"DATABASE_URL": database_url}),
            ):
                self.assertFalse(auth._manual_capture_access_allowed())

    def test_rejected_for_non_loopback_client(self):
        with self._request_context(remote_addr="203.0.113.10"):
            self.assertFalse(auth._manual_capture_access_allowed())

    def test_rejected_for_non_loopback_host_header(self):
        with self._request_context(host="turnobot.example"):
            self.assertFalse(auth._manual_capture_access_allowed())

    def test_allowed_only_with_all_authorized_conditions(self):
        with self._request_context():
            self.assertTrue(auth._manual_capture_access_allowed())

    def test_route_returns_404_when_disabled(self):
        with (
            patch.dict(os.environ, {"FLASK_ENV": "development"}, clear=True),
            self._request_context(),
        ):
            with self.assertRaises(NotFound):
                auth.manual_capture_access(auth.MANUAL_CAPTURE_SLUG)

    def test_route_rejects_other_business_slug(self):
        with self._request_context():
            with self.assertRaises(NotFound):
                auth.manual_capture_access("otro-comercio")

    def test_route_rejects_unknown_owner(self):
        with self._request_context():
            g.current_business = {"id": 1, "slug": auth.MANUAL_CAPTURE_SLUG}
            with patch("routes.auth.get_user_by_email_scoped", return_value=None):
                with self.assertRaises(NotFound):
                    auth.manual_capture_access(auth.MANUAL_CAPTURE_SLUG)

    def test_route_rejects_non_owner_membership(self):
        with self._request_context():
            g.current_business = {"id": 1, "slug": auth.MANUAL_CAPTURE_SLUG}
            with (
                patch(
                    "routes.auth.get_user_by_email_scoped", return_value={"id": 9, "active": True}
                ),
                patch("routes.auth.get_membership_scoped", return_value={"role_name": "staff"}),
            ):
                with self.assertRaises(NotFound):
                    auth.manual_capture_access(auth.MANUAL_CAPTURE_SLUG)

    def test_route_establishes_normal_session_for_authorized_owner(self):
        with self._request_context():
            g.current_business = {"id": 1, "slug": auth.MANUAL_CAPTURE_SLUG}
            with (
                patch(
                    "routes.auth.get_user_by_email_scoped", return_value={"id": 9, "active": True}
                ),
                patch("routes.auth.get_membership_scoped", return_value={"role_name": "owner"}),
                patch("routes.auth._establish_session") as establish_session,
            ):
                response = auth.manual_capture_access(auth.MANUAL_CAPTURE_SLUG)
        establish_session.assert_called_once_with(9)
        self.assertIn(f"/b/{auth.MANUAL_CAPTURE_SLUG}/admin", response.location)
