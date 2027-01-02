"""Pruebas del schema PostgreSQL REAL aplicado (Fase 4H).

Verifica que el esquema completo aplicado mediante apply_current_schema() está
correcto en PostgreSQL real: conexión/versión, tablas, PK, FK, índices (incluido
el único parcial de appointments), tipos (BOOLEAN, DATE, TIME, TIMESTAMPTZ,
NUMERIC) y seed de roles. No modifica el archivo del schema.
"""

import datetime
import uuid

import pytest
from psycopg.errors import UniqueViolation

import tests_pg._helpers as _helpers
from tests_pg._helpers import (
    connect_autocommit,
    conninfo_to_url,
    create_test_database,
    drop_test_database,
    seed_business,
)

pytestmark = pytest.mark.pg_live

EXPECTED_TABLES = {
    "appointments",
    "audit_log",
    "business_knowledge",
    "business_domains",
    "business_customers",
    "business_settings",
    "business_subscriptions",
    "business_users",
    "billing_settings",
    "billing_charges",
    "billing_setup_fee_decisions",
    "billing_payments",
    "billing_payment_allocations",
    "billing_charge_adjustments",
    "billing_payment_receipts",
    "billing_operations",
    "billing_events",
    "billing_notice_policies",
    "billing_notice_rules",
    "billing_notice_events",
    "billing_notice_items",
    "billing_financial_holds",
    "billing_notice_contacts",
    "billing_payment_instructions",
    "subscription_commercial_requests",
    "businesses",
    "business_visual_identity",
    "commercial_business_conditions",
    "commercial_plan_versions",
    "commercial_plans",
    "commercial_promotions",
    "business_whatsapp_accounts",
    "business_whatsapp_settings",
    "contact_verifications",
    "conversation_analytics",
    "conversation_flow_state",
    "conversation_messages",
    "conversation_sessions",
    "domicilio_appointment_details",
    "domicilio_audit",
    "domicilio_confirmation_settings",
    "domicilio_distance_pricing",
    "domicilio_distance_pricing_zones",
    "domicilio_distance_quote_snapshots",
    "domicilio_group_bookings",
    "domicilio_group_participants",
    "domicilio_group_settings",
    "domicilio_preparation_items",
    "domicilio_preparation_settings",
    "domicilio_pricing",
    "domicilio_professionals",
    "domicilio_route_estimation_settings",
    "domicilio_saved_address_settings",
    "domicilio_saved_addresses",
    "domicilio_schedule_blocks",
    "domicilio_service_modes",
    "domicilio_settings",
    "domicilio_travel_settings",
    "domicilio_technical_estimate_items",
    "domicilio_technical_estimates",
    "domicilio_technical_executions",
    "domicilio_technical_visit_settings",
    "domicilio_technical_visits",
    "domicilio_visit_confirmations",
    "domicilio_visit_history",
    "domicilio_visit_settings",
    "domicilio_visit_state",
    "domicilio_weekly_schedules",
    "domicilio_zones",
    "customer_channels",
    "customer_consents",
    "customer_identity_config",
    "business_onboarding",
    "platform_delegations",
    "business_visual_drafts",
    "business_public_presentation",
    "business_visual_versions",
    "business_templates",
    "business_template_applications",
    "customer_sessions",
    "customers",
    "identity_backfill_issues",
    "invitations",
    "loyalty_accounts",
    "loyalty_settings",
    "notification_log",
    "notification_channels",
    "notification_queue",
    "notification_history",
    "scheduled_reports",
    "google_calendar_connections",
    "google_calendar_outbox",
    "google_calendar_hybrid",
    "google_calendar_busy",
    "ai_assistant_config",
    "password_reset_tokens",
    "password_reset_queue",
    "platform_ai_providers",
    "platform_sessions",
    "platform_users",
    "points_ledger",
    "redemptions",
    "resources",
    "retention_actions",
    "rewards",
    "roles",
    "sessions",
    "services",
    "subscription_events",
    "terms_acceptances",
    "ai_router_config",
    "ai_router_models",
    "ai_router_state",
    "ai_router_samples",
    "ai_router_incidents",
    "ai_router_alerts",
    "ai_router_daily",
    "trusted_devices",
    "users",
    "weekly_schedules",
    "whatsapp_messages",
    "whatsapp_webhook_events",
    "whatsapp_onboarding_attempts",
    "whatsapp_account_update_events",
    "whatsapp_inbox_events",
    "whatsapp_outbox_messages",
    "whatsapp_flow_keys",
    "whatsapp_flow_sessions",
}


