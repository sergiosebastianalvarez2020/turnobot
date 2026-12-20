"""Pruebas de Etapa 10: recuperación de contraseña.

- request_password_reset genera un token válido para usuarios existentes.
- El token se consume una sola vez (concurrency-safe).
- La contraseña nueva debe tener >= 12 caracteres.
- Tras un reset exitoso se revocan todas las sesiones del usuario.
- El mismo token usado/consumido no puede reutilizarse.
"""

import os
import re
import smtplib
import sqlite3
import ssl
import unittest
from concurrent.futures import ThreadPoolExecutor
from email import message_from_string
from threading import Event
from unittest.mock import patch

import psycopg
import pytest
from werkzeug.security import check_password_hash

import app as application
from database import database
from database.database import create_session_scoped, get_connection, is_session_valid_scoped
from routes import auth_public
from services import password_reset_queue
from services import platform as platform_service


class PasswordResetBase(unittest.TestCase):
    OWNER_EMAIL = "owner@test-reset.com"
    OWNER_PASSWORD = "clave-segura-123"

    @pytest.fixture(autouse=True)
    def isolated_reset(self, request, monkeypatch, pg_test_env, pg_isolate_module_app):
        if application.app.config["DB_BACKEND"] == "sqlite":
            request.getfixturevalue("sqlite_temp_db")
        monkeypatch.setenv("SMTP_HOST", "smtp.invalid")
        monkeypatch.setenv("SMTP_USER", "")
        monkeypatch.setenv("EMAIL_FROM", "test@example.org")
        monkeypatch.setenv("SMTP_PORT", "587")
        monkeypatch.setenv(
            "PASSWORD_RESET_ENCRYPTION_KEY", "test-only-durable-reset-key-with-32-characters"
        )
        self.pending = []
        submit = auth_public._reset_executor.submit

        def track(task):
            future = submit(task)
            self.pending.append(future)
            return future

        monkeypatch.setattr(auth_public._reset_executor, "submit", track)
        with patch("services.notifications.smtplib.SMTP") as smtp:
            self.smtp = smtp.return_value.__enter__.return_value
            try:
                yield
            finally:
                self._wait_for_reset()

    def _wait_for_reset(self):
        for future in self.pending:
            future.result(timeout=10)
        self.pending.clear()

    def _drain_reset_queue(self):
        while password_reset_queue.process_one_password_reset():
            pass

    def setUp(self):
        application.rate_limit_state.clear()
        self.client = application.app.test_client()

    @staticmethod
    def _csrf(page):
        match = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
        return match.group(1) if match else None

    def _query(self, sql, params=None):
        c = get_connection()
        try:
            return c.execute(sql, params or ()).fetchall()
        finally:
            c.close()

    def _provision_and_approve(self):
        result = platform_service.provision_business("Test Biz", "test-reset-biz", self.OWNER_EMAIL)
        self.assertTrue(result["success"], result["reason"])
        approved = platform_service.approve_business(result["business_id"])
        return result, approved

    def _set_owner_password(self, business_id, token):
        platform_service.accept_invitation(business_id, token, self.OWNER_PASSWORD)


