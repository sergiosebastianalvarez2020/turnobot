-- A-11.55.4: Función de agregación controlada para métricas de clientes (endurecida).
--
-- Función: calcular_metricas_clientes_negocio(integer, date, date, date)
-- Propietario del esquema: turnobot_metricas_clientes_schema (NOLOGIN).
-- Propietario de la funcion: turnobot_metricas_clientes_agregados (NOLOGIN),
-- independiente y sin CREATE sobre los esquemas utilizados.
-- search_path: pg_catalog, metrica_agregada, pg_temp (pg_temp al final).
-- Rol autorizado para ejecutar: turnobot_metrics_business_ro.
--
-- Propósito: calcular estadísticas de clientes (únicos, nuevos, recurrentes,
-- inactivos) usando internamente columnas de teléfono, sin devolver filas
-- personales ni exponer teléfonos, nombres, emails, customer_id ni BSUID.
--
-- El rol turnobot_metrics_business_ro NO tiene SELECT directo sobre columnas
-- PII ni BSUID. Esta función (SECURITY DEFINER) ejecuta con los privilegios de
-- su propietario dedicado, que sí tiene SELECT sobre las columnas necesarias,
-- y devuelve únicamente agregados numéricos.
--
-- Aislamiento importante: el rol turnobot_metrics_business_ro COMPARTIDO no
-- aísla entre comercios a nivel de PostgreSQL. El aislamiento comercial
-- continúa dependiendo de Flask (sesión autenticada + slug de URL resuelto
-- por el servidor). Esta función solo calcula agregados para el business_id
-- que Flask le pasa.
--
-- Modo de uso (operación de base de datos, DBA/operaciones, jamás en arranque
-- de Flask ni en migraciones):
--   psql -U <admin> -d <base_objetivo> -v TARGET_DB=<base_objetivo> -f scripts/func_metricas_clientes_negocio.sql
--
-- Base destino: se debe pasar explícitamente con -d o -v TARGET_DB. No hay
-- selección automática de base ni fallback.

\set ON_ERROR_STOP on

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
       current_user AS identidad_provisioning,
       EXISTS (SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = 'metrica_agregada') AS esquema_existente;

-- Roles propietarios separados. El comercial debe existir previamente.
DO $$
DECLARE v_is_superuser boolean;
BEGIN
    SELECT rolsuper INTO v_is_superuser
      FROM pg_catalog.pg_roles WHERE rolname = current_user;
    IF NOT coalesce(v_is_superuser, false) THEN
        RAISE EXCEPTION 'Este instalador requiere un DBA superusuario';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'turnobot_metrics_business_ro') THEN
        RAISE EXCEPTION 'Debe existir previamente el rol comercial turnobot_metrics_business_ro';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'turnobot_metricas_clientes_schema') THEN
        CREATE ROLE turnobot_metricas_clientes_schema
            NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
    ELSIF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles
        WHERE rolname = 'turnobot_metricas_clientes_schema'
          AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolinherit OR rolbypassrls)
    ) THEN
        RAISE EXCEPTION 'El rol propietario del esquema existe con atributos incompatibles';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'turnobot_metricas_clientes_agregados') THEN
        CREATE ROLE turnobot_metricas_clientes_agregados
            NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
    ELSIF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles
        WHERE rolname = 'turnobot_metricas_clientes_agregados'
          AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolinherit OR rolbypassrls)
    ) THEN
        RAISE EXCEPTION 'El rol propietario de la funcion existe con atributos incompatibles';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_auth_members m
        WHERE m.roleid IN ('turnobot_metricas_clientes_schema'::regrole::oid,
                           'turnobot_metricas_clientes_agregados'::regrole::oid)
           OR m.member IN ('turnobot_metricas_clientes_schema'::regrole::oid,
                           'turnobot_metricas_clientes_agregados'::regrole::oid)
    ) THEN
        RAISE EXCEPTION 'Los roles propietarios no deben tener membresias';
    END IF;
    IF pg_catalog.pg_has_role('turnobot_metrics_business_ro', 'turnobot_metricas_clientes_schema', 'MEMBER')
       OR pg_catalog.pg_has_role('turnobot_metrics_business_ro', 'turnobot_metricas_clientes_agregados', 'MEMBER') THEN
        RAISE EXCEPTION 'El rol comercial no puede asumir roles propietarios';
    END IF;