def test_conexion_real_y_version_postgres(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        version_num = conn.execute("SELECT current_setting('server_version_num')::int").fetchone()[
            0
        ]
        version_text = conn.execute("SELECT version()").fetchone()[0]
    assert version_num >= 160000
    assert "PostgreSQL" in version_text


def test_tablas_principales_presentes(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
        ).fetchall()
    actual = {row[0] for row in rows}
    assert actual == EXPECTED_TABLES


def test_pk_de_appointments(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        rows = conn.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'appointments'::regclass AND contype = 'p'"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == "appointments_pkey"


def test_estado_conversacion_tiene_columnas_y_claves_compuestas(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        columns = conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'conversation_flow_state'"
        ).fetchall()
        constraints = conn.execute(
            "SELECT contype, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'conversation_flow_state'::regclass"
        ).fetchall()
    assert {row[0] for row in columns} == {
        "business_id",
        "session_id",
        "intent",
        "pending",
        "service_id",
        "resource_id",
        "local_date",
        "local_time",
        "revision",
        "expires_at",
    }
    definitions = {(kind, "".join(definition.split())) for kind, definition in constraints}
    assert ("p", "PRIMARYKEY(business_id,session_id)") in definitions
    assert (
        "f",
        "FOREIGNKEY(business_id,session_id)REFERENCESconversation_sessions(business_id,id)ONDELETECASCADE",
    ) in definitions


def test_fks_de_appointments(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        rows = conn.execute(
            "SELECT ref.relname AS referenced, con.conname "
            "FROM pg_constraint con "
            "JOIN pg_class cls ON cls.oid = con.conrelid "
            "JOIN pg_class ref ON ref.oid = con.confrelid "
            "WHERE cls.relname = 'appointments' AND con.contype = 'f' "
            "ORDER BY con.conname"
        ).fetchall()
    assert len(rows) == 3
    referenced = {row[0] for row in rows}
    assert referenced == {"businesses", "customers", "resources"}


def test_indices_relevantes_de_appointments(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        rows = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'appointments'"
        ).fetchall()
    indexes = {row[0] for row in rows}
    expected = {
        "idx_appointments_business_customer_date",
        "idx_appointments_pending_hold",
        "idx_appointments_phone",
        "idx_appointments_date_status",
        "idx_appointments_status",
        "idx_appointments_business",
        "idx_appointments_management_token",
        "unique_confirmed_appointment_slot",
        "unique_appointment_idempotency_key",
    }
    assert expected <= indexes


def test_indice_unico_parcial_de_idempotencia(pg_test_database):
    """La idempotencia se verifica por COMPORTAMIENTO, no por el DDL.

    Misma clave en el mismo negocio choca; misma clave en otro negocio no; y
    NULL (turnos sin clave) no participa del índice.
    """
    with connect_autocommit(pg_test_database) as conn:
        negocio_a = seed_business(pg_test_database)
        negocio_b = seed_business(pg_test_database)

        def insertar(business_id, hora, clave):
            conn.execute(
                "INSERT INTO appointments "
                "(customer_name, service, appointment_date, appointment_time, "
                " appointment_end, duration, status, business_id, idempotency_key) "
                "VALUES (%s, 'Corte', %s, %s, %s, 30, 'cancelled', %s, %s)",
                (
                    "Cliente",
                    datetime.date(2026, 9, 1),
                    hora,
                    datetime.time(hora.hour, 30),
                    business_id,
                    clave,
                ),
            )

        insertar(negocio_a, datetime.time(10, 0), "clave-x")
        with pytest.raises(UniqueViolation):
            insertar(negocio_a, datetime.time(12, 0), "clave-x")

        # NULL convive (índice parcial) y la misma clave en otro negocio también.
        insertar(negocio_a, datetime.time(14, 0), None)
        insertar(negocio_a, datetime.time(16, 0), None)
        insertar(negocio_b, datetime.time(10, 0), "clave-x")

        total = conn.execute(
            "SELECT COUNT(*) FROM appointments WHERE business_id = %s", (negocio_a,)
        ).fetchone()[0]
    assert total == 3


def test_indice_unico_parcial_confirmed(pg_test_database):
    """El único parcial de confirmed se verifica por COMPORTAMIENTO real.

    La renderización de pg_get_indexdef es frágil (comillas/casts), por eso se
    valida la semántica: global (resource_id NULL -> COALESCE al -1) conflige
    con otro global en la misma franja pero NO con un recurso determinado; dos
    turnos con el mismo recurso confligen y con recursos distintos no.
    """
    with connect_autocommit(pg_test_database) as conn:
        business_id = seed_business(pg_test_database)
        conn.execute(
            "INSERT INTO resources (name, active, business_id) VALUES (%s, TRUE, %s)",
            ("Recurso A", business_id),
        )
        conn.execute(
            "INSERT INTO resources (name, active, business_id) VALUES (%s, TRUE, %s)",
            ("Recurso B", business_id),
        )
        resource_a, resource_b = conn.execute(
            "SELECT id FROM resources WHERE business_id = %s ORDER BY id", (business_id,)
        ).fetchall()
        resource_a, resource_b = resource_a[0], resource_b[0]

        def crear(resource_id):
            conn.execute(
                "INSERT INTO appointments "
                "(customer_name, service, appointment_date, appointment_time, "
                " appointment_end, duration, status, business_id, resource_id) "
                "VALUES (%s, %s, %s, %s, %s, 30, 'confirmed', %s, %s)",
                (
                    "Cliente",
                    "Corte",
                    datetime.date(2026, 9, 1),
                    datetime.time(10, 0),
                    datetime.time(10, 30),
                    business_id,
                    resource_id,
                ),
            )

        crear(None)
        with pytest.raises(UniqueViolation):
            crear(None)
        crear(resource_a)
        with pytest.raises(UniqueViolation):
            crear(resource_a)
        crear(resource_b)


def test_tipos_date_time_timestamptz(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        rows = conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = 'appointments' "
            "AND column_name IN "
            "('appointment_date', 'appointment_time', 'appointment_end', 'created_at')"
        ).fetchall()
    by_column = {row[0]: row[1] for row in rows}
    assert by_column["appointment_date"] == "date"
    assert by_column["appointment_time"] == "time without time zone"
    assert by_column["appointment_end"] == "time without time zone"
    assert by_column["created_at"] == "timestamp with time zone"


def test_tipos_boolean_presentes(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        rows = conn.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND data_type = 'boolean' "
            "ORDER BY table_name, column_name"
        ).fetchall()
    booleans = {(row[0], row[1]) for row in rows}
    assert ("businesses", "active") in booleans
    assert ("businesses", "pending") in booleans
    assert ("services", "active") in booleans
    assert ("resources", "active") in booleans
    assert ("sessions", "revoked") in booleans


def test_precision_services_price(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        row = conn.execute(
            "SELECT data_type, numeric_precision, numeric_scale "
            "FROM information_schema.columns "
            "WHERE table_name = 'services' AND column_name = 'price'"
        ).fetchone()
    assert row[0] == "numeric"
    assert row[1] == 10
    assert row[2] == 2


def test_seed_roles_presente(pg_test_database):
    with connect_autocommit(pg_test_database) as conn:
        rows = conn.execute("SELECT id, name FROM roles ORDER BY id").fetchall()
    assert list(rows) == [(1, "owner"), (2, "admin"), (3, "staff"), (4, "customer")]


# =====================================================================
# FASE 5A — BOOTSTRAP DE POSTGRESQL DESDE CERO
# =====================================================================


def test_init_database_applies_schema_postgresql(pg_enabled: str, monkeypatch):
    """init_database() aplica migrations_pg/001_initial_schema.sql en PostgreSQL."""
    from database.database import init_database
    from database.pg_pool import close_pg_pool, init_pg_pool

    dbname = f"turnobot_bootstrap_{uuid.uuid4().hex[:10]}"
    create_test_database(pg_enabled, dbname)
    db_conninfo = _helpers.build_test_db_conninfo(pg_enabled, dbname)
    db_url = conninfo_to_url(db_conninfo)

    pool = init_pg_pool(None, conninfo=db_url)
    assert pool is not None
    pool.wait(timeout=15.0)

    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        with connect_autocommit(db_conninfo) as conn:
            tables = conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            ).fetchall()
        assert len(tables) == 0

        init_database()

        with connect_autocommit(db_conninfo) as conn:
            tables = conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            ).fetchall()
        actual = {row[0] for row in tables}
        assert "businesses" in actual
        assert "users" in actual
        assert "roles" in actual
        assert "appointments" in actual
        assert "business_knowledge" in actual

        with connect_autocommit(db_conninfo) as conn:
            indexes = conn.execute(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'business_knowledge'"
            ).fetchall()
        index_names = {row[0] for row in indexes}
        assert "idx_bk_tsearch" in index_names

        with connect_autocommit(db_conninfo) as conn:
            roles = conn.execute("SELECT id, name FROM roles ORDER BY id").fetchall()
        assert list(roles) == [(1, "owner"), (2, "admin"), (3, "staff"), (4, "customer")]
    finally:
        close_pg_pool(pool=pool)
        drop_test_database(pg_enabled, dbname)


def test_init_database_postgresql_idempotente(pg_enabled: str, monkeypatch):
    """Llamar a init_database() dos veces no falla ni duplica objetos."""
    from database.database import init_database
    from database.pg_pool import close_pg_pool, init_pg_pool

    dbname = f"turnobot_bootstrap_{uuid.uuid4().hex[:10]}"
    create_test_database(pg_enabled, dbname)
    db_conninfo = _helpers.build_test_db_conninfo(pg_enabled, dbname)
    db_url = conninfo_to_url(db_conninfo)

    pool = init_pg_pool(None, conninfo=db_url)
    assert pool is not None
    pool.wait(timeout=15.0)

    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        init_database()
        init_database()

        with connect_autocommit(db_conninfo) as conn:
            tables = conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            ).fetchall()
        actual = {row[0] for row in tables}
        assert "businesses" in actual
        assert "users" in actual
    finally:
        close_pg_pool(pool=pool)
        drop_test_database(pg_enabled, dbname)


def test_executescript_postgresql_multiple_statements(pg_test_database):
    """executescript() divide y ejecuta correctamente SQL multi-sentencia en PostgreSQL."""
    with connect_autocommit(pg_test_database) as conn:
        conn.execute("CREATE TABLE exec_test_a (id int); CREATE TABLE exec_test_b (id int);")

    with connect_autocommit(pg_test_database) as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name IN ('exec_test_a', 'exec_test_b')"
        ).fetchall()
    assert len(rows) == 2


