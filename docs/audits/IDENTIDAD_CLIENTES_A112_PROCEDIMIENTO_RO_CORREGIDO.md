# Identidad de Clientes — A-11.12: Procedimiento corregido del rol de métricas

**Estado:** PROCEDIMIENTO CORREGIDO — **NO AUTORIZADO / NO EJECUTADO**

**Objetivo:** corregir los hallazgos de
`docs/audits/IDENTIDAD_CLIENTES_A111_REVISION_PROCEDIMIENTO_ROL_METRICAS.md` y dejar un
procedimiento único, técnicamente consistente, para crear y revocar `turnobot_metrics_ro`.

**Alcance:** exclusivamente auditoría y documentación. No se conectó a producción, no se ejecutó
SQL, no se creó ningún rol, no se modificaron permisos, `pg_hba.conf`, configuraciones PostgreSQL,
AWS, migraciones ni archivos rastreados. **A-11 permanece ABIERTO.**

**Fuentes:** A-11.9 (diseño), A-11.11 (revisión), `database/pg_migrator.py`,
`migrations_pg/001_initial_schema.sql`, `migrations_pg/010_customer_identity.sql`,
`migrations_pg/011_customer_identity_hardening.sql`, `migrations_pg/012_customer_identity_enabled.sql`,
`docs/audits/IDENTIDAD_CLIENTES_A118_METRICAS_RESTORE.md` y
`docs/audits/IDENTIDAD_CLIENTES_A11_METRICAS_PRODUCCION_RESULTADOS.md`.

---

## 1. Dictamen

**APROBABLE CON CONDICIONES.**

El procedimiento es aprobable como documento de ejecución futura, siempre que se cumplan estas
condiciones antes de autorizar cualquier SQL:

1. Verificación en vivo de base, esquema, columnas, ausencia del rol, ACL de `PUBLIC`, RLS,
   `password_encryption`, SSL, `listen_addresses`, método real de conexión y límite de conexiones.
2. Aprobación separada para crear el rol y conceder permisos.
3. Aprobación separada para cualquier cambio en `pg_hba.conf` y su recarga.
4. Aprobación separada para cualquier cambio global sobre `PUBLIC` (`CONNECT`, `TEMP`, `USAGE`,
   `SELECT` o `EXECUTE`). **No se propone hacerlo en esta fase.**
5. Decisión del propietario sobre `business_id` para las consultas D/G y sobre el riesgo residual de
   `TEMP`/`CONNECT` heredados de `PUBLIC`.
6. Aprobación separada para `DROP ROLE`, después de demostrar que no quedan permisos ni sesiones.

Si alguna verificación falla, el procedimiento se detiene; no se corrige automáticamente.

---

## 2. Matriz de hallazgos

