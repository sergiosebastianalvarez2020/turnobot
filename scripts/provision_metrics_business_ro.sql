-- A-11.55: Rol de métricas comerciales de solo lectura.
--
-- Rol: turnobot_metrics_business_ro
-- Variable de entorno: TURNOBOT_METRICS_BUSINESS_PG_URL
--
-- Propósito: pool independiente de solo lectura para métricas comerciales
-- (panel /b/<slug>/admin/metricas).
--
-- Aislamiento importante: este rol COMPARTIDO no aísla entre comercios a nivel
-- de PostgreSQL. El aislamiento comercial continúa dependiendo de Flask
-- (sesión autenticada + slug de URL resuelto por el servidor).
--
-- Columnas concedidas (solo las necesarias por services/metrics.py):
--   appointments: business_id, status, appointment_date, service, appointment_time
--   conversation_sessions: id, business_id, created_at, status, needs_human,
--                          human_requested_at, resolved_at
--   conversation_messages: id, session_id, role, created_at
--   points_ledger: business_id, type, delta, created_at
--   redemptions: business_id, status, points_used, created_at
--   loyalty_accounts: business_id, points_balance
--   retention_actions: business_id, action_type, created_at
--
-- Columnas NO concedidas (PII / BSUID / credenciales):
--   appointments: customer_name, phone, customer_email, customer_id,
--                 external_customer_id (BSUID), management_token_hash
--
-- Nota de diseño: customer_name y phone fueron concedidos en una versión
-- previa como "excepción controlada" para la métrica de clientes. Esa
-- excepción se elimina: el rol comercial no debe tener SELECT directo sobre
-- ninguna columna PII ni BSUID. La métrica de clientes se calcula ahora con
-- consultas agregadas que no exponen teléfonos ni nombres individuales.
--
-- Modo de uso (operación de base de datos, DBA/operaciones, jamás en arranque
-- de Flask ni en migraciones):
--   psql -U <admin> -d <base_objetivo> -v TARGET_DB=<base_objetivo> -f scripts/provision_metrics_business_ro.sql
--
-- Base destino: se debe pasar explícitamente con -d o -v TARGET_DB. No hay
-- selección automática de base ni fallback.

\set ON_ERROR_STOP on

-- Verificación del estado inicial (previsualización): comprobar si el rol ya existe.
SELECT
    current_database() AS base_destino,
    EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'turnobot_metrics_business_ro') AS rol_ya_existe;

-- 1. Crear el rol si no existe (idempotente).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'turnobot_metrics_business_ro') THEN
        CREATE ROLE turnobot_metrics_business_ro WITH LOGIN
            NOSUPERUSER NOCREATEDB NOCREATEROLE
            NOINHERIT NOBYPASSRLS
            CONNECTION LIMIT 5;
    END IF;
END $$;

-- Los roles de métricas no deben heredar ni delegar privilegios entre sí
-- ni mediante membresías a roles de terceros.
DO $$
DECLARE
    metrics_role_oid oid;
BEGIN
    SELECT oid INTO metrics_role_oid
    FROM pg_roles WHERE rolname = 'turnobot_metrics_business_ro';
    IF EXISTS (
        SELECT 1 FROM pg_auth_members
        WHERE member = metrics_role_oid OR roleid = metrics_role_oid
    ) THEN
        RAISE EXCEPTION 'turnobot_metrics_business_ro tiene membresías de rol inesperadas';
    END IF;
END $$;

-- 2. USAGE exclusivamente en el esquema público.
GRANT USAGE ON SCHEMA public TO turnobot_metrics_business_ro;

-- 3. SELECT únicamente sobre las columnas necesarias para métricas comerciales.
GRANT SELECT (business_id, status, appointment_date, service, appointment_time)
    ON public.appointments TO turnobot_metrics_business_ro;

GRANT SELECT (id, business_id, created_at, status, needs_human, human_requested_at, resolved_at)
    ON public.conversation_sessions TO turnobot_metrics_business_ro;

GRANT SELECT (id, session_id, role, created_at)
    ON public.conversation_messages TO turnobot_metrics_business_ro;

GRANT SELECT (business_id, type, delta, created_at)
    ON public.points_ledger TO turnobot_metrics_business_ro;

GRANT SELECT (business_id, status, points_used, created_at)
    ON public.redemptions TO turnobot_metrics_business_ro;

GRANT SELECT (business_id, points_balance)
    ON public.loyalty_accounts TO turnobot_metrics_business_ro;

GRANT SELECT (business_id, action_type, created_at)
    ON public.retention_actions TO turnobot_metrics_business_ro;

-- 4. Verificación de privilegios efectivos.
SELECT
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'business_id', 'SELECT') AS appointments_business_id_ok,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'status', 'SELECT') AS appointments_status_ok,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'appointment_date', 'SELECT') AS appointments_appointment_date_ok,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'service', 'SELECT') AS appointments_service_ok,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'appointment_time', 'SELECT') AS appointments_appointment_time_ok,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'customer_name', 'SELECT') AS appointments_customer_name_denegado,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'phone', 'SELECT') AS appointments_phone_denegado,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'customer_email', 'SELECT') AS appointments_customer_email_denegado,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'customer_id', 'SELECT') AS appointments_customer_id_denegado,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'external_customer_id', 'SELECT') AS appointments_external_customer_id_denegado,
    has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'management_token_hash', 'SELECT') AS appointments_token_denegado;

SELECT 'provision_metrics_business_ro_ok' AS paso;
