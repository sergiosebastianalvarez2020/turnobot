# Identidad de Clientes — A-11.16: Autorización A1 — Rol de Métricas de Solo Lectura (NOLOGIN)

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** ABIERTO
**Documento de origen:** `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md` (etapa A1)
**Procedimiento base:** `docs/audits/IDENTIDAD_CLIENTES_A112_PROCEDIMIENTO_RO_CORREGIDO.md` (§9.2)
**Preflight vigente:** `docs/audits/IDENTIDAD_CLIENTES_A113_PREFLIGHT_METRICAS.md`

**Naturaleza:** paquete de autorización independiente. No se conecta a producción, no ejecuta SQL, no crea el rol, no genera contraseña, no otorga permisos, no modifica `pg_hba.conf`, no aplica migraciones, no modifica infraestructura AWS y no hace commit ni push.

**Alcance exacto:** únicamente A1 (crear rol `NOLOGIN`, grants, settings y verificación de privilegios). No incluye A2 (contraseña y `LOGIN`), ni B (HBA y recarga), ni 010/011/012.

---

## 1. Objetivo

Crear `turnobot_metrics_ro` con el rol `NOLOGIN`, privilegios mínimos de solo lectura por columna y configuración de sesión por rol/base, para que quede listo para ser habilitado posteriormente mediante A2 solo cuando B esté verificada. A1 por sí solo no permite conexiones.

---

## 2. Alcance exacto

Incluye:

- Creación del rol `turnobot_metrics_ro` con `NOLOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS`, `NOINHERIT`, `CONNECTION LIMIT 5`.
- `GRANT CONNECT ON DATABASE turnobot`.
- `GRANT USAGE ON SCHEMA public`.
- `GRANT SELECT` por columna en `public.appointments` y `public.schema_migrations`.
- `ALTER ROLE ... IN DATABASE turnobot SET` para `default_transaction_read_only`, `statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout`, `temp_file_limit`, `search_path`.

No incluye:

- Contraseña ni `LOGIN` (corresponde a A2).
- Edición de `pg_hba.conf` ni recarga de PostgreSQL (corresponde a B).
- Cambios en `PUBLIC`, `CONNECT`, `TEMP`, configuración global (corresponde a C).
- Pool dedicado, DSN, `.pgpass`, `TURNOBOT_METRICS_PG_URL` (paso operativo separado).
- Migraciones 010/011/012.
- Vistas o funciones agregadas.
- Commit/push.

---

## 3. SQL o comandos exactos

```sql
-- A-11.16 / Autorización A1
-- No ejecutar sin autorización A y preflight aprobado.
-- No ejecutar A2 en esta etapa.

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

- `NOLOGIN` en A1 evita conexiones antes de que B esté verificada.
- No se asigna contraseña en A1.
- No se concede `TEMP`, `CREATE`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES` ni `TRIGGER`.
- No se concede `SELECT` de tabla completa.
- No se concede `SELECT` sobre PII, secretos ni `external_customer_id`.
- `temp_file_limit` es un límite de archivos temporales de ejecución, no de tablas temporales explícitas. Requiere superusuario para `ALTER ROLE`; el rol no recibe `SET` para cambiarlo.
- `search_path = public` no impide el `pg_temp` implícito; las consultas usan `public.*`.

### Variante si D3 se rechaza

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

No crear vistas ni funciones en esta fase.

---

## 4. Precondiciones

Ejecutar como administrador autorizado, en la instancia correcta, antes de A1:

1. Base `turnobot`, PostgreSQL 18.7 / `180007`, instancia `i-008fce10e17156007`.
2. Tablas `public.appointments` y `public.schema_migrations` presentes con las columnas esperadas.
3. Rol `turnobot_metrics_ro` ausente (`SELECT 1 FROM pg_roles WHERE rolname = 'turnobot_metrics_ro'` devuelve 0 filas).
4. Migraciones 1–9 aplicadas; 010/011/012 no aplicadas.
5. `PUBLIC` sin `SELECT` sobre tablas/columnas de métricas.
6. `password_encryption = scram-sha-256`; `ssl = on`; `listen_addresses = localhost`.
7. No hay RLS sin política evaluada; no hay funciones `SECURITY DEFINER` peligrosas ejecutables.
8. D1–D5 aceptadas o decisiones registradas del propietario.
9. Evidencia de A-11.13 revalidada.

Detenerse si falta cualquiera. No corregir automáticamente ninguna condición inesperada.

---

## 5. Identidad PostgreSQL que ejecutaría la operación

Usuario administrador `postgres` conectado vía socket local en la instancia de producción, con perfil AWS `turnobot-operator` y SSM. No se usan credenciales de la aplicación ni DSN de métricas.