| # | Hallazgo original | Corrección propuesta | Evidencia | Estado |
|---|---|---|---|---|
| 1 | `REVOKE ALL PRIVILEGES ON TABLE` no elimina los `SELECT` por columna. | Revocar primero las columnas con `REVOKE SELECT (columnas) ON TABLE ...`; después los privilegios de tabla. | Semántica de `GRANT/REVOKE` de PostgreSQL; A-11.11 §13 y A-11.9 §8 solo revocaban tabla. | Corregido en §3. |
| 2 | `REVOKE CONNECT` no impide conectar si `PUBLIC` conserva `CONNECT`. | Verificar ACL de base; el control efectivo es `pg_hba.conf`; no revocar `PUBLIC` sin autorización. | A-11.11 §3/§13; A-11.9 §4.3. | Corregido en §4 y §5. |
| 3 | `REVOKE USAGE ON SCHEMA` no elimina el `USAGE` heredado de `PUBLIC`. | Verificar `nspacl`; no confundir revocación al rol con revocación a `PUBLIC`. | ACL de `public`; A-11.11 §4. | Corregido en §4. |
| 4 | La regla `pg_hba.conf` solo cubría `host` IPv4/IPv6; faltaba socket Unix, TLS, orden y `password_encryption`. | Añadir evaluación `local`, `host`/`hostssl`, IPv4/IPv6, orden y preflight de autenticación. | A-11.11 §8; A-11.9 §4.3 usaba `hostssl`. | Corregido en §5. |
| 5 | No se verificaba RLS ni `FORCE ROW LEVEL SECURITY`. | Añadir consultas a `pg_class`, `pg_policies` y `pg_roles.rolbypassrls`. | `migrations_pg/*.sql` y `database/*.py` no contienen RLS ni políticas; verificación en vivo pendiente. | Corregido en §6; verificación en vivo pendiente. |
| 6 | No se verificaban ACL de tabla/columna ni privilegios de `PUBLIC`. | Añadir `relacl`, `attacl`, `datacl`, `nspacl`, `pg_default_acl` y `aclexplode`. | A-11.11 §1.7 era genérico. | Corregido en §4. |
| 7 | `CONNECTION LIMIT 5` no estaba coordinado con el pool. | Documentar pool máximo, saturación y comportamiento ante exceso; recomendar `max_size <= 2`. | A-11.11 §2; A-11.9 no fijaba pool. | Corregido en §7. |
| 8 | Verificación de privilegios incompleta. | Añadir `has_any_column_privilege`, `role_column_grants`, `role_table_grants`, `role_usage_grants`, membresías y PII. | A-11.11 §10. | Corregido en §8. |
| 9 | `has_table_privilege(..., 'SELECT') = FALSE` podía interpretarse como fallo. | Aclarar que es esperado con grants por columna; `COUNT(*)` funciona si hay `SELECT` sobre al menos una columna. | Comportamiento de PostgreSQL; consultas A–G de A-11.9. | Aclarado en §8. |
| 10 | `PUBLIC` puede conservar `TEMP` y `CONNECT` en la base. | Verificar `has_database_privilege` y ACL; si se exige “sin TEMP”, requiere cambio global separado o aceptación documentada. | Privilegios por defecto de PostgreSQL; verificación en vivo pendiente. | Condición abierta en §4 y §9. |
| 11 | Funciones `SECURITY DEFINER` y `pg_default_acl` no se revisaban. | Inspeccionar funciones `SECURITY DEFINER`, `EXECUTE` efectivo y default ACL; no revocar globalmente sin autorización. | Catálogo PostgreSQL; revisión en vivo pendiente. | Condición abierta en §4. |
| 12 | Se afirmaba que la consulta G devuelve `business_id`. | Corregido: ni D ni G devuelven `business_id`; ambas necesitan privilegio de columna para agrupar. Decidir si se concede `business_id` o se retiran D/G. | A-11.9 §6.D y §6.G devuelven solo agregados; A-11.14 §3.3 cierra la corrección. | Corregido; pendiente decisión D3. |

---

## 3. Fase 1 — Revocación completa

### 3.1 Secuencia correcta

La revocación se ejecuta solo con autorización específica. El orden evita dejar permisos por columna
y permite comprobar dependencias antes de `DROP ROLE`.

```sql
-- 1. Bloquear nuevas sesiones del rol.
ALTER ROLE turnobot_metrics_ro NOLOGIN;

-- 2. Identificar y, solo tras autorización, terminar sesiones activas.
SELECT pid, usename, datname, state, backend_start, query_start
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro';

SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro'
  AND pid <> pg_backend_pid();

-- 3. Revocar SELECT por columna (los grants de columna NO se eliminan con REVOKE ALL de tabla).
REVOKE SELECT (status, business_id, appointment_date, appointment_time, resource_id, created_at)
ON TABLE public.appointments FROM turnobot_metrics_ro;

REVOKE SELECT (version, name, checksum, applied_at)
ON TABLE public.schema_migrations FROM turnobot_metrics_ro;

-- 4. Revocar privilegios de tabla (defensa adicional; no sustituye al paso 3).
REVOKE ALL PRIVILEGES ON TABLE public.appointments FROM turnobot_metrics_ro;
REVOKE ALL PRIVILEGES ON TABLE public.schema_migrations FROM turnobot_metrics_ro;

-- 5. Revocar esquema y base.
REVOKE USAGE ON SCHEMA public FROM turnobot_metrics_ro;
REVOKE CONNECT ON DATABASE turnobot FROM turnobot_metrics_ro;

-- 6. Restablecer configuraciones por rol/base.
ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot RESET ALL;
```

