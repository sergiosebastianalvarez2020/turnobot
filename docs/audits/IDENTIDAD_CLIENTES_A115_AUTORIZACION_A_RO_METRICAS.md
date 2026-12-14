# Identidad de Clientes — A-11.15: Autorización A — Rol de Métricas de Solo Lectura

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** propuesta de autorización y procedimiento exacto. **No** se conectó a producción,
**no** se ejecutó SQL, **no** se creó el rol, **no** se generó contraseña, **no** se configuró
`TURNOBOT_METRICS_PG_URL`, `.pgpass` ni pool. **A-11 permanece ABIERTO.**

**Decisión de origen:** `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md`.
**Autorización B asociada:** `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md`.

---

## 1. Objetivo y alcance

Crear `turnobot_metrics_ro` con privilegios mínimos para ejecutar las métricas A–G de solo lectura
sin acceso a PII, y verificar de forma efectiva:

- atributos del rol;
- `CONNECT` a `turnobot` y `USAGE` en `public`;
- `SELECT` por columna, sin `SELECT` de tabla completa;
- settings por rol/base;
- límite de conexiones;
- ausencia de escritura, DDL y privilegios amplios;
- PII no concedida, incluida `external_customer_id`;
- `business_id` solo si D3 se acepta;
- métricas A–G;
- pruebas negativas en entorno aislado.

### 1.1 División A1/A2

| Etapa | Contenido | Requisito |
|---|---|---|
| **A1** | Crear rol `NOLOGIN`, grants, settings y verificación de privilegios | No permite conexiones |
| **A2** | Contraseña SCRAM, `.pgpass` y `ALTER ROLE ... LOGIN` | **Solo con B verificado** |

A1 puede ejecutarse antes de B. A2 no debe ejecutarse hasta que B esté aplicado y validado. Si B no
se autoriza, el rol debe quedar `NOLOGIN` o no crearse.

### 1.2 Fuera de alcance

- Editar `pg_hba.conf`, recargar PostgreSQL o cambiar `ssl`, `listen_addresses` o
  `password_encryption` global.
- Cambiar privilegios de `PUBLIC` (C).
- Crear el pool de métricas, el DSN o `.pgpass` como implementación operativa.
- Aplicar 010/011/012.
- Crear vistas o funciones agregadas.
- Modificar AWS, IAM, SSM, EC2, S3, backups o servicios.
- Commit/push.

---

## 2. Prerrequisitos de decisión

Antes de ejecutar A1:

1. D1 aceptada: `PUBLIC CONNECT` se mantiene y B es obligatoria para el aislamiento.
2. D2 aceptada con controles, o C autorizada si se exige “sin TEMP”.
3. D3 aceptada con control de `business_id`, o D/G retiradas y `business_id` omitido.
4. D4 aceptada: pool dedicado, un proceso, `max_size<=2`.
5. D5 aceptada: verificación PII en dos fases.
6. A y B autorizadas por separado.
7. Evidencia de A-11.13 revalidada antes de ejecutar.

Si falta cualquiera, detenerse. A-11.15 no otorga ninguna autorización.

---

## 3. Preflight de solo lectura (no ejecutado)

Ejecutar como administrador autorizado, en la instancia correcta, antes de A1. Estas consultas son de
lectura, pero acceden a producción y requieren autorización.

### 3.1 Identidad, base y versión

```sql
SELECT current_database()                    AS database,
       current_user                          AS usuario,
       current_setting('server_version')     AS server_version,
       current_setting('server_version_num') AS server_version_num,
       inet_server_addr()                    AS server_addr,
       inet_server_port()                    AS server_port;

SHOW hba_file;
SHOW ssl;
SHOW listen_addresses;
SHOW port;
SHOW password_encryption;
```

Esperado según A-11.13:

- base `turnobot`;
- PostgreSQL 18.7 / `180007`;
- `ssl = on`;
- `listen_addresses = localhost`;
- puerto `5432`;
- `password_encryption = scram-sha-256`;
- `server_addr`/`server_port` pueden ser nulos si la sesión administrativa usa socket.

