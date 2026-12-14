\set ON_ERROR_STOP on

-- A-11.56: provisionamiento administrativo global de métricas.
-- Modelo aprobado: Opción C (vistas agregadas globales, sin acceso a tablas base).
-- Política aprobada por el propietario: umbral mínimo N=3.
--   - grupos de 0, 1 o 2 registros: suprimir
--   - grupos de 3 o más: mostrar agregado
-- No exponer filas individuales, PII, ni resultados reconstruibles por inferencia.
--
-- Uso DBA/operaciones (nunca en arranque Flask):
--   psql -U <admin> -d <base_objetivo> -v TARGET_DB=<base_objetivo> -f scripts/provision_metrics_admin_ro.sql

\if :{?TARGET_DB}
\else
    \echo 'ERROR: especifique -v TARGET_DB=<base_objetivo>'
    \quit 3
\endif

SELECT current_database() = :'TARGET_DB' AS target_db_ok \gset
\if :target_db_ok
\else
    \echo 'ERROR: TARGET_DB no coincide con current_database(); no se aplicaron cambios.'
    \quit 3
\endif

BEGIN;
SET LOCAL search_path = pg_catalog;

SELECT current_database() AS base_destino,
       current_user AS identidad_provisioning;

DO $$
DECLARE
    v_is_superuser boolean;
BEGIN
    SELECT rolsuper INTO v_is_superuser FROM pg_catalog.pg_roles WHERE rolname = current_user;
    IF NOT coalesce(v_is_superuser, false) THEN
        RAISE EXCEPTION 'Este instalador requiere un DBA superusuario';
    END IF;
END $$;

-- Roles dedicados. Owner NOLOGIN; rol de consulta LOGIN sin privilegios heredados.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'turnobot_metrics_admin_owner') THEN
        CREATE ROLE turnobot_metrics_admin_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
    ELSIF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles
        WHERE rolname = 'turnobot_metrics_admin_owner'
          AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolinherit OR rolbypassrls)
    ) THEN
        RAISE EXCEPTION 'turnobot_metrics_admin_owner existe con atributos incompatibles';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'turnobot_metrics_admin_ro') THEN
        CREATE ROLE turnobot_metrics_admin_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS CONNECTION LIMIT 2;
    ELSIF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles
        WHERE rolname = 'turnobot_metrics_admin_ro'
          AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolinherit OR rolbypassrls)
    ) THEN
        RAISE EXCEPTION 'turnobot_metrics_admin_ro existe con atributos incompatibles';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_auth_members m
        WHERE m.roleid IN ('turnobot_metrics_admin_owner'::regrole::oid, 'turnobot_metrics_admin_ro'::regrole::oid)
           OR m.member IN ('turnobot_metrics_admin_owner'::regrole::oid, 'turnobot_metrics_admin_ro'::regrole::oid)
    ) THEN
        RAISE EXCEPTION 'Los roles de métricas admin no deben tener membresías';
    END IF;
END $$;

-- Esquema dedicado.
DO $$
DECLARE v_owner oid;
BEGIN
    SELECT nspowner INTO v_owner FROM pg_catalog.pg_namespace WHERE nspname = 'metrics_admin';
    IF v_owner IS NULL THEN
        CREATE SCHEMA metrics_admin AUTHORIZATION turnobot_metrics_admin_owner;
    ELSIF v_owner <> 'turnobot_metrics_admin_owner'::regrole::oid THEN
        RAISE EXCEPTION 'metrics_admin ya existe con propietario incompatible: %', v_owner::regrole;
    END IF;
END $$;

REVOKE ALL ON SCHEMA metrics_admin FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM turnobot_metrics_admin_ro;
REVOKE ALL ON SCHEMA metrics_admin FROM turnobot_metrics_admin_ro;
REVOKE CREATE ON SCHEMA metrics_admin FROM PUBLIC;
REVOKE CREATE ON SCHEMA metrics_admin FROM turnobot_metrics_admin_ro;

-- Privilegios mínimos del owner sobre tablas base: solo columnas no PII necesarias.
REVOKE ALL PRIVILEGES ON TABLE public.appointments FROM turnobot_metrics_admin_owner;
REVOKE ALL PRIVILEGES ON TABLE public.schema_migrations FROM turnobot_metrics_admin_owner;
DO $$
DECLARE v_column record;
BEGIN
    FOR v_column IN
        SELECT attname FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.appointments'::regclass AND attnum > 0 AND NOT attisdropped
    LOOP
        EXECUTE pg_catalog.format(
            'REVOKE ALL PRIVILEGES (%I) ON TABLE public.appointments FROM turnobot_metrics_admin_owner',
            v_column.attname
        );
    END LOOP;
    FOR v_column IN
        SELECT attname FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.schema_migrations'::regclass AND attnum > 0 AND NOT attisdropped
    LOOP
        EXECUTE pg_catalog.format(
            'REVOKE ALL PRIVILEGES (%I) ON TABLE public.schema_migrations FROM turnobot_metrics_admin_owner',
            v_column.attname
        );
    END LOOP;
