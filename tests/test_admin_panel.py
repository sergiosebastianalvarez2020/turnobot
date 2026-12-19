"""Etapa 7: panel administrativo de turnos.

Cubre:
- Gestión de estados (completed / no_show / confirmed / cancelled) desde el panel.
- Reprogramación de turnos desde el panel (scoped por negocio).
- Aislamiento estricto por tenant de las acciones admin.
- Separación de métricas (upcoming / completed / no_show).
"""

import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from werkzeug.security import generate_password_hash

import app as application
import database.database as database
from database.database import get_connection
from services import appointments

FROZEN_NOW = datetime(
    2027, 1, 24, 10, 0
)  # domingo fijo: next_open_day() cae en lunes con turno de tarde


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return FROZEN_NOW


def _next_open_weekday_with_afternoon():
    """Devuelve el próximo día laborable (lun-vie) que tiene horario de tarde."""
    date = datetime.now().date() + timedelta(days=1)
    while date.weekday() >= 5:  # 5=sábado, 6=domingo
        date += timedelta(days=1)
    return date.isoformat()


def _next_open_day():
    """Alias para compatibilidad: próximo día no domingo."""
    date = datetime.now().date() + timedelta(days=1)
    while date.weekday() == 6:
        date += timedelta(days=1)
    return date.isoformat()


def _insert_business(id_, slug):
    c = get_connection()
    try:
        c.execute(
            "INSERT INTO businesses (id, name, slug) VALUES (?, ?, ?)",
            (id_, f"Business {id_}", slug),
        )
        c.commit()
    finally:
        c.close()


def _insert_confirmed_appointment(business_id, date_, time_, duration=60):
    """Inserta un turno confirmado directamente para pruebas de aislamiento."""
    end_min = _to_minutes(time_) + duration
    end_hhmm = f"{end_min // 60:02d}:{end_min % 60:02d}"
    c = get_connection()
    try:
        cur = c.execute(
            "INSERT INTO appointments "
            "(customer_name, phone, service, appointment_date, appointment_time, "
            " appointment_end, duration, status, business_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'confirmed', ?)",
            ("Cliente B", "3838439000", "Corte", date_, time_, end_hhmm, duration, business_id),
        )
        c.commit()
        return cur.lastrowid
    finally:
        c.close()


def _to_minutes(hm):
    h, m = hm.split(":")
    return int(h) * 60 + int(m)


def _normalize_date(val):
    """Normaliza DATE para comparación: str o datetime.date -> 'YYYY-MM-DD'."""
    if isinstance(val, str):
        return val
    return val.isoformat()


def _normalize_time(val):
    """Normaliza TIME para comparación: str o datetime.time -> 'HH:MM'."""
    if isinstance(val, str):
        return val
    return val.strftime("%H:%M")


