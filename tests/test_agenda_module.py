"""Pruebas del módulo "Mi agenda y avisos".

Cubre:
- Servicios: agenda, reports, notifications_queue, email_dispatcher,
  whatsapp_dispatcher, ai_assistant, queue_worker.
- Rutas: dashboard, canales, reportes, notificaciones, Google Calendar, IA, WhatsApp.
- Aislamiento multi-tenant (no acceso cruzado entre comercios).
- No mutaciones a través del asistente IA.
- No depender de credenciales externas (modo simulado).
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Barrier
from unittest import mock

import pytest

import app as application
import database.database as database
from database.database import get_connection

# Skip QueueWorker tests en Windows (fcntl no disponible)
_IS_WINDOWS = sys.platform == "win32"

_today_iso = date.today().isoformat()


def _insert_business(id_, slug, name="Negocio Test"):
    c = get_connection()
    try:
        c.execute(
            "INSERT OR IGNORE INTO businesses (id, name, slug) VALUES (?, ?, ?)", (id_, name, slug)
        )
        c.execute(
            """
            INSERT OR REPLACE INTO business_settings
                (business_id, business_name, slot_duration, break_between_slots, notifications_enabled)
            VALUES (?, ?, 60, 15, 1)
            """,
            (id_, name),
        )
        c.commit()
    finally:
        c.close()


def _to_minutes(time_str):
    hh, mm = map(int, time_str.split(":"))
    return hh * 60 + mm


def _insert_appointment(
    business_id,
    customer_name,
    service,
    appointment_date,
    appointment_time,
    status="confirmed",
    duration=60,
):
    c = get_connection()
    try:
        end_min = _to_minutes(appointment_time) + duration
        end_hhmm = f"{end_min // 60:02d}:{end_min % 60:02d}"
        cur = c.execute(
            """
            INSERT INTO appointments
                (customer_name, phone, service, appointment_date, appointment_time,
                 appointment_end, duration, status, business_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                customer_name,
                "3838439000",
                service,
                appointment_date,
                appointment_time,
                end_hhmm,
                duration,
                status,
                business_id,
            ),
        )
        c.commit()
        return cur.lastrowid
    finally:
        c.close()


class AgendaModuleBase(unittest.TestCase):
    """Clase base para pruebas del módulo agenda."""

    def setUp(self):
        application.rate_limit_state.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"

        self._original_db_backend = os.environ.get("DB_BACKEND")
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ.pop("DATABASE_URL", None)

        database.init_database()

        # Provisionar owner real con credenciales conocidas
        from werkzeug.security import generate_password_hash

        from database.seed_auth import provision_owner_from_bootstrap

        _insert_business(1, "el-corte", "El Corte")
        _insert_business(2, "otro-negocio", "Otro Negocio")

        provision_owner_from_bootstrap(1, "owner@test.local", generate_password_hash("testpass123"))

        # Configurar variable necesaria para WhatsApp dispatcher
        os.environ["WHATSAPP_ENCRYPTION_KEY"] = "test-encryption-key-32-bytes-long!!"

        # Insertar cuenta WhatsApp para el negocio 1
        c = get_connection()
        try:
            c.execute(
                """
                INSERT OR IGNORE INTO business_whatsapp_accounts
                    (business_id, waba_id, phone_number_id, status, access_token_encrypted)
                VALUES (1, 'waba-1', '123456789', 'connected', 'encrypted-token')
                """
            )
            c.commit()
        finally:
            c.close()

        from application import create_app

        self.app = create_app()
        self.client = self.app.test_client()

        self.original_hash = application.ADMIN_PASSWORD_HASH
        self.original_password = application.ADMIN_PASSWORD
        application.ADMIN_PASSWORD_HASH = None
        application.ADMIN_PASSWORD = None

        # Login como owner del negocio 1
        login_page = self.client.get("/login")
        self.csrf_login = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)
        self.client.post(
            "/login",
            data={
                "email": "owner@test.local",
                "password": "testpass123",
                "csrf_token": self.csrf_login,
            },
        )

        admin_page = self.client.get("/admin")
        csrf_match = re.search(r'name="csrf_token" value="([^"]+)"', admin_page.text)
        self.csrf_token = csrf_match.group(1) if csrf_match else self.csrf_login

    def tearDown(self):
        application.ADMIN_PASSWORD_HASH = self.original_hash
        application.ADMIN_PASSWORD = self.original_password
        database.DATABASE_PATH = self.original_database_path
        if self._original_db_backend is not None:
            os.environ["DB_BACKEND"] = self._original_db_backend
        else:
            os.environ.pop("DB_BACKEND", None)
        self.temp_dir.cleanup()


# ============================================================
# Pruebas de servicios
# ============================================================