Después de lo anterior:

- Eliminar la regla específica de `pg_hba.conf` si fue creada para este rol y recargar PostgreSQL
  con autorización separada.
- Eliminar la línea de `.pgpass` y la variable de entorno de métricas.
- Verificar que no queden permisos por columna, tabla, esquema, base, funciones ni dependencias.
- Confirmar que no haya sesiones activas.

### 3.2 Cuándo puede ejecutarse `DROP ROLE`

Solo cuando se cumplan **todas** estas condiciones:

1. `ALTER ROLE ... NOLOGIN` aplicado.
2. Cero sesiones activas del rol.
3. Cero privilegios por columna y de tabla; comprobado con `information_schema.role_column_grants`
   y `information_schema.role_table_grants`.
4. Sin `USAGE`/`CONNECT` concedidos por este procedimiento; se acepta que `PUBLIC` conserve los
   suyos y que `pg_hba.conf` sea el control efectivo.
5. Configuraciones `IN DATABASE` reseteadas.
6. Regla de `pg_hba.conf` retirada y configuración recargada, si correspondía.
7. `.pgpass` y variable de entorno eliminados.
8. `pg_shdepend` sin dependencias del rol y `DROP ROLE` sin errores de dependencia.
9. Autorización separada y explícita para eliminar el rol.

Consulta de dependencias:

```sql
SELECT *
FROM pg_shdepend
WHERE refobjid = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');
```

No usar `DROP OWNED BY` como atajo: podría eliminar objetos si el rol llegara a ser propietario de
algo. El rol no debe poseer objetos.

---

## 4. Fase 2 — Análisis de `PUBLIC` y ACL

### 4.1 Consultas de solo lectura

```sql
-- ACL de base y esquema.
SELECT datname, datacl FROM pg_database WHERE datname = 'turnobot';
SELECT nspname, nspacl FROM pg_namespace WHERE nspname = 'public';

-- ACL de tablas.
SELECT relname, relacl
FROM pg_class
WHERE oid IN ('public.appointments'::regclass, 'public.schema_migrations'::regclass);

-- ACL por columna.
SELECT attname, attacl
FROM pg_attribute
WHERE attrelid = 'public.appointments'::regclass
  AND attacl IS NOT NULL;

SELECT attname, attacl
FROM pg_attribute
WHERE attrelid = 'public.schema_migrations'::regclass
  AND attacl IS NOT NULL;

-- Privilegios por defecto que podrían afectar tablas futuras.
SELECT * FROM pg_default_acl;
```

Interpretación:

- `datacl IS NULL` significa ACL por defecto; no asumir que no hay `CONNECT` o `TEMP` para `PUBLIC`.
- `nspacl IS NULL` significa ACL por defecto; `PUBLIC` suele conservar `USAGE` en `public`.
- `relacl`/`attacl` con `grantee = 0` representan a `PUBLIC`. Si `PUBLIC` tiene `SELECT` de tabla o
  columna sobre `appointments`/`schema_migrations`, los grants por columna no aíslan nada.
- `pg_default_acl` puede conceder privilegios a `PUBLIC` en objetos futuros; revisar antes de
  aprobar.

### 4.2 Verificación de privilegios heredados

```sql
SELECT has_database_privilege('turnobot_metrics_ro', 'turnobot', 'CONNECT') AS connect_turnobot,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'TEMP')    AS temp_turnobot,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'CREATE')  AS create_turnobot;

SELECT has_schema_privilege('turnobot_metrics_ro', 'public', 'USAGE')  AS usage_public,
       has_schema_privilege('turnobot_metrics_ro', 'public', 'CREATE') AS create_public;
```