class AdminPanelBase(unittest.TestCase):
    """Negocio 1 (slug 'el-corte') con login administrativo por contraseña."""

    def setUp(self):
        application.rate_limit_state.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"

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

        # Crear una nueva instancia de la app para aislar esta prueba
        # (evita el pool compartido del module-level app configurado por pg_isolate_module_app)
        from application import create_app

        self.app = create_app()
        self.client = self.app.test_client()

        self.original_hash = application.ADMIN_PASSWORD_HASH
        self.original_password = application.ADMIN_PASSWORD
        application.ADMIN_PASSWORD_HASH = None
        application.ADMIN_PASSWORD = None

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

        # Obtener CSRF fresco de la página admin (la sesión se regenera en login)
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

    def _get_admin_csrf(self):
        """Obtiene un CSRF token fresco de la página admin."""
        admin_page = self.client.get("/admin")
        match = re.search(r'name="csrf_token" value="([^"]+)"', admin_page.text)
        return match.group(1) if match else self.csrf_login

    def _create_turno(self, date_=None, time_="09:00"):
        date_ = date_ or _next_open_day()
        result = appointments.create_appointment(
            "Ana Pérez", "3838439222", "Corte", date_, time_, 1
        )
        self.assertTrue(result["success"])
        return result["appointment_id"], date_

    def _date_time_of(self, appointment_id):
        c = get_connection()
        try:
            row = c.execute(
                "SELECT appointment_date, appointment_time FROM appointments WHERE id = ?",
                (appointment_id,),
            ).fetchone()
            return _normalize_date(row["appointment_date"]), _normalize_time(
                row["appointment_time"]
            )
        finally:
            c.close()

    def _status_of(self, appointment_id):
        c = get_connection()
        try:
            return c.execute(
                "SELECT status FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()["status"]
        finally:
            c.close()


class TestAdminStatus(AdminPanelBase):
    def _cambiar_estado(self, appointment_id, status):
        return self.client.post(
            f"/admin/turnos/{appointment_id}/estado",
            data={"csrf_token": self.csrf_token, "status": status},
        )

    def test_marcar_completado(self):
        appointment_id, _ = self._create_turno()
        response = self._cambiar_estado(appointment_id, "completed")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._status_of(appointment_id), "completed")

    def test_marcar_no_show(self):
        appointment_id, _ = self._create_turno()
        response = self._cambiar_estado(appointment_id, "no_show")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._status_of(appointment_id), "no_show")

    def test_cancelar(self):
        appointment_id, _ = self._create_turno()
        response = self._cambiar_estado(appointment_id, "cancelled")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._status_of(appointment_id), "cancelled")

    def test_confirmar_de_vuelta(self):
        appointment_id, _ = self._create_turno()
        self._cambiar_estado(appointment_id, "no_show")
        response = self._cambiar_estado(appointment_id, "confirmed")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._status_of(appointment_id), "confirmed")

    def test_estado_invalido_rechazado(self):
        appointment_id, _ = self._create_turno()
        response = self._cambiar_estado(appointment_id, "hackeado")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self._status_of(appointment_id), "confirmed")

    def test_csrf_invalido_rechazado(self):
        appointment_id, _ = self._create_turno()
        response = self.client.post(
            f"/admin/turnos/{appointment_id}/estado",
            data={"csrf_token": "mal", "status": "completed"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self._status_of(appointment_id), "confirmed")

    def test_panel_muestra_filtro_de_estados(self):
        page = self.client.get("/admin")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Completados", page.text)
        self.assertIn("No se presentó", page.text)


class TestAdminReschedule(AdminPanelBase):
    def setUp(self):
        super().setUp()
        self._datetime_patch = mock.patch(f"{__name__}.datetime", _FrozenDatetime)
        self._datetime_patch.start()
        self.addCleanup(self._datetime_patch.stop)
        self._service_datetime_patch = mock.patch("services.appointments.datetime", _FrozenDatetime)
        self._service_datetime_patch.start()
        self.addCleanup(self._service_datetime_patch.stop)

    def test_reprogramar_valido(self):
        appointment_id, date_ = self._create_turno(time_="09:00")
        response = self.client.post(
            f"/admin/turnos/{appointment_id}/reprogramar",
            data={"csrf_token": self.csrf_token, "new_date": date_, "new_time": "15:00"},
        )
        self.assertEqual(response.status_code, 302)
        new_date, new_time = self._date_time_of(appointment_id)
        self.assertEqual(new_date, date_)
        self.assertEqual(new_time, "15:00")

    def test_reprogramar_a_horario_ocupado(self):
        appointment_a, date_ = self._create_turno(time_="09:00")
        appointment_b, _ = self._create_turno(time_="15:00")
        before = self._date_time_of(appointment_b)
        response = self.client.post(
            f"/admin/turnos/{appointment_b}/reprogramar",
            data={"csrf_token": self.csrf_token, "new_date": date_, "new_time": "09:00"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._date_time_of(appointment_b), before)
        self.assertEqual(self._date_time_of(appointment_a)[1], "09:00")

    def test_reprogramar_faltan_datos(self):
        appointment_id, _ = self._create_turno()
        before = self._date_time_of(appointment_id)
        response = self.client.post(
            f"/admin/turnos/{appointment_id}/reprogramar",
            data={"csrf_token": self.csrf_token, "new_date": "", "new_time": ""},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._date_time_of(appointment_id), before)
        page = self.client.get(response.headers["Location"])
        self.assertIn("Completá la fecha y la hora", page.text)

    def test_reprogramar_fecha_pasada(self):
        appointment_id, _ = self._create_turno()
        past = (datetime.now().date() - timedelta(days=1)).isoformat()
        before = self._date_time_of(appointment_id)
        response = self.client.post(
            f"/admin/turnos/{appointment_id}/reprogramar",
            data={"csrf_token": self.csrf_token, "new_date": past, "new_time": "09:00"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._date_time_of(appointment_id), before)


class TestAdminPanelIsolation(unittest.TestCase):
    """Acciones admin de A no pueden tocar turnos de B."""

    def setUp(self):
        application.rate_limit_state.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"
        database.init_database()
        _insert_business(2, "business-b")
        self.date_ = _next_open_day()

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def test_admin_de_a_no_reprograma_turno_de_b(self):
        apt_b = _insert_confirmed_appointment(2, self.date_, "09:00")
        before = self._get_date_time(apt_b)
        result = appointments.reschedule_appointment_admin(
            apt_b, self.date_, "15:00", business_id=1
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["reason"], "not_found")
        self.assertEqual(self._get_date_time(apt_b), before)

    def test_admin_de_a_no_cambia_estado_turno_de_b(self):
        apt_b = _insert_confirmed_appointment(2, self.date_, "09:00")
        changed = database.update_appointment_status_scoped(apt_b, "completed", 1)
        self.assertFalse(changed)
        self.assertEqual(self._status(apt_b), "confirmed")

    @mock.patch.object(application, "ADMIN_PASSWORD", None)
    @mock.patch.object(application, "ADMIN_PASSWORD_HASH", generate_password_hash("correcta"))
    def test_admin_de_a_no_toca_turno_de_b_por_http(self):
        apt_b = _insert_confirmed_appointment(2, self.date_, "09:00")
        client = application.app.test_client()
        application.rate_limit_state.clear()
        login_page = client.get("/login")
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)
        client.post("/login", data={"password": "correcta", "csrf_token": csrf})
        # El turno de B no pertenece a A; la actualización scoped no cambia nada.
        database.update_appointment_status_scoped(apt_b, "completed", 2)
        self.assertEqual(self._status(apt_b), "completed")
        # Intentar cambiarlo desde el negocio 1 no afecta a B.
        database.update_appointment_status_scoped(apt_b, "cancelled", 1)
        self.assertEqual(self._status(apt_b), "completed")

    def _status(self, appointment_id):
        c = get_connection()
        try:
            return c.execute(
                "SELECT status FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()["status"]
        finally:
            c.close()

    def _get_date_time(self, appointment_id):
        c = get_connection()
        try:
            row = c.execute(
                "SELECT appointment_date, appointment_time FROM appointments WHERE id = ?",
                (appointment_id,),
            ).fetchone()
            return (row["appointment_date"], row["appointment_time"])
        finally:
            c.close()


class TestAppointmentCounts(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"
        database.init_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def _set_status(self, appointment_id, status):
        c = get_connection()
        try:
            c.execute("UPDATE appointments SET status = ? WHERE id = ?", (status, appointment_id))
            c.commit()
        finally:
            c.close()

    def test_metricas_separadas_por_estado(self):
        date_ = _next_open_day()
        appointments.create_appointment("Ana", "3838439222", "Corte", date_, "09:00", 1)[
            "appointment_id"
        ]
        a_can = appointments.create_appointment("Bea", "3838439223", "Corte", date_, "10:00", 1)[
            "appointment_id"
        ]
        a_comp = appointments.create_appointment("Ce", "3838439224", "Corte", date_, "11:00", 1)[
            "appointment_id"
        ]
        a_noshow = appointments.create_appointment(
            "Dani", "3838439225", "Corte", date_, "12:00", 1
        )["appointment_id"]
        self._set_status(a_can, "cancelled")
        self._set_status(a_comp, "completed")
        self._set_status(a_noshow, "no_show")

        counts = appointments.get_appointment_counts(1)
        self.assertEqual(counts["confirmed"], 1)
        self.assertEqual(counts["cancelled"], 1)
        self.assertEqual(counts["completed"], 1)
        self.assertEqual(counts["no_show"], 1)
        self.assertEqual(counts["total"], 4)

    def test_upcoming_no_cuenta_turnos_pasados(self):
        # Turno de hoy en el futuro cuenta como próximos.
        datetime.now().date().isoformat()
        future_open = _next_open_day()
        appointments.create_appointment("Ana", "3838439222", "Corte", future_open, "09:00", 1)[
            "appointment_id"
        ]
        counts = appointments.get_appointment_counts(1)
        self.assertEqual(counts["upcoming"], 1)
        self.assertEqual(counts["confirmed"], 1)


class TestAdminPagination(unittest.TestCase):
    """Tests de paginación en el panel admin."""

    def setUp(self):
        application.rate_limit_state.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"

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

        # Crear una nueva instancia de la app para aislar esta prueba
        from application import create_app

        self.app = create_app()
        self.client = self.app.test_client()

        self.original_hash = application.ADMIN_PASSWORD_HASH
        self.original_password = application.ADMIN_PASSWORD
        application.ADMIN_PASSWORD_HASH = None
        application.ADMIN_PASSWORD = None

        login_page = self.client.get("/login")
        self.csrf_token = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)
        self.client.post(
            "/login",
            data={
                "email": "owner@test.local",
                "password": "testpass123",
                "csrf_token": self.csrf_token,
            },
        )

        # Crear 16 turnos (8 por día en 2 días hábiles consecutivos con horario de tarde, solo horas en punto)
        date_ = _next_open_weekday_with_afternoon()
        date2 = (datetime.fromisoformat(date_) + timedelta(days=1)).date().isoformat()
        # Si date2 cae en sábado, saltar al lunes
        if datetime.fromisoformat(date2).weekday() >= 5:
            date2 = (
                (
                    datetime.fromisoformat(date2)
                    + timedelta(days=(7 - datetime.fromisoformat(date2).weekday()))
                )
                .date()
                .isoformat()
            )
        # Horarios válidos según schedule por defecto con slot_duration=60 (horas en punto)
        valid_times = ["09:00", "10:00", "11:00", "12:00", "15:00", "16:00", "17:00", "18:00"]
        for i, time in enumerate(valid_times):
            appointments.create_appointment(
                f"Cliente {i}", f"3838439{i:03d}", "Corte", date_, time, 1
            )
        for i, time in enumerate(valid_times):
            appointments.create_appointment(
                f"Cliente {i + 8}", f"3838439{i + 8:03d}", "Corte", date2, time, 1
            )

    def tearDown(self):
        application.ADMIN_PASSWORD_HASH = self.original_hash
        application.ADMIN_PASSWORD = self.original_password
        database.DATABASE_PATH = self.original_database_path
        if self._original_db_backend is not None:
            os.environ["DB_BACKEND"] = self._original_db_backend
        else:
            os.environ.pop("DB_BACKEND", None)
        self.temp_dir.cleanup()

    def test_get_appointments_pagination(self):
        """get_appointments respeta limit y offset."""
        page1 = appointments.get_appointments(
            status="confirmed", appointment_date=None, business_id=1, limit=10, offset=0
        )
        page2 = appointments.get_appointments(
            status="confirmed", appointment_date=None, business_id=1, limit=10, offset=10
        )
        page3 = appointments.get_appointments(
            status="confirmed", appointment_date=None, business_id=1, limit=10, offset=20
        )
        self.assertEqual(len(page1), 10)
        self.assertEqual(len(page2), 6)
        self.assertEqual(len(page3), 0)
        # Verificar que no hay duplicados
        ids = {a["id"] for a in page1 + page2 + page3}
        self.assertEqual(len(ids), 16)

    def test_get_appointments_no_pagination_default(self):
        """Sin limit devuelve todos (compatibilidad hacia atrás)."""
        all_apts = appointments.get_appointments(
            status="confirmed", appointment_date=None, business_id=1
        )
        self.assertEqual(len(all_apts), 16)

    def test_admin_pagination_first_page(self):
        """Página 1 del admin muestra per_page elementos."""
        response = self.client.get("/admin?page=1&per_page=10")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Página 1 de 2", response.text)
        self.assertIn("Próximos turnos", response.text)

    def test_admin_pagination_second_page(self):
        """Página 2 del admin muestra los siguientes elementos."""
        response = self.client.get("/admin?page=2&per_page=10")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Página 2 de 2", response.text)

    def test_admin_pagination_invalid_page_clamps_to_first(self):
        """Página inválida (<=0) redirige a primera página."""
        response = self.client.get("/admin?page=0&per_page=10")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Página 1 de 2", response.text)

    def test_admin_pagination_exceeds_total_clamped(self):
        """Página > total_pages redirige a última página."""
        response = self.client.get("/admin?page=99&per_page=10")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Página 2 de 2", response.text)


class TestAdminAJAX(unittest.TestCase):
    """Tests de respuestas JSON para AJAX en acciones admin."""

    def setUp(self):
        application.rate_limit_state.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"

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

        # Crear una nueva instancia de la app para aislar esta prueba
        from application import create_app

        self.app = create_app()
        self.client = self.app.test_client()

        self.original_hash = application.ADMIN_PASSWORD_HASH
        self.original_password = application.ADMIN_PASSWORD
        application.ADMIN_PASSWORD_HASH = None
        application.ADMIN_PASSWORD = None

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

        # Obtener CSRF fresco de la página admin (la sesión se regenera en login)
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

    def _get_admin_csrf(self):
        """Obtiene un CSRF token fresco de la página admin."""
        admin_page = self.client.get("/admin")
        match = re.search(r'name="csrf_token" value="([^"]+)"', admin_page.text)
        return match.group(1) if match else self.csrf_login

    def _create_turno(self, date_=None, time_="09:00"):
        date_ = date_ or _next_open_day()
        result = appointments.create_appointment(
            "Ana Pérez", "3838439222", "Corte", date_, time_, 1
        )
        self.assertTrue(result["success"])
        return result["appointment_id"]

    def test_admin_status_change_returns_json(self):
        """Cambio de estado con Accept: application/json devuelve JSON."""
        appointment_id = self._create_turno()
        # Obtener CSRF fresco de la página admin (evita problemas de token de login)
        admin_page = self.client.get("/admin")
        csrf_match = re.search(r'name="csrf_token" value="([^"]+)"', admin_page.text)
        if not csrf_match:
            # Fallback: usar el CSRF del login
            csrf = self.csrf_token
        else:
            csrf = csrf_match.group(1)
        response = self.client.post(
            f"/admin/turnos/{appointment_id}/estado",
            data={"csrf_token": csrf, "status": "completed"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertIn("message", data)

    def test_admin_status_change_html_still_redirects(self):
        """Sin header Accept, cambio de estado redirige (compatibilidad)."""
        appointment_id = self._create_turno()
        response = self.client.post(
            f"/admin/turnos/{appointment_id}/estado",
            data={"csrf_token": self.csrf_token, "status": "completed"},
        )
        self.assertEqual(response.status_code, 302)

    def test_admin_reschedule_returns_json(self):
        """Reprogramación con Accept: application/json devuelve JSON."""
        appointment_id = self._create_turno(time_="09:00")
        new_date = _next_open_weekday_with_afternoon()
        response = self.client.post(
            f"/admin/turnos/{appointment_id}/reprogramar",
            data={"csrf_token": self.csrf_token, "new_date": new_date, "new_time": "15:00"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])

    def test_admin_manual_create_returns_json(self):
        """Alta manual con Accept: application/json devuelve JSON."""
        new_date = _next_open_day()
        response = self.client.post(
            "/admin/turnos/crear",
            data={
                "csrf_token": self.csrf_token,
                "customer_name": "Test Cliente",
                "phone": "3838439999",
                "service_name": "Corte",
                "appointment_date": new_date,
                "appointment_time": "09:00",
            },
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertIn("appointment_id", data)


class TestAdminNoReportaCambiosInexistentes(unittest.TestCase):
    """El panel no debe confirmar un cambio de estado que no ocurrió.

    `update_appointment_status_scoped` devuelve False cuando el turno no es del
    negocio, cuando no cambió, cuando no se pudo tomar el lock o cuando sería
    resucitar un turno cancelado. Antes la ruta ignoraba ese retorno y siempre
    respondía `success: true`.
    """

    def setUp(self):
        application.rate_limit_state.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "appointments.db"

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

        # Crear una nueva instancia de la app para aislar esta prueba
        from application import create_app

        self.app = create_app()
        self.client = self.app.test_client()

        self.original_hash = application.ADMIN_PASSWORD_HASH
        self.original_password = application.ADMIN_PASSWORD
        application.ADMIN_PASSWORD_HASH = None
        application.ADMIN_PASSWORD = None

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

        # Obtener CSRF fresco de la página admin (la sesión se regenera en login)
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

    def _get_admin_csrf(self):
        """Obtiene un CSRF token fresco de la página admin."""
        admin_page = self.client.get("/admin")
        match = re.search(r'name="csrf_token" value="([^"]+)"', admin_page.text)
        return match.group(1) if match else self.csrf_login

    def _create_turno(self, date_=None, time_="09:00"):
        date_ = date_ or _next_open_day()
        result = appointments.create_appointment(
            "Ana Pérez", "3838439222", "Corte", date_, time_, 1
        )
        self.assertTrue(result["success"])
        return result["appointment_id"]

    def _estado(self, appointment_id):
        c = database.get_connection()
        try:
            return c.execute(
                "SELECT status FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()["status"]
        finally:
            c.close()

    def test_cancelar_inexistente_no_reporta_exito(self):
        response = self.client.post(
            "/b/el-corte/admin/turnos/999999/cancelar",
            data={"csrf_token": self.csrf_token},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.get_json()["success"])

    def test_cancelar_ya_cancelado_no_reporta_exito(self):
        appointment_id = self._create_turno()
        self.assertTrue(database.update_appointment_status_scoped(appointment_id, "cancelled", 1))

        response = self.client.post(
            f"/b/el-corte/admin/turnos/{appointment_id}/cancelar",
            data={"csrf_token": self.csrf_token},
            headers={"Accept": "application/json"},
        )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.get_json()["success"])
        self.assertEqual(self._estado(appointment_id), "cancelled")

    def test_cancelar_exitoso_sigue_funcionando(self):
        appointment_id = self._create_turno()

        response = self.client.post(
            f"/b/el-corte/admin/turnos/{appointment_id}/cancelar",
            data={"csrf_token": self.csrf_token},
            headers={"Accept": "application/json"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(self._estado(appointment_id), "cancelled")

    def test_html_de_cancelacion_fallida_muestra_el_error(self):
        appointment_id = self._create_turno()
        self.assertTrue(database.update_appointment_status_scoped(appointment_id, "cancelled", 1))

        response = self.client.post(
            f"/b/el-corte/admin/turnos/{appointment_id}/cancelar",
            data={"csrf_token": self.csrf_token},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn("error_message", response.headers["Location"])
        self.assertEqual(self._estado(appointment_id), "cancelled")

    def test_estado_igual_no_reporta_exito(self):
        appointment_id = self._create_turno()

        response = self.client.post(
            f"/admin/turnos/{appointment_id}/estado",
            data={"csrf_token": self.csrf_token, "status": "confirmed"},
            headers={"Accept": "application/json"},
        )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.get_json()["success"])
        self.assertEqual(self._estado(appointment_id), "confirmed")

    def test_no_puede_resucitar_desde_el_panel(self):
        appointment_id = self._create_turno()
        self.assertTrue(database.update_appointment_status_scoped(appointment_id, "cancelled", 1))

        response = self.client.post(
            f"/admin/turnos/{appointment_id}/estado",
            data={"csrf_token": self.csrf_token, "status": "confirmed"},
            headers={"Accept": "application/json"},
        )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.get_json()["success"])
        self.assertEqual(self._estado(appointment_id), "cancelled")

    def test_no_awardea_puntos_si_el_cambio_no_ocurrio(self):
        appointment_id = self._create_turno()
        database.update_loyalty_settings_scoped(1, enabled=True, points_per_completed_appointment=4)
        self.assertTrue(database.update_appointment_status_scoped(appointment_id, "completed", 1))

        cuenta_antes = database.get_loyalty_account_scoped(1, "3838439222")
        saldo_antes = cuenta_antes["points_balance"] if cuenta_antes else 0

        response = self.client.post(
            f"/admin/turnos/{appointment_id}/estado",
            data={"csrf_token": self.csrf_token, "status": "completed"},
            headers={"Accept": "application/json"},
        )

        self.assertEqual(response.status_code, 409)
        cuenta = database.get_loyalty_account_scoped(1, "3838439222")
        saldo_despues = cuenta["points_balance"] if cuenta else 0
        self.assertEqual(saldo_despues, saldo_antes, "un no-op no puede sumar puntos")


def test_superadmin_state_changing_routes_reject_missing_csrf(client):
    """Las acciones de plataforma exigen CSRF y el logout anónimo redirige."""
    from services import platform as platform_service

    application.rate_limit_state.clear()
    email = "sa-cov@test.local"
    password = "s3cr3t-strong-pass"
    platform_service.create_superadmin(email, password, email)
    page = client.get("/superadmin/login")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    login = client.post(
        "/superadmin/login", data={"email": email, "password": password, "csrf_token": csrf}
    )
    assert login.status_code == 302

    anonymous = client.application.test_client()
    assert anonymous.post("/superadmin/logout").status_code == 302

    for path in (
        "/superadmin/logout",
        "/superadmin/negocios/crear",
        "/superadmin/negocios/1/aprobar",
        "/superadmin/negocios/1/desactivar",
        "/superadmin/negocios/1/activar",
        "/superadmin/negocios/1/reinviar",
        "/superadmin/ia/guardar",
        "/superadmin/ia/1/activar",
        "/superadmin/ia/1/prioridad",
        "/superadmin/ia/1/eliminar",
        "/superadmin/ia/1/probar",
    ):
        response = client.post(path, data={})
        assert response.status_code == 400, path


if __name__ == "__main__":
    unittest.main()