END $$;

-- Crear el esquema una vez que exista su propietario. Se admite la transferencia
-- unicamente desde el propietario legado conocido y solo si no hay objetos ajenos.
DO $$
DECLARE v_owner oid;
BEGIN
    SELECT nspowner INTO v_owner FROM pg_catalog.pg_namespace WHERE nspname = 'metrica_agregada';
    IF v_owner IS NULL THEN
        CREATE SCHEMA metrica_agregada AUTHORIZATION turnobot_metricas_clientes_schema;
    ELSIF v_owner = 'turnobot_metricas_clientes_agregados'::regrole::oid THEN
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_class
                   WHERE relnamespace = 'metrica_agregada'::regnamespace)
           OR EXISTS (SELECT 1 FROM pg_catalog.pg_proc
                      WHERE pronamespace = 'metrica_agregada'::regnamespace
                        AND proname <> 'calcular_metricas_clientes_negocio') THEN
            RAISE EXCEPTION 'El esquema legado contiene objetos adicionales; se requiere revision manual';
        END IF;
        ALTER SCHEMA metrica_agregada OWNER TO turnobot_metricas_clientes_schema;
    ELSIF v_owner <> 'turnobot_metricas_clientes_schema'::regrole::oid THEN
        RAISE EXCEPTION 'metrica_agregada ya existe con propietario incompatible: %', v_owner::regrole;
    END IF;
END $$;

REVOKE CREATE ON SCHEMA metrica_agregada FROM PUBLIC;
REVOKE CREATE ON SCHEMA metrica_agregada FROM turnobot_metrics_business_ro;
REVOKE CREATE ON SCHEMA metrica_agregada FROM turnobot_metricas_clientes_agregados;
GRANT USAGE ON SCHEMA metrica_agregada TO turnobot_metrics_business_ro;

-- Limpiar grants previos del propietario de funcion y conceder solo lo usado.
REVOKE ALL PRIVILEGES ON TABLE public.appointments FROM turnobot_metricas_clientes_agregados;
DO $$
DECLARE v_column record;
BEGIN
    FOR v_column IN
        SELECT attname FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.appointments'::regclass AND attnum > 0 AND NOT attisdropped
    LOOP
        EXECUTE pg_catalog.format(
            'REVOKE ALL PRIVILEGES (%I) ON TABLE public.appointments FROM turnobot_metricas_clientes_agregados',
            v_column.attname
        );
    END LOOP;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_class c
        CROSS JOIN LATERAL pg_catalog.aclexplode(
            coalesce(c.relacl, pg_catalog.acldefault('r', c.relowner))
        ) acl
        WHERE c.oid = 'public.appointments'::regclass
          AND acl.grantee = 0 AND acl.privilege_type = 'SELECT'
    ) OR EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute a
        WHERE a.attrelid = 'public.appointments'::regclass AND a.attnum > 0 AND NOT a.attisdropped
          AND a.attacl IS NOT NULL
          AND EXISTS (
              SELECT 1 FROM pg_catalog.aclexplode(a.attacl) acl
              WHERE acl.grantee = 0 AND acl.privilege_type = 'SELECT'
          )
    ) THEN
        RAISE EXCEPTION 'PUBLIC tiene SELECT en appointments; retire ese privilegio de forma revisada antes de continuar';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_class
               WHERE oid = 'public.appointments'::regclass
                 AND relowner = 'turnobot_metricas_clientes_agregados'::regrole::oid) THEN
        RAISE EXCEPTION 'El propietario de funcion no puede ser propietario de appointments';
    END IF;
END $$;

REVOKE CREATE ON SCHEMA public FROM turnobot_metricas_clientes_agregados;
GRANT USAGE ON SCHEMA public TO turnobot_metricas_clientes_agregados;
GRANT SELECT (business_id, phone, appointment_date, status)
    ON public.appointments TO turnobot_metricas_clientes_agregados;