Si `temp_turnobot = TRUE`, el rol puede crear tablas temporales aunque no se le haya concedido
`TEMP` explícitamente. Si el requisito es “sin TEMP”, hay que revocar `TEMP` a `PUBLIC` (cambio
global que afecta a todos los roles) o aceptar y documentar el riesgo residual. **No hacerlo en
esta fase.**

Si `connect_turnobot = TRUE` por `PUBLIC`, el rol puede conectar a otras bases si `pg_hba.conf` lo
permite y esas bases conservan `CONNECT` para `PUBLIC`. La restricción efectiva es la regla
`pg_hba.conf` específica por base y usuario.

### 4.3 Funciones y privilegios adicionales

```sql
SELECT n.nspname, p.proname, p.prosecdef, p.proacl
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
  AND p.prosecdef;

SELECT has_function_privilege('turnobot_metrics_ro', p.oid, 'EXECUTE') AS puede_ejecutar,
       n.nspname, p.proname
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
ORDER BY n.nspname, p.proname;
```

Si existe una función `SECURITY DEFINER` que escriba datos o exponga PII y el rol puede ejecutarla,
el aislamiento no está garantizado. No revocar `EXECUTE` a `PUBLIC` sin autorización global; en ese
caso, detenerse y elevar el hallazgo.

### 4.4 Regla de decisión

- `PUBLIC` con `SELECT` sobre las tablas/columnas de métricas → **detenerse**.
- `PUBLIC` con `TEMP` y requisito estricto “sin TEMP” → **decisión del propietario / cambio global
  separado**.
- `PUBLIC` con `CONNECT` y necesidad de impedir otras bases → **regla `pg_hba` específica** o cambio
  global separado.
- Función `SECURITY DEFINER` peligrosa ejecutable → **detenerse** hasta evaluar.
- Sin privilegios adicionales → continuar.

No modificar privilegios de `PUBLIC` en esta fase.

---

## 5. Fase 3 — `pg_hba.conf` y autenticación

### 5.1 Inspección previa

```sql
SHOW hba_file;
SELECT * FROM pg_hba_file_rules;
SHOW password_encryption;
SHOW ssl;
SHOW listen_addresses;
SHOW port;
```

Revisar el orden real de las reglas. La primera regla que coincide gana; una regla general
`all/all` colocada antes deja inutilizable una regla específica posterior.

### 5.2 Cobertura necesaria

| Origen | Regla propuesta | Condición |
|---|---|---|
| Socket Unix | `local turnobot turnobot_metrics_ro scram-sha-256` | Solo si la aplicación usa socket Unix. `peer` no sirve si no existe un usuario OS homónimo. |
| TCP IPv4 local | `hostssl turnobot turnobot_metrics_ro 127.0.0.1/32 scram-sha-256` | Preferida si `ssl = on`. Si SSL no está activo, usar `host` y no afirmar cifrado. |
| TCP IPv6 local | `hostssl turnobot turnobot_metrics_ro ::1/128 scram-sha-256` | Solo si se usa IPv6 local. |
| Alternativa sin TLS | `host turnobot turnobot_metrics_ro 127.0.0.1/32 scram-sha-256` | Solo con decisión explícita; tráfico local sin cifrado. |

La regla debe colocarse antes de reglas generales que también coincidan. Si ya existe una regla
general segura que cubre al rol, no es obligatorio crear otra, pero entonces no se restringe por
base/usuario a nivel `pg_hba`; la restricción efectiva serán los privilegios y la base.

### 5.3 SCRAM-SHA-256

Antes de fijar la contraseña:

```sql
SHOW password_encryption;
```

Debe ser `scram-sha-256`. Si es `md5`, se puede usar una sesión administrativa con:

```sql
SET password_encryption = 'scram-sha-256';
\password turnobot_metrics_ro
```