Detenerse si la base, versión o instancia no coinciden, o si SSL/SCRAM no están disponibles y no hay
decisión explícita.

### 3.2 Objetos y columnas

```sql
SELECT to_regclass('public.appointments')      AS appointments,
       to_regclass('public.schema_migrations') AS schema_migrations;

SELECT table_name, column_name, data_type
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name IN ('appointments', 'schema_migrations')
ORDER BY table_name, ordinal_position;
```

Requisitos actuales (sin 010):

- `appointments` incluye `status`, `business_id`, `appointment_date`, `appointment_time`,
  `resource_id`, `created_at`, `external_customer_id`, PII y columnas no necesarias.
- `appointments` **no** incluye `customer_id` ni `hold_expires_at`.
- `schema_migrations` incluye `version`, `name`, `checksum`, `applied_at`.
- Si 010 ya está aplicada, este procedimiento debe reauditarse antes de usarlo.

### 3.3 Rol ausente y migraciones

```sql
SELECT 1 FROM pg_roles WHERE rolname = 'turnobot_metrics_ro';

SELECT version, name, applied_at
FROM public.schema_migrations
ORDER BY version;
```

Esperado:

- rol ausente (0 filas);
- versiones 1–9 aplicadas;
- 10 no aplicada.

Detenerse si el rol existe sin origen conocido o si 010/011/012 están aplicadas.

### 3.4 ACL, RLS, políticas y funciones

```sql
SELECT relname, relacl
FROM pg_class
WHERE oid IN ('public.appointments'::regclass, 'public.schema_migrations'::regclass);

SELECT attname, attacl
FROM pg_attribute
WHERE attrelid = 'public.appointments'::regclass
  AND attacl IS NOT NULL;

SELECT * FROM pg_default_acl;

SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN ('appointments', 'schema_migrations');

SELECT * FROM pg_policies
WHERE schemaname = 'public'
  AND tablename IN ('appointments', 'schema_migrations');

SELECT n.nspname, p.proname, p.prosecdef, p.proacl
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
  AND p.prosecdef;
```

Interpretación:

- `relacl`/`attacl` con grantee `0` representa a `PUBLIC`. Si `PUBLIC` tiene `SELECT` sobre las
  columnas de métricas, **detenerse**.
- `pg_default_acl` no debe conceder acceso futuro inesperado a `PUBLIC`.
- RLS debe ser `false`/sin políticas, o estar evaluado con una política que no exponga datos de
  otros comercios.
- No debe existir una función `SECURITY DEFINER` peligrosa ejecutable por el rol.

### 3.5 HBA y estado de B

```sql
SELECT line_number, type, database, user_name, address, auth_method, error
FROM pg_hba_file_rules
ORDER BY line_number;
```

Para A1 no se requiere que B esté aplicado. Para A2, el bloque de B debe existir, estar antes de las
reglas generales y no tener errores. Si B no está verificado, no ejecutar A2.

---

## 4. A1 — Creación del rol `NOLOGIN`, grants y settings

> **NO EJECUTAR AÚN.** Requiere autorización A y aceptación de D1–D5. No ejecutar A2 en esta etapa.

### 4.1 SQL exacto (D3 aceptada)

```sql
-- A-11.15 / Autorización A1
-- No ejecutar sin autorización A y preflight aprobado.

CREATE ROLE turnobot_metrics_ro
    NOLOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION
    NOBYPASSRLS
    NOINHERIT
    CONNECTION LIMIT 5;

GRANT CONNECT ON DATABASE turnobot TO turnobot_metrics_ro;
GRANT USAGE ON SCHEMA public TO turnobot_metrics_ro;

-- business_id solo si D3 se acepta.
GRANT SELECT (
    status,
    business_id,
    appointment_date,
    appointment_time,
    resource_id,
    created_at
)
ON TABLE public.appointments
TO turnobot_metrics_ro;

GRANT SELECT (
    version,
    name,
    checksum,
    applied_at
)
ON TABLE public.schema_migrations
TO turnobot_metrics_ro;

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET default_transaction_read_only = on;

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET statement_timeout = '30s';

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET lock_timeout = '5s';

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET idle_in_transaction_session_timeout = '60s';

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET temp_file_limit = '128MB';

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET search_path = public;
```

