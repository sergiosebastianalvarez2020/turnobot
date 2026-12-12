# Identidad de Clientes — A-11.13: Preflight de Métricas en Producción

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** verificación de solo lectura en producción. **No** se creó el rol, **no** se
otorgaron permisos, **no** se modificó `pg_hba.conf`, configuración PostgreSQL, migraciones ni
infraestructura AWS. Solo se usaron comandos SSM de inspección. **A-11 permanece ABIERTO.**

---

## 1. Dictamen

**PRECONDICIONES FAVORABLES — APROBABLE CON CONDICIONES.**

No se detectaron bloqueos absolutos para crear `turnobot_metrics_ro` con el diseño de A-11.9 y el
procedimiento corregido de A-11.12. Las condiciones que quedan abiertas son de decisión y de
configuración, no fallas del esquema:

1. `PUBLIC` conserva `CONNECT` y `TEMP` en `turnobot`; el rol heredará ambos. Decidir si se acepta
   el riesgo residual o se autoriza un cambio global (C).
2. `pg_hba.conf` solo tiene reglas generales `all/all` para loopback; para restringir el rol a
   `turnobot` hace falta una regla específica colocada antes de esas reglas (B).
3. El pool por defecto del repositorio es `max_size = 10`, superior a `CONNECTION LIMIT 5`; el
   proceso de métricas debe usar un pool dedicado con `max_size <= 2`.
4. Decidir si `business_id` se concede como identificador interno para las consultas D/G.
5. La verificación de PII de A-11.12 incluye `customer_id`, columna que **no existe** mientras 010
   no se aplique. Antes de usarla hay que adaptar la comprobación y añadir `external_customer_id`.

El rol **no existe**; por lo tanto, los privilegios efectivos del rol recién podrán verificarse
después de la autorización A. **Este documento no autoriza la creación ni la ejecución de SQL de
cambio.**

---

## 2. Alcance, método y evidencia

La verificación se realizó en la instancia de producción de TurnoBot mediante AWS SSM, con el perfil
`turnobot-operator`, y `psql` ejecutado como el usuario `postgres`. No se usaron credenciales de la
aplicación ni un DSN de métricas. No se leyó ningún archivo `.env` ni se imprimieron secretos.

| Elemento | Evidencia |
|---|---|
| Identidad AWS | `aws sts get-caller-identity`; cuenta `528120377808`; usuario `turnobot-agent-operator` |
| Instancia | `i-008fce10e17156007`; SSM `Online`; Ubuntu; agente `3.3.4793.0` |
| Comando SSM 1 | `2e5dc40b-610c-4fcb-a58f-b3ca8407ff02`; estado `Success` |
| Comando SSM 2 | `8a031f33-895a-4228-8bb5-9dd75a31aa6f`; estado `Success` |
| Comando SSM 3 | `6998b54d-7288-436d-8564-3f8cf05bb566`; estado `Success`; índices y ACL de tablas |
| Consultas | `SELECT` y `SHOW` únicamente; sin DML, DDL, `GRANT`, `REVOKE`, `CREATE` ni `ALTER` |
| Transacción | No se envolvió en `BEGIN READ ONLY`; se ejecutaron únicamente sentencias de lectura |
| Secretos | No se leyeron ni mostraron contraseñas, `.pgpass`, `.env` ni credenciales |

La salida de la primera inspección quedó truncada en la transcripción inicial; se recuperó completa
con `get-command-invocation`. La segunda inspección se ejecutó para completar migraciones, catálogo,
funciones, triggers, índice y límites de conexión.

---

## 3. Identidad y entorno PostgreSQL