Esto evita cambiar la configuración global. Si se requiere cambiar el valor global, es una
operación administrativa independiente. No incluir la contraseña en SQL, historial, informes ni
`.pgpass` compartido.

### 5.4 Restricción a localhost

- Confirmar `listen_addresses`; si es `*`, la restricción externa depende de firewall/security
  group y no solo de PostgreSQL.
- Usar `127.0.0.1/32` y `::1/128`, nunca `0.0.0.0/0`.
- Si la aplicación resuelve `localhost` a IPv6, incluir `::1/128`.
- Si usa socket Unix, incluir `local`; el `host` no cubre socket.
- No editar ni recargar en esta fase. La edición y `SELECT pg_reload_conf()` (o
  `systemctl reload postgresql`) requieren autorización separada.

---

## 6. Fase 4 — RLS y protección de datos

### 6.1 Evidencia del repositorio

La búsqueda en `migrations_pg/*.sql` y `database/*.py` no encontró `ROW LEVEL SECURITY`,
`CREATE POLICY`, `ENABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY` ni `BYPASSRLS`. Por lo
tanto, **en el esquema versionado** no hay RLS. Esto no sustituye la verificación en vivo: la
producción pudo recibir cambios manuales.

### 6.2 Verificación en vivo

```sql
SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN ('appointments', 'schema_migrations');

SELECT *
FROM pg_policies
WHERE schemaname = 'public'
  AND tablename IN ('appointments', 'schema_migrations');

SELECT rolname, rolbypassrls
FROM pg_roles
WHERE rolname = 'turnobot_metrics_ro';
```

Si `relrowsecurity = TRUE` o `relforcerowsecurity = TRUE`:

- El rol **no** debe tener `BYPASSRLS`.
- Sin política aplicable, las métricas pueden devolver cero filas.
- Con una política aplicable, el rol puede ver las filas permitidas; revisar si eso expone datos
  de otros comercios.
- No crear políticas ni modificar RLS en esta fase; requiere diseño y autorización.

### 6.3 Columnas y PII

Columnas concedidas: `status`, `business_id`, `appointment_date`, `appointment_time`,
`resource_id`, `created_at`.

Columnas **no** concedidas y que deben dar `FALSE` en la fase actual (sin 010):

- PII directa: `customer_name`, `phone`, `customer_email`.
- Secretos/identificadores sensibles: `management_token_hash`, `idempotency_key`,
  `external_customer_id` (BSUID de WhatsApp, 009).
- Otros datos no necesarios: `id`, `service`, `appointment_end`, `duration`.

Columnas añadidas por 010 que se verifican **solo después** de aplicarla:

- `customer_id` y `hold_expires_at`; hoy no existen y una consulta a `has_column_privilege` fallaría.

La comprobación debe ser por privilegio efectivo, no solo por los `GRANT` ejecutados:

```sql
SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_name', 'SELECT')       AS customer_name,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'phone', 'SELECT')                 AS phone,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_email', 'SELECT')        AS customer_email,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'management_token_hash', 'SELECT') AS management_token_hash,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'idempotency_key', 'SELECT')       AS idempotency_key,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'external_customer_id', 'SELECT')  AS external_customer_id;
```

Todas deben ser `FALSE`.

Después de aplicar 010, ejecutar la verificación de `customer_id` y `hold_expires_at`; ambas deben
dar `FALSE`.

**Corrección:** A-11.9 §6.D y §6.G no devuelven `business_id`; devuelven solo agregados. El requisito
real es el privilegio `SELECT (business_id)` para agrupar. La decisión de aceptar ese privilegio o
retirar D/G queda en A-11.14 §3.3. No cambiar código en esta fase.

---

## 7. Fase 5 — Conexiones

`CONNECTION LIMIT 5` es un límite por rol, no por base ni por proceso. Implica:

- Máximo 5 sesiones simultáneas de `turnobot_metrics_ro`.
- Las conexiones adicionales fallan al conectar; no se encolan automáticamente.
- Un pool con `max_size > 5` puede provocar errores intermitentes.
- Varios scripts o workers comparten el mismo límite.
- `idle_in_transaction_session_timeout = 60s` ayuda a liberar sesiones ociosas, pero no reemplaza
  el control del pool.

Recomendación: un solo proceso de métricas con pool `min_size = 1`, `max_size <= 2`, timeout de
adquisición y reintento con backoff. Si se necesitan más conexiones, justificarlo y ajustar
`CONNECTION LIMIT` con autorización; no instalar ni configurar un pool en esta fase.

Verificación operativa:

```sql
SELECT count(*) AS sesiones_metricas
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro';
```

No ejecutar pruebas de carga contra producción en esta fase.

---

## 8. Fase 6 — Pruebas de privilegios

### 8.1 Roles y atributos

```sql
SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb,
       rolcanlogin, rolreplication, rolbypassrls, rolconnlimit
FROM pg_roles
WHERE rolname = 'turnobot_metrics_ro';
```

Esperado: `rolsuper = FALSE`, `rolcreaterole = FALSE`, `rolcreatedb = FALSE`,
`rolreplication = FALSE`, `rolbypassrls = FALSE`, `rolcanlogin = TRUE`, `rolconnlimit = 5`.
`rolinherit` puede ser `FALSE` por `NOINHERIT`; no es una frontera si hay membresías.

### 8.2 Membresías

```sql
SELECT r.rolname AS rol_otorgado, m.admin_option,
       r.rolsuper, r.rolbypassrls, r.rolreplication
FROM pg_auth_members m
JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');
```

Esperado: cero filas. Si hay membresías, revisar si `SET ROLE` podría ampliar privilegios; no
asumir que `NOINHERIT` lo impide.

### 8.3 Privilegios de tabla, columna y esquema

```sql
SELECT has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'SELECT')       AS appointments_table_select,
       has_table_privilege('turnobot_metrics_ro', 'public.schema_migrations', 'SELECT') AS migrations_table_select,
       has_any_column_privilege('turnobot_metrics_ro', 'public.appointments', 'SELECT') AS appointments_any_column_select;

SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'status', 'SELECT')           AS status,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'business_id', 'SELECT')      AS business_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'appointment_date', 'SELECT') AS appointment_date,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'appointment_time', 'SELECT') AS appointment_time,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'resource_id', 'SELECT')      AS resource_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'created_at', 'SELECT')       AS created_at;

SELECT has_schema_privilege('turnobot_metrics_ro', 'public', 'CREATE') AS create_public,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'CREATE') AS create_turnobot,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'TEMP')   AS temp_turnobot;
```

Esperado:

- `appointments_table_select = FALSE` y `migrations_table_select = FALSE`.
- `appointments_any_column_select = TRUE`.
- Las seis columnas concedidas = `TRUE`.
- `create_public = FALSE`, `create_turnobot = FALSE`.
- `temp_turnobot = FALSE` solo si `PUBLIC` no lo aporta; si es `TRUE`, ver §4.2.

**Aclaración:** `has_table_privilege(..., 'SELECT') = FALSE` es compatible con `SELECT` por columna
y con `SELECT COUNT(*)`; PostgreSQL permite `COUNT(*)` si hay `SELECT` sobre al menos una columna.
No conceder `SELECT` de tabla para “arreglar” esa comprobación.

### 8.4 Grants efectivos

```sql
SELECT grantee, table_schema, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE grantee = 'turnobot_metrics_ro';

SELECT grantee, table_schema, table_name, column_name, privilege_type
FROM information_schema.role_column_grants
WHERE grantee = 'turnobot_metrics_ro';

SELECT grantee, object_schema, object_name, privilege_type
FROM information_schema.role_usage_grants
WHERE grantee = 'turnobot_metrics_ro';
```