-- SECURITY DEFINER
SELECT to_regprocedure('metrica_agregada.calcular_metricas_clientes_negocio(integer,date,date,date)') IS NULL
       AS function_missing \gset
\if :function_missing
CREATE FUNCTION metrica_agregada.calcular_metricas_clientes_negocio(
    p_business_id integer,
    p_start_date date,
    p_end_date date,
    p_today date
)
RETURNS TABLE (
    unique_completed integer,
    new_clients integer,
    recurrent_clients integer,
    inactive_count integer
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, metrica_agregada, pg_temp
AS $$
DECLARE
    v_cutoff date := (p_today - interval '60 days')::date;
BEGIN
    -- Validar parámetros de entrada.
    IF p_business_id IS NULL OR p_business_id <= 0 THEN
        RAISE EXCEPTION 'business_id debe ser un entero positivo';
    END IF;
    IF p_start_date IS NULL OR p_end_date IS NULL OR p_today IS NULL THEN
        RAISE EXCEPTION 'start_date, end_date y today no pueden ser nulos';
    END IF;
    IF p_end_date < p_start_date THEN
        RAISE EXCEPTION 'end_date no puede ser anterior a start_date';
    END IF;

    RETURN QUERY
    WITH phone_stats AS (
        -- Agrupar todos los turnos completed por teléfono normalizado.
        -- La normalización replica la lógica de Python: quita espacios,
        -- paréntesis, guiones y signo + inicial; acepta solo dígitos.
        SELECT
            pg_catalog.regexp_replace(
                pg_catalog.regexp_replace(pg_catalog.btrim(phone), '[\s()\-]', '', 'g'),
                '^\+',
                ''
            ) AS norm_phone,
            MIN(appointment_date) AS first_date,
            MAX(appointment_date) AS last_date,
            COUNT(*) AS total
        FROM public.appointments
        WHERE business_id = p_business_id
          AND status = 'completed'
          AND phone IS NOT NULL
          AND pg_catalog.btrim(phone) <> ''
        GROUP BY 1
        HAVING pg_catalog.regexp_replace(
                   pg_catalog.regexp_replace(pg_catalog.btrim(phone), '[\s()\-]', '', 'g'),
                   '^\+',
                   ''
               ) ~ '^\d+$'
    ),
    phones_in_period AS (
        SELECT DISTINCT
            pg_catalog.regexp_replace(
                pg_catalog.regexp_replace(pg_catalog.btrim(a.phone), '[\s()\-]', '', 'g'),
                '^\+',
                ''
            ) AS norm_phone
        FROM public.appointments a
        WHERE a.business_id = p_business_id
          AND a.status = 'completed'
          AND a.phone IS NOT NULL
          AND pg_catalog.btrim(a.phone) <> ''
          AND a.appointment_date BETWEEN p_start_date AND p_end_date
    )
    SELECT
        (COUNT(*))::integer AS unique_completed,
        (COUNT(*) FILTER (
            WHERE ps.first_date BETWEEN p_start_date AND p_end_date
        ))::integer AS new_clients,
        (COUNT(*) FILTER (
            WHERE ps.first_date < p_start_date
        ))::integer AS recurrent_clients,
        (COUNT(*) FILTER (
            WHERE ps.total >= 2 AND ps.last_date < v_cutoff
        ))::integer AS inactive_count
    FROM phone_stats ps
    WHERE EXISTS (
        SELECT 1 FROM phones_in_period pip WHERE pip.norm_phone = ps.norm_phone
    );
END;
$$;
\else
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc p
        WHERE p.oid = 'metrica_agregada.calcular_metricas_clientes_negocio(integer,date,date,date)'::regprocedure
          AND p.prosecdef
          AND p.prolang = (SELECT l.oid FROM pg_catalog.pg_language l WHERE l.lanname = 'plpgsql')
          AND p.proowner = 'turnobot_metricas_clientes_agregados'::regrole::oid
          AND p.proconfig = ARRAY['search_path=pg_catalog, metrica_agregada, pg_temp']::text[]
          AND pg_catalog.md5(p.prosrc) = 'ed3f0757d3ec66c2599c86491c165450'
          AND pg_catalog.pg_get_function_result(p.oid) =
              'TABLE(unique_completed integer, new_clients integer, recurrent_clients integer, inactive_count integer)'
    ) THEN
        RAISE EXCEPTION 'La funcion existente difiere del instalador; no se sobrescribio. Inspeccion y migracion DBA requeridas.';
    END IF;