---

## 6. Impacto esperado

- Existe el rol `turnobot_metrics_ro` con `NOLOGIN`.
- El rol tiene `CONNECT` en `turnobot` y `USAGE` en `public`.
- El rol tiene `SELECT` por columna sobre las columnas de métricas autorizadas.
- El rol no tiene `LOGIN`, por lo que no puede conectarse.
- No hay cambios en `PUBLIC`, HBA, pool, DSN ni migraciones.

---

## 7. Riesgos

- Si D3 no se acepta y se omite `business_id`, D y G salen del alcance del rol.
- `default_transaction_read_only` es reversible por la sesión del rol; la protección principal son los grants por columna.
- `PUBLIC TEMP` permite objetos temporales; riesgo aceptado con controles operativos (D2).
- `PUBLIC CONNECT` permite conexión a otras bases si B no se aplica o el orden HBA es incorrecto; riesgo mitigado por B.

---

## 8. Verificaciones posteriores (solo lectura)

### 8.1 Atributos y membresías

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

- `rolsuper = FALSE`, `rolcreaterole = FALSE`, `rolcreatedb = FALSE`, `rolreplication = FALSE`, `rolbypassrls = FALSE`, `rolinherit = FALSE`, `rolconnlimit = 5`.
- `rolcanlogin = FALSE` después de A1.
- Cero membresías.

### 8.2 Settings por rol/base

```sql
SELECT d.datname, s.setconfig
FROM pg_db_role_setting s
JOIN pg_database d ON d.oid = s.setdatabase
WHERE s.setrole = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');
```

Esperado: `default_transaction_read_only=on`, `statement_timeout=30s`, `lock_timeout=5s`, `idle_in_transaction_session_timeout=60s`, `temp_file_limit=128MB`, `search_path=public`.

### 8.3 Privilegios de tabla, columna y esquema

```sql
SELECT has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'SELECT') AS appointments_table_select,
       has_table_privilege('turnobot_metrics_ro', 'public.schema_migrations', 'SELECT') AS migrations_table_select,
       has_any_column_privilege('turnobot_metrics_ro', 'public.appointments', 'SELECT') AS appointments_any_column_select,
       has_any_column_privilege('turnobot_metrics_ro', 'public.schema_migrations', 'SELECT') AS migrations_any_column_select;

SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'status', 'SELECT') AS status,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'business_id', 'SELECT') AS business_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'appointment_date', 'SELECT') AS appointment_date,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'appointment_time', 'SELECT') AS appointment_time,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'resource_id', 'SELECT') AS resource_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'created_at', 'SELECT') AS created_at;
```

Esperado:

- `appointments_table_select = FALSE`; `migrations_table_select = FALSE`.
- `appointments_any_column_select = TRUE`; `migrations_any_column_select = TRUE`.
- Seis columnas en `TRUE` si D3 se acepta; cinco si se rechaza.
- `business_id = FALSE` si D3 se rechaza.

### 8.4 PII y columnas no concedidas

```sql
SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_name', 'SELECT') AS customer_name,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'phone', 'SELECT') AS phone,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_email', 'SELECT') AS customer_email,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'management_token_hash', 'SELECT') AS management_token_hash,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'idempotency_key', 'SELECT') AS idempotency_key,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'external_customer_id', 'SELECT') AS external_customer_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'id', 'SELECT') AS id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'service', 'SELECT') AS service,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'appointment_end', 'SELECT') AS appointment_end,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'duration', 'SELECT') AS duration;
```

Todas deben ser `FALSE`.

Después de 010, solo si las columnas existen:

```sql
SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_id', 'SELECT') AS customer_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'hold_expires_at', 'SELECT') AS hold_expires_at;
```

Ambas deben ser `FALSE`.

### 8.5 Base, esquema y grants efectivos

```sql
SELECT has_database_privilege('turnobot_metrics_ro', 'turnobot', 'CONNECT') AS connect_turnobot,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'TEMP') AS temp_turnobot,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'CREATE') AS create_turnobot;

SELECT has_schema_privilege('turnobot_metrics_ro', 'public', 'USAGE') AS usage_public,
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

- `connect_turnobot = TRUE`; `temp_turnobot = TRUE` por `PUBLIC` (riesgo D2 aceptado); `create_turnobot = FALSE`.
- `usage_public = TRUE`; `create_public = FALSE`.
- `role_table_grants` sin privilegios de tabla.
- `role_column_grants` solo las columnas autorizadas.
- `role_usage_grants` solo `USAGE` en `public`.

### 8.6 Funciones y default ACL

```sql
SELECT n.nspname, p.proname, p.prosecdef, p.proacl
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
  AND p.prosecdef;