Notas:

- `NOLOGIN` en A1 evita conexiones antes de que B esté verificado.
- No se asigna contraseña en A1.
- No se concede `TEMP`, `CREATE`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES` ni
  `TRIGGER`.
- No se concede `SELECT` de tabla completa.
- No se concede `SELECT` sobre PII, secretos ni `external_customer_id`.
- `temp_file_limit` es un límite de archivos temporales de ejecución, **no** de tablas temporales
  explícitas. Requiere superusuario para `ALTER ROLE`; el rol no recibe `SET` para cambiarlo.
- `search_path = public` no impide el `pg_temp` implícito; las consultas usan `public.*`.

### 4.2 Variante si D3 se rechaza

Omitir `business_id` del `GRANT` y retirar D/G del alcance:

```sql
GRANT SELECT (
    status,
    appointment_date,
    appointment_time,
    resource_id,
    created_at
)
ON TABLE public.appointments
TO turnobot_metrics_ro;
```

No crear vistas ni funciones en esta fase. Si se elige la alternativa de vista/función, requiere una
autorización DDL separada y un diseño de permisos propio.

### 4.3 Qué no hace A1

- No permite conexiones: el rol queda `NOLOGIN`.
- No modifica HBA.
- No cambia `PUBLIC`.
- No configura el pool ni el DSN.
- No aplica migraciones.
- No crea objetos temporales ni funciones.

---

## 5. A2 — Contraseña SCRAM y `LOGIN`

> **NO EJECUTAR HASTA QUE B ESTÉ APLICADO Y VERIFICADO.**

### 5.1 SQL exacto

```sql
-- A-11.15 / Autorización A2
-- Requiere A1 y B verificado.

SHOW password_encryption;              -- debe ser scram-sha-256
SET password_encryption = 'scram-sha-256';
\password turnobot_metrics_ro
ALTER ROLE turnobot_metrics_ro LOGIN;
```

La contraseña se ingresa por el prompt de `\password`; no se escribe en SQL, historial, informe,
Git, DSN ni variable de entorno. No usar `PGPASSWORD`.

### 5.2 `.pgpass` y DSN

Después de A2, el operador del proceso de métricas debe usar un `.pgpass`/`PGPASSFILE` con permisos
`0600`, fuera del repositorio:

```text
127.0.0.1:5432:turnobot:turnobot_metrics_ro:<CONTRASEÑA>
```

DSN sin contraseña:

```text
postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require&connect_timeout=5&application_name=turnobot-metrics-ro
```

- `sslmode=require` es el mínimo; `verify-full` es preferido si el certificado lo permite.
- `sslmode=prefer` no es aceptable: puede degradar a no-TLS y B lo rechazará, pero el proceso debe
  fallar de forma explícita.
- `require` cifra, pero no verifica la identidad del servidor. Si no se usa `verify-full`, el riesgo
  residual debe aceptarse por escrito.
- No configurar `TURNOBOT_METRICS_PG_URL`, el pool ni el servicio en A-11.15. Es un paso operativo
  separado.

### 5.3 Verificación de conexión positiva

Solo con A2 y B:

```bash
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require" \
     -c "SELECT current_user, current_database(),
                (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()) AS ssl;"
```

Esperado:

- `current_user = turnobot_metrics_ro`;
- `current_database = turnobot`;
- `ssl = t`.

Si el error es de contraseña, corregir `.pgpass`. Si el error es de HBA, no continuar: B no está
correcto.

---

## 6. Verificación posterior a A1/A2

### 6.1 Atributos y membresías

```sql
SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb,
       rolcanlogin, rolreplication, rolbypassrls, rolconnlimit
FROM pg_roles
WHERE rolname = 'turnobot_metrics_ro';