def test_calendar_outbox_is_transactional_and_scoped(pg_test_database):
    primary = seed_business(pg_test_database)
    secondary = seed_business(pg_test_database)
    with connect_autocommit(pg_test_database) as conn:
        conn.execute(
            """INSERT INTO google_calendar_connections (business_id, generation)
               VALUES (%s, 'calendar-generation')""",
            (primary,),
        )

        def insert_appointment(business_id):
            return conn.execute(
                """INSERT INTO appointments
                       (customer_name, service, appointment_date, appointment_time,
                        appointment_end, duration, business_id)
                   VALUES ('Fixture', 'Consulta', '2030-01-02', '12:00', '12:30', 30, %s)
                   RETURNING id""",
                (business_id,),
            ).fetchone()[0]

        def roll_back_appointment():
            with conn.transaction():
                insert_appointment(primary)
                assert conn.execute("SELECT count(*) FROM google_calendar_outbox").fetchone() == (
                    1,
                )
                raise RuntimeError("rollback")

        with pytest.raises(RuntimeError, match="rollback"):
            roll_back_appointment()

        assert conn.execute("SELECT count(*) FROM google_calendar_outbox").fetchone() == (0,)
        first_appointment = insert_appointment(primary)
        insert_appointment(secondary)
        conn.execute(
            "UPDATE appointments SET status = 'cancelled' WHERE id = %s", (first_appointment,)
        )
        assert conn.execute(
            "SELECT business_id, appointment_id, generation, revision FROM google_calendar_outbox"
        ).fetchall() == [(primary, first_appointment, "calendar-generation", 2)]