Revisar que no aparezcan permisos de escritura, `CREATE`, `TEMP`, `TRIGGER`, `REFERENCES` ni
privilegios sobre tablas distintas de las autorizadas.

### 8.5 Pruebas funcionales y negativas

Funcionales (solo lectura, en producción solo con autorización):

```sql
BEGIN READ ONLY;

SELECT count(*) FROM public.appointments;
SELECT status, count(*) FROM public.appointments GROUP BY status;
SELECT version, name, checksum, applied_at
FROM public.schema_migrations
ORDER BY version DESC;

COMMIT;
```

Negativas (exclusivamente en entorno aislado con los mismos grants):

- `SELECT customer_name, phone, customer_email FROM public.appointments;` → debe fallar.
- `SELECT * FROM public.appointments;` → debe fallar.
- `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE` sobre `appointments` → deben fallar.
- `CREATE TABLE`, `CREATE TEMP TABLE` → deben fallar si no hay `CREATE`/`TEMP`.
- `SELECT` sobre tablas no autorizadas → debe fallar.

No ejecutar pruebas de escritura en producción.

---

## 9. Fase 7 — Procedimiento definitivo

### 9.1 Precondiciones (solo lectura)

Ejecutar como administrador autorizado, en la instancia correcta:

```sql
SELECT current_database(), current_user, version(),
       inet_server_addr(), inet_server_port();

SELECT to_regclass('public.appointments')       AS appointments,
       to_regclass('public.schema_migrations')  AS schema_migrations;

SELECT table_name, column_name, data_type
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name IN ('appointments', 'schema_migrations')
ORDER BY table_name, ordinal_position;

SELECT 1 FROM pg_roles WHERE rolname = 'turnobot_metrics_ro';
```

Detenerse si:

- La base no es `turnobot`, la versión no es PostgreSQL 18 o la instancia no es la esperada.
- Falta alguna tabla o columna.
- El rol ya existe y no se conoce su origen.
- `PUBLIC` tiene `SELECT` sobre las tablas/columnas de métricas.
- Hay RLS sin política evaluada.
- `password_encryption` no es SCRAM y no se autoriza el ajuste de sesión.
- `pg_hba.conf` no permite una regla específica segura antes de reglas generales.
- Hay funciones `SECURITY DEFINER` peligrosas ejecutables.
- El pool de métricas excede el límite de conexiones.

### 9.2 Creación del rol (autorización A)

```sql
CREATE ROLE turnobot_metrics_ro
    WITH
    LOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION
    NOBYPASSRLS
    NOINHERIT
    CONNECTION LIMIT 5;
```

Sin contraseña literal. Después:

```sql
SHOW password_encryption;              -- debe ser scram-sha-256
SET password_encryption = 'scram-sha-256';
\password turnobot_metrics_ro
```

La contraseña se genera aleatoriamente y se guarda solo en `.pgpass` del usuario operativo
(`0600`), fuera del repositorio. No se imprime ni se incluye en el DSN.

### 9.3 Grants mínimos (autorización A)

```sql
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
```

No conceder `CREATE`, `TEMP`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, `TRIGGER` ni
`SELECT` de tabla completa.

### 9.4 Configuración por rol y base (autorización A)

```sql
ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET default_transaction_read_only = on;

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET statement_timeout = '30s';

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET lock_timeout = '5s';

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET idle_in_transaction_session_timeout = '60s';

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot
    SET search_path = public;
```

Son valores por defecto; el rol puede cambiarlos en su sesión. La protección principal son los
privilegios mínimos.

### 9.5 Restricción de conexión (autorización B)

Inspeccionar `pg_hba_file_rules` y elegir, según el método real de conexión:

```text
local   turnobot turnobot_metrics_ro scram-sha-256
hostssl turnobot turnobot_metrics_ro 127.0.0.1/32 scram-sha-256
hostssl turnobot turnobot_metrics_ro ::1/128      scram-sha-256
```