SELECT r.rolname AS rol_otorgado, m.admin_option
FROM pg_auth_members m
JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');
```

Esperado:

- `rolsuper = FALSE`;
- `rolcreaterole = FALSE`;
- `rolcreatedb = FALSE`;
- `rolreplication = FALSE`;
- `rolbypassrls = FALSE`;
- `rolinherit = FALSE`;
- `rolconnlimit = 5`;
- `rolcanlogin = FALSE` después de A1, `TRUE` después de A2;
- cero membresías.

### 6.2 Settings por rol/base

```sql
SELECT d.datname, s.setconfig
FROM pg_db_role_setting s
JOIN pg_database d ON d.oid = s.setdatabase
WHERE s.setrole = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');
```

Esperado: `default_transaction_read_only=on`, `statement_timeout=30s`, `lock_timeout=5s`,
`idle_in_transaction_session_timeout=60s`, `temp_file_limit=128MB`, `search_path=public`.

Los settings son valores por defecto; el rol puede cambiar algunos en su sesión. La protección
principal son los grants, no los GUC.

### 6.3 Privilegios de tabla, columna y esquema

```sql
SELECT has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'SELECT')
           AS appointments_table_select,
       has_table_privilege('turnobot_metrics_ro', 'public.schema_migrations', 'SELECT')
           AS migrations_table_select,
       has_any_column_privilege('turnobot_metrics_ro', 'public.appointments', 'SELECT')
           AS appointments_any_column_select,
       has_any_column_privilege('turnobot_metrics_ro', 'public.schema_migrations', 'SELECT')
           AS migrations_any_column_select;

SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'status', 'SELECT')
           AS status,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'business_id', 'SELECT')
           AS business_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'appointment_date', 'SELECT')
           AS appointment_date,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'appointment_time', 'SELECT')
           AS appointment_time,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'resource_id', 'SELECT')
           AS resource_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'created_at', 'SELECT')
           AS created_at;
```

Esperado:

- `appointments_table_select = FALSE`;
- `migrations_table_select = FALSE`;
- `appointments_any_column_select = TRUE`;
- `migrations_any_column_select = TRUE`;
- seis columnas en `TRUE` si D3 se acepta; cinco si se rechaza;
- `business_id = FALSE` si D3 se rechaza.

`has_table_privilege(...) = FALSE` es esperado con grants por columna. No conceder `SELECT` de tabla
para “corregirlo”.

### 6.4 PII y columnas no concedidas

Fase actual, sin 010:

```sql
SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_name', 'SELECT')       AS customer_name,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'phone', 'SELECT')                 AS phone,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_email', 'SELECT')        AS customer_email,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'management_token_hash', 'SELECT') AS management_token_hash,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'idempotency_key', 'SELECT')       AS idempotency_key,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'external_customer_id', 'SELECT')  AS external_customer_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'id', 'SELECT')                   AS id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'service', 'SELECT')              AS service,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'appointment_end', 'SELECT')       AS appointment_end,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'duration', 'SELECT')             AS duration;
```

Todas deben ser `FALSE`.

Después de 010, solo si las columnas existen:

```sql
SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_id', 'SELECT')     AS customer_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'hold_expires_at', 'SELECT') AS hold_expires_at;
```

Ambas deben ser `FALSE`.

### 6.5 Base, esquema y grants efectivos

```sql
SELECT has_database_privilege('turnobot_metrics_ro', 'turnobot', 'CONNECT') AS connect_turnobot,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'TEMP')    AS temp_turnobot,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'CREATE')  AS create_turnobot;

SELECT has_schema_privilege('turnobot_metrics_ro', 'public', 'USAGE')  AS usage_public,
       has_schema_privilege('turnobot_metrics_ro', 'public', 'CREATE') AS create_public;

SELECT grantee, table_schema, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE grantee = 'turnobot_metrics_ro';

SELECT grantee, table_schema, table_name, column_name, privilege_type
FROM information_schema.role_column_grants
WHERE grantee = 'turnobot_metrics_ro'
ORDER BY table_name, column_name;