END $$;

GRANT USAGE ON SCHEMA metrics_admin TO turnobot_metrics_admin_owner;
GRANT USAGE ON SCHEMA public TO turnobot_metrics_admin_owner;
GRANT SELECT (status, business_id, appointment_date, appointment_time, resource_id, created_at)
    ON public.appointments TO turnobot_metrics_admin_owner;
GRANT SELECT (version, name, checksum, applied_at)
    ON public.schema_migrations TO turnobot_metrics_admin_owner;

-- El rol de consulta nunca recibe acceso a tablas base.
REVOKE ALL PRIVILEGES ON TABLE public.appointments FROM turnobot_metrics_admin_ro;
REVOKE ALL PRIVILEGES ON TABLE public.schema_migrations FROM turnobot_metrics_admin_ro;
DO $$
DECLARE v_column record;
BEGIN
    FOR v_column IN
        SELECT attname FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.appointments'::regclass AND attnum > 0 AND NOT attisdropped
    LOOP
        EXECUTE pg_catalog.format(
            'REVOKE ALL PRIVILEGES (%I) ON TABLE public.appointments FROM turnobot_metrics_admin_ro',
            v_column.attname
        );
    END LOOP;
END $$;

GRANT USAGE ON SCHEMA metrics_admin TO turnobot_metrics_admin_ro;

-- Vista: resumen global seguro. No desgloses; valores < 3 se suprimen.
CREATE OR REPLACE VIEW metrics_admin.v_global_summary AS
WITH totals AS (
    SELECT
        count(*)::bigint AS total_appointments,
        count(DISTINCT business_id)::bigint AS businesses_with_appointments,
        min(created_at) AS first_created_at,
        max(created_at) AS last_created_at
    FROM public.appointments
),
migrations AS (
    SELECT max(version)::bigint AS schema_version
    FROM public.schema_migrations
)
SELECT
    CASE WHEN totals.total_appointments >= 3 THEN totals.total_appointments END AS total_appointments,
    CASE WHEN totals.businesses_with_appointments >= 3 THEN totals.businesses_with_appointments END AS businesses_with_appointments,
    CASE WHEN totals.total_appointments >= 3 THEN totals.first_created_at END AS first_created_at,
    CASE WHEN totals.total_appointments >= 3 THEN totals.last_created_at END AS last_created_at,
    migrations.schema_version,
    (CASE WHEN totals.total_appointments < 3 THEN true ELSE false END) AS total_suppressed,
    3::integer AS suppression_threshold
FROM totals, migrations;

ALTER VIEW metrics_admin.v_global_summary OWNER TO turnobot_metrics_admin_owner;

-- Vista: conteo por estado suprimida por defecto para evitar inferencia.
-- No se publican buckets/desgloses; N=3 aprobado y no reconstruible.
CREATE OR REPLACE VIEW metrics_admin.v_status_counts AS
SELECT
    'SUPPRESSED'::text AS status_bucket,
    NULL::bigint AS appointment_count,
    true AS suppressed,
    3::integer AS suppression_threshold;

ALTER VIEW metrics_admin.v_status_counts OWNER TO turnobot_metrics_admin_owner;

-- Vista: distribución mensual suprimida por defecto para evitar inferencia.
-- No se publican buckets/desgloses; N=3 aprobado y no reconstruible.
CREATE OR REPLACE VIEW metrics_admin.v_monthly_counts AS
SELECT
    'SUPPRESSED'::text AS month_bucket,
    NULL::bigint AS appointment_count,
    true AS suppressed,
    3::integer AS suppression_threshold;

ALTER VIEW metrics_admin.v_monthly_counts OWNER TO turnobot_metrics_admin_owner;

-- Vista: duplicados agregados (solo total global), suprimido si < 3.
CREATE OR REPLACE VIEW metrics_admin.v_duplicate_summary AS
WITH dup AS (
    SELECT business_id, appointment_date, appointment_time, COALESCE(resource_id, -1) AS rid, count(*)::bigint AS n
    FROM public.appointments
    WHERE status IN ('confirmed', 'pending_verification')
    GROUP BY 1, 2, 3, 4
    HAVING count(*) > 1
),
agg AS (
    SELECT count(*)::bigint AS duplicate_groups
    FROM dup
)
SELECT
    CASE WHEN duplicate_groups >= 3 THEN duplicate_groups END AS duplicate_groups,
    (duplicate_groups < 3) AS suppressed,
    3::integer AS suppression_threshold
FROM agg;

ALTER VIEW metrics_admin.v_duplicate_summary OWNER TO turnobot_metrics_admin_owner;

-- Vista: estado de migraciones (sin datos personales; no sujeto a N por no ser dato de personas).
CREATE OR REPLACE VIEW metrics_admin.v_migration_status AS
SELECT version, name, checksum, applied_at
FROM public.schema_migrations
ORDER BY version;