Usar `host` en lugar de `hostssl` solo si no hay TLS y con decisión explícita. Colocar las reglas
antes de reglas generales. Editar y recargar requiere autorización independiente; no hacerlo en esta
fase.

### 9.6 Verificación (solo lectura)

Ejecutar §6.2, §8.1–§8.4 y comprobar:

- Atributos y límite correctos.
- Cero membresías.
- Seis columnas permitidas y PII en `FALSE`.
- `has_table_privilege` de tabla completa en `FALSE`.
- `has_any_column_privilege` en `TRUE`.
- Sin `CREATE` ni `TEMP` (salvo riesgo documentado de `PUBLIC`).
- Sin escritura ni privilegios adicionales.

### 9.7 Pruebas funcionales (autorización A)

Ejecutar §8.5 solo lectura con el rol. Las pruebas negativas de escritura, únicamente en entorno
aislado.

### 9.8 Revocación (autorización D; B si hay `pg_hba`)

Ejecutar §3 completa. No eliminar el rol hasta cumplir §3.2.

### 9.9 Separación de autorizaciones

| Acción | Autorización |
|---|---|
| Crear rol, fijar contraseña, grants y configuración por rol/base | A |
| Editar `pg_hba.conf` y recargar PostgreSQL | B |
| Cambiar privilegios de `PUBLIC` o configuración global | C (crítica; no propuesta aquí) |
| `DROP ROLE` | D (separada, tras verificación) |

---

## 10. Criterios de aborto

Detener la operación si:

- La instancia, base, versión o esquema no coinciden.
- El rol ya existe y no se conoce su origen.
- `PUBLIC` tiene `SELECT` sobre las tablas/columnas que se pretenden restringir.
- `appointments` tiene RLS sin política evaluada o el rol podría omitir políticas.
- `password_encryption` no es SCRAM y no se autoriza el ajuste de sesión.
- `pg_hba.conf` no permite una regla específica segura antes de reglas generales.
- La conexión exige abrir acceso externo.
- Hay funciones `SECURITY DEFINER` peligrosas ejecutables.
- El pool de métricas excede `CONNECTION LIMIT` o no puede limitarse.
- Aparecen membresías o privilegios no previstos.
- No puede garantizarse la revocación de los grants por columna.
- Se requiere modificar `PUBLIC` o configuración global sin autorización C.

No corregir automáticamente ninguna condición inesperada.

---

## 11. Evidencia requerida

Antes y después de la ejecución autorizada, conservar fuera de Git si contiene datos sensibles:

- SHA y rama del repositorio; estado de Git; hash del presente documento.
- Identidad del operador, fecha/hora y autorización A/B/C/D.
- Salida de precondiciones: base, versión, instancia, tablas/columnas, ausencia de rol.
- ACL de base/esquema/tabla/columna y `pg_default_acl`; resultado de RLS.
- `SHOW password_encryption`, `SHOW ssl`, `SHOW listen_addresses`, `SHOW port`.
- Reglas `pg_hba_file_rules` con número de línea y orden; confirmación de recarga.
- Atributos del rol, membresías, grants por tabla/columna y privilegios efectivos.
- Resultados de las consultas A–G (solo agregados; sin PII).
- Pruebas negativas en laboratorio aislado.
- Revocación: sesiones terminadas, grants por columna revocados, `pg_shdepend` vacío,
  configuraciones reseteadas, regla `pg_hba` retirada, `.pgpass` eliminado.
- Confirmación de que no se expusieron contraseñas ni secretos.

---

## 12. Cierre de esta fase

- Ningún SQL ejecutado.
- Ningún acceso a producción.
- Ningún rol creado.
- Ningún permiso modificado.
- Ningún cambio en AWS.
- Ningún cambio en archivos rastreados.
- Nuevo archivo no rastreado: `docs/audits/IDENTIDAD_CLIENTES_A112_PROCEDIMIENTO_RO_CORREGIDO.md`.

**Dictamen: APROBABLE CON CONDICIONES.** A-11 permanece ABIERTO.