class TestPasswordResetFlow(PasswordResetBase):
    def test_request_reset_returns_token_for_existing_user(self):
        result, approved = self._provision_and_approve()
        token = approved["invitation_url"].rsplit("/", 1)[-1]
        business_id = result["business_id"]
        self._set_owner_password(business_id, token)

        reset_result = platform_service.request_password_reset(self.OWNER_EMAIL)
        self.assertTrue(reset_result["success"])
        self.assertIsNotNone(reset_result["reset_token"])

    def test_request_reset_unknown_email_returns_success_but_no_token(self):
        result = platform_service.request_password_reset("nobody@test-reset.com")
        self.assertTrue(result["success"])
        self.assertIsNone(result["reset_token"])

    def test_get_reset_token_returns_active_token(self):
        result, approved = self._provision_and_approve()
        token = approved["invitation_url"].rsplit("/", 1)[-1]
        business_id = result["business_id"]
        self._set_owner_password(business_id, token)

        reset_result = platform_service.request_password_reset(self.OWNER_EMAIL)
        reset_row = platform_service.get_reset_token(reset_result["reset_token"])
        self.assertIsNotNone(reset_row)
        self.assertEqual(reset_row["user_email"], self.OWNER_EMAIL)

    def test_reset_password_sets_new_password_and_revokes_sessions(self):
        result, approved = self._provision_and_approve()
        token = approved["invitation_url"].rsplit("/", 1)[-1]
        business_id = result["business_id"]
        self._set_owner_password(business_id, token)

        reset_result = platform_service.request_password_reset(self.OWNER_EMAIL)
        new_password = "nueva-clave-segura-456"
        consumed = platform_service.reset_password(reset_result["reset_token"], new_password)
        self.assertTrue(consumed["success"])

        rows = self._query("SELECT password_hash FROM users WHERE email = ?", (self.OWNER_EMAIL,))
        self.assertTrue(check_password_hash(rows[0]["password_hash"], new_password))
        sessions = self._query(
            "SELECT revoked FROM sessions WHERE user_id = ?", (consumed["user_id"],)
        )
        for s in sessions:
            self.assertEqual(s["revoked"], 1)

    def test_reset_password_weak_password_rejected(self):
        result, approved = self._provision_and_approve()
        token = approved["invitation_url"].rsplit("/", 1)[-1]
        business_id = result["business_id"]
        self._set_owner_password(business_id, token)

        reset_result = platform_service.request_password_reset(self.OWNER_EMAIL)
        consumed = platform_service.reset_password(reset_result["reset_token"], "corta")
        self.assertFalse(consumed["success"])
        self.assertEqual(consumed["reason"], "weak_password")

    def test_same_token_cannot_be_reused_after_consumption(self):
        result, approved = self._provision_and_approve()
        token = approved["invitation_url"].rsplit("/", 1)[-1]
        business_id = result["business_id"]
        self._set_owner_password(business_id, token)

        reset_result = platform_service.request_password_reset(self.OWNER_EMAIL)
        rt = reset_result["reset_token"]
        platform_service.reset_password(rt, "nueva-clave-segura-456")
        second = platform_service.reset_password(rt, "otra-clave-segura-789")
        self.assertFalse(second["success"])
        self.assertEqual(second["reason"], "invalid_token")

    def test_concurrent_reset_same_token_only_one_wins(self):
        import threading

        result, approved = self._provision_and_approve()
        token = approved["invitation_url"].rsplit("/", 1)[-1]
        business_id = result["business_id"]
        self._set_owner_password(business_id, token)

        reset_result = platform_service.request_password_reset(self.OWNER_EMAIL)
        rt = reset_result["reset_token"]

        barrier = threading.Barrier(2)
        outcomes = []

        def worker():
            barrier.wait()
            outcomes.append(platform_service.reset_password(rt, "clave-segura-12345"))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(sum(o["success"] for o in outcomes), 1)
        self.assertEqual(sum(o["reason"] == "invalid_token" for o in outcomes), 1)

    def test_forgot_route_get_returns_form(self):
        response = self.client.get("/forgot")
        self.assertEqual(response.status_code, 200)
        self.assertIn("csrf_token", response.text)

    def test_forgot_route_post_sends_email_when_email_exists(self):
        result, approved = self._provision_and_approve()
        token = approved["invitation_url"].rsplit("/", 1)[-1]
        business_id = result["business_id"]
        self._set_owner_password(business_id, token)

        page = self.client.get("/forgot")
        csrf = self._csrf(page)
        response = self.client.post("/forgot", data={"email": self.OWNER_EMAIL, "csrf_token": csrf})
        self.assertEqual(response.status_code, 302)
        self._drain_reset_queue()
        self.smtp.sendmail.assert_called_once()
        unknown = self.client.post(
            "/forgot",
            data={
                "email": "unknown@example.org",
                "csrf_token": self._csrf(self.client.get("/forgot")),
            },
        )
        self.assertEqual(
            (unknown.status_code, unknown.location), (response.status_code, response.location)
        )
        self._drain_reset_queue()
        self.smtp.sendmail.assert_called_once()

    def test_forgot_post_rate_limited(self):
        with patch.object(auth_public, "enqueue_password_reset") as enqueue:
            for _ in range(6):
                csrf = self._csrf(self.client.get("/forgot"))
                response = self.client.post(
                    "/forgot", data={"email": self.OWNER_EMAIL, "csrf_token": csrf}
                )
                self.assertEqual(response.status_code, 302)
            self.assertEqual(enqueue.call_count, 5)


