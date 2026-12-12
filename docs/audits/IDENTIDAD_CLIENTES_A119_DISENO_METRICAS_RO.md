# Identidad de Clientes — A-11.9: Diseño del Rol de Métricas de Solo Lectura

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** diseño y documentación. **No** se creó el rol, **no** se otorgaron permisos,
**no** se modificó `pg_hba.conf`, **no** se tocó producción. **A-11 permanece ABIERTO.**

---

## 1. Objetivo y alcance

Diseñar el rol PostgreSQL `turnobot_metrics_ro` con privilegios mínimos para obtener métricas
agregadas de producción sin acceso a datos personales, y preparar las consultas SQL de solo lectura
que se usarán cuando el propietario autorice la habilitación.

**Fuera de alcance:** crear el rol, conceder/revocar permisos, editar `pg_hba.conf`, crear
contraseñas, escribir `TURNOBOT_METRICS_PG_URL`, conectarse a producción o ejecutar SQL.

---

## 2. Esquema real verificado en el repositorio

| Elemento | Valor | Evidencia |
|---|---|---|
| Base de datos | **`turnobot`** | Cabecera del dump `pg_dump` (`dbname: turnobot`); confirmar en vivo con `SELECT current_database()` |
| Esquema de tablas | **`public`** | `migrations_pg/001_initial_schema.sql`, `010_customer_identity.sql`, `database/pg_migrator.py` |
| Tabla de turnos | **`public.appointments`** | Migraciones 001 y 010 |
| Tabla de migraciones | **`public.schema_migrations`** | `database/pg_migrator.py` (`METADATA_TABLE = "schema_migrations"`) |
| Motor de producción | **PostgreSQL 18** | Dump: `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` |

**Columnas de `public.appointments` usadas por las métricas (no PII):**

| Columna | Tipo | Uso |
|---|---|---|
| `status` | TEXT NOT NULL | total, distribución y predicado de duplicados |
| `business_id` | BIGINT NOT NULL | agrupación de duplicados / distribución por comercio |
| `appointment_date` | DATE NOT NULL | clave de duplicados |
| `appointment_time` | TIME NOT NULL | clave de duplicados |
| `resource_id` | BIGINT NULL | clave de duplicados (`COALESCE(resource_id, -1)`) |
| `created_at` | TIMESTAMPTZ NOT NULL | distribución temporal |

**No se requieren** `customer_name`, `phone`, `customer_email`, `management_token_hash`,
`customer_id` ni `id`.

**Estructura de `public.schema_migrations` (verificada en `database/pg_migrator.py`):**

```
version     BIGINT PRIMARY KEY
name        TEXT NOT NULL
checksum    TEXT NOT NULL
applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
```

Para consultar la versión y el estado de 010 se requieren `version`, `name`, `checksum` y
`applied_at` (metadatos, sin PII).

---

## 3. Principios del rol

- Sin `SUPERUSER`, `CREATEDB`, `CREATEROLE`, `REPLICATION` ni `BYPASSRLS`.
- Sin capacidad de escritura ni de DDL (`INSERT/UPDATE/DELETE/TRUNCATE/CREATE/ALTER/DROP`).
- Acceso limitado a la base `turnobot` (ver 4.3).
- `SELECT` **solo por columna** sobre `appointments` y `schema_migrations`.
- Sin `SELECT` a nivel de tabla (anularía la restricción por columna).
- Sin `pg_read_all_data`, `pg_read_all_stats` ni `pg_monitor` (privilegios amplios; ver 7).
- Límite de conexiones bajo.
- `default_transaction_read_only = on` como defensa adicional.

---

## 4. Propuesta SQL de permisos mínimos

> **NO EJECUTAR en A-11.9.** Requiere autorización del propietario y ejecución por un
> administrador autorizado.

### 4.1 Creación del rol

```sql
-- La contraseña se provee por canal seguro (ver 4.4); nunca en el repositorio.
CREATE ROLE turnobot_metrics_ro
    LOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION
    NOBYPASSRLS
    NOINHERIT
    CONNECTION LIMIT 5
    PASSWORD '<GESTIONADA_FUERA_DEL_REPO>';
```