SELECT * FROM pg_default_acl;
```

No debe haber funciones `SECURITY DEFINER` peligrosas ejecutables por el rol ni `pg_default_acl` inesperado que amplíe acceso.

### 8.7 Conexiones activas

```sql
SELECT count(*) AS sesiones_metricas
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro';
```

Después de A1 debe ser 0.

---

## 9. Pruebas negativas

En producción, solo comprobaciones de privilegios (no leen filas ni escriben). Las pruebas de escritura y lectura de PII se ejecutan únicamente en entorno aislado con los mismos grants:

- `SELECT customer_name, phone, customer_email FROM public.appointments;` → debe fallar.
- `SELECT external_customer_id FROM public.appointments;` → debe fallar.
- `SELECT * FROM public.appointments;` → debe fallar.
- `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE` sobre `appointments` → deben fallar.
- `CREATE TABLE ...` → debe fallar.
- `SELECT` sobre tablas no autorizadas → debe fallar.
- `SELECT business_id FROM public.appointments LIMIT 1;` → funciona si D3 se acepta; es la prueba de exposición directa. No ejecutar extracciones en producción.

No usar `CREATE TEMP TABLE` como criterio único de seguridad.

---

## 10. Criterios de aborto

Detener A1 si:

- La instancia, base, versión o esquema no coinciden.
- El rol ya existe y no se conoce su origen.
- Falta alguna tabla o columna esperada.
- 010/011/012 están aplicadas y el procedimiento no fue reauditado.
- `PUBLIC` tiene `SELECT` sobre las tablas/columnas de métricas.
- Hay RLS sin política evaluada o el rol podría omitir políticas.
- Hay una función `SECURITY DEFINER` peligrosa ejecutable.
- `password_encryption` no es SCRAM y no se autoriza el ajuste de sesión.
- `ssl` no está activo y no hay una decisión explícita de aceptar no-TLS.
- No hay decisión sobre D3, o se intenta conceder `business_id` sin el control obligatorio.
- Se intenta aplicar 010/011/012 o desplegar como parte de A1.
- Se requiere modificar `PUBLIC` o configuración global sin C.
- Aparecen membresías, ownership o privilegios no previstos.

No corregir automáticamente ninguna condición inesperada.

---

## 11. Procedimiento de reversión

La reversión de A es D, no A/B:

1. `ALTER ROLE turnobot_metrics_ro NOLOGIN`.
2. Identificar y, solo con autorización D, terminar sesiones del rol.
3. Revocar primero `SELECT` por columna; después privilegios de tabla.
4. Revocar `USAGE` y `CONNECT` explícitos.
5. `ALTER ROLE ... IN DATABASE turnobot RESET ALL`.
6. Verificar cero sesiones, cero grants y cero dependencias; recién entonces `DROP ROLE` (solo con autorización D).
7. No usar `DROP OWNED BY` como atajo.

---

## 12. Evidencia que debe conservarse

- SHA y rama del repositorio; estado de Git; hash del presente documento.
- Identidad del operador, fecha/hora y autorización A.
- Salida de precondiciones: base, versión, instancia, tablas/columnas, ausencia de rol.
- ACL de base/esquema/tabla/columna y `pg_default_acl`; resultado de RLS.
- `SHOW password_encryption`, `SHOW ssl`, `SHOW listen_addresses`, `SHOW port`.
- Atributos del rol, membresías, grants por tabla/columna y privilegios efectivos.
- Confirmación de que no se expusieron contraseñas ni secretos.

---

## 13. No ejecutado y no autorizado

- No se conectó a producción.
- No se ejecutó SQL.
- No se creó el rol.
- No se otorgaron ni revocaron permisos.
- No se modificó HBA ni se recargó PostgreSQL.
- No se configuró pool, DSN ni `.pgpass`.
- No se aplicaron 010/011/012.
- No se crearon vistas/funciones.
- No se modificó AWS ni archivos rastreados.
- No se hizo commit ni push.

---

## 14. Dictamen

**LISTO PARA AUTORIZAR A1.**

Condiciones:

- A1 se ejecuta con `NOLOGIN`; no permite conexiones.
- D3 aceptada con control de exposición directa, o D/G retiradas y `business_id` omitido.
- D2 aceptada con controles; si se exige “sin TEMP”, C antes de crear el rol.
- La evidencia de A-11.13 se revalida antes de A1.
- 010/011/012 no se aplican.

Si el propietario no acepta D1–D5 o no autoriza A1, el dictamen cambia a **REQUIERE CORRECCIONES ANTES DE CUALQUIER AUTORIZACIÓN**. No se declara el rol habilitado ni producción modificada.

**A-11 permanece ABIERTO.**

**Estado de Git:** archivo nuevo no rastreado `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md`.