SELECT grantee, object_schema, object_name, privilege_type
FROM information_schema.role_usage_grants
WHERE grantee = 'turnobot_metrics_ro';
```

Esperado:

- `connect_turnobot = TRUE` (explícito y heredado);
- `temp_turnobot = TRUE` por `PUBLIC`; riesgo D2 aceptado;
- `create_turnobot = FALSE`;
- `usage_public = TRUE` (explícito y heredado);
- `create_public = FALSE`;
- `role_table_grants` sin privilegios de tabla;
- `role_column_grants` solo las columnas autorizadas;
- `role_usage_grants` solo `USAGE` en `public`.

### 6.6 `business_id`: control de exposición directa

Si D3 se acepta:

```sql
SELECT has_column_privilege(
    'turnobot_metrics_ro',
    'public.appointments',
    'business_id',
    'SELECT'
) AS business_id_select;
```

Esperado: `TRUE`.

En entorno aislado con los mismos grants, comprobar que el privilegio permite la consulta directa:

```sql
SELECT business_id FROM public.appointments LIMIT 1;
```

Esperado: funciona. Esto demuestra el riesgo residual: D/G no devuelven `business_id`, pero el rol
puede consultarlo directamente. No ejecutar extracciones en producción; allí solo se autorizan A–G.
Si el propietario no acepta esta exposición, no conceder `business_id` y retirar D/G.

### 6.7 Ausencia de escritura y DDL

```sql
SELECT has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'INSERT')     AS insert_appointments,
       has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'UPDATE')     AS update_appointments,
       has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'DELETE')     AS delete_appointments,
       has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'TRUNCATE')   AS truncate_appointments,
       has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'REFERENCES') AS references_appointments,
       has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'TRIGGER')    AS trigger_appointments,
       has_any_column_privilege('turnobot_metrics_ro', 'public.appointments', 'INSERT') AS insert_any_column,
       has_any_column_privilege('turnobot_metrics_ro', 'public.appointments', 'UPDATE') AS update_any_column;
```

Todas deben ser `FALSE`.

### 6.8 Funciones y default ACL

```sql
SELECT n.nspname, p.proname, p.prosecdef, p.proacl
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
  AND p.prosecdef;

SELECT * FROM pg_default_acl;
```

No debe haber funciones `SECURITY DEFINER` peligrosas ejecutables por el rol ni `pg_default_acl`
inesperado que amplíe acceso.

### 6.9 Conexiones activas

```sql
SELECT count(*) AS sesiones_metricas
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro';
```

Después de A1 debe ser 0. Después de A2, el proceso de métricas debe mantenerse dentro de
`CONNECTION LIMIT 5` y del pool `max_size<=2`.

---

## 7. Métricas autorizadas A–G

> **NO EJECUTAR EN A-11.15.** Requieren A2 y B. Ejecutar con `ON_ERROR_STOP`, transacción
> `READ ONLY`, `statement_timeout=30s` y `lock_timeout=5s`. No usar `EXPLAIN ANALYZE` en producción.

Prefijo obligatorio para cada bloque:

```sql
\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
-- consulta
COMMIT;
```

### A. Identidad, tamaño, conexiones y parámetros

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

SELECT current_database()                    AS database,
       current_user                          AS usuario,
       current_setting('server_version')     AS server_version,
       current_setting('server_version_num') AS server_version_num,
       pg_size_pretty(pg_database_size(current_database())) AS db_size,
       pg_database_size(current_database())  AS db_size_bytes;

SELECT name, setting, unit
FROM pg_settings
WHERE name IN (
    'max_connections', 'superuser_reserved_connections',
    'shared_buffers', 'work_mem', 'maintenance_work_mem', 'effective_cache_size',
    'max_wal_size', 'checkpoint_timeout',
    'statement_timeout', 'lock_timeout', 'idle_in_transaction_session_timeout',
    'TimeZone', 'standard_conforming_strings'
)
ORDER BY name;

SELECT count(*)                                             AS connections_total,
       count(*) FILTER (WHERE state = 'active')              AS active,
       count(*) FILTER (WHERE state = 'idle in transaction') AS idle_in_transaction,
       count(*) FILTER (WHERE state = 'idle')                AS idle
FROM pg_stat_activity
WHERE datname = current_database();

COMMIT;
```

Sin `pg_read_all_stats`, el texto de consultas de otros usuarios aparece como
`<insufficient privilege>`; los conteos siguen siendo válidos.