Justificación de atributos:

| Atributo | Valor | Motivo |
|---|---|---|
| `LOGIN` | Sí | Necesario para conectarse |
| `SUPERUSER` | No | Nunca |
| `CREATEDB` / `CREATEROLE` | No | No crea bases ni roles |
| `REPLICATION` | No | No replica |
| `BYPASSRLS` | No | No evade RLS |
| `INHERIT` | No | Evita heredar privilegios de roles concedidos accidentalmente |
| `CONNECTION LIMIT` | 5 | Acota consumo de conexiones; ajustable |

### 4.2 Privilegios mínimos

```sql
GRANT CONNECT ON DATABASE turnobot TO turnobot_metrics_ro;
GRANT USAGE ON SCHEMA public TO turnobot_metrics_ro;

-- Solo columnas no personales:
GRANT SELECT (status, business_id, appointment_date, appointment_time, resource_id, created_at)
    ON public.appointments TO turnobot_metrics_ro;

-- Metadatos de migraciones:
GRANT SELECT (version, name, checksum, applied_at)
    ON public.schema_migrations TO turnobot_metrics_ro;
```

**No** se concede `SELECT` sobre otras tablas, ni `USAGE`/`SELECT` sobre secuencias, ni
`EXECUTE` sobre funciones de escritura.

### 4.3 Restricción a la base `turnobot`

PostgreSQL concede `CONNECT` a `PUBLIC` por defecto, por lo que `GRANT CONNECT` por sí solo no impide
conectarse a otras bases. Para acotar el rol a `turnobot` se propone una entrada **específica** en
`pg_hba.conf`, ubicada **antes** de reglas amplias (primera coincidencia gana):

```
# PROPUESTA — requiere autorización y recarga de PostgreSQL
hostssl  turnobot  turnobot_metrics_ro  127.0.0.1/32  scram-sha-256
```

Notas:

- `hostssl` exige TLS habilitado. Si no lo estuviera, usar `host` con `scram-sha-256` **solo** por
  loopback y documentar la limitación de transporte.
- **No** se propone `REVOKE CONNECT ... FROM PUBLIC` (afectaría a todos los roles; cambio crítico).
- Requiere revisar el orden de `pg_hba.conf` para que ninguna regla previa `all/all` permita al rol
  conectarse a otras bases.

### 4.4 Configuración del rol (defensa en profundidad)

```sql
ALTER ROLE turnobot_metrics_ro SET default_transaction_read_only = on;
ALTER ROLE turnobot_metrics_ro SET statement_timeout = '30s';
ALTER ROLE turnobot_metrics_ro SET lock_timeout = '5s';
ALTER ROLE turnobot_metrics_ro SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE turnobot_metrics_ro SET search_path = public;
```

### 4.5 Gestión de contraseña / autenticación sin exponer secretos

1. Generar una contraseña aleatoria fuerte (p. ej. 32 bytes en base64) con una herramienta local
   autorizada. **No** imprimirla en logs ni en el historial de shell.
2. Preferir **SCRAM-SHA-256** y TLS (`sslmode=verify-full` cuando el certificado lo permita).
3. Evitar la contraseña dentro del DSN. Usar `~/.pgpass` del usuario operador (permisos `0600`) o
   `PGPASSFILE`, con la línea:
   `host:puerto:turnobot:turnobot_metrics_ro:<contraseña>`.
4. Si se requiere `TURNOBOT_METRICS_PG_URL`, construirlo **sin contraseña**
   (`postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require`) y dejar que libpq lea
   `.pgpass`. Si se optara por incluirla, guardarla solo en un archivo de entorno protegido
   (p. ej. `/etc/turnobot-metrics.env`, `0600`, fuera del repositorio) y nunca en Git, tickets,
   SSM parameters sin autorización, ni en la salida de comandos.
5. Rotación: `ALTER ROLE ... PASSWORD ...` + actualización de `.pgpass`; revocar la anterior.
6. **No** crear el secreto en AWS ni en SSM en esta fase.

---

## 5. Justificación del mínimo privilegio