class TestResetRouteIntegration(PasswordResetBase):
    def _full_setup(self):
        result, approved = self._provision_and_approve()
        token = approved["invitation_url"].rsplit("/", 1)[-1]
        business_id = result["business_id"]
        self._set_owner_password(business_id, token)
        reset_result = platform_service.request_password_reset(self.OWNER_EMAIL)
        return result, reset_result["reset_token"]

    def _execute(self, sql, params=()):
        conn = get_connection()
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def test_failed_replacement_preserves_previous_token(self):
        result, token = self._full_setup()
        # Una inserción rechazada por NOT NULL debe revertir también la revocación.
        with self.assertRaises((sqlite3.IntegrityError, psycopg.IntegrityError)):
            platform_service.create_password_reset_token(
                result["user_id"], None, platform_service.password_reset_expires_iso()
            )
        self.assertIsNotNone(platform_service.get_reset_token(token))

    def test_deactivation_between_lookup_and_issue(self):
        _, token = self._full_setup()
        user = platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)
        self._execute("UPDATE users SET active = FALSE WHERE email = ?", (self.OWNER_EMAIL,))
        with patch.object(platform_service, "get_user_by_email_scoped", return_value=user):
            result = platform_service.request_password_reset(self.OWNER_EMAIL)
        self.assertTrue(result["success"])
        self.assertIsNone(result["reset_token"])
        self.assertIsNone(platform_service.get_reset_token(token))
        self.assertEqual(
            len(
                self._query("SELECT id FROM password_reset_tokens WHERE user_id = ?", (user["id"],))
            ),
            1,
        )

    def test_forgot_returns_before_smtp_for_all_accounts(self):
        self._full_setup()
        disabled = "disabled@example.org"
        platform_service.provision_business("Disabled", "disabled-reset", disabled)
        self.assertFalse(platform_service.get_user_by_email_scoped(disabled)["active"])
        entered, release, timed_out = Event(), Event(), Event()

        def delayed_send(*args):
            entered.set()
            if not release.wait(timeout=10):
                timed_out.set()

        self.smtp.sendmail.side_effect = delayed_send
        for email in (self.OWNER_EMAIL, disabled, "unknown@example.org"):
            csrf = self._csrf(self.client.get("/forgot"))
            response = self.client.post("/forgot", data={"email": email, "csrf_token": csrf})
            self.assertEqual((response.status_code, response.location), (302, "/forgot?sent=1"))
        self.smtp.sendmail.assert_not_called()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(password_reset_queue.process_one_password_reset)
            try:
                self.assertTrue(entered.wait(timeout=5))
                self.assertFalse(future.done())
            finally:
                release.set()
            self.assertTrue(future.result(timeout=5))
        self._drain_reset_queue()
        self.assertFalse(timed_out.is_set())
        self.smtp.sendmail.assert_called_once()

    def test_slow_smtp_does_not_block_other_account(self):
        self._full_setup()
        other = "other@example.org"
        result = platform_service.provision_business("Other", "other-reset", other)
        approval = platform_service.approve_business(result["business_id"])
        self._set_owner_password(
            result["business_id"], approval["invitation_url"].rsplit("/", 1)[-1]
        )
        blocked, release, delivered = Event(), Event(), Event()

        def send(sender, recipients, message):
            if recipients == [self.OWNER_EMAIL]:
                blocked.set()
                release.wait(timeout=15)
            elif recipients == [other]:
                delivered.set()

        self.smtp.sendmail.side_effect = send
        for email in (self.OWNER_EMAIL, other):
            csrf = self._csrf(self.client.get("/forgot"))
            response = self.client.post("/forgot", data={"email": email, "csrf_token": csrf})
            self.assertEqual(response.status_code, 302)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(password_reset_queue.process_one_password_reset)
            try:
                self.assertTrue(blocked.wait(timeout=5))
                second = pool.submit(password_reset_queue.process_one_password_reset)
                self.assertTrue(delivered.wait(timeout=5))
                self.assertFalse(first.done())
                self.assertTrue(second.result(timeout=5))
            finally:
                release.set()
            self.assertTrue(first.result(timeout=5))
        self.assertEqual(self.smtp.sendmail.call_count, 2)

    def test_submit_failure_after_enqueue_releases_only_once(self):
        csrf = self._csrf(self.client.get("/forgot"))
        with (
            patch.object(
                auth_public, "enqueue_password_reset", side_effect=RuntimeError("private")
            ),
            self.assertLogs(application.app.logger, level="ERROR"),
        ):
            response = self.client.post(
                "/forgot", data={"email": self.OWNER_EMAIL, "csrf_token": csrf}
            )
        self.assertEqual((response.status_code, response.location), (302, "/forgot?sent=1"))

    def test_rejected_certificate_stops_before_login(self):
        self.smtp.starttls.side_effect = ssl.SSLCertVerificationError("hostname mismatch")
        with (
            patch.dict(os.environ, {"SMTP_USER": "smtp@example.org"}),
            self.assertLogs("turnobot.notifications", level="ERROR"),
        ):
            sent, reason = auth_public.notifications.send_password_reset_email(
                self.OWNER_EMAIL, "https://example.org/reset/example"
            )
        self.assertFalse(sent)
        self.assertEqual(reason, "send_failed")
        context = self.smtp.starttls.call_args.kwargs["context"]
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.smtp.login.assert_not_called()
        self.smtp.sendmail.assert_not_called()

    def test_forgot_queue_full_returns_generic_response(self):
        csrf = self._csrf(self.client.get("/forgot"))
        with (
            patch.dict(os.environ, {"PASSWORD_RESET_ENCRYPTION_KEY": ""}),
            self.assertLogs(application.app.logger, level="ERROR"),
        ):
            response = self.client.post(
                "/forgot", data={"email": self.OWNER_EMAIL, "csrf_token": csrf}
            )
        self.assertEqual(self._query("SELECT count(*) AS n FROM password_reset_queue")[0]["n"], 0)
        self.assertEqual((response.status_code, response.location), (302, "/forgot?sent=1"))

    def test_forgot_executor_unavailable_releases_capacity(self):
        with (
            patch.object(auth_public, "_reset_slots") as slots,
            patch.object(auth_public._reset_executor, "submit", side_effect=RuntimeError("closed")),
            self.assertLogs(application.app.logger, level="ERROR"),
        ):
            with application.app.app_context():
                auth_public._submit_reset_task(lambda: None)
        slots.release.assert_called_once_with()

    def test_forgot_mail_errors_do_not_disclose_account(self):
        self._full_setup()

        def submit():
            csrf = self._csrf(self.client.get("/forgot"))
            response = self.client.post(
                "/forgot", data={"csrf_token": csrf, "email": self.OWNER_EMAIL}
            )
            password_reset_queue.process_one_password_reset()
            self.assertEqual((response.status_code, response.location), (302, "/forgot?sent=1"))

        self.smtp.starttls.side_effect = smtplib.SMTPException("private SMTP detail")
        submit()
        self.smtp.sendmail.assert_not_called()
        with (
            patch(
                "services.notifications.send_password_reset_email",
                side_effect=RuntimeError("private SMTP detail"),
            ),
            self.assertLogs("turnobot.password_reset_queue", level="ERROR") as logs,
        ):
            self._execute(
                "UPDATE password_reset_queue SET next_retry_at = NULL WHERE status = 'queued'"
            )
            password_reset_queue.process_one_password_reset()
        self.assertNotIn("private SMTP detail", str(logs.output))

    def test_missing_smtp_does_not_undo_change(self):
        _, token = self._full_setup()
        with (
            patch("services.notifications.smtp_configured", return_value=False),
            self.assertLogs("turnobot.notifications", level="ERROR"),
        ):
            result = platform_service.reset_password(token, "nueva-clave-segura")
        self.assertTrue(result["success"])
        self.assertIsNone(platform_service.get_reset_token(token))
        self.smtp.sendmail.assert_not_called()

    def test_reset_rejected_for_disabled_user(self):
        _, token = self._full_setup()
        self._execute("UPDATE users SET active = FALSE WHERE email = ?", (self.OWNER_EMAIL,))
        result = platform_service.request_password_reset(self.OWNER_EMAIL)
        self.assertTrue(result["success"])
        self.assertIsNone(result["reset_token"])
        consumed = platform_service.reset_password(token, "nueva-clave-segura-456")
        self.assertFalse(consumed["success"])
        self.assertEqual(consumed["reason"], "invalid_token")
        user = platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)
        self.assertFalse(user["active"])
        self.assertTrue(check_password_hash(user["password_hash"], self.OWNER_PASSWORD))

    def test_reset_revokes_all_sessions_and_logs_audit(self):
        result, approved = self._provision_and_approve()
        token = approved["invitation_url"].rsplit("/", 1)[-1]
        business_id = result["business_id"]
        self._set_owner_password(business_id, token)

        user = platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)
        create_session_scoped(user["id"], "hash1", "2099-01-01 00:00:00")

        reset_result = platform_service.request_password_reset(self.OWNER_EMAIL)
        consumed = platform_service.reset_password(
            reset_result["reset_token"], "nueva-clave-segura-456", ip_address="127.0.0.1"
        )
        self.assertTrue(consumed["success"])

        sessions = self._query("SELECT revoked FROM sessions WHERE user_id = ?", (user["id"],))
        self.assertTrue(sessions)
        self.assertTrue(all(s["revoked"] == 1 for s in sessions))

        audit = self._query(
            "SELECT action, actor_email FROM audit_log WHERE action = 'password_changed' ORDER BY id DESC LIMIT 1"
        )
        self.assertTrue(audit)
        self.assertEqual(audit[0]["actor_email"], self.OWNER_EMAIL)
        self.assertFalse(is_session_valid_scoped(user["id"], "hash1", "2026-01-01 00:00:00"))
        self.smtp.sendmail.assert_called_once()
        self.assertEqual(self.smtp.sendmail.call_args.args[1], [self.OWNER_EMAIL])
        message = message_from_string(self.smtp.sendmail.call_args.args[2])
        for part in message.get_payload():
            body = part.get_payload(decode=True).decode("utf-8")
            self.assertIn("restablecida", body)
            self.assertNotIn(reset_result["reset_token"], body)
            self.assertNotIn("nueva-clave-segura-456", body)

    def test_reset_does_not_reactivate_disabled_user_on_route(self):
        _, token = self._full_setup()
        url = f"/reset/{token}"
        csrf = self._csrf(self.client.get(url))
        self._execute("UPDATE users SET active = FALSE WHERE email = ?", (self.OWNER_EMAIL,))
        self.assertEqual(self.client.get(url).status_code, 404)
        response = self.client.post(
            url,
            data={
                "password": self.OWNER_PASSWORD,
                "password2": self.OWNER_PASSWORD,
                "csrf_token": csrf,
            },
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(self.OWNER_EMAIL, response.text)
        self.assertFalse(platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)["active"])

    def test_expired_and_superseded_tokens(self):
        _, old = self._full_setup()
        token = platform_service.request_password_reset(self.OWNER_EMAIL)["reset_token"]
        self.assertIsNone(platform_service.get_reset_token(old))
        self.assertFalse(platform_service.reset_password(old, self.OWNER_PASSWORD)["success"])
        self.assertIsNotNone(platform_service.get_reset_token(token))
        self._execute(
            "UPDATE password_reset_tokens SET expires_at = ? WHERE token_hash = ?",
            ("2000-01-01 00:00:00", platform_service.hash_token(token)),
        )
        self.assertIsNone(platform_service.get_reset_token(token))
        self.assertFalse(platform_service.reset_password(token, self.OWNER_PASSWORD)["success"])

    def test_rollback_when_session_revocation_fails(self):
        _, token = self._full_setup()
        user = platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)
        conn = get_connection()
        execute = conn.execute

        def fail_sessions(sql, *params):
            if "UPDATE sessions" in sql:
                raise RuntimeError("session failure")
            return execute(sql, *params)

        with patch("database.database.get_connection", wraps=get_connection) as factory:
            factory.return_value = unittest.mock.Mock(wraps=conn)
            factory.return_value.execute.side_effect = fail_sessions
            with self.assertRaisesRegex(RuntimeError, "session failure"):
                platform_service.reset_password(token, "clave-nueva-segura")
        self.assertIsNotNone(platform_service.get_reset_token(token))
        self.assertEqual(
            user["password_hash"],
            platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)["password_hash"],
        )
        self.smtp.sendmail.assert_not_called()

    def test_smtp_failure_preserves_password_and_audit(self):
        _, token = self._full_setup()
        password = "clave-nueva-segura"
        self.smtp.sendmail.side_effect = RuntimeError(token + password)
        with self.assertLogs("turnobot.notifications", level="ERROR") as logs:
            result = platform_service.reset_password(token, password)
        self.assertTrue(result["success"])
        self.smtp.sendmail.assert_called_once()
        user = platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)
        self.assertTrue(check_password_hash(user["password_hash"], password))
        self.assertIsNone(platform_service.get_reset_token(token))
        audit = self._query("SELECT * FROM audit_log WHERE action = 'password_changed'")
        self.assertEqual(len(audit), 1)
        data = str(logs.output) + str(dict(audit[0]))
        for secret in (token, password, platform_service.hash_token(token), user["password_hash"]):
            self.assertNotIn(secret, data)

    def test_audit_failure_rolls_back_and_allows_retry(self):
        result, token = self._full_setup()
        uid = result["user_id"]
        create_session_scoped(uid, "prior", "2099-01-01 00:00:00")
        with (
            patch.object(database, "_insert_platform_action", side_effect=RuntimeError(token)),
            self.assertLogs(database.logger, level="ERROR") as logs,
            self.assertRaises(RuntimeError),
        ):
            platform_service.reset_password(token, "nueva-clave-segura")
        self.assertNotIn(token, str(logs.output))
        self.assertTrue(is_session_valid_scoped(uid, "prior", "2026-01-01 00:00:00"))
        self.assertIsNotNone(platform_service.get_reset_token(token))
        user = platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)
        self.assertTrue(check_password_hash(user["password_hash"], self.OWNER_PASSWORD))
        self.smtp.sendmail.assert_not_called()
        self.assertTrue(platform_service.reset_password(token, "nueva-clave-segura")["success"])
        self.smtp.sendmail.assert_called_once()
        self.assertEqual(
            len(self._query("SELECT id FROM audit_log WHERE action = 'password_changed'")), 1
        )

    def test_failed_session_insert_releases_user_lock_for_reset(self):
        result, token = self._full_setup()
        user = platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)
        # La restricción NOT NULL fuerza un error después de adquirir el bloqueo.
        with self.assertRaises((sqlite3.IntegrityError, psycopg.IntegrityError)):
            create_session_scoped(
                result["user_id"], None, "2099-01-01 00:00:00", checked_hash=user["password_hash"]
            )
        self.assertFalse(
            self._query("SELECT id FROM sessions WHERE user_id = ?", (result["user_id"],))
        )
        self.assertTrue(platform_service.reset_password(token, "nueva-clave-segura")["success"])

    def test_login_with_old_hash_racing_reset_cannot_create_session(self):
        result, token = self._full_setup()
        url = "/b/test-reset-biz/login"
        csrf = self._csrf(self.client.get(url))
        audit_ready, commit, inserting = Event(), Event(), Event()
        insert_audit = database._insert_platform_action

        def pause_before_commit(*args):
            insert_audit(*args)
            audit_ready.set()
            if not commit.wait(15):
                raise TimeoutError("commit")

        def start_session(*args, **kwargs):
            inserting.set()
            return create_session_scoped(*args, **kwargs)

        def login(password):
            return self.client.post(
                url, data={"email": self.OWNER_EMAIL, "password": password, "csrf_token": csrf}
            )

        with (
            patch.object(database, "_insert_platform_action", side_effect=pause_before_commit),
            patch("routes.auth.create_session_scoped", side_effect=start_session),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            reset = pool.submit(platform_service.reset_password, token, "nueva-clave-segura")
            try:
                self.assertTrue(audit_ready.wait(5))
                old_login = pool.submit(login, self.OWNER_PASSWORD)
                self.assertTrue(inserting.wait(5))
                if database.get_backend() == "postgresql":
                    for _ in range(100):
                        if self._query("""SELECT pid FROM pg_stat_activity
                            WHERE datname = current_database() AND wait_event_type = 'Lock'
                            AND query LIKE 'SELECT password_hash, active FROM users%FOR SHARE%'"""):
                            break
                        commit.wait(0.02)
                    else:
                        self.fail("El login no esperó el bloqueo de la fila de usuario")
                self.assertFalse(old_login.done())
            finally:
                commit.set()
            self.assertTrue(reset.result(timeout=10)["success"])
            self.assertEqual(old_login.result(timeout=10).status_code, 200)
        self.assertFalse(
            self._query("SELECT id FROM sessions WHERE user_id = ?", (result["user_id"],))
        )
        with self.client.session_transaction() as session:
            self.assertNotIn("session_token", session)
        self.assertEqual(login("nueva-clave-segura").status_code, 302)

    def test_concurrent_deactivation_blocks_reset(self):
        _, token = self._full_setup()
        started = Event()

        def reset_connection():
            conn = get_connection()
            started.set()
            return conn

        with ThreadPoolExecutor(max_workers=1) as pool:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("UPDATE users SET active = FALSE WHERE email = ?", (self.OWNER_EMAIL,))
                with patch("database.database.get_connection", side_effect=reset_connection):
                    task = pool.submit(platform_service.reset_password, token, "clave-nueva-segura")
                    self.assertTrue(started.wait(10))
                    conn.commit()
                    self.assertEqual(task.result(timeout=15)["reason"], "invalid_token")
            finally:
                conn.close()
        user = platform_service.get_user_by_email_scoped(self.OWNER_EMAIL)
        self.assertFalse(user["active"])
        self.assertTrue(check_password_hash(user["password_hash"], self.OWNER_PASSWORD))
        self.smtp.sendmail.assert_not_called()

    def test_other_tenant_retains_password_session_and_token(self):
        _, token = self._full_setup()
        other = platform_service.provision_business("Other", "other-reset", "other@example.org")
        approved = platform_service.approve_business(other["business_id"])
        self._set_owner_password(
            other["business_id"], approved["invitation_url"].rsplit("/", 1)[-1]
        )
        other_token = platform_service.request_password_reset("other@example.org")["reset_token"]
        create_session_scoped(other["user_id"], "other-session", "2099-01-01 00:00:00")
        self.assertTrue(platform_service.reset_password(token, "clave-nueva-segura")["success"])
        self.assertTrue(
            is_session_valid_scoped(other["user_id"], "other-session", "2026-01-01 00:00:00")
        )
        self.assertEqual(platform_service.get_reset_token(other_token)["user_id"], other["user_id"])
        user = platform_service.get_user_by_email_scoped("other@example.org")
        self.assertTrue(check_password_hash(user["password_hash"], self.OWNER_PASSWORD))

    def test_csrf_and_mismatch_preserve_token(self):
        _, token = self._full_setup()
        url = f"/reset/{token}"
        self.assertEqual(self.client.post("/forgot").status_code, 400)
        self.assertEqual(self.client.post(url).status_code, 400)
        response = self.client.post(
            url,
            data={
                "csrf_token": self._csrf(self.client.get(url)),
                "password": self.OWNER_PASSWORD,
                "password2": "otra",
            },
        )
        self.assertIn("no coinciden", response.text)
        self.assertIsNotNone(platform_service.get_reset_token(token))
        self.smtp.sendmail.assert_not_called()

    def test_unexpected_notification_failure_is_safe(self):
        _, token = self._full_setup()
        with (
            patch(
                "services.notifications.send_password_changed_email",
                side_effect=RuntimeError(token),
            ),
            self.assertLogs(platform_service.logger, level="ERROR") as logs,
        ):
            result = platform_service.reset_password(token, "nueva-clave-segura")
        self.assertTrue(result["success"])
        self.assertNotIn(token, str(logs.output))
        self.assertIsNone(platform_service.get_reset_token(token))

    def test_older_request_cannot_revoke_newer_link(self):
        self._full_setup()
        for _ in range(2):
            csrf = self._csrf(self.client.get("/forgot"))
            response = self.client.post(
                "/forgot", data={"email": self.OWNER_EMAIL, "csrf_token": csrf}
            )
            self.assertEqual(response.status_code, 302)
        with patch(
            "services.notifications.send_password_reset_email", return_value=(True, None)
        ) as send:
            self._drain_reset_queue()
        token = send.call_args.args[1].rsplit("/", 1)[-1]
        self.assertIsNotNone(platform_service.get_reset_token(token))
        send.assert_called_once()

    def test_durable_request_survives_restart_without_plaintext_in_database(self):
        self._full_setup()
        csrf = self._csrf(self.client.get("/forgot"))
        self.assertEqual(
            self.client.post(
                "/forgot", data={"email": self.OWNER_EMAIL, "csrf_token": csrf}
            ).status_code,
            302,
        )
        queued = self._query("SELECT * FROM password_reset_queue")[0]
        self.assertEqual(queued["status"], "queued")
        self.assertNotIn(self.OWNER_EMAIL, queued["payload_encrypted"])
        plaintext_token = password_reset_queue._decrypt(queued["payload_encrypted"])["token"]
        self.assertNotIn(plaintext_token, str(dict(queued)))
        self.assertIsNone(queued["token_hash"])
        self.smtp.sendmail.assert_not_called()
        # Simulate a new worker process: only the database row is needed.
        password_reset_queue.recover_abandoned_password_resets()
        self.assertTrue(password_reset_queue.process_one_password_reset())
        self.smtp.sendmail.assert_called_once()
        sent_link = self.smtp.sendmail.call_args.args[2]
        self.assertNotIn(queued["payload_encrypted"], sent_link)
        done = self._query("SELECT * FROM password_reset_queue")[0]
        self.assertEqual(done["status"], "sent")
        self.assertIsNone(done["payload_encrypted"])

    def test_interruption_after_claim_and_issue_recovers_same_token(self):
        self._full_setup()
        password_reset_queue.enqueue_password_reset(self.OWNER_EMAIL, "https://example.org/reset/")
        claimed = password_reset_queue._claim()
        self.assertIsNotNone(claimed)
        self._execute(
            "UPDATE password_reset_queue SET claimed_at = ? WHERE id = ?",
            ("2000-01-01 00:00:00", claimed["id"]),
        )
        self.assertEqual(password_reset_queue.recover_abandoned_password_resets(), 1)
        claimed = password_reset_queue._claim()
        prepared = password_reset_queue._prepare(claimed)
        self.assertIsNotNone(prepared)
        self._execute(
            "UPDATE password_reset_queue SET claimed_at = ? WHERE id = ?",
            ("2000-01-01 00:00:00", claimed["id"]),
        )
        self.assertEqual(password_reset_queue.recover_abandoned_password_resets(), 1)
        self.assertTrue(password_reset_queue.process_one_password_reset())
        self.assertEqual(
            self._query("SELECT count(*) AS n FROM password_reset_tokens")[0]["n"], 2
        )  # one direct setup token and one durable token
        message = message_from_string(self.smtp.sendmail.call_args.args[2])
        self.assertIn(prepared[1], message.get_payload()[0].get_payload(decode=True).decode())
        self.assertEqual(
            self._query("SELECT status FROM password_reset_queue")[0]["status"], "sent"
        )

    def test_interruption_after_smtp_acceptance_reuses_same_link(self):
        self._full_setup()
        password_reset_queue.enqueue_password_reset(self.OWNER_EMAIL, "https://example.org/reset/")
        claimed = password_reset_queue._claim()
        prepared = password_reset_queue._prepare(claimed)
        self.assertIsNotNone(prepared)
        self.assertTrue(auth_public.notifications.send_password_reset_email(*prepared)[0])
        self._execute(
            "UPDATE password_reset_queue SET claimed_at = ? WHERE id = ?",
            ("2000-01-01 00:00:00", claimed["id"]),
        )
        self.assertEqual(password_reset_queue.recover_abandoned_password_resets(), 1)
        self.assertTrue(password_reset_queue.process_one_password_reset())
        self.assertEqual(self.smtp.sendmail.call_count, 2)
        for call in self.smtp.sendmail.call_args_list:
            message = message_from_string(call.args[2])
            self.assertIn(prepared[1], message.get_payload()[0].get_payload(decode=True).decode())
        self.assertEqual(self._query("SELECT count(*) AS n FROM password_reset_queue")[0]["n"], 1)

    def test_smtp_retry_then_recovery_erases_sensitive_payload(self):
        self._full_setup()
        password_reset_queue.enqueue_password_reset(self.OWNER_EMAIL, "https://example.org/reset/")
        self.smtp.sendmail.side_effect = smtplib.SMTPException("SMTP down")
        self.assertTrue(password_reset_queue.process_one_password_reset())
        retry = self._query("SELECT * FROM password_reset_queue")[0]
        self.assertEqual(retry["status"], "queued")
        self.assertEqual(retry["attempts"], 1)
        self.assertIsNotNone(retry["payload_encrypted"])
        self.assertIsNotNone(retry["next_retry_at"])
        self.smtp.sendmail.side_effect = None
        self._execute("UPDATE password_reset_queue SET next_retry_at = NULL")
        self.assertTrue(password_reset_queue.process_one_password_reset())
        done = self._query("SELECT * FROM password_reset_queue")[0]
        self.assertEqual(done["status"], "sent")
        self.assertEqual(done["attempts"], 2)
        self.assertIsNone(done["payload_encrypted"])
        self.assertEqual(self._query("SELECT count(*) AS n FROM password_reset_tokens")[0]["n"], 2)

    def test_expired_and_unknown_jobs_are_scrubbed(self):
        password_reset_queue.enqueue_password_reset("unknown@example.org", "https://example.org/")
        self.assertTrue(password_reset_queue.process_one_password_reset())
        row = self._query("SELECT status, payload_encrypted FROM password_reset_queue")[0]
        self.assertEqual(row["status"], "discarded")
        self.assertIsNone(row["payload_encrypted"])
        password_reset_queue.enqueue_password_reset("other@example.org", "https://example.org/")
        self._execute(
            "UPDATE password_reset_queue SET expires_at = ? WHERE status = 'queued'",
            ("2000-01-01 00:00:00",),
        )
        password_reset_queue.recover_abandoned_password_resets()
        self.assertFalse(password_reset_queue.process_one_password_reset())
        self.assertEqual(
            self._query(
                "SELECT count(*) AS n FROM password_reset_queue WHERE payload_encrypted IS NOT NULL"
            )[0]["n"],
            0,
        )
        self.smtp.sendmail.assert_not_called()

    def test_concurrent_workers_claim_once(self):
        self._full_setup()
        password_reset_queue.enqueue_password_reset(self.OWNER_EMAIL, "https://example.org/reset/")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda _: password_reset_queue.process_one_password_reset(), range(2))
            )
        self.assertEqual(results.count(True), 1)
        self.smtp.sendmail.assert_called_once()

    def test_late_finisher_cannot_clobber_reclaimed_task(self):
        self._full_setup()
        password_reset_queue.enqueue_password_reset(self.OWNER_EMAIL, "https://example.org/reset/")
        stale = password_reset_queue._claim()
        self.assertIsNotNone(stale)
        self._execute(
            "UPDATE password_reset_queue SET claimed_at = ? WHERE id = ?",
            ("2000-01-01 00:00:00", stale["id"]),
        )
        self.assertEqual(password_reset_queue.recover_abandoned_password_resets(), 1)
        current = password_reset_queue._claim()
        self.assertEqual(current["attempts"], stale["attempts"] + 1)

        self.assertIsNone(password_reset_queue._prepare(stale))
        password_reset_queue._finish(stale, False)
        password_reset_queue._finish(stale, True)

        row = self._query(
            "SELECT status, payload_encrypted, next_retry_at FROM password_reset_queue"
        )[0]
        self.assertEqual(row["status"], "processing")
        self.assertIsNotNone(row["payload_encrypted"])
        self.assertIsNone(row["next_retry_at"])

        password_reset_queue._finish(current, True)
        done = self._query("SELECT status, payload_encrypted FROM password_reset_queue")[0]
        self.assertEqual(done["status"], "sent")
        self.assertIsNone(done["payload_encrypted"])
        self.smtp.sendmail.assert_not_called()

    def test_retry_limit_discards_payload(self):
        self._full_setup()
        password_reset_queue.enqueue_password_reset(self.OWNER_EMAIL, "https://example.org/reset/")
        self.smtp.sendmail.side_effect = smtplib.SMTPException("SMTP down")
        for _ in range(4):
            self.assertTrue(password_reset_queue.process_one_password_reset())
            self._execute("UPDATE password_reset_queue SET next_retry_at = NULL")
        row = self._query("SELECT status, attempts, payload_encrypted FROM password_reset_queue")[0]
        self.assertEqual((row["status"], row["attempts"]), ("failed", 4))
        self.assertIsNone(row["payload_encrypted"])
        self.assertFalse(password_reset_queue.process_one_password_reset())

    def test_consumed_token_is_not_resent_after_smtp_recovers(self):
        self._full_setup()
        password_reset_queue.enqueue_password_reset(self.OWNER_EMAIL, "https://example.org/reset/")
        self.smtp.sendmail.side_effect = smtplib.SMTPException("SMTP down")
        self.assertTrue(password_reset_queue.process_one_password_reset())
        row = self._query("SELECT * FROM password_reset_queue")[0]
        token = password_reset_queue._decrypt(row["payload_encrypted"])["token"]
        self.assertTrue(platform_service.reset_password(token, "new-password-123456")["success"])
        self._wait_for_reset()
        self.smtp.reset_mock()
        self.smtp.sendmail.side_effect = None
        self._execute("UPDATE password_reset_queue SET next_retry_at = NULL")
        self.assertTrue(password_reset_queue.process_one_password_reset())
        self.assertEqual(
            self._query("SELECT status FROM password_reset_queue")[0]["status"], "discarded"
        )
        self.smtp.sendmail.assert_not_called()

    def test_deactivated_account_is_not_sent_on_retry(self):
        self._full_setup()
        password_reset_queue.enqueue_password_reset(self.OWNER_EMAIL, "https://example.org/reset/")
        self.smtp.sendmail.side_effect = smtplib.SMTPException("SMTP down")
        self.assertTrue(password_reset_queue.process_one_password_reset())
        self._execute("UPDATE users SET active = FALSE WHERE email = ?", (self.OWNER_EMAIL,))
        self.smtp.reset_mock()
        self.smtp.sendmail.side_effect = None
        self._execute("UPDATE password_reset_queue SET next_retry_at = NULL")
        self.assertTrue(password_reset_queue.process_one_password_reset())
        self.assertEqual(
            self._query("SELECT status FROM password_reset_queue")[0]["status"], "discarded"
        )
        self.smtp.sendmail.assert_not_called()

    def test_key_tampering_fails_closed_and_scrubs_at_retry_limit(self):
        self._full_setup()
        password_reset_queue.enqueue_password_reset(self.OWNER_EMAIL, "https://example.org/reset/")
        row = self._query("SELECT payload_encrypted FROM password_reset_queue")[0]
        altered = ("A" if row["payload_encrypted"][0] != "A" else "B") + row["payload_encrypted"][
            1:
        ]
        self._execute("UPDATE password_reset_queue SET payload_encrypted = ?", (altered,))
        for _ in range(4):
            with self.assertLogs("turnobot.password_reset_queue", level="ERROR"):
                self.assertTrue(password_reset_queue.process_one_password_reset())
            self._execute("UPDATE password_reset_queue SET next_retry_at = NULL")
        failed = self._query("SELECT status, payload_encrypted FROM password_reset_queue")[0]
        self.assertEqual(failed["status"], "failed")
        self.assertIsNone(failed["payload_encrypted"])
        self.smtp.sendmail.assert_not_called()

    def test_redirect_before_confirmation_smtp_finishes(self):
        _, token = self._full_setup()
        url = f"/reset/{token}"
        csrf = self._csrf(self.client.get(url))
        entered, release = Event(), Event()

        def slow_send(*args):
            entered.set()
            release.wait(10)

        self.smtp.sendmail.side_effect = slow_send
        with ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(
                self.client.post,
                url,
                data={
                    "csrf_token": csrf,
                    "password": self.OWNER_PASSWORD,
                    "password2": self.OWNER_PASSWORD,
                },
            )
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(response.result(timeout=2).status_code, 302)
                self.assertIsNone(platform_service.get_reset_token(token))
            finally:
                release.set()
                self._wait_for_reset()

    def test_reset_get_shows_email(self):
        result, reset_token = self._full_setup()
        page = self.client.get(f"/reset/{reset_token}")
        self.assertEqual(page.status_code, 200)
        self.assertIn(self.OWNER_EMAIL, page.text)

    def test_reset_invalid_token_returns_404(self):
        page = self.client.get("/reset/token-que-no-existe")
        self.assertEqual(page.status_code, 404)
        self.assertIn("vencido", page.text)

    def test_reset_post_sets_new_password(self):
        result, reset_token = self._full_setup()
        page = self.client.get(f"/reset/{reset_token}")
        csrf = self._csrf(page)
        new_password = "nueva-clave-segura-456"
        response = self.client.post(
            f"/reset/{reset_token}",
            data={"password": new_password, "password2": new_password, "csrf_token": csrf},
        )
        self.assertEqual(response.status_code, 302)