### B. Turnos: total, tamaño y distribución por estado

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

SELECT count(status) AS total_turnos FROM public.appointments;

SELECT pg_size_pretty(pg_total_relation_size('public.appointments')) AS total,
       pg_size_pretty(pg_relation_size('public.appointments'))       AS heap,
       pg_size_pretty(pg_indexes_size('public.appointments'))        AS indices;

SELECT status, count(*) AS n,
       round(100.0 * count(*) / sum(count(*)) OVER (), 2) AS pct
FROM public.appointments
GROUP BY status
ORDER BY n DESC;

COMMIT;
```

### C. Distribución temporal

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

SELECT count(created_at) FILTER (WHERE created_at >= now() - INTERVAL '30 days')  AS ultimos_30d,
       count(created_at) FILTER (WHERE created_at >= now() - INTERVAL '90 days')  AS ultimos_90d,
       count(created_at) FILTER (WHERE created_at >= now() - INTERVAL '365 days') AS ultimos_365d,
       count(status)                                                              AS total,
       min(created_at)                                                            AS primer_registro,
       max(created_at)                                                            AS ultimo_registro
FROM public.appointments;

SELECT date_trunc('month', created_at) AS mes, count(created_at) AS n
FROM public.appointments
GROUP BY 1
ORDER BY 1 DESC
LIMIT 13;

COMMIT;
```

### D. Duplicados (solo si D3 se acepta)

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

WITH dup AS (
    SELECT business_id, appointment_date, appointment_time,
           COALESCE(resource_id, -1) AS rid,
           count(*) AS n
    FROM public.appointments
    WHERE status IN ('confirmed', 'pending_verification')
    GROUP BY 1, 2, 3, 4
    HAVING count(*) > 1
)
SELECT count(*)                AS grupos_duplicados,
       COALESCE(sum(n - 1), 0) AS filas_extra,
       COALESCE(sum(n), 0)     AS filas_involucradas
FROM dup;

COMMIT;
```

No devuelve `business_id`, fechas, horas, recursos ni datos personales.

### E. Índices de `appointments`

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

SELECT c.relname              AS index_name,
       i.indisunique          AS es_unico,
       i.indisvalid           AS es_valido,
       i.indisready           AS esta_listo,
       pg_get_indexdef(c.oid) AS definicion
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indrelid = 'public.appointments'::regclass
ORDER BY c.relname;

COMMIT;
```

### F. Migraciones y estado de 010

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

SELECT max(version) AS version_actual FROM public.schema_migrations;

SELECT version, name, checksum, applied_at
FROM public.schema_migrations
WHERE version IN (9, 10)
ORDER BY version;

SELECT EXISTS (SELECT 1 FROM public.schema_migrations WHERE version = 10) AS v10_aplicada;

COMMIT;
```

### G. Distribución por comercio (solo si D3 se acepta)

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

WITH per_business AS (
    SELECT business_id, count(*) AS n
    FROM public.appointments
    GROUP BY business_id
)
SELECT count(*)                                        AS negocios_con_turnos,
       round(avg(n), 2)                                AS promedio,
       percentile_cont(0.5)  WITHIN GROUP (ORDER BY n) AS mediana,
       percentile_cont(0.9)  WITHIN GROUP (ORDER BY n) AS p90,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY n) AS p95,
       max(n)                                          AS maximo
FROM per_business;

COMMIT;
```

No devuelve `business_id`; solo agregados. Si D3 se rechaza, no ejecutar D ni G.

---

## 8. Pruebas negativas

### 8.1 En producción, solo comprobaciones de privilegios

Las consultas de §6.3–§6.8 no leen filas ni escriben. No ejecutar pruebas de escritura en
producción.

### 8.2 En entorno aislado, con los mismos grants

Ejecutar con una copia/entorno aislado, nunca en producción:

- `SELECT customer_name, phone, customer_email FROM public.appointments;` → debe fallar.
- `SELECT external_customer_id FROM public.appointments;` → debe fallar.
- `SELECT * FROM public.appointments;` → debe fallar.
- `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE` sobre `appointments` → deben fallar.
- `CREATE TABLE ...` → debe fallar.
- `SELECT` sobre tablas no autorizadas → debe fallar.
- `SELECT business_id FROM public.appointments LIMIT 1;` → debe funcionar si D3 se acepta; es la
  prueba de la exposición directa.