| Métrica | Objeto/columna | Privilegio |
|---|---|---|
| Versión, base, tamaño, conexiones, parámetros | `pg_settings`, `pg_stat_activity`, `pg_database_size()` | Catálogo/funciones; sin privilegios sobre tablas |
| Total y distribución de turnos | `appointments.status` | `SELECT (status)` |
| Tamaño de `appointments` | `pg_relation_size`, `pg_indexes_size` | Funciones de catálogo |
| Distribución temporal | `appointments.created_at` | `SELECT (created_at)` |
| Duplicados | `status, business_id, appointment_date, appointment_time, resource_id` | `SELECT` por columna |
| Índices | `pg_index`, `pg_class`, `pg_get_indexdef()` | Catálogo |
| Versión / estado 010 | `schema_migrations.version/name/checksum/applied_at` | `SELECT` por columna |
| Conexiones activas | `pg_stat_activity` | Lectura; sin `pg_read_all_stats` |

Privilegios **prohibidos**: `SELECT` a nivel de tabla sobre `appointments`; cualquier `INSERT`,
`UPDATE`, `DELETE`, `TRUNCATE`, `CREATE`, `ALTER`, `DROP`, `REFERENCES`, `TRIGGER`; `GRANT ALL`;
pertenencia a roles con acceso amplio; `pg_read_all_data`/`pg_read_all_stats`/`pg_monitor`.

---

## 6. Consultas de métricas preparadas (solo SELECT)

> **NO EJECUTAR contra producción en esta fase.** Prefijo obligatorio en cada bloque; detener si se
> supera `statement_timeout` (30 s) o `lock_timeout` (5 s).

```sql
\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
-- ... consulta ...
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

SELECT count(*)                                        AS connections_total,
       count(*) FILTER (WHERE state = 'active')        AS active,
       count(*) FILTER (WHERE state = 'idle in transaction') AS idle_in_transaction,
       count(*) FILTER (WHERE state = 'idle')          AS idle
FROM pg_stat_activity
WHERE datname = current_database();

COMMIT;
```

> Sin `pg_read_all_stats`, el rol ve los recuentos de sesiones pero el texto de consultas de otros
> usuarios aparecerá como `<insufficient privilege>`; los conteos siguen siendo válidos.

### B. Turnos: total, tamaño y distribución por estado

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

SELECT count(status) AS total_turnos FROM public.appointments;

SELECT pg_size_pretty(pg_total_relation_size('public.appointments')) AS total,
       pg_size_pretty(pg_relation_size('public.appointments'))      AS heap,
       pg_size_pretty(pg_indexes_size('public.appointments'))       AS indices;

SELECT status, count(*) AS n,
       round(100.0 * count(*) / sum(count(*)) OVER (), 2) AS pct
FROM public.appointments
GROUP BY status
ORDER BY n DESC;

COMMIT;
```

### C. Distribución temporal (usa `created_at`, no `appointment_date`)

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

### D. Duplicados (clave exacta de 010; solo agregados)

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
SELECT count(*)                    AS grupos_duplicados,
       COALESCE(sum(n - 1), 0)     AS filas_extra,
       COALESCE(sum(n), 0)         AS filas_involucradas
FROM dup;

COMMIT;
```

No devuelve `business_id`, fechas, horas, recursos ni datos personales.

### E. Índices de `appointments`

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

SELECT c.relname                AS index_name,
       i.indisunique            AS es_unico,
       i.indisvalid             AS es_valido,
       i.indisready             AS esta_listo,
       pg_get_indexdef(c.oid)   AS definicion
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

### G. Distribución por comercio (opcional, agregada sin identificadores)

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

---

## 7. Verificación de privilegios efectivos (post-creación, autorizada)