@pytest.mark.no_pg
@pytest.mark.parametrize(
    "port,user", [(25, ""), (2525, ""), (587, ""), (2525, "sender@example.org")]
)
@pytest.mark.parametrize(
    "failure", [None, smtplib.SMTPNotSupportedError, ssl.SSLCertVerificationError]
)
def test_sensitive_mail_requires_tls(monkeypatch, port, user, failure):
    monkeypatch.setenv("SMTP_HOST", "smtp.invalid")
    monkeypatch.setenv("SMTP_PORT", str(port))
    monkeypatch.setenv("SMTP_USER", user)
    monkeypatch.setenv("SMTP_PASSWORD", "")
    monkeypatch.setenv("EMAIL_FROM", "sender@example.org")
    with patch("services.notifications.smtplib.SMTP") as smtp:
        server = smtp.return_value.__enter__.return_value
        if failure:
            server.starttls.side_effect = failure("TLS unavailable")
        for send, args in [
            (
                auth_public.notifications.send_password_reset_email,
                ("https://example.org/reset/test",),
            ),
            (auth_public.notifications.send_password_changed_email, ()),
        ]:
            server.reset_mock()
            sent, _ = send("recipient@example.org", *args)
            server.starttls.assert_called_once()
            context = server.starttls.call_args.kwargs["context"]
            assert context.verify_mode == ssl.CERT_REQUIRED
            assert context.check_hostname
            if failure:
                assert not sent
                server.login.assert_not_called()
                server.sendmail.assert_not_called()
            else:
                assert sent
                expected = ["ehlo", "starttls", "ehlo"] + (["login"] if user else []) + ["sendmail"]
                assert [call[0] for call in server.method_calls] == expected


@pytest.mark.no_pg
def test_password_reset_queue_migration_preserves_existing_sqlite_data(tmp_path):
    path = tmp_path / "existing.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL)")
        connection.execute("CREATE TABLE existing_data (value TEXT NOT NULL)")
        connection.execute("INSERT INTO existing_data VALUES ('keep')")
        migration = (database.BASE_DIR / "migrations" / "036_password_reset_queue.sql").read_text(
            encoding="utf-8"
        )
        connection.executescript(migration)
        assert connection.execute("SELECT value FROM existing_data").fetchone()[0] == "keep"
        assert connection.execute("SELECT count(*) FROM password_reset_queue").fetchone()[0] == 0
