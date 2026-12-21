-- A-11.50 / D3: Vista agregada controlada para métricas, aislamiento multi-tenant.
--
-- Propietario dedicado: turnobot_metrics_view_owner (NO superusuario, NOBYPASSRLS).
-- El rol de métricas (turnobot_metrics_ro) recibe SELECT únicamente sobre esta
-- vista; no obtiene SELECT directo sobre tablas base.
--
-- security_invoker=false (por defecto, SECURITY DEFINER): la vista se ejecuta
-- con los privilegios de su propietario, no del rol consultante. No es una
-- función SECURITY DEFINER, es una vista.
--
-- No expone business_id individualmente, ni columnas PII, ni metadatos de
-- índices con nombres de columnas sensibles.
--
-- Modelo de alcance: este archivo define SOLO el objeto de agregación. La
-- decisión entre métricas globales (Modelo A) y métricas por comercio
-- (Modelo B/C) es de negocio y queda pendiente; la vista es segura bajo
-- cualquiera de ellos porque el rol métricas no lee tablas base.
--
-- Uso (operación de base de datos, DBA/operaciones, jamás en arranque de Flask):
--   psql -U <admin> -d turnobot -f database/metric_views.sql

\set ON_ERROR_STOP on

-- 1. Propietario dedicado de la vista (no superusuario, NOBYPASSRLS).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'turnobot_metrics_view_owner') THEN
        CREATE ROLE turnobot_metrics_view_owner WITH LOGIN NOINHERIT NOBYPASSRLS;
    END IF;
END $$;

-- 2. El propietario de la vista necesita SELECT sobre las tablas subyacentes
--    para que la vista (SECURITY DEFINER) pueda leerlas. Este privilegio es
--    del propietario, NO del rol de métricas.
GRANT SELECT ON public.appointments TO turnobot_metrics_view_owner;
GRANT SELECT ON public.schema_migrations TO turnobot_metrics_view_owner;

-- 3. Vista agregada: únicamente conteos por comercio, sin filas individuales.
CREATE OR REPLACE VIEW public.v_negocios_resumen AS
SELECT business_id, count(*) AS total_turnos
FROM public.appointments
GROUP BY business_id;

ALTER VIEW public.v_negocios_resumen OWNER TO turnobot_metrics_view_owner;

-- 4. Rol de métricas: solo SELECT sobre la vista, nada sobre tablas base.
GRANT USAGE ON SCHEMA public TO turnobot_metrics_ro;
GRANT SELECT ON public.v_negocios_resumen TO turnobot_metrics_ro;
REVOKE ALL ON public.appointments FROM turnobot_metrics_ro;
REVOKE ALL ON public.schema_migrations FROM turnobot_metrics_ro;

-- 5. Verificación de privilegios efectivos.
WITH permisos AS (
    SELECT
        'turnobot_metrics_ro'::name AS metrics_role,
        'turnobot_metrics_view_owner'::name AS view_owner,
        'public.appointments'::text AS appointments_table,
        'SELECT'::text AS select_privilege
)
SELECT
    has_table_privilege(metrics_role, appointments_table, select_privilege) AS metrics_puede_leer_appointments,
    has_table_privilege(metrics_role, 'public.v_negocios_resumen', select_privilege) AS metrics_puede_leer_vista,
    has_table_privilege(view_owner, appointments_table, select_privilege) AS view_owner_puede_leer_appointments,
    EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = view_owner) AS rol_view_owner_existe
FROM permisos;