```sql
-- Atributos del rol
SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication,
       rolbypassrls, rolcanlogin, rolconnlimit
FROM pg_roles WHERE rolname = 'turnobot_metrics_ro';

-- Membresías (debe estar vacío)
SELECT r.rolname AS rol_otorgado, m.admin_option
FROM pg_auth_members m
JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');

-- Privilegios por columna efectivos
SELECT has_table_privilege('turnobot_metrics_ro','public.appointments','SELECT') AS select_tabla_completa,
       has_column_privilege('turnobot_metrics_ro','public.appointments','status','SELECT')        AS status,
       has_column_privilege('turnobot_metrics_ro','public.appointments','business_id','SELECT')   AS business_id,
       has_column_privilege('turnobot_metrics_ro','public.appointments','appointment_date','SELECT') AS appointment_date,
       has_column_privilege('turnobot_metrics_ro','public.appointments','appointment_time','SELECT') AS appointment_time,
       has_column_privilege('turnobot_metrics_ro','public.appointments','resource_id','SELECT')   AS resource_id,
       has_column_privilege('turnobot_metrics_ro','public.appointments','created_at','SELECT')    AS created_at,
       has_column_privilege('turnobot_metrics_ro','public.appointments','customer_name','SELECT') AS pii_customer_name,
       has_column_privilege('turnobot_metrics_ro','public.appointments','phone','SELECT')         AS pii_phone,
       has_column_privilege('turnobot_metrics_ro','public.appointments','customer_email','SELECT') AS pii_email;

-- Detalle de grants por columna
SELECT grantee, column_name, privilege_type
FROM information_schema.role_column_grants
WHERE table_schema = 'public' AND table_name = 'appointments'
  AND grantee = 'turnobot_metrics_ro'
ORDER BY column_name;
```

**Criterios de aceptación:** `select_tabla_completa = false`, columnas necesarias `true`, columnas
PII `false`, sin membresías, atributos peligrosos `false`.

---

## 8. Procedimiento futuro de habilitación (solo cuando se autorice)

> Todos estos pasos requieren autorización explícita. **Ninguno se ejecutó en A-11.9.**

1. **Verificación de identidad y base:** el administrador confirma `current_database()` =
   `turnobot`, versión 18, y que está en el servidor correcto (`i-008fce10e17156007`).
2. **Creación del rol:** ejecutar 4.1 con contraseña provista por canal seguro.
3. **Privilegios mínimos:** ejecutar 4.2 y 4.4.
4. **Autenticación:** agregar la entrada `pg_hba.conf` de 4.3 (si se autoriza) y recargar
   PostgreSQL; o restringir por otra vía aprobada.
5. **Prueba de conexión:** con el rol, `SELECT current_user, current_database();` → debe funcionar
   solo contra `turnobot`.
6. **Prueba de SELECT:** ejecutar las consultas A–G (o un subconjunto) y verificar resultados.
7. **Prueba negativa de escritura:** en un **entorno de prueba** con los mismos grants, intentar
   `INSERT/UPDATE/DELETE/CREATE TEMP/DDL`; deben fallar por permisos o por
   `default_transaction_read_only`.
8. **Verificación de no privilegios extra:** ejecutar la sección 7; todo según criterios.
9. **Configuración segura del DSN:** `.pgpass`/`PGPASSFILE` y, si aplica, archivo de entorno
   protegido; `TURNOBOT_METRICS_PG_URL` sin contraseña embebida.
10. **Revocación:** documentar y poder ejecutar
    `ALTER ROLE turnobot_metrics_ro NOLOGIN;`
    `REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM turnobot_metrics_ro;`
    (y los grants por columna), terminar sesiones activas del rol y, si corresponde,
    `DROP ROLE turnobot_metrics_ro;`. Requiere autorización.

---

## 9. Limitaciones y observaciones

- Sin `pg_read_all_stats`, la visibilidad de `pg_stat_activity` es parcial (conteos sí, texto de
  otras sesiones no). No se propone concederlo para no ampliar privilegios.
- `pg_stat_user_tables` puede mostrar solo tablas sobre las que el rol tiene privilegios; los
  tamaños e índices se obtienen de `pg_class`/`pg_index`, que no requieren grants de tabla.
- `hostssl` requiere TLS configurado; su estado en producción **no se verificó** en esta fase.
- El nombre de base `turnobot` proviene del dump; debe confirmarse en vivo antes de usar `GRANT`.
- La contraseña y el DSN no deben registrarse en este repositorio ni en la documentación.

---

## 10. Estado

**Diseño completo. Nada ejecutado.** El rol `turnobot_metrics_ro` **no existe** aún. La habilitación
requiere autorización del propietario (ver matriz de autorizaciones).