ALTER VIEW metrics_admin.v_migration_status OWNER TO turnobot_metrics_admin_owner;

-- Permisos finales: solo USAGE + SELECT sobre vistas del esquema dedicado.
REVOKE ALL ON ALL TABLES IN SCHEMA metrics_admin FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA metrics_admin FROM turnobot_metrics_admin_ro;
GRANT SELECT ON metrics_admin.v_global_summary TO turnobot_metrics_admin_ro;
GRANT SELECT ON metrics_admin.v_status_counts TO turnobot_metrics_admin_ro;
GRANT SELECT ON metrics_admin.v_monthly_counts TO turnobot_metrics_admin_ro;
GRANT SELECT ON metrics_admin.v_duplicate_summary TO turnobot_metrics_admin_ro;
GRANT SELECT ON metrics_admin.v_migration_status TO turnobot_metrics_admin_ro;

-- Revocar cualquier acceso residual del rol de consulta a tablas base.
REVOKE ALL PRIVILEGES ON TABLE public.appointments FROM turnobot_metrics_admin_ro;
REVOKE ALL PRIVILEGES ON TABLE public.schema_migrations FROM turnobot_metrics_admin_ro;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM turnobot_metrics_admin_ro;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM turnobot_metrics_admin_ro;
REVOKE CREATE ON SCHEMA public FROM turnobot_metrics_admin_ro;

-- Verificación fail-closed.
DO $$
DECLARE v_bad text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'turnobot_metrics_admin_ro' AND rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolinherit AND NOT rolbypassrls AND rolconnlimit = 2) THEN
        RAISE EXCEPTION 'turnobot_metrics_admin_ro no cumple atributos mínimos';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'turnobot_metrics_admin_owner' AND NOT rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolinherit AND NOT rolbypassrls) THEN
        RAISE EXCEPTION 'turnobot_metrics_admin_owner no cumple atributos mínimos';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_auth_members m
        WHERE m.roleid IN ('turnobot_metrics_admin_owner'::regrole::oid, 'turnobot_metrics_admin_ro'::regrole::oid)
           OR m.member IN ('turnobot_metrics_admin_owner'::regrole::oid, 'turnobot_metrics_admin_ro'::regrole::oid)
    ) THEN
        RAISE EXCEPTION 'Existen membresías indebidas en roles de métricas admin';
    END IF;
    IF has_table_privilege('turnobot_metrics_admin_ro', 'public.appointments', 'SELECT')
       OR has_table_privilege('turnobot_metrics_admin_ro', 'public.schema_migrations', 'SELECT')
       OR has_schema_privilege('turnobot_metrics_admin_ro', 'public', 'CREATE') THEN
        RAISE EXCEPTION 'turnobot_metrics_admin_ro conserva acceso indebido a objetos base';
    END IF;
    IF NOT has_schema_privilege('turnobot_metrics_admin_ro', 'metrics_admin', 'USAGE') THEN
        RAISE EXCEPTION 'turnobot_metrics_admin_ro no tiene USAGE sobre metrics_admin';
    END IF;
    IF NOT has_table_privilege('turnobot_metrics_admin_ro', 'metrics_admin.v_global_summary', 'SELECT')
       OR NOT has_table_privilege('turnobot_metrics_admin_ro', 'metrics_admin.v_status_counts', 'SELECT')
       OR NOT has_table_privilege('turnobot_metrics_admin_ro', 'metrics_admin.v_monthly_counts', 'SELECT')
       OR NOT has_table_privilege('turnobot_metrics_admin_ro', 'metrics_admin.v_duplicate_summary', 'SELECT')
       OR NOT has_table_privilege('turnobot_metrics_admin_ro', 'metrics_admin.v_migration_status', 'SELECT') THEN
        RAISE EXCEPTION 'turnobot_metrics_admin_ro no puede leer las vistas agregadas requeridas';
    END IF;
    -- Ninguna columna PII de appointments debe quedar concedida al rol de consulta.
    IF EXISTS (
        SELECT 1 FROM pg_attribute a
        WHERE a.attrelid = 'public.appointments'::regclass
          AND a.attnum > 0 AND NOT a.attisdropped
          AND a.attname IN ('customer_name','customer_email','phone','customer_id','external_customer_id','management_token_hash','idempotency_key')
          AND has_column_privilege('turnobot_metrics_admin_ro', 'public.appointments', a.attname, 'SELECT')
    ) THEN
        RAISE EXCEPTION 'turnobot_metrics_admin_ro conserva SELECT sobre columnas sensibles';
    END IF;
    SELECT string_agg(table_name, ',') INTO v_bad
    FROM information_schema.role_table_grants
    WHERE grantee = 'turnobot_metrics_admin_ro'
      AND table_schema = 'public'
      AND privilege_type = 'SELECT';
    IF v_bad IS NOT NULL THEN
        RAISE EXCEPTION 'turnobot_metrics_admin_ro conserva SELECT en public: %', v_bad;
    END IF;
END $$;

COMMIT;