class TestAgendaService(AgendaModuleBase):
    """Pruebas de services/agenda.py."""

    def test_dashboard_summary(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        _insert_appointment(1, "Bea", "Manicura", _today_iso, "10:00", "pending")

        from services.agenda import get_dashboard_summary

        summary = get_dashboard_summary(1)

        self.assertEqual(summary["business_id"], 1)
        self.assertEqual(summary["business_name"], "El Corte")
        self.assertEqual(summary["date"], _today_iso)
        self.assertEqual(summary["total_appointments_today"], 2)
        self.assertEqual(summary["confirmed_today"], 1)
        self.assertEqual(summary["pending_today"], 1)
        self.assertEqual(summary["cancelled_today"], 0)

    def test_dashboard_summary_isolated_by_business(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        _insert_appointment(2, "Bea", "Manicura", _today_iso, "10:00", "confirmed")

        from services.agenda import get_dashboard_summary

        s1 = get_dashboard_summary(1)
        s2 = get_dashboard_summary(2)

        self.assertEqual(s1["total_appointments_today"], 1)
        self.assertEqual(s2["total_appointments_today"], 1)
        self.assertEqual(s1["business_name"], "El Corte")
        self.assertEqual(s2["business_name"], "Otro Negocio")

    def test_get_today_appointments(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        _insert_appointment(1, "Bea", "Manicura", "2027-01-25", "10:00", "confirmed")

        from services.agenda import get_today_appointments

        apps = get_today_appointments(1)
        self.assertEqual(len(apps), 1)
        self.assertEqual(apps[0]["customer_name"], "Ana")

    def test_upsert_scheduled_reports(self):
        from services.agenda import upsert_scheduled_reports

        result = upsert_scheduled_reports(
            1,
            report_type="pdf",
            frequency="daily",
            delivery_time="09:00",
            timezone="America/Argentina/Buenos_Aires",
            recipient_email="test@test.com",
            recipient_whatsapp=None,
            enabled=True,
        )
        self.assertIsNotNone(result)
        self.assertTrue(result["enabled"])
        self.assertEqual(result["report_type"], "pdf")
        self.assertEqual(result["frequency"], "daily")

        # Actualizar (no duplicar)
        result2 = upsert_scheduled_reports(
            1,
            report_type="excel",
            frequency="weekly",
            delivery_time="10:00",
            timezone="America/Argentina/Buenos_Aires",
            recipient_email="test2@test.com",
            recipient_whatsapp=None,
            enabled=False,
        )
        self.assertEqual(result2["report_type"], "excel")
        self.assertEqual(result2["frequency"], "weekly")
        self.assertFalse(result2["enabled"])

    def test_scheduled_reports_isolated_by_business(self):
        from services.agenda import get_scheduled_reports, upsert_scheduled_reports

        upsert_scheduled_reports(
            1,
            report_type="pdf",
            frequency="daily",
            delivery_time="09:00",
            timezone="America/Argentina/Buenos_Aires",
            recipient_email="b1@test.com",
            recipient_whatsapp=None,
            enabled=True,
        )
        upsert_scheduled_reports(
            2,
            report_type="excel",
            frequency="weekly",
            delivery_time="10:00",
            timezone="America/Argentina/Buenos_Aires",
            recipient_email="b2@test.com",
            recipient_whatsapp=None,
            enabled=False,
        )

        r1 = get_scheduled_reports(1)
        r2 = get_scheduled_reports(2)
        self.assertEqual(r1["recipient_email"], "b1@test.com")
        self.assertEqual(r2["recipient_email"], "b2@test.com")


class TestReportsService(AgendaModuleBase):
    """Pruebas de services/reports.py."""

    def test_generate_pdf_report(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")

        from services.reports import generate_appointment_report_pdf

        pdf = generate_appointment_report_pdf(1)
        self.assertIsInstance(pdf, bytes)
        self.assertTrue(pdf.startswith(b"%PDF"))

        pypdf = pytest.importorskip("pypdf")
        reader = pypdf.PdfReader(io.BytesIO(pdf), strict=True)
        fonts = reader.pages[0]["/Resources"]["/Font"]
        # /F2 debe resolver realmente a Helvetica-Bold (sin asumir número de objeto).
        bold_font = fonts["/F2"].get_object()
        self.assertEqual(bold_font["/BaseFont"], "/Helvetica-Bold")
        regular_font = fonts["/F1"].get_object()
        self.assertEqual(regular_font["/BaseFont"], "/Helvetica")
        # El título usa negrita (F2) y no la fuente regular con tamaño de título.
        contents = reader.pages[0].get_contents().get_data()
        self.assertIn(b"/F2 16 Tf", contents)
        self.assertNotIn(b"/F1 16 Tf", contents)

    def test_generate_excel_report(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")

        from services.reports import generate_appointment_report_excel

        csv_data = generate_appointment_report_excel(1)
        self.assertIsInstance(csv_data, bytes)
        self.assertIn(b"Ana", csv_data)
        self.assertIn(b"Corte", csv_data)

    def test_report_filename(self):
        from services.reports import generate_report_filename

        name = generate_report_filename(1, "pdf", _today_iso)
        expected_date = _today_iso.replace("-", "")
        self.assertIn(f"turnobot_reporte_1_{expected_date}.pdf", name)
        name2 = generate_report_filename(1, "excel")
        self.assertIn("turnobot_reporte_1_", name2)
        self.assertTrue(name2.endswith(".csv"))


class TestNotificationsQueueService(AgendaModuleBase):
    """Pruebas de services/notifications_queue.py."""

    def test_enqueue_and_claim_task(self):
        from services.notifications_queue import (
            claim_next_queued_task,
            enqueue_notification_task,
            mark_task_sent,
        )

        task_id, created = enqueue_notification_task(
            business_id=1,
            channel="email",
            notification_type="confirmation",
            destination="test@test.com",
            subject="Test",
            payload_encrypted="{}",
            idempotency_key="test-1",
        )
        self.assertTrue(created)
        self.assertIsInstance(task_id, int)

        # Idempotencia: misma clave no duplica
        task_id2, created2 = enqueue_notification_task(
            business_id=1,
            channel="email",
            notification_type="confirmation",
            destination="test@test.com",
            subject="Test",
            payload_encrypted="{}",
            idempotency_key="test-1",
        )
        self.assertFalse(created2)
        self.assertEqual(task_id, task_id2)

        # Reclamar tarea
        task = claim_next_queued_task()
        self.assertIsNotNone(task)
        self.assertEqual(task["id"], task_id)
        self.assertEqual(task["status"], "processing")
        self.assertEqual(task["attempts"], 1)
        self.assertTrue(task["updated_at"])

        # Marcar como enviada
        ok = mark_task_sent(task_id)
        self.assertTrue(ok)

    def test_queue_stats(self):
        from services.notifications_queue import enqueue_notification_task, get_queue_stats

        enqueue_notification_task(
            business_id=1,
            channel="email",
            notification_type="confirmation",
            destination="a@test.com",
            subject="A",
            payload_encrypted="{}",
            idempotency_key="k1",
        )
        enqueue_notification_task(
            business_id=2,
            channel="whatsapp",
            notification_type="reminder",
            destination="+1234",
            subject="B",
            payload_encrypted="{}",
            idempotency_key="k2",
        )

        stats1 = get_queue_stats(1)
        self.assertEqual(stats1["queued"], 1)
        self.assertEqual(stats1["total"], 1)

        stats2 = get_queue_stats(2)
        self.assertEqual(stats2["queued"], 1)
        self.assertEqual(stats2["total"], 1)


class TestAIAssistantService(AgendaModuleBase):
    """Pruebas de services/ai_assistant.py - solo lectura, no mutaciones."""

    def test_get_service_popularity(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        _insert_appointment(1, "Bea", "Corte", _today_iso, "10:00", "confirmed")
        _insert_appointment(1, "Ceci", "Manicura", _today_iso, "11:00", "cancelled")

        from services.ai_assistant import execute_ai_assistant_tool

        result = execute_ai_assistant_tool("get_service_popularity", {}, 1)
        self.assertTrue(result["success"])
        self.assertEqual(result["total_appointments"], 3)
        services = {s["name"]: s for s in result["services"]}
        self.assertEqual(services["Corte"]["total_appointments"], 2)
        self.assertEqual(services["Manicura"]["total_appointments"], 1)

    def test_get_appointment_summary(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        _insert_appointment(1, "Bea", "Manicura", _today_iso, "10:00", "pending")

        from services.ai_assistant import execute_ai_assistant_tool

        result = execute_ai_assistant_tool(
            "get_appointment_summary", {"start_date": _today_iso, "end_date": _today_iso}, 1
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["by_status"]["confirmed"], 1)
        self.assertEqual(result["by_status"]["pending"], 1)

    def test_rejects_mutating_tools(self):
        from services.ai_assistant import execute_ai_assistant_tool

        result = execute_ai_assistant_tool("reservar_turno", {}, 1)
        self.assertFalse(result["success"])
        self.assertIn("no permitida", result["error"].lower())

        result2 = execute_ai_assistant_tool("create_appointment", {}, 1)
        self.assertFalse(result2["success"])

    def test_rejects_unknown_tools(self):
        from services.ai_assistant import execute_ai_assistant_tool

        result = execute_ai_assistant_tool("tool_inexistente", {}, 1)
        self.assertFalse(result["success"])
        self.assertIn("no reconocida", result["error"].lower())

    def test_ai_tools_isolated_by_business(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        _insert_appointment(2, "Bea", "Manicura", _today_iso, "10:00", "confirmed")

        from services.ai_assistant import execute_ai_assistant_tool

        r1 = execute_ai_assistant_tool("get_service_popularity", {}, 1)
        r2 = execute_ai_assistant_tool("get_service_popularity", {}, 2)
        self.assertEqual(r1["services"][0]["name"], "Corte")
        self.assertEqual(r2["services"][0]["name"], "Manicura")


class TestEmailDispatcher(AgendaModuleBase):
    """Pruebas de services/email_dispatcher.py (sin SMTP real)."""

    def test_send_email_notification_smtp_not_configured(self):
        from services.email_dispatcher import send_email_notification

        ok, reason = send_email_notification(
            1, destination="test@test.com", subject="Test", html="<p>Hola</p>", text="Hola"
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "smtp_not_configured")

    def test_send_report_email_smtp_not_configured(self):
        from services.email_dispatcher import send_report_email

        ok, reason = send_report_email(
            1,
            destination="test@test.com",
            subject="Reporte",
            html_body="<p>Reporte</p>",
            attachment_name="reporte.pdf",
            attachment_content=b"%PDF-1.4 test",
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "smtp_not_configured")


class TestWhatsAppDispatcher(AgendaModuleBase):
    """Pruebas de services/whatsapp_dispatcher.py."""

    def test_send_whatsapp_notification(self):
        from services.whatsapp_dispatcher import send_whatsapp_notification

        ok, reason = send_whatsapp_notification(
            1,
            recipient_wa_id="+1234567890",
            notification_type="confirmation",
            subject="Tu turno está confirmado",
            payload_encrypted=None,
        )
        self.assertTrue(ok)
        self.assertIsNone(reason)

    def test_is_whatsapp_configured(self):
        from services.whatsapp_dispatcher import is_whatsapp_configured

        # Ahora hay una cuenta WhatsApp conectada para el negocio 1
        self.assertTrue(is_whatsapp_configured(1))


@unittest.skipIf(_IS_WINDOWS, "fcntl no disponible en Windows")
class TestQueueWorker(AgendaModuleBase):
    """Pruebas de services/queue_worker.py."""

    def test_process_one_task_email(self):
        from services.notifications_queue import enqueue_notification_task
        from services.queue_worker import process_one_task

        enqueue_notification_task(
            business_id=1,
            channel="email",
            notification_type="confirmation",
            destination="test@test.com",
            subject="Test",
            payload_encrypted="{}",
            idempotency_key="wt-1",
        )

        processed = process_one_task()
        self.assertTrue(processed)

    def test_process_one_task_no_tasks(self):
        from services.queue_worker import process_one_task

        processed = process_one_task()
        self.assertFalse(processed)

    def test_recover_abandoned_tasks(self):
        from services.notifications_queue import enqueue_notification_task
        from services.queue_worker import recover_abandoned_tasks

        enqueue_notification_task(
            business_id=1,
            channel="email",
            notification_type="confirmation",
            destination="test@test.com",
            subject="Test",
            payload_encrypted="{}",
            idempotency_key="wt-2",
        )

        # Reclamar la tarea (pasa a processing) sin completarla
        from services.notifications_queue import claim_next_queued_task

        task = claim_next_queued_task()
        self.assertIsNotNone(task)
        self.assertEqual(task["status"], "processing")

        # Simular abandono: actualizar updated_at a hace mucho tiempo
        c = get_connection()
        try:
            c.execute(
                """
                UPDATE notification_queue
                SET updated_at = datetime('now', '-2 hours')
                WHERE id = ?
                """,
                (task["id"],),
            )
            c.commit()
        finally:
            c.close()

        recovered = recover_abandoned_tasks()
        self.assertEqual(recovered, 1)

    def test_advisory_lock_prevents_duplicate_workers(self):
        from services.queue_worker import _AdvisoryLock

        lock1 = _AdvisoryLock()
        lock2 = _AdvisoryLock()

        self.assertTrue(lock1.acquire())
        self.assertFalse(lock2.acquire())
        lock1.release()


# ============================================================
# Pruebas de rutas
# ============================================================


class TestAgendaRoutes(AgendaModuleBase):
    """Pruebas de routes/agenda.py."""

    def test_dashboard_route(self):
        response = self.client.get("/admin/agenda")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Mi agenda y avisos", response.data)

    def test_channels_toggle_route(self):
        response = self.client.post(
            "/admin/agenda/canales/toggle",
            data=json.dumps({"channel": "email", "enabled": True}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["channel"], "email")
        self.assertTrue(data["enabled"])

    def test_channels_toggle_invalid_channel(self):
        response = self.client.post(
            "/admin/agenda/canales/toggle",
            data=json.dumps({"channel": "sms", "enabled": True}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 400)

    def test_reports_config_route(self):
        response = self.client.get("/admin/agenda/reportes/config")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("enabled", data)

    def test_save_reports_config_route(self):
        response = self.client.post(
            "/admin/agenda/reportes/guardar",
            data=json.dumps(
                {
                    "report_type": "pdf",
                    "frequency": "daily",
                    "delivery_time": "09:00",
                    "timezone": "America/Argentina/Buenos_Aires",
                    "recipient_email": "test@test.com",
                    "enabled": True,
                }
            ),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["enabled"])

    def test_download_report_route(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        response = self.client.get("/admin/agenda/reportes/descargar?type=pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content_type, "application/pdf")
        self.assertTrue(response.data.startswith(b"%PDF"))

    def test_notification_history_route(self):
        response = self.client.get("/admin/agenda/notificaciones")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("items", data)
        self.assertIn("total", data)

    def test_queue_stats_route(self):
        response = self.client.get("/admin/agenda/cola/estadisticas")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("queued", data)
        self.assertIn("total", data)

    def test_google_calendar_connect_not_configured(self):
        response = self.client.post(
            "/admin/agenda/google-calendar/conectar",
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 503)

    def test_ai_config_route(self):
        response = self.client.get("/admin/agenda/ia/config")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("enabled", data)

    def test_ai_tools_route(self):
        response = self.client.get("/admin/agenda/ia/herramientas")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("tools", data)
        self.assertTrue(data["read_only"])

    def test_whatsapp_query_route(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        response = self.client.post(
            "/admin/agenda/whatsapp/query",
            data=json.dumps({"query": "¿Qué citas tengo hoy?"}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("response", data)
        self.assertIn("Ana", data["response"])

    def test_whatsapp_status_route(self):
        response = self.client.get("/admin/agenda/whatsapp/estado")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("configured", data)


# ============================================================
# Pruebas de aislamiento multi-tenant
# ============================================================


class TestMultiTenantIsolation(AgendaModuleBase):
    """Pruebas de aislamiento estricto por negocio."""

    def test_cannot_access_other_business_dashboard(self):
        _insert_appointment(2, "Bea", "Manicura", _today_iso, "10:00", "confirmed")

        from services.agenda import get_dashboard_summary

        s1 = get_dashboard_summary(1)
        s2 = get_dashboard_summary(2)

        self.assertEqual(s1["total_appointments_today"], 0)
        self.assertEqual(s2["total_appointments_today"], 1)
        self.assertNotEqual(s1["business_id"], s2["business_id"])

    def test_cannot_access_other_business_reports(self):
        from services.agenda import get_scheduled_reports, upsert_scheduled_reports

        upsert_scheduled_reports(
            1,
            report_type="pdf",
            frequency="daily",
            delivery_time="09:00",
            timezone="America/Argentina/Buenos_Aires",
            recipient_email="b1@test.com",
            recipient_whatsapp=None,
            enabled=True,
        )
        r1 = get_scheduled_reports(1)
        r2 = get_scheduled_reports(2)
        self.assertIsNotNone(r1)
        self.assertIsNone(r2)

    def test_ai_tools_isolated(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        _insert_appointment(2, "Bea", "Manicura", _today_iso, "10:00", "confirmed")

        from services.ai_assistant import execute_ai_assistant_tool

        r1 = execute_ai_assistant_tool("get_service_popularity", {}, 1)
        r2 = execute_ai_assistant_tool("get_service_popularity", {}, 2)
        self.assertEqual(r1["services"][0]["name"], "Corte")
        self.assertEqual(r2["services"][0]["name"], "Manicura")


# ============================================================
# Pruebas de validación externa con mocks
# ============================================================


class TestExternalValidations(AgendaModuleBase):
    """Pruebas con mocks para integraciones externas (sin credenciales reales)."""

    def test_email_dispatcher_smtp_mock(self):
        """Valida que el dispatcher de email maneje SMTP mock correctamente."""
        from services.email_dispatcher import send_email_notification

        with mock.patch.dict(
            os.environ,
            {
                "SMTP_HOST": "smtp.test.local",
                "SMTP_PORT": "587",
                "SMTP_USER": "test@test.local",
                "SMTP_PASSWORD": "test-password",
                "EMAIL_FROM": "test@test.local",
            },
            clear=False,
        ):
            with mock.patch("services.email_dispatcher.smtplib.SMTP") as mock_smtp:
                mock_server = mock.MagicMock()
                mock_smtp.return_value.__enter__.return_value = mock_server
                mock_server.ehlo.return_value = None
                mock_server.starttls.return_value = None
                mock_server.login.return_value = None
                mock_server.sendmail.return_value = {}

                ok, reason = send_email_notification(
                    1,
                    destination="dest@test.local",
                    subject="Test",
                    html="<p>Hola</p>",
                    text="Hola",
                )
                self.assertTrue(ok)
                self.assertIsNone(reason)
                mock_server.sendmail.assert_called_once()

    def test_email_dispatcher_smtp_failure(self):
        """Valida que fallos de SMTP se manejen sin revelar secretos."""
        from services.email_dispatcher import send_email_notification

        with mock.patch("services.email_dispatcher.smtplib.SMTP") as mock_smtp:
            mock_smtp.side_effect = Exception("Connection refused")

            ok, reason = send_email_notification(
                1, destination="dest@test.local", subject="Test", html="<p>Hola</p>", text="Hola"
            )
            self.assertFalse(ok)
            self.assertIsNotNone(reason)
            # No debe contener la contraseña
            self.assertNotIn("test-password", reason)

    def test_google_calendar_not_configured(self):
        """Valida que Google Calendar rechace sin credenciales."""
        from services.google_calendar import google_oauth_configured

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GOOGLE_CLIENT_ID", None)
            os.environ.pop("GOOGLE_CLIENT_SECRET", None)
            self.assertFalse(google_oauth_configured())

    def test_google_calendar_configured(self):
        """Valida que Google Calendar detecte credenciales."""
        from services.google_calendar import google_oauth_configured

        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "test-client-id", "GOOGLE_CLIENT_SECRET": "test-client-secret"},
            clear=False,
        ):
            self.assertTrue(google_oauth_configured())

    def test_google_calendar_generate_oauth_url(self):
        """Valida generación de URL de autorización OAuth."""
        from services.google_calendar import generate_google_oauth_url

        with mock.patch.dict(
            os.environ,
            {
                "GOOGLE_CLIENT_ID": "test-client-id",
                "GOOGLE_CLIENT_SECRET": "test-client-secret",
                "GOOGLE_REDIRECT_URI": "https://test.local/callback",
            },
            clear=False,
        ):
            result = generate_google_oauth_url(1)
            self.assertIn("authorization_url", result)
            self.assertIn("state", result)
            self.assertIn("accounts.google.com", result["authorization_url"])
            self.assertIn("scope", result["authorization_url"])

    def test_google_calendar_parse_state_valid(self):
        """Valida que el state de OAuth se parsee correctamente."""
        from services.google_calendar import generate_google_oauth_url, parse_google_oauth_state

        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "test-client-id", "GOOGLE_CLIENT_SECRET": "test-client-secret"},
            clear=False,
        ):
            result = generate_google_oauth_url(1)
            parsed = parse_google_oauth_state(result["state"])
            self.assertEqual(parsed, 1)

    def test_google_calendar_parse_state_invalid(self):
        """Valida que un state corrupto retorne None."""
        from services.google_calendar import parse_google_oauth_state

        self.assertIsNone(parse_google_oauth_state("invalid-state"))

    def test_whatsapp_dispatcher_no_encryption_key(self):
        """Valida que WhatsApp falle sin WHATSAPP_ENCRYPTION_KEY."""
        os.environ.pop("WHATSAPP_ENCRYPTION_KEY", None)

        from services.whatsapp_dispatcher import send_whatsapp_notification

        ok, reason = send_whatsapp_notification(
            1, recipient_wa_id="+1234567890", notification_type="confirmation", subject="Test"
        )
        self.assertFalse(ok)
        self.assertIsNotNone(reason)

    def test_ai_assistant_read_only_tools(self):
        """Valida que el asistente IA solo exponga herramientas de solo lectura."""
        from services.ai_assistant import AI_ASSISTANT_TOOLS, DEFAULT_ALLOWED_TOOLS

        tool_names = {decl.name for decl in AI_ASSISTANT_TOOLS.function_declarations}
        expected = {
            "get_appointment_summary",
            "get_client_statistics",
            "get_professional_occupancy",
            "get_service_popularity",
        }
        self.assertEqual(tool_names, expected)

        # Ninguna herramienta mutante está permitida
        from services.ai_assistant import MUTATING_TOOLS

        self.assertTrue(DEFAULT_ALLOWED_TOOLS.isdisjoint(MUTATING_TOOLS))

    def test_scheduler_idempotency_key(self):
        """Valida que las claves de idempotencia de reportes sean determinísticas."""
        from services.reports import generate_report_filename

        name1 = generate_report_filename(1, "pdf", _today_iso)
        name2 = generate_report_filename(1, "pdf", _today_iso)
        self.assertEqual(name1, name2)  # Mismo nombre para mismo negocio/fecha/tipo

    def test_queue_idempotency_key_prevents_duplicates(self):
        """Valida que la cola prevenga duplicados por idempotency_key."""
        from services.notifications_queue import enqueue_notification_task

        task_id1, created1 = enqueue_notification_task(
            business_id=1,
            channel="email",
            notification_type="test",
            destination="test@test.com",
            subject="Test",
            payload_encrypted="{}",
            idempotency_key="idem-1",
        )
        self.assertTrue(created1)

        task_id2, created2 = enqueue_notification_task(
            business_id=1,
            channel="email",
            notification_type="test",
            destination="test@test.com",
            subject="Test",
            payload_encrypted="{}",
            idempotency_key="idem-1",
        )
        self.assertFalse(created2)
        self.assertEqual(task_id1, task_id2)

    def test_queue_stats_empty(self):
        """Valida estadísticas de cola vacía."""
        from services.notifications_queue import get_queue_stats

        stats = get_queue_stats(999)
        self.assertEqual(stats["total"], 0)
        self.assertEqual(stats["queued"], 0)


class TestGoogleCalendarServiceMore(AgendaModuleBase):
    """Pruebas adicionales de services/google_calendar.py."""

    def test_make_oauth_state_roundtrip(self):
        from services.google_calendar import generate_google_oauth_url, parse_google_oauth_state

        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "test-client-id", "GOOGLE_CLIENT_SECRET": "test-client-secret"},
            clear=False,
        ):
            result = generate_google_oauth_url(42)
            parsed = parse_google_oauth_state(result["state"])
            self.assertEqual(parsed, 42)

    def test_parse_google_oauth_state_tampered(self):
        from services.google_calendar import parse_google_oauth_state

        with mock.patch.dict(
            os.environ, {"GOOGLE_CLIENT_SECRET": "test-client-secret"}, clear=False
        ):
            self.assertIsNone(parse_google_oauth_state("invalid-state"))
        self.assertIsNone(parse_google_oauth_state(""))

    def test_sync_appointment_not_configured(self):
        from services.google_calendar import sync_appointment_to_google_calendar

        for key in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
            os.environ.pop(key, None)

        result = sync_appointment_to_google_calendar(
            1,
            appointment_id=1,
            customer_name="Ana",
            service="Corte",
            appointment_date=_today_iso,
            appointment_time="09:00",
            appointment_end="10:00",
            professional=None,
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["reason"], "not_configured")

    def test_disconnect_google_calendar(self):
        from services.google_calendar import disconnect_google_calendar

        self.assertFalse(disconnect_google_calendar(999))


class TestQueueWorkerMore(AgendaModuleBase):
    """Pruebas adicionales de services/queue_worker.py."""

    def test_process_one_task_unknown_channel(self):
        from services.notifications_queue import enqueue_notification_task

        with self.assertRaises(ValueError):
            enqueue_notification_task(
                business_id=1,
                channel="canal_inexistente",
                notification_type="test",
                destination="test@test.com",
                subject="Test",
                payload_encrypted="{}",
                idempotency_key="wt-unknown",
            )

    def test_recover_abandoned_tasks_none(self):
        from services.queue_worker import recover_abandoned_tasks

        recovered = recover_abandoned_tasks()
        self.assertEqual(recovered, 0)


class TestEmailDispatcherMore(AgendaModuleBase):
    """Pruebas adicionales de services/email_dispatcher.py."""

    def test_get_business_notification_email_without_settings(self):
        from services.email_dispatcher import get_business_notification_email

        self.assertIsNone(get_business_notification_email(999))

    def test_get_business_notification_email_with_settings(self):
        from services.email_dispatcher import get_business_notification_email

        c = get_connection()
        try:
            c.execute(
                """
                INSERT OR REPLACE INTO business_settings
                    (business_id, business_name, slot_duration, break_between_slots,
                     notifications_enabled, notification_email)
                VALUES (1, 'Test Biz', 60, 15, 1, 'biz@test.local')
                """
            )
            c.commit()
        finally:
            c.close()

        email = get_business_notification_email(1)
        self.assertEqual(email, "biz@test.local")


class TestAgendaRoutesMore(AgendaModuleBase):
    """Pruebas adicionales de routes/agenda.py."""

    def test_google_calendar_disconnect_route(self):
        response = self.client.post(
            "/admin/agenda/google-calendar/desconectar",
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertFalse(data["disconnected"])

    def test_requeue_errors_route(self):
        response = self.client.post(
            "/admin/agenda/cola/reencolar",
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("requeued", data)

    def test_channels_toggle_csrf_failure(self):
        response = self.client.post(
            "/admin/agenda/canales/toggle",
            data=json.dumps({"channel": "email", "enabled": True}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_save_reports_config_invalid_type(self):
        response = self.client.post(
            "/admin/agenda/reportes/guardar",
            data=json.dumps(
                {
                    "report_type": "invalido",
                    "frequency": "daily",
                    "delivery_time": "09:00",
                    "enabled": True,
                }
            ),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 400)

    def test_whatsapp_query_empty(self):
        response = self.client.post(
            "/admin/agenda/whatsapp/query",
            data=json.dumps({"query": ""}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 400)


class TestWhatsAppDispatcherMore(AgendaModuleBase):
    """Pruebas adicionales de services/whatsapp_dispatcher.py."""

    def test_send_whatsapp_with_encrypted_payload(self):
        from services.whatsapp.crypto import encrypt_secret
        from services.whatsapp_dispatcher import send_whatsapp_notification

        payload = encrypt_secret(
            '{"customer_name": "Ana", "service": "Corte", '
            '"appointment_date": "2027-01-20", "appointment_time": "09:00"}'
        )

        ok, reason = send_whatsapp_notification(
            1,
            recipient_wa_id="+1234567890",
            notification_type="confirmation",
            subject=None,
            payload_encrypted=payload,
        )
        self.assertTrue(ok)
        self.assertIsNone(reason)

    def test_is_whatsapp_configured_no_account(self):
        from services.whatsapp_dispatcher import is_whatsapp_configured

        self.assertFalse(is_whatsapp_configured(999))


class TestAIAssistantMore(AgendaModuleBase):
    """Pruebas adicionales de services/ai_assistant.py."""

    def test_get_client_statistics(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        _insert_appointment(1, "Ana", "Manicura", _today_iso, "10:00", "pending")

        from services.ai_assistant import execute_ai_assistant_tool

        result = execute_ai_assistant_tool("get_client_statistics", {}, 1)
        self.assertTrue(result["success"])
        self.assertEqual(result["total_unique_clients"], 1)
        self.assertEqual(len(result["clients"]), 1)
        self.assertEqual(result["clients"][0]["name"], "Ana")

    def test_get_professional_occupancy(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")

        from services.ai_assistant import execute_ai_assistant_tool

        result = execute_ai_assistant_tool("get_professional_occupancy", {}, 1)
        self.assertTrue(result["success"])
        self.assertEqual(len(result["professionals"]), 1)

    def test_execute_ai_tool_handler_exception(self):
        from services.ai_assistant import execute_ai_assistant_tool

        result = execute_ai_assistant_tool(
            "get_appointment_summary", {"start_date": "fecha-invalida"}, 1
        )
        self.assertIn("success", result)

    def test_invalid_business_id(self):
        from services.ai_assistant import execute_ai_assistant_tool

        for invalid_business_id in (-1, 0, "abc", None):
            result = execute_ai_assistant_tool("get_service_popularity", {}, invalid_business_id)
            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "business_id inválido")

    def test_invalid_business_id_does_not_execute_handler(self):
        from unittest.mock import Mock, patch

        import services.ai_assistant as ai_assistant

        handler = Mock(return_value={"ok": True})
        with patch.dict(
            ai_assistant.AI_ASSISTANT_TOOL_HANDLERS, {"get_service_popularity": handler}
        ):
            result = ai_assistant.execute_ai_assistant_tool("get_service_popularity", {}, -1)

        self.assertFalse(result["success"])
        handler.assert_not_called()


_CALLBACK = "/admin/agenda/google-calendar/callback"


def _assert_single_calendar_exchange(app, client, state):
    """Dos peticiones independientes parten de una copia idéntica de la cookie."""
    cookie_name = app.config["SESSION_COOKIE_NAME"]
    cookie = client.get_cookie(cookie_name).value
    ready = Barrier(2, timeout=10)

    def submit(code):
        worker = app.test_client()
        worker.set_cookie(cookie_name, cookie)
        ready.wait()
        return worker.post(_CALLBACK, data={"code": code, "state": state}).status_code

    with (
        mock.patch("routes.agenda.exchange_google_oauth_code", return_value={}) as exchange,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        assert sorted(pool.map(submit, ("first", "second"))) == [200, 403]
        exchange.assert_called_once()


def test_google_calendar_callback_concurrent_postgresql(app, client, monkeypatch):
    from werkzeug.security import generate_password_hash

    from database.seed_auth import provision_owner_from_bootstrap

    application.rate_limit_state.clear()
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid-test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csecret-test")
    with app.app_context():
        provision_owner_from_bootstrap(1, "owner@test.local", generate_password_hash("testpass123"))
    client.get("/login")
    with client.session_transaction() as sess:
        token = sess["csrf_token"]
    client.post(
        "/login", data={"email": "owner@test.local", "password": "testpass123", "csrf_token": token}
    )
    with client.session_transaction() as sess:
        token = sess["csrf_token"]
    start = client.post("/admin/agenda/google-calendar/conectar", data={"csrf_token": token})
    assert start.status_code == 200
    _assert_single_calendar_exchange(app, client, start.get_json()["state"])


class TestAgendaRoutesExtended(AgendaModuleBase):
    """Cobertura adicional de ramas de routes/agenda.py."""

    # --- Canales -----------------------------------------------------------

    def test_channels_status_route(self):
        response = self.client.get("/admin/agenda/canales")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("channels", data)
        self.assertEqual(data["business_id"], 1)

    def test_channels_toggle_rejects_invalid_enabled(self):
        response = self.client.post(
            "/admin/agenda/canales/toggle",
            data=json.dumps({"channel": "email", "enabled": "quizas"}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Estado", response.get_json()["error"])

    # --- Reportes programados ---------------------------------------------

    def test_save_reports_rejects_invalid_frequency(self):
        response = self.client.post(
            "/admin/agenda/reportes/guardar",
            data=json.dumps({"report_type": "pdf", "frequency": "monthly"}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 400)

    def test_save_reports_rejects_invalid_type(self):
        response = self.client.post(
            "/admin/agenda/reportes/guardar",
            data=json.dumps({"report_type": "word", "frequency": "daily"}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 400)

    def test_save_reports_returns_500_on_persistence_error(self):
        with mock.patch(
            "routes.agenda.upsert_scheduled_reports", side_effect=RuntimeError("db rota")
        ):
            response = self.client.post(
                "/admin/agenda/reportes/guardar",
                data=json.dumps({"report_type": "pdf", "frequency": "daily"}),
                content_type="application/json",
                headers={"X-CSRF-Token": self.csrf_token},
            )
        self.assertEqual(response.status_code, 500)

    # --- Descarga de reportes ---------------------------------------------

    def test_download_report_rejects_invalid_type(self):
        response = self.client.get("/admin/agenda/reportes/descargar?type=docx")
        self.assertEqual(response.status_code, 400)

    def test_download_report_excel(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "09:00", "confirmed")
        response = self.client.get("/admin/agenda/reportes/descargar?type=excel")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.content_type)
        self.assertIn("attachment", response.headers["Content-Disposition"])

    # --- Cola de notificaciones -------------------------------------------

    def test_requeue_errors_route(self):
        response = self.client.post(
            "/admin/agenda/cola/reencolar", headers={"X-CSRF-Token": self.csrf_token}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("requeued", response.get_json())

    def test_requeue_errors_requires_csrf(self):
        response = self.client.post("/admin/agenda/cola/reencolar")
        self.assertEqual(response.status_code, 400)

    # --- Google Calendar OAuth --------------------------------------------

    def _start_calendar_oauth(self, prefix=""):
        response = self.client.post(
            f"{prefix}/admin/agenda/google-calendar/conectar", data={"csrf_token": self.csrf_token}
        )
        self.assertEqual(response.status_code, 200)
        return response.get_json()["state"]

    @mock.patch.dict(os.environ, GOOGLE_CLIENT_ID="cid-test", GOOGLE_CLIENT_SECRET="csecret-test")
    def test_google_calendar_connect_requires_valid_csrf(self):
        for prefix in ("", "/b/el-corte"):
            for data in ({}, {"csrf_token": "invalid"}):
                with self.subTest(prefix=prefix, missing=not data):
                    response = self.client.post(
                        f"{prefix}/admin/agenda/google-calendar/conectar", data=data
                    )
                    self.assertEqual(response.status_code, 400)

    @mock.patch.dict(os.environ, GOOGLE_CLIENT_ID="cid-test", GOOGLE_CLIENT_SECRET="csecret-test")
    def test_google_calendar_callback_rejects_other_session(self):
        state = self._start_calendar_oauth("/b/el-corte")
        other = self.app.test_client()
        other.get("/login")
        with other.session_transaction() as sess:
            token = sess["csrf_token"]
        other.post(
            "/login",
            data={"email": "owner@test.local", "password": "testpass123", "csrf_token": token},
        )
        with other.session_transaction() as sess:
            self.assertIn("user_id", sess)
        path = "/b/el-corte/admin/agenda/google-calendar/callback"
        with mock.patch("routes.agenda.exchange_google_oauth_code", return_value={}) as exchange:
            response = other.post(path, data={"code": "abc", "state": state})
            self.assertEqual(response.status_code, 403)
            exchange.assert_not_called()
            response = self.client.post(path, data={"code": "abc", "state": state})
            self.assertEqual(response.status_code, 200)
            exchange.assert_called_once_with(1, code="abc")

    def test_google_hybrid_panel_settings_are_scoped_and_csrf_protected(self):
        from database.database import create_resource_scoped
        from services.whatsapp.crypto import encrypt_secret

        resource = create_resource_scoped(1, "Profesional local")
        foreign = create_resource_scoped(2, "Profesional ajeno")
        connection = get_connection()
        try:
            connection.execute(
                """INSERT INTO google_calendar_connections
                   (business_id, google_calendar_id, generation, access_token_encrypted)
                   VALUES (1, 'primary', 'hybrid-generation', ?)""",
                (encrypt_secret("example-access"),),
            )
            connection.commit()
        finally:
            connection.close()

        url = "/admin/agenda/google-calendar/modalidad"
        assert (
            self.client.post(url, data={"mode": "hybrid", "resource_id": resource}).status_code
            == 400
        )
        assert (
            self.client.post(
                url, data={"mode": "unknown", "csrf_token": self.csrf_token}
            ).status_code
            == 400
        )
        foreign_response = self.client.post(
            url,
            data={"mode": "hybrid", "resource_id": foreign, "csrf_token": self.csrf_token},
            follow_redirects=True,
        )
        assert foreign_response.status_code == 200
        assert "Profesional ajeno" not in foreign_response.text
        assert "elegí un recurso activo" in foreign_response.text
        response = self.client.post(
            url,
            data={"mode": "hybrid", "resource_id": resource, "csrf_token": self.csrf_token},
            follow_redirects=True,
        )
        assert "Recurso asociado" in response.text
        assert "Profesional local" in response.text
        refresh = self.client.post(
            url, data={"mode": "refresh", "csrf_token": self.csrf_token}, follow_redirects=True
        )
        assert "Actualización de disponibilidad programada" in refresh.text
        paused = self.client.post(
            "/admin/agenda/google-calendar/sincronizacion",
            data={"enabled": "0", "csrf_token": self.csrf_token},
            follow_redirects=True,
        )
        assert "Sincronización pausada" in paused.text
        basic = self.client.post(
            url, data={"mode": "basic", "csrf_token": self.csrf_token}, follow_redirects=True
        )
        assert "Recurso asociado" not in basic.text

    @mock.patch.dict(
        os.environ,
        GOOGLE_CLIENT_ID="cid-test",
        GOOGLE_CLIENT_SECRET="csecret-test",
        GOOGLE_REDIRECT_URI="http://localhost/admin",
    )
    def test_calendar_panel_returns_to_signed_second_business(self):
        from urllib.parse import parse_qs, urlsplit

        from werkzeug.security import generate_password_hash

        from database.seed_auth import provision_owner_from_bootstrap

        provision_owner_from_bootstrap(
            2, "second@test.local", generate_password_hash("testpass123")
        )
        client = self.app.test_client()
        client.get("/b/otro-negocio/login")
        with client.session_transaction() as sess:
            token = sess["csrf_token"]
        client.post(
            "/b/otro-negocio/login",
            data={"email": "second@test.local", "password": "testpass123", "csrf_token": token},
        )
        path = "/b/otro-negocio/admin/agenda"
        assert client.get(path + "/configuracion").status_code == 200
        with client.session_transaction() as sess:
            token = sess["csrf_token"]
        start = client.post(
            path + "/google-calendar/conectar", data={"csrf_token": token, "calendar_panel": "1"}
        )
        assert start.status_code == 303
        params = parse_qs(urlsplit(start.location).query)
        assert params["redirect_uri"] == ["http://localhost/admin/agenda/google-calendar/callback"]
        with mock.patch("routes.agenda.exchange_google_oauth_code", return_value={}) as exchange:
            result = client.post(_CALLBACK, data={"state": params["state"][0], "code": "simulated"})
        exchange.assert_called_once_with(2, code="simulated")
        assert result.status_code == 303
        assert result.location == path + "/configuracion"

    def test_google_calendar_connect_success(self):
        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "cid-test", "GOOGLE_CLIENT_SECRET": "csecret-test"},
            clear=False,
        ):
            response = self.client.post(
                "/admin/agenda/google-calendar/conectar",
                content_type="application/json",
                headers={"X-CSRF-Token": self.csrf_token},
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("authorization_url", data)
        self.assertIn("state", data)

    def test_google_calendar_callback_requires_params(self):
        self.assertEqual(self.client.get(_CALLBACK).status_code, 400)
        self.assertEqual(self.client.post(_CALLBACK, data={"code": "abc"}).status_code, 400)

    @mock.patch.dict(os.environ, GOOGLE_CLIENT_ID="cid-test", GOOGLE_CLIENT_SECRET="csecret-test")
    def test_google_calendar_callback_denied_by_google(self):
        state = self._start_calendar_oauth()
        with mock.patch("routes.agenda.exchange_google_oauth_code") as exchange:
            denied = self.client.post(_CALLBACK, data={"error": "access_denied", "state": state})
            self.assertEqual(denied.status_code, 400)
            self.assertIn("denegado", denied.get_json()["error"])
            retry = self.client.post(_CALLBACK, data={"code": "abc", "state": state})
            self.assertEqual(retry.status_code, 403)
            exchange.assert_not_called()

    def test_google_calendar_callback_rejects_invalid_state(self):
        response = self.client.post(_CALLBACK, data={"code": "abc", "state": "invalid"})
        self.assertEqual(response.status_code, 403)

    @mock.patch.dict(os.environ, GOOGLE_CLIENT_ID="cid-test", GOOGLE_CLIENT_SECRET="csecret-test")
    def test_google_calendar_callback_rejects_expired_state(self):
        with mock.patch("services.google_calendar.time", return_value=1000):
            state = self._start_calendar_oauth()
        with (
            mock.patch("services.google_calendar.time", return_value=1600),
            mock.patch("routes.agenda.exchange_google_oauth_code") as exchange,
        ):
            response = self.client.post(_CALLBACK, data={"code": "abc", "state": state})
            self.assertEqual(response.status_code, 403)
            exchange.assert_not_called()

    @mock.patch.dict(os.environ, GOOGLE_CLIENT_ID="cid-test", GOOGLE_CLIENT_SECRET="csecret-test")
    def test_google_calendar_callback_concurrent_sqlite(self):
        _assert_single_calendar_exchange(self.app, self.client, self._start_calendar_oauth())

    @mock.patch.dict(os.environ, GOOGLE_CLIENT_ID="cid-test", GOOGLE_CLIENT_SECRET="csecret-test")
    def test_google_calendar_callback_success(self):
        state = self._start_calendar_oauth()
        data = {"code": "abc", "state": state}
        with mock.patch(
            "routes.agenda.exchange_google_oauth_code",
            return_value={"connected": True, "google_calendar_id": "cal-1"},
        ) as exchange:
            # El navegador no envía la cookie Strict en el primer GET externo.
            landing = self.app.test_client().get(_CALLBACK, query_string=data)
            self.assertEqual(landing.status_code, 200)
            self.assertNotIn("Set-Cookie", landing.headers)
            self.assertEqual(landing.headers["Referrer-Policy"], "no-referrer")
            self.assertTrue(landing.cache_control.no_store)
            self.assertIn('method="post"', landing.text)
            exchange.assert_not_called()
            response = self.client.post(_CALLBACK, data=data)
            repeated = self.client.post(_CALLBACK, data={"code": "second", "state": state})
        self.assertEqual(repeated.status_code, 403)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["connected"])
        exchange.assert_called_once_with(1, code="abc")

    @mock.patch.dict(os.environ, GOOGLE_CLIENT_ID="cid-test", GOOGLE_CLIENT_SECRET="csecret-test")
    def test_google_calendar_callback_exchange_error(self):
        data = {"code": "abc", "state": self._start_calendar_oauth()}
        with mock.patch(
            "routes.agenda.exchange_google_oauth_code",
            side_effect=RuntimeError("Google no respondió"),
        ) as exchange:
            response = self.client.post(_CALLBACK, data=data)
            self.assertEqual(response.status_code, 500)
            self.assertEqual(self.client.post(_CALLBACK, data=data).status_code, 403)
            exchange.assert_called_once()

    def test_google_calendar_status_route(self):
        response = self.client.get("/admin/agenda/google-calendar/estado")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("connected", data)
        self.assertIn("configured", data)

    def test_google_calendar_disconnect_route(self):
        response = self.client.post(
            "/admin/agenda/google-calendar/desconectar", headers={"X-CSRF-Token": self.csrf_token}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("disconnected", response.get_json())

    def test_google_calendar_disconnect_requires_csrf(self):
        response = self.client.post("/admin/agenda/google-calendar/desconectar")
        self.assertEqual(response.status_code, 400)

    # --- Consultas WhatsApp del administrador ------------------------------

    def test_whatsapp_query_tomorrow_without_appointments(self):
        response = self.client.post(
            "/admin/agenda/whatsapp/query",
            data=json.dumps({"query": "Envíame la agenda de mañana"}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("mañana", response.get_json()["response"])

    def test_whatsapp_query_three_pm_with_match(self):
        _insert_appointment(1, "Ana", "Corte", _today_iso, "15:00", "confirmed")
        response = self.client.post(
            "/admin/agenda/whatsapp/query",
            data=json.dumps({"query": "¿Quién viene a las 3 PM?"}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("A las 3 PM hoy: Ana", response.get_json()["response"])

    def test_whatsapp_query_three_pm_without_match(self):
        response = self.client.post(
            "/admin/agenda/whatsapp/query",
            data=json.dumps({"query": "citas a las 3 pm"}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("No hay citas a las 3 PM hoy", response.get_json()["response"])

    def test_whatsapp_query_summary_branch(self):
        response = self.client.post(
            "/admin/agenda/whatsapp/query",
            data=json.dumps({"query": "dame un resumen general"}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Resumen de hoy", response.get_json()["response"])

    def test_whatsapp_query_rejects_empty_query(self):
        response = self.client.post(
            "/admin/agenda/whatsapp/query",
            data=json.dumps({"query": "   "}),
            content_type="application/json",
            headers={"X-CSRF-Token": self.csrf_token},
        )
        self.assertEqual(response.status_code, 400)

    def test_whatsapp_query_requires_csrf(self):
        response = self.client.post(
            "/admin/agenda/whatsapp/query",
            data=json.dumps({"query": "hoy"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    # --- Denegación sin membresía administrativa --------------------------

    def test_agenda_routes_denied_without_membership(self):
        from werkzeug.security import generate_password_hash

        from database.database import create_user_scoped

        create_user_scoped(
            "sin-membresia@test.local", generate_password_hash("clave-valida-1"), active=True
        )
        client = self.app.test_client()
        page = client.get("/login")
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        client.post(
            "/login",
            data={
                "email": "sin-membresia@test.local",
                "password": "clave-valida-1",
                "csrf_token": token,
            },
        )

        get_routes = [
            "/admin/agenda",
            "/admin/agenda/canales",
            "/admin/agenda/reportes/config",
            "/admin/agenda/reportes/descargar",
            "/admin/agenda/notificaciones",
            "/admin/agenda/cola/estadisticas",
            "/admin/agenda/google-calendar/estado",
            "/admin/agenda/ia/config",
            "/admin/agenda/whatsapp/estado",
        ]
        for path in get_routes:
            response = client.get(path)
            self.assertIn(response.status_code, (301, 302, 401, 403), path)

        post_routes = [
            "/admin/agenda/canales/toggle",
            "/admin/agenda/reportes/guardar",
            "/admin/agenda/cola/reencolar",
            "/admin/agenda/google-calendar/conectar",
            _CALLBACK,
            "/admin/agenda/google-calendar/desconectar",
            "/admin/agenda/whatsapp/query",
        ]
        for path in post_routes:
            response = client.post(path, json={})
            self.assertIn(response.status_code, (301, 302, 401, 403), path)


@pytest.mark.no_pg
class TestPDFWriterStructure(unittest.TestCase):
    """Valida el PDF generado por _PDFWriter con un parser mínimo propio.

    No depende de librerías externas: verifica que la tabla xref apunta a los
    offsets reales de cada objeto, que los números de objeto son únicos, que
    cada /Length coincide con los bytes reales del stream y que el contenido
    incluye texto y fuentes con codificación WinAnsi (caracteres españoles).
    """

    MARGIN = 54.0
    PAGE_WIDTH = 595.0
    PAGE_HEIGHT = 842.0

    @staticmethod
    def _build(pages: int) -> bytes:
        from services.reports import _PDFWriter

        pdf = _PDFWriter()
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 16)
        pdf.cell(0, 12, "Reporte - T\u00edtulo", ln=True, align="C")
        pdf.set_font("Helvetica", "", 11)
        pdf.cell(0, 8, "Fecha: 15/12/2026", ln=True, align="C")
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 8, "Espa\u00f1ol: ni\u00f1o, ma\u00f1ana", ln=True)
        for i in range(1, pages):
            pdf.add_page()
            pdf.set_font("Helvetica", "B", 12)
            pdf.cell(0, 8, f"P\u00e1gina {i + 1}", ln=True)
            pdf.set_font("Helvetica", "", 10)
            pdf.cell(0, 8, "L\u00ednea con accents", ln=True)
        return pdf.output()

    def _parse(self, out: bytes):
        """Devuelve (objects dict num->(offset, body), xref_start, size, root)."""
        self.assertTrue(out.startswith(b"%PDF-1.4\n"), "debe empezar con cabecera")
        self.assertTrue(out.rstrip().endswith(b"%%EOF"), "debe terminar en %%EOF")
        startxref = int(re.search(rb"startxref\s+(\d+)", out).group(1))
        xref_start = startxref
        # Objetos: "N 0 obj ... endobj"
        objects = {}
        for m in re.finditer(rb"(\d+) 0 obj\r?\n(.*?)\r?\nendobj", out, re.S):
            num = int(m.group(1))
            body = m.group(2)
            objects[num] = (m.start(), body)
        # Xref
        size_match = re.search(rb"/Size (\d+)", out[out.find(b"trailer") :])
        size = int(size_match.group(1))
        root_match = re.search(rb"/Root (\d+) 0 R", out[out.find(b"trailer") :])
        root = int(root_match.group(1))
        return objects, xref_start, size, root

    def _xref_entries(self, out: bytes, xref_start: int):
        """Parsea las entradas de la xref (desplazamientos por objeto 0..N-1)."""
        trailer_idx = out.find(b"trailer", xref_start)
        xref_section = out[xref_start:trailer_idx]
        lines = xref_section.splitlines()
        assert lines[0] == b"xref"
        count = int(lines[1].split()[1])
        entries = {}
        idx = 0
        for line in lines[2 : 2 + count]:
            parts = line.split()
            if len(parts) == 3:
                entries[idx] = int(parts[0])
                idx += 1
        assert idx == count, "deben parsearse todas las entradas de xref"
        return entries, count

    def test_xref_offsets_match_objects(self):
        for pages in (1, 2, 3, 4):
            with self.subTest(pages=pages):
                out = self._build(pages)
                objects, xref_start, size, root = self._parse(out)
                entries, count = self._xref_entries(out, xref_start)
                # /Size == total de objetos (índices 0..Size-1)
                self.assertEqual(size, count)
                self.assertEqual(root, 1)
                # Todo objeto con entrada xref válida debe estar en el offset real
                for num, (offset, body) in objects.items():
                    if num == 0:
                        continue
                    self.assertIn(num, entries, f"objeto {num} falta en xref")
                    self.assertEqual(entries[num], offset, f"offset xref incorrecto para {num}")
                    self.assertTrue(
                        body.startswith(b"<<") or b"obj" in body[:20],
                        f"cuerpo de {num} no parece un objeto",
                    )

    def test_object_numbers_unique_and_sequential(self):
        for pages in (1, 2, 3):
            with self.subTest(pages=pages):
                out = self._build(pages)
                objects, _, _, _ = self._parse(out)
                nums = sorted(objects)
                # 1 catálogo, 2 páginas, y por página: página + stream, luego 2 fuentes
                expected_min = 2 + 2 * pages + 2
                self.assertEqual(
                    nums,
                    list(range(1, expected_min + 1)),
                    "números de objeto deben ser 1..N sin huecos ni duplicados",
                )

    def test_stream_lengths_match_actual_bytes(self):
        for pages in (1, 2, 3):
            with self.subTest(pages=pages):
                out = self._build(pages)
                # Para cada "N 0 obj << /Length L >> stream\nDATA\nendstream", verificar L
                for m in re.finditer(
                    rb"(\d+) 0 obj\s*<< /Length (\d+) >>\s*stream\n(.*?)\nendstream", out, re.S
                ):
                    num = int(m.group(1))
                    declared = int(m.group(2))
                    data = m.group(3)
                    self.assertEqual(len(data), declared, f"/Length incorrecto en stream {num}")

    def test_pages_reference_valid_streams_and_fonts(self):
        for pages in (1, 2, 3):
            with self.subTest(pages=pages):
                out = self._build(pages)
                objects, _, size, _ = self._parse(out)
                # Cada página debe referenciar un stream existente y las fuentes /F1 /F2
                for _, body in objects.items():
                    if b"/Type /Page" in body and b"/Parent" in body:
                        contents = re.search(rb"/Contents (\d+) 0 R", body)
                        self.assertIsNotNone(contents, "página sin /Contents")
                        self.assertIn(
                            int(contents.group(1)),
                            objects,
                            "página referencia un stream inexistente",
                        )
                        self.assertIn(b"/F1", body)
                        self.assertIn(b"/F2", body)
                # Las fuentes /F1 y /F2 deben existir y ser distintas de páginas/streams.
                font_nums = {n for n, (_, b) in objects.items() if b"/BaseFont" in b}
                self.assertGreaterEqual(len(font_nums), 2, "se esperan al menos 2 fuentes")
                # Cada página debe referenciar sus fuentes por número real.
                page_nums = [
                    n for n, (_, b) in objects.items() if b"/Type /Page" in b and b"/Parent" in b
                ]
                for pn in page_nums:
                    body = objects[pn][1]
                    refs = set(int(x) for x in re.findall(rb"/F[12] (\d+) 0 R", body))
                    self.assertTrue(
                        refs.issubset(font_nums), "página referencia una fuente inexistente"
                    )
                    self.assertEqual(len(refs), 2, "página debe referenciar /F1 y /F2")

    def test_no_object_collisions_between_pages_and_fonts(self):
        # Con muchas páginas los streams NO deben colisionar con las fuentes 4/5.
        for pages in (2, 5, 8):
            with self.subTest(pages=pages):
                out = self._build(pages)
                objects, _, _, _ = self._parse(out)
                nums = sorted(objects)
                self.assertEqual(len(nums), len(set(nums)), "hay objetos duplicados")
                self.assertEqual(nums, list(range(1, len(nums) + 1)))

    def test_text_extraction_includes_spanish_accents(self):
        # Con 2 páginas aparece "Página" (con acento) además del título.
        for pages in (2, 3):
            with self.subTest(pages=pages):
                out = self._build(pages)
                text = out.decode("latin-1")
                self.assertIn("T\u00edtulo", text)
                self.assertIn("ni\u00f1o", text)
                self.assertIn("ma\u00f1ana", text)
                self.assertIn("P\u00e1gina", text)
                self.assertIn("L\u00ednea", text)
                # Fuentes deben declarar WinAnsiEncoding para que los viewers
                # mapeen los bytes latin-1 a Unicode correctamente.
                self.assertIn(b"/Encoding /WinAnsiEncoding", out)

    def test_center_alignment_within_available_width(self):
        from services.reports import _PDFWriter

        pdf = _PDFWriter()
        pdf.add_page()
        pdf.set_font("Helvetica", "", 12)
        pdf.cell(0, 10, "CENTRO", ln=True, align="C")
        op = pdf._content[0]
        m = re.search(r"TL ([\d.]+) ([\d.]+) Td \(CENTRO\)", op)
        tx = float(m.group(1))
        # Ancho disponible = 595 - 2*54 = 487; texto centrado empieza cerca del centro.
        available = self.PAGE_WIDTH - 2 * self.MARGIN
        text_width = 12 * len("CENTRO") * 0.5
        expected = self.MARGIN + (available - text_width) / 2
        self.assertAlmostEqual(tx, expected, places=1)
        self.assertGreaterEqual(tx, self.MARGIN, "centrado no debe quedar antes del margen")
        self.assertLessEqual(
            tx, self.MARGIN + available, "centrado no debe exceder el margen derecho"
        )

    def test_zero_width_uses_full_available_width_for_border(self):
        from services.reports import _PDFWriter

        pdf = _PDFWriter()
        pdf.add_page()
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 8, "X", border=1, align="L")
        # La última operación es el rect de borde con ancho = disponible.
        rect = pdf._content[-1]
        m = re.search(r"([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) re S", rect)
        self.assertIsNotNone(m, "debe emitirse un rect de borde")
        width = float(m.group(3))
        self.assertAlmostEqual(width, self.PAGE_WIDTH - 2 * self.MARGIN, places=1)

    def test_multi_page_content_not_mixed(self):
        from services.reports import _PDFWriter

        pdf = _PDFWriter()
        pdf.add_page()
        pdf.cell(0, 8, "Pagina Uno")
        pdf.add_page()
        pdf.cell(0, 8, "Pagina Dos")
        out = pdf.output()
        objects, _, _, _ = self._parse(out)
        # Cada página debe tener su propio stream con solo su texto.
        streams = [b for (_, b) in objects.values() if b"/Length" in b and b"stream" in b]
        self.assertEqual(len(streams), 2)
        all_text = b"".join(objects[n][1] for n in objects).decode("latin-1")
        self.assertIn("Pagina Uno", all_text)
        self.assertIn("Pagina Dos", all_text)


@pytest.mark.no_pg
class TestGenerateReportPdfStrict:
    """Valida generate_appointment_report_pdf con pypdf en modo estricto.

    No toca la BD: se sustituye get_today_appointments por datos sintéticos.
    pypdf es dependencia de desarrollo, así que en CI estos tests corren en
    lugar de omitirse; la validación estructural dependency-free vive en
    TestPDFWriterStructure.
    """

    @staticmethod
    def _appointment(aid, name, service, time_, status="confirmed"):
        return {
            "id": aid,
            "customer_name": name,
            "service": service,
            "professional": "Ana",
            "appointment_time": time_,
            "status": status,
        }

    def _run(self, monkeypatch, appointments):
        import services.reports as reports

        monkeypatch.setattr(reports, "get_today_appointments", lambda business_id: appointments)
        return reports.generate_appointment_report_pdf(1, business_name="El Corte")

    def test_strict_parse_text_accents_and_structure(self, monkeypatch):
        pypdf = pytest.importorskip("pypdf")

        appointments = [
            self._appointment(1, "Jos\u00e9 Luis", "Corte", "09:00"),
            self._appointment(2, "Mar\u00eda", "Manicura", "10:30", "pending"),
            self._appointment(3, "Luis", "Pelado", "11:00", "cancelled"),
        ]
        pdf_bytes = self._run(monkeypatch, appointments)

        reader = pypdf.PdfReader(__import__("io").BytesIO(pdf_bytes), strict=True)
        assert len(reader.pages) == 1

        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        # Contenido esperado presente.
        assert "Reporte de Agenda" in text
        assert "Jos\u00e9" in text
        assert "Mar\u00eda" in text
        assert "Corte" in text
        # Sin caracteres de reemplazo ni artefactos (cid:) de codificación.
        assert "\ufffd" not in text
        assert "(cid:" not in text

    def test_multi_page_via_writer_strict(self, monkeypatch):
        pypdf = pytest.importorskip("pypdf")
        from services.reports import _PDFWriter

        pdf = _PDFWriter()
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 12, "Primera p\u00e1gina", ln=True, align="C")
        pdf.add_page()
        pdf.set_font("Helvetica", "", 11)
        pdf.cell(0, 10, "Segunda p\u00e1gina con accents", ln=True)
        out = pdf.output()

        reader = pypdf.PdfReader(__import__("io").BytesIO(out), strict=True)
        assert len(reader.pages) == 2
        t0 = reader.pages[0].extract_text() or ""
        t1 = reader.pages[1].extract_text() or ""
        assert "Primera" in t0
        assert "Segunda" in t1
        assert "Primera" not in t1
        assert "Segunda" not in t0