- `CREATE TEMP TABLE ...` → **no usar como criterio único**. Puede fallar por
  `default_transaction_read_only` y puede tener éxito si el rol desactiva ese default y `PUBLIC`
  conserva `TEMP`. Registrar el comportamiento y la aceptación D2.

No ejecutar pruebas de carga ni `EXPLAIN ANALYZE` en producción.

---

## 9. Criterios de aborto

Detener A1/A2 si:

- La instancia, base, versión o esquema no coinciden.
- El rol ya existe y no se conoce su origen.
- Falta alguna tabla o columna esperada.
- 010/011/012 están aplicadas y el procedimiento no fue reauditado.
- `PUBLIC` tiene `SELECT` sobre las tablas/columnas de métricas.
- Hay RLS sin política evaluada o el rol podría omitir políticas.
- Hay una función `SECURITY DEFINER` peligrosa ejecutable.
- `password_encryption` no es SCRAM y no se autoriza el ajuste de sesión.
- `ssl` no está activo y no hay una decisión explícita de aceptar no-TLS.
- B no está verificado y se pretende ejecutar A2.
- El HBA no puede colocarse antes de las reglas generales o tiene errores.
- El pool no puede limitarse a `max_size<=2` o se pretenden varios procesos sin control.
- Aparecen membresías, ownership o privilegios no previstos.
- No hay decisión sobre D3, o se intenta conceder `business_id` sin el control obligatorio.
- Se intenta aplicar 010/011/012 o desplegar como parte de A.
- Se requiere modificar `PUBLIC` o configuración global sin C.
- Se intenta escribir la contraseña en SQL, Git, logs o DSN.

No corregir automáticamente ninguna condición inesperada.

---

## 10. Reversión

La reversión de A es **D**, no A/B. Resumen:

1. `ALTER ROLE turnobot_metrics_ro NOLOGIN`.
2. Identificar y, solo con autorización D, terminar sesiones del rol.
3. Revocar primero `SELECT` por columna; después privilegios de tabla.
4. Revocar `USAGE` y `CONNECT` explícitos.
5. `ALTER ROLE ... IN DATABASE turnobot RESET ALL`.
6. Retirar HBA (B), `.pgpass` y DSN.
7. Verificar cero sesiones, cero grants y cero dependencias; recién entonces `DROP ROLE`.
8. No usar `DROP OWNED BY` como atajo.

---

## 11. No ejecutado y no autorizado

- No se conectó a producción.
- No se ejecutó SQL.
- No se creó el rol.
- No se generó ni guardó contraseña.
- No se otorgaron ni revocaron permisos.
- No se modificó HBA ni se recargó PostgreSQL.
- No se configuró pool, DSN ni `.pgpass`.
- No se aplicaron 010/011/012.
- No se crearon vistas/funciones.
- No se modificó AWS ni archivos rastreados.
- No se hizo commit ni push.
- A/B no están autorizadas; C no se propone; D no aplica aún.

---

## 12. Dictamen

**LISTO PARA AUTORIZAR A Y B POR SEPARADO.**

Recomendación operativa: **A1 → B → A2**.

Condiciones:

- A1 se ejecuta con `NOLOGIN`; no permite conexiones.
- B se aplica y valida antes de A2.
- A2 solo con B verificado y `.pgpass` `0600`.
- D3 aceptada con control de exposición directa, o D/G retiradas y `business_id` omitido.
- D2 aceptada con controles; si se exige “sin TEMP”, C antes de crear el rol.
- La evidencia de A-11.13 se revalida antes de A1.
- 010/011/012 no se aplican.

Si el propietario no acepta D1–D5, no autoriza B o no acepta el control de `business_id`, el
dictamen cambia a **REQUIERE CORRECCIONES ANTES DE CUALQUIER AUTORIZACIÓN**. No se declara el rol
habilitado ni producción modificada.

**A-11 permanece ABIERTO.**