END $$;
\endif

-- CREATE es transitorio para la transferencia de ownership. Al ejecutarse
-- dentro de esta transacción no queda visible en el estado confirmado.
GRANT CREATE ON SCHEMA metrica_agregada TO turnobot_metricas_clientes_agregados;
ALTER FUNCTION metrica_agregada.calcular_metricas_clientes_negocio(integer, date, date, date)
    OWNER TO turnobot_metricas_clientes_agregados;
REVOKE CREATE ON SCHEMA metrica_agregada FROM turnobot_metricas_clientes_agregados;
REVOKE CREATE ON SCHEMA public FROM turnobot_metricas_clientes_agregados;
REVOKE ALL PRIVILEGES ON FUNCTION metrica_agregada.calcular_metricas_clientes_negocio(integer, date, date, date) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION metrica_agregada.calcular_metricas_clientes_negocio(integer, date, date, date)
    TO turnobot_metrics_business_ro;

-- Validacion fail-closed de rol, membresias, ACL y definicion efectiva.
DO $$
DECLARE v_function oid := 'metrica_agregada.calcular_metricas_clientes_negocio(integer,date,date,date)'::regprocedure;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_namespace
                   WHERE nspname = 'metrica_agregada'
                     AND nspowner = 'turnobot_metricas_clientes_schema'::regrole::oid) THEN
        RAISE EXCEPTION 'Propietario del esquema incorrecto';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc
                   WHERE oid = v_function
                     AND proowner = 'turnobot_metricas_clientes_agregados'::regrole::oid) THEN
        RAISE EXCEPTION 'Propietario de funcion incorrecto';
    END IF;
    IF pg_catalog.has_schema_privilege('turnobot_metricas_clientes_agregados', 'metrica_agregada', 'CREATE')
       OR pg_catalog.has_schema_privilege('turnobot_metrics_business_ro', 'metrica_agregada', 'CREATE')
       OR EXISTS (
           SELECT 1 FROM pg_catalog.pg_namespace n
           CROSS JOIN LATERAL pg_catalog.aclexplode(
               coalesce(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
           ) acl
           WHERE n.nspname = 'metrica_agregada'
             AND acl.grantee = 0 AND acl.privilege_type = 'CREATE'
       ) THEN
        RAISE EXCEPTION 'Un rol no confiable conserva CREATE en metrica_agregada';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles r
        WHERE NOT r.rolsuper AND r.rolname <> 'turnobot_metricas_clientes_schema'
          AND pg_catalog.has_schema_privilege(r.oid, 'metrica_agregada', 'CREATE')
    ) THEN
        RAISE EXCEPTION 'Un rol distinto del propietario dedicado conserva CREATE en metrica_agregada';
    END IF;
    IF pg_catalog.has_schema_privilege('turnobot_metricas_clientes_agregados', 'public', 'CREATE') THEN
        RAISE EXCEPTION 'El propietario de funcion tiene CREATE en public';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_namespace n
        CROSS JOIN LATERAL pg_catalog.aclexplode(
            coalesce(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
        ) acl
        WHERE n.nspname = 'public' AND acl.grantee = 0 AND acl.privilege_type = 'CREATE'
    ) THEN
        RAISE EXCEPTION 'PUBLIC tiene CREATE en public; retire ese privilegio de forma revisada antes de continuar';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles r
        WHERE NOT r.rolsuper AND r.rolname NOT IN ('pg_database_owner', 'turnobot_metricas_clientes_schema')
          AND pg_catalog.has_schema_privilege(r.oid, 'public', 'CREATE')
    ) THEN
        RAISE EXCEPTION 'Un rol no confiable conserva CREATE en public; reviselo sin cambiar grants globales automaticamente';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc p
        CROSS JOIN LATERAL pg_catalog.aclexplode(
            coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))
        ) acl
        WHERE p.oid = v_function AND acl.grantee = 0 AND acl.privilege_type = 'EXECUTE'
    ) OR NOT pg_catalog.has_function_privilege('turnobot_metrics_business_ro', v_function, 'EXECUTE') THEN
        RAISE EXCEPTION 'ACL EXECUTE incorrecta';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles r
        WHERE NOT r.rolsuper
          AND r.rolname NOT IN ('turnobot_metricas_clientes_agregados', 'turnobot_metrics_business_ro')
          AND NOT pg_catalog.pg_has_role(r.oid, 'turnobot_metrics_business_ro', 'MEMBER')
          AND pg_catalog.has_function_privilege(r.oid, v_function, 'EXECUTE')
    ) THEN
        RAISE EXCEPTION 'Hay roles no autorizados con EXECUTE efectivo';
    END IF;
    IF EXISTS (
        SELECT 1 FROM (VALUES ('business_id'), ('phone'), ('appointment_date'), ('status')) AS needed(column_name)
        WHERE NOT pg_catalog.has_column_privilege('turnobot_metricas_clientes_agregados', 'public.appointments', needed.column_name, 'SELECT')
    ) THEN
        RAISE EXCEPTION 'Falta SELECT sobre una columna requerida';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute a
        WHERE a.attrelid = 'public.appointments'::regclass AND a.attnum > 0 AND NOT a.attisdropped
          AND pg_catalog.has_column_privilege('turnobot_metricas_clientes_agregados', a.attrelid, a.attnum, 'SELECT')
          AND a.attname NOT IN ('business_id', 'phone', 'appointment_date', 'status')
    ) THEN
        RAISE EXCEPTION 'El propietario de funcion conserva SELECT sobre columnas adicionales';
    END IF;
    IF pg_catalog.has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'phone', 'SELECT')
       OR pg_catalog.has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'customer_name', 'SELECT')
       OR pg_catalog.has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'customer_email', 'SELECT')
       OR pg_catalog.has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'customer_id', 'SELECT')
       OR pg_catalog.has_column_privilege('turnobot_metrics_business_ro', 'public.appointments', 'external_customer_id', 'SELECT') THEN
        RAISE EXCEPTION 'El rol comercial tiene SELECT efectivo sobre PII/BSUID';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_proc p
               WHERE p.oid = v_function
                 AND (NOT p.prosecdef
                      OR p.prolang <> (SELECT l.oid FROM pg_catalog.pg_language l WHERE l.lanname = 'plpgsql')
                      OR p.proconfig IS DISTINCT FROM ARRAY['search_path=pg_catalog, metrica_agregada, pg_temp']::text[])) THEN
        RAISE EXCEPTION 'Configuracion SECURITY DEFINER/search_path incorrecta';
    END IF;