| Dato | Valor observado |
|---|---|
| Base actual | `turnobot` |
| Usuario de inspección | `postgres` |
| Versión | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` |
| `server_version_num` | `180007` |
| `inet_server_addr()` | vacío: la inspección usó socket Unix |
| `inet_server_port()` | vacío: la inspección usó socket Unix |
| `listen_addresses` | `localhost` |
| Puerto | `5432` |
| SSL | `on` |
| `password_encryption` | `scram-sha-256` |
| Socket Unix | `/var/run/postgresql` |
| Archivo HBA | `/etc/postgresql/18/main/pg_hba.conf` |

La conexión administrativa se realizó por socket local; eso no implica que el futuro rol de
métricas deba usar socket. La aplicación usa TCP local a `localhost` según la configuración
observada y los documentos previos.

---

## 4. Esquema real y migraciones

### 4.1 Tablas y propietarios

| Esquema | Tabla | Tipo | Propietario |
|---|---|---|---|
| `public` | `appointments` | tabla ordinaria | `postgres` |
| `public` | `schema_migrations` | tabla ordinaria | `postgres` |

Esquemas presentes: `information_schema`, `pg_catalog`, `pg_toast`, `public`. No hay tablas de
identidad de clientes (`customers`, `customer_channels`, etc.) porque 010 no está aplicada.

### 4.2 Columnas de `public.appointments`

| # | Columna | Tipo | Nulabilidad / default |
|---|---|---|---|
| 1 | `id` | `bigint` | NOT NULL |
| 2 | `customer_name` | `text` | NOT NULL |
| 3 | `phone` | `text` | NULL |
| 4 | `customer_email` | `text` | NULL |
| 5 | `service` | `text` | NOT NULL |
| 6 | `appointment_date` | `date` | NOT NULL |
| 7 | `appointment_time` | `time without time zone` | NOT NULL |
| 8 | `appointment_end` | `time without time zone` | NOT NULL |
| 9 | `duration` | `integer` | NOT NULL |
| 10 | `status` | `text` | NOT NULL, default `'confirmed'::text` |
| 11 | `created_at` | `timestamp with time zone` | NOT NULL, default `CURRENT_TIMESTAMP` |
| 12 | `business_id` | `bigint` | NOT NULL |
| 13 | `management_token_hash` | `text` | NULL |
| 14 | `resource_id` | `bigint` | NULL |
| 15 | `idempotency_key` | `text` | NULL |
| 16 | `external_customer_id` | `text` | NULL |

`external_customer_id` proviene de `migrations_pg/009_whatsapp_phase3.sql` y representa el BSUID de
WhatsApp. No es una columna nueva de identidad de clientes. No existe `customer_id` ni
`hold_expires_at`, porque 010 no se aplicó.

### 4.3 Columnas de `public.schema_migrations`

| Columna | Tipo | Nulabilidad / default |
|---|---|---|
| `version` | `bigint` | NOT NULL |
| `name` | `text` | NOT NULL |
| `checksum` | `text` | NOT NULL |
| `applied_at` | `timestamp with time zone` | NOT NULL, default `now()` |

### 4.4 Estado de migraciones

Producción tiene aplicadas las versiones **1 a 9**. La versión **10 no está aplicada**.

| Versión | Migración aplicada |
|---|---|
| 1 | `001_initial_schema.sql` |
| 2 | `002_notification_retry_policy.sql` |
| 3 | `003_business_domains.sql` |
| 4 | `004_business_visual_identity.sql` |
| 5 | `005_platform_ai_providers.sql` |
| 6 | `006_ai_encryption_key_version.sql` |
| 7 | `007_whatsapp_foundation.sql` |
| 8 | `008_whatsapp_embedded_signup.sql` |
| 9 | `009_whatsapp_phase3.sql` |

Verificación de checksums:

- `001_initial_schema.sql`: checksum de producción
  `ec50c033fd07fbd528467311734c5d0b1282495609c6320a791123f37de1a75e`; coincide con el archivo local.
- `009_whatsapp_phase3.sql`: checksum de producción
  `f4f7d337e6cbdf6a609aa78d81323c828b2796e7f1a151c57bf4b0d0e831dc10`; coincide con el archivo local
  normalizado a LF. El archivo local usa CRLF; el runner lee con `read_text()`, que normaliza los
  saltos de línea. No es una deriva de esquema.

No se aplicaron 010, 011 ni 012. En consecuencia:

- No existen las tablas de identidad de clientes.
- `appointments` no tiene `customer_id` ni `hold_expires_at`.
- `unique_confirmed_appointment_slot` conserva la definición anterior, limitada a `status = 'confirmed'`.
- No existen triggers de identidad ni `customer_identity_enabled` en `business_settings`.

### 4.5 Índices y restricciones relevantes

Índices de `appointments` observados:

- `appointments_pkey` (`id`).
- `idx_appointments_business` (`business_id`).
- `idx_appointments_business_external_customer` (`business_id`, `external_customer_id`) parcial.
- `idx_appointments_date_status` (`appointment_date`, `status`).
- `idx_appointments_management_token` (`management_token_hash`).
- `idx_appointments_phone` (`phone`).
- `idx_appointments_status` (`status`).
- `unique_appointment_idempotency_key` (`business_id`, `idempotency_key`) parcial.
- `unique_confirmed_appointment_slot` (`business_id`, `appointment_date`, `appointment_time`,
  `COALESCE(resource_id, -1)`) parcial, solo `status = 'confirmed'`.

Restricciones: clave primaria de `id`; claves foráneas a `businesses(id)` y `resources(id)`; `NOT
NULL` en las columnas obligatorias. No hay claves foráneas ni columnas de identidad de clientes.
No se observaron triggers en `public` (`0 rows`).

---

## 5. Roles y membresías

| Rol | Superuser | Inherit | Create role | Create DB | Login | Replication | Bypass RLS | Connection limit |
|---|---|---|---|---|---|---|---|---|
| `postgres` | sí | sí | sí | sí | sí | sí | sí | -1 |
| `turnobot_app` | no | sí | no | no | sí | no | no | -1 |
| `turnobot_test` | no inspeccionado | no inspeccionado | no inspeccionado | no inspeccionado | no inspeccionado | no inspeccionado | no inspeccionado | no inspeccionado |
| `turnobot_metrics_ro` | **no existe** | — | — | — | — | — | — | — |

Roles no internos presentes: `postgres`, `turnobot_app`, `turnobot_test`. El rol objetivo
`turnobot_metrics_ro` no existe.

Membresías directas o transitivas para `postgres`, `turnobot_app` y `turnobot_metrics_ro`: **0
filas**. No hay evidencia de que el futuro rol herede privilegios de otro rol.

`postgres` tiene `BYPASSRLS` y es superusuario. `turnobot_app` no tiene `BYPASSRLS`. El rol de
métricas deberá crearse con `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`,
`NOBYPASSRLS` y `NOINHERIT`, y verificarse después de su creación.

---

## 6. ACL, privilegios y RLS

### 6.1 Base de datos

ACL de `turnobot`:

| Grantor | Grantee | Privilegio |
|---|---|---|
| `postgres` | `PUBLIC` | `CONNECT` |
| `postgres` | `PUBLIC` | `TEMPORARY` |
| `postgres` | `postgres` | `CONNECT`, `CREATE`, `TEMPORARY` |
| `postgres` | `turnobot_app` | `CONNECT` |

No hay `CREATE` para `PUBLIC`. Sin embargo, `PUBLIC` conserva `CONNECT` y `TEMP`; el futuro rol
heredará ambos por pertenecer implícitamente a `PUBLIC`.

Otras bases visibles en la instancia:

| Base | ACL resumida |
|---|---|
| `postgres` | ACL nula: valores por defecto |
| `template0` | `PUBLIC` con `CONNECT`/`TEMP`; `postgres` con todos |
| `template1` | `PUBLIC` con `CONNECT`/`TEMP`; `postgres` con todos |
| `turnobot_migration_test` | `PUBLIC` con `CONNECT`/`TEMP`; `turnobot_app` con `CONNECT` |
| `turnobot_test_validation` | `PUBLIC` con `CONNECT`/`TEMP`; propietario `turnobot_test` |

Esto significa que, con las reglas HBA actuales, el rol de métricas podría conectarse a bases
distintas de `turnobot` si `PUBLIC` conserva `CONNECT` y la regla HBA coincide. La restricción
efectiva a `turnobot` requiere una regla HBA específica (autorización B) o un cambio global sobre
`PUBLIC` (autorización C, no propuesto).

### 6.2 Esquema `public`

| Grantee | Privilegios |
|---|---|
| `PUBLIC` | `USAGE` |
| `pg_database_owner` | `CREATE`, `USAGE` |
| `turnobot_app` | `USAGE` |

No hay `CREATE` para `PUBLIC`. El rol de métricas heredará `USAGE` por `PUBLIC`; eso no concede
`SELECT` sobre tablas, pero permite resolver nombres de objetos del esquema.

### 6.3 Tablas y columnas

ACL de tablas:

| Tabla | `PUBLIC` | `postgres` | `turnobot_app` |
|---|---|---|---|
| `appointments` | sin privilegios | todos | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `schema_migrations` | sin privilegios | todos | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |

No hay privilegios de tabla para `PUBLIC` ni para el futuro rol. No hay `SELECT` de tabla completa
para `PUBLIC`; por lo tanto, los grants por columna propuestos podrán ser efectivos.

ACL por columna: **0 filas** en `pg_attribute` para ambas tablas. No existen grants por columna
actualmente.

`pg_default_acl`:

| Propietario | Esquema | Tipo | ACL |
|---|---|---|---|
| `postgres` | `public` | secuencia | `turnobot_app=rwU/postgres` |
| `postgres` | `public` | tabla | `turnobot_app=arwd/postgres` |

No hay privilegios por defecto para `PUBLIC` en objetos futuros. Los defaults observados solo
afectan a `turnobot_app`.

### 6.4 RLS, políticas y funciones

- `appointments`: `relrowsecurity = false`, `relforcerowsecurity = false`.
- `schema_migrations`: `relrowsecurity = false`, `relforcerowsecurity = false`.
- `pg_policies`: **0 filas** para `public`.
- Triggers en `public`: **0 filas**.
- Funciones en `public`: 118, todas `prosecdef = false` (sin `SECURITY DEFINER`), propietario
  `postgres`, correspondientes a la extensión `pg_trgm`. No hay funciones de aplicación creadas
  por 011 porque esa migración no está aplicada.

No hay RLS que pueda reducir las métricas a cero ni funciones `SECURITY DEFINER` peligrosas
ejecutables por el rol. La ausencia de RLS también significa que la protección depende de los
grants por columna y de no conceder tablas completas.

---

## 7. Conectividad y autenticación

Reglas observadas en `pg_hba_file_rules` (la primera coincidencia gana):

| # | Línea | Tipo | Base | Usuario | Dirección | Método |
|---|---|---|---|---|---|---|
| 1 | 118 | `local` | `all` | `postgres` | — | `peer` |
| 2 | 123 | `local` | `all` | `all` | — | `peer` |
| 3 | 125 | `host` | `all` | `all` | `127.0.0.1/32` | `scram-sha-256` |
| 4 | 127 | `host` | `all` | `all` | `::1/128` | `scram-sha-256` |
| 5 | 130 | `local` | `replication` | `all` | — | `peer` |
| 6 | 131 | `host` | `replication` | `all` | `127.0.0.1/32` | `scram-sha-256` |
| 7 | 132 | `host` | `replication` | `all` | `::1/128` | `scram-sha-256` |

No hay errores de sintaxis en las reglas. Observaciones:

- TCP loopback ya permite autenticación SCRAM, pero sin restricción por base ni por usuario.
- El socket Unix usa `peer` para `all/all`. Si se usara socket, el rol necesitaría un usuario OS
  homónimo o una regla `local` específica con SCRAM. La conexión de la aplicación se documentó
  previamente como TCP local; no se asumió socket para el futuro rol.
- Una regla específica para `turnobot_metrics_ro` debe insertarse **antes** de las líneas 125 y 127;
  de lo contrario, la regla general `all/all` la eclipsa.
- `ssl = on` permite usar `hostssl`; las reglas actuales usan `host`, por lo que TLS no está
  exigido por HBA. No se editó ni recargó nada.

---

## 8. Límites de conexión y pool

| Parámetro | Valor observado |
|---|---|
| `max_connections` | `100` |
| `superuser_reserved_connections` | `3` |
| `default_transaction_read_only` | `off` |
| `idle_in_transaction_session_timeout` | `0` (sin límite global) |
| Sesiones totales en la instancia | `11` |
| Sesiones de `turnobot_app` | `2` |
| Sesiones activas | `1` |
| Sesiones `idle in transaction` | `0` |

El límite propuesto para `turnobot_metrics_ro` es `CONNECTION LIMIT 5`. Ese límite es por rol, no
por proceso: varias instancias del script comparten las mismas cinco sesiones, y las conexiones
adicionales fallan; no se encolan.

El repositorio define `create_pg_pool()` e `init_pg_pool()` con `max_size = 10` por defecto. No se
identificó un servicio o DSN de métricas dedicado en el repositorio. Si se reutiliza el pool
genérico, el máximo supera el límite del rol y puede producir fallos intermitentes. El proceso de
métricas debe usar un pool dedicado con `min_size = 1` y `max_size <= 2`, timeout de adquisición y
reintento con backoff.

`default_transaction_read_only` está en `off` a nivel global; la protección del rol debe venir de
`ALTER ROLE ... IN DATABASE turnobot SET default_transaction_read_only = on`, además de los grants
mínimos. Esa configuración no se aplicó.

---

## 9. Datos sensibles y columnas

Clasificación de las columnas de `appointments`:

| Clase | Columnas | Tratamiento |
|---|---|---|
| PII directa | `customer_name`, `phone`, `customer_email` | No conceder |
| Secretos / identificadores sensibles | `management_token_hash`, `idempotency_key`, `external_customer_id` | No conceder |
| Identificadores internos / datos no necesarios | `id`, `service`, `appointment_end`, `duration` | No conceder |
| Necesarias para métricas | `status`, `business_id` (decisión pendiente), `appointment_date`, `appointment_time`, `resource_id`, `created_at` | Conceder solo por columna |

`external_customer_id` no estaba incluido en la lista de PII de A-11.12. Es un BSUID de WhatsApp y
debe tratarse como identificador sensible; los grants propuestos no lo incluyen.

Columnas que A-11.12 menciona pero que hoy no existen:

- `customer_id`: se añade en 010.
- `hold_expires_at`: se añade en 010.

Por eso, la consulta de verificación de PII de A-11.12 no puede ejecutarse literalmente hoy:
`has_column_privilege(..., 'customer_id', 'SELECT')` fallaría porque la columna no existe. Antes
de aplicarla hay que:

1. Verificar solo columnas existentes.
2. Añadir `external_customer_id` a las columnas que deben dar `FALSE`.
3. Añadir `customer_id` y `hold_expires_at` solo después de aplicar 010.

`business_id` se usa en las consultas D y G. G **no devuelve** `business_id` en su resultado, pero
agrupa por él y por lo tanto requiere `SELECT (business_id)`. Sigue pendiente la decisión del
propietario: aceptarlo como identificador interno o eliminar G del conjunto de métricas.

No se consultaron filas de `appointments`; no se leyó PII durante esta auditoría.

---

## 10. Hallazgos, riesgos y criterios de aborto

| # | Hallazgo | Severidad | Efecto | Acción |
|---|---|---|---|---|
| 1 | `PUBLIC` conserva `TEMP` en `turnobot` | Media | El rol puede crear tablas temporales; no accede a PII por eso | Aceptar y documentar o autorización C |
| 2 | `PUBLIC` conserva `CONNECT`; HBA `all/all`; existen bases de prueba | Media | El rol podría conectar a bases distintas de `turnobot` | Regla HBA específica (B) |
| 3 | Regla HBA específica no existe y las generales están primero | Media | Una regla añadida al final no se aplicaría | Insertar antes de líneas 125/127 (B) |
| 4 | Pool por defecto `max_size = 10`; límite del rol 5 | Alta (operativa) | Fallos intermitentes por exceso de conexiones | Pool dedicado `max_size <= 2` |
| 5 | A-11.12 verifica `customer_id`, que no existe sin 010 | Media | La verificación de PII fallaría | Adaptar a columnas existentes; añadir `external_customer_id` |
| 6 | `business_id` en D/G | Baja/Media | Identificador interno en el alcance de métricas | Decisión del propietario |
| 7 | `external_customer_id` no figuraba como PII en A-11.12 | Baja | Riesgo de omisión en verificaciones futuras | Incluirlo como no concedido |
| 8 | 009 local con CRLF | Informativa | Hash bruto distinto; el runner normaliza | Sin acción; checksum normalizado coincide |
| 9 | Sin RLS y sin `SECURITY DEFINER` | Favorable | No hay bloqueo oculto ni elevación de privilegios | Mantener verificación post-creación |
| 10 | Bases `turnobot_migration_test` y `turnobot_test_validation` | Baja/Media | Amplían el alcance de conexión si HBA no se restringe | Incluir en decisión B/C |

Criterios de aborto de A-11.12 revisados:

- Base, versión e instancia: **correctas**.
- Tablas y columnas de métricas: **presentes**.
- Rol objetivo: **ausente**.
- `PUBLIC` con `SELECT` sobre tablas/columnas: **no observado**.
- RLS sin política: **no observado** (`false`, sin políticas).
- `password_encryption`: **SCRAM-SHA-256**.
- `pg_hba` con regla específica segura: **pendiente**; no es un aborto si se autoriza B y se
  inserta antes de las reglas generales.
- Funciones `SECURITY DEFINER` peligrosas: **no observadas**.
- Membresías inesperadas: **no observadas**.
- Pool que excede el límite: **riesgo real** con el default; se corrige con configuración dedicada.

**No se activó ningún criterio de aborto absoluto.** Las condiciones 1, 2, 3, 4, 5 y 6 requieren
decisión o autorización antes de ejecutar la creación.

---

## 11. Condiciones y autorizaciones

### 11.1 Condiciones previas

1. **Decisión sobre `PUBLIC`:** aceptar `CONNECT`/`TEMP` heredados y documentar el riesgo, o
   autorizar un cambio global separado (C). No se propone revocar `PUBLIC` en esta fase.
2. **Decisión sobre bases de prueba:** si el rol debe quedar limitado a `turnobot`, aprobar la regla
   HBA específica (B) antes de crear el rol o inmediatamente después.
3. **Decisión sobre `business_id`:** aceptar el identificador interno en D/G o retirar G del alcance.
4. **Pool:** implementar un pool dedicado `min_size = 1`, `max_size <= 2`, timeout y backoff.
5. **Verificación de PII:** adaptar la consulta de A-11.12 a las columnas existentes; incluir
   `external_customer_id`; no ejecutar `customer_id` hasta que 010 esté aplicada.
6. **Contraseña/DSN:** generar fuera del repositorio, usar SCRAM, `.pgpass` `0600` o archivo de
   entorno protegido; no incluir la contraseña en el DSN ni en Git.

### 11.2 Autorizaciones

| Acción | Autorización | Estado |
|---|---|---|
| Crear rol, fijar contraseña, grants por columna y configuración por rol/base | A | No otorgada |
| Editar `pg_hba.conf` y recargar PostgreSQL | B | No otorgada |
| Cambiar privilegios de `PUBLIC` o configuración global | C | No propuesta |
| `DROP ROLE` y revocación completa | D | No aplica aún |

### 11.3 Verificación posterior a la creación (solo lectura)

Después de A, verificar con el rol existente:

- Atributos: `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS`,
  `NOINHERIT`, `CONNECTION LIMIT 5`.
- Cero membresías.
- `has_table_privilege(..., 'SELECT') = false` en ambas tablas.
- `has_any_column_privilege(..., 'SELECT') = true` en `appointments`.
- Seis columnas de métricas en `true`; PII, secretos, `external_customer_id`, `id`, `service`,
  `appointment_end` y `duration` en `false`.
- `create_public = false`, `create_turnobot = false`.
- `temp_turnobot`: decidir si se acepta `true` por `PUBLIC`; no confundirlo con un grant explícito.
- Sin grants de escritura, `TRIGGER`, `REFERENCES`, `TRUNCATE` ni privilegios sobre otras tablas.
- Prueba funcional A–G en transacción de solo lectura.
- Pruebas negativas de escritura, `CREATE TEMP` y `SELECT *` **solo en entorno aislado**.
- Prueba de conexión: el rol debe poder conectarse a `turnobot` y no a otras bases si se aprobó B.
- Cero sesiones activas del rol antes de una eventual revocación.

---

## 12. Cierre de esta fase

- Se ejecutaron únicamente consultas de lectura vía SSM; no se emitió DML ni DDL.
- No se creó `turnobot_metrics_ro`.
- No se otorgaron ni revocaron permisos.
- No se modificó `pg_hba.conf`, `postgresql.conf` ni se recargó PostgreSQL.
- No se aplicaron migraciones; 010, 011 y 012 siguen sin ejecutar.
- No se modificó infraestructura AWS ni IAM; solo se usaron comandos SSM de inspección.
- No se leyó `.env` ni se expusieron secretos.
- No se modificaron archivos rastreados.
- Nuevo archivo no rastreado: `docs/audits/IDENTIDAD_CLIENTES_A113_PREFLIGHT_METRICAS.md`.

**Dictamen: APROBABLE CON CONDICIONES. A-11 permanece ABIERTO.** La creación y cualquier cambio de
HBA, `PUBLIC` o configuración requieren las autorizaciones A/B/C/D correspondientes.