END $$;

SELECT n.nspname AS schema_name, n.nspowner::regrole AS schema_owner,
       p.proowner::regrole AS function_owner, p.prosecdef, p.proconfig,
       pg_catalog.has_schema_privilege('turnobot_metricas_clientes_agregados', 'metrica_agregada', 'CREATE') AS function_owner_can_create,
       EXISTS (SELECT 1 FROM pg_catalog.aclexplode(
           coalesce(n.nspacl, pg_catalog.acldefault('n', n.nspowner))) acl
           WHERE acl.grantee = 0 AND acl.privilege_type = 'CREATE') AS public_can_create,
       EXISTS (SELECT 1 FROM pg_catalog.aclexplode(
           coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))) acl
           WHERE acl.grantee = 0 AND acl.privilege_type = 'EXECUTE') AS public_can_execute,
       pg_catalog.has_function_privilege('turnobot_metrics_business_ro', p.oid, 'EXECUTE') AS commercial_can_execute
FROM pg_catalog.pg_namespace n
JOIN pg_catalog.pg_proc p ON p.pronamespace = n.oid
WHERE n.nspname = 'metrica_agregada' AND p.proname = 'calcular_metricas_clientes_negocio';

SELECT 'func_metricas_clientes_negocio_ok' AS paso;
COMMIT;
