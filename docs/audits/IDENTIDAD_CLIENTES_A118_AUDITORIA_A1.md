# Identidad de Clientes — A-11.18: Auditoria Independiente de A1 en Produccion

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** ABIERTO (A1 ejecutada y auditada; B y A2 pendientes)

**Documento de referencia:** `docs/audits/IDENTIDAD_CLIENTES_A117_RESULTADO_A1.md`
**Procedimiento auditado:** `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md`

**Naturaleza:** auditoría técnica independiente de solo lectura. No se ejecutaron sentencias SQL de modificación, no se ejecutó A2, no se modificó `pg_hba.conf`, no se habilitó LOGIN, no se establecieron contraseñas, no se ejecutaron migraciones, no se modificó producción, no se hicieron commit ni push, no se modificaron archivos rastreados.

---

## 1. Identidad y entorno auditado

| Elemento | Valor |
|---|---|
| Instancia EC2 | `i-008fce10e17156007` |
| Región | `us-east-2` |
| Base de datos | `turnobot` |
| Usuario de inspección | `postgres` (vía socket local, SSM) |
| Versión PostgreSQL | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` |
| `server_version_num` | `180007` |
| SSL | `on` |
| `listen_addresses` | `localhost` |
| Puerto | `5432` |
| `password_encryption` | `scram-sha-256` |
| Perfil AWS | `turnobot-operator` |
| Identidad AWS | `arn:aws:iam::528120377808:user/turnobot-agent-operator` |

**SHA de referencia del documento A1:** `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md` (versión creada en A-11.16)

---

## 2. Metodología

La auditoría se realizó mediante consultas SQL de solo lectura ejecutadas vía AWS SSM (documento `AWS-RunShellScript`) en la instancia de producción, con el perfil `turnobot-operator` y el usuario `postgres`. Se utilizó `ON_ERROR_STOP=1` para garantizar que cualquier error detuviera la ejecución.

Las consultas cubrieron cinco áreas:

- **A. Identidad y configuración:** instancia, región, base, versión PostgreSQL, existencia del rol, `rolcanlogin`, membresías.
- **B. Privilegios:** permisos de tabla, permisos por columna, columnas PII, privilegios heredados, PUBLIC, secuencias, funciones, procedimientos.
- **C. Seguridad de objetos:** vistas accesibles, `SECURITY DEFINER`, funciones que puedan exponer información personal, `search_path`, riesgos de escalamiento de privilegios, RLS, políticas.
- **D. Configuración:** settings específicos del rol y de la base, configuraciones que permitan eludir restricciones, sesiones activas del rol.
- **E. Consistencia:** contraste de todos los resultados con el informe A1, identificación de discrepancias.

No se expusieron contraseñas, tokens ni datos personales en ninguna consulta ni en este informe.

---

## 3. Comprobaciones realizadas

### 3.1 A — Identidad y configuración

| Comprobación | Valor esperado | Valor observado | Estado |
|---|---|---|---|
| Base de datos | `turnobot` | `turnobot` | OK |
| Versión PostgreSQL | 18.7 / 180007 | 18.7 / 180007 | OK |
| SSL | on | on | OK |
| `listen_addresses` | localhost | localhost | OK |
| `password_encryption` | scram-sha-256 | scram-sha-256 | OK |
| Rol `turnobot_metrics_ro` existe | true | true | OK |
| `rolcanlogin = FALSE` (NOLOGIN) | true | true | OK |
| `rolsuper = FALSE` | true | true | OK |
| `rolcreaterole = FALSE` | true | true | OK |
| `rolcreatedb = FALSE` | true | true | OK |
| `rolreplication = FALSE` | true | true | OK |
| `rolbypassrls = FALSE` | true | true | OK |
| `rolconnlimit = 5` | true | true | OK |
| Membresías inesperadas | 0 filas | 0 filas | OK |

### 3.2 B — Privilegios

| Comprobación | Valor esperado | Valor observado | Estado |
|---|---|---|---|
| `appointments` table SELECT | FALSE | FALSE | OK |
| `appointments` table INSERT | FALSE | FALSE | OK |
| `appointments` table UPDATE | FALSE | FALSE | OK |
| `appointments` table DELETE | FALSE | FALSE | OK |
| `appointments` table TRUNCATE | FALSE | FALSE | OK |
| `appointments` table REFERENCES | FALSE | FALSE | OK |
| `appointments` table TRIGGER | FALSE | FALSE | OK |
| `schema_migrations` table SELECT | FALSE | FALSE | FALSE | OK |
| `schema_migrations` table INSERT/UPDATE/DELETE | FALSE | FALSE | OK |
| `appointments` column `status` SELECT | TRUE | TRUE | OK |
| `appointments` column `business_id` SELECT | TRUE | TRUE | OK |
| `appointments` column `appointment_date` SELECT | TRUE | TRUE | OK |
| `appointments` column `appointment_time` SELECT | TRUE | TRUE | OK |
| `appointments` column `resource_id` SELECT | TRUE | TRUE | OK |
| `appointments` column `created_at` SELECT | TRUE | TRUE | OK |
| `schema_migrations` column `version` SELECT | TRUE | TRUE | OK |
| `schema_migrations` column `name` SELECT | TRUE | TRUE | OK |
| `schema_migrations` column `checksum` SELECT | TRUE | TRUE | OK |
| `schema_migrations` column `applied_at` SELECT | TRUE | TRUE | OK |
| Columna `customer_name` SELECT | FALSE | FALSE | OK |
| Columna `phone` SELECT | FALSE | FALSE | OK |
| Columna `customer_email` SELECT | FALSE | FALSE | OK |
| Columna `management_token_hash` SELECT | FALSE | FALSE | OK |
| Columna `idempotency_key` SELECT | FALSE | FALSE | OK |
| Columna `external_customer_id` SELECT | FALSE | FALSE | OK |
| Columna `id` SELECT | FALSE | FALSE | OK |
| Columna `service` SELECT | FALSE | FALSE | OK |
| Columna `appointment_end` SELECT | FALSE | FALSE | OK |
| Columna `duration` SELECT | FALSE | FALSE | OK |
| `role_table_grants` filas | 0 | 0 | OK |
| `role_column_grants` filas | 10 | 10 | OK |
| `role_usage_grants` filas | 0 | 0 | OK |
| `has_database_privilege(CONNECT)` | TRUE | TRUE | OK |
| `has_database_privilege(TEMP)` | TRUE (heredado PUBLIC) | TRUE | OK |
| `has_database_privilege(CREATE)` | FALSE | FALSE | OK |
| `has_schema_privilege(USAGE)` | TRUE | TRUE | OK |
| `has_schema_privilege(CREATE)` | FALSE | FALSE | OK |

ACL observadas:

- Base `turnobot`: `{=Tc/postgres,postgres=CTc/postgres,turnobot_app=c/postgres,turnobot_metrics_ro=c/postgres}`
- Esquema `public`: `{pg_database_owner=UC/pg_database_owner,=U/pg_database_owner,turnobot_app=U/pg_database_owner,turnobot_metrics_ro=U/pg_database_owner}`
- Tabla `appointments`: `{postgres=arwdDxtm/postgres,turnobot_app=arwd/postgres}` (sin `turnobot_metrics_ro`)
- Tabla `schema_migrations`: `{postgres=arwdDxtm/postgres,turnobot_app=arwd/postgres}` (sin `turnobot_metrics_ro`)

### 3.3 C — Seguridad de objetos

| Comprobación | Valor esperado | Valor observado | Estado |
|---|---|---|---|
| Vistas en `public` | 0 | 0 | OK |
| Funciones `SECURITY DEFINER` en `public` | 0 | 0 | OK |
| Funciones ejecutables por el rol | 118 (pg_trgm, sin SECURITY DEFINER) | 118, todas `prosecdef = FALSE` | OK |
| RLS en `appointments` | FALSE | FALSE | OK |
| RLS en `schema_migrations` | FALSE | FALSE | OK |
| `relforcerowsecurity` | FALSE | FALSE | OK |
| Políticas RLS | 0 filas | 0 filas | OK |
| Secuencias con acceso al rol | Ninguna | Ninguna | OK |
| `pg_default_acl` | Sin cambios para el rol | Sin cambios | OK |

### 3.4 D — Configuración

| Comprobación | Valor esperado | Valor observado | Estado |
|---|---|---|---|
| `default_transaction_read_only` | on | on | OK |
| `statement_timeout` | 30s | 30s | OK |
| `lock_timeout` | 5s | 5s | OK |
| `idle_in_transaction_session_timeout` | 60s | 60s | OK |
| `temp_file_limit` | 128MB | 128MB | OK |
| `search_path` | public | public | OK |
| Sesiones activas del rol | 0 | 0 | OK |
| Errores en `pg_hba_file_rules` | 0 | 0 | OK |

### 3.5 E — Consistencia con A1

| Chequeo | Valor | Estado |
|---|---|---|
| `rol_existe` | true | OK |
| `rol_nologin` | true | OK |
| `sin_membresias` | true | OK |
| `no_sesiones_activas` | true | OK |
| `hba_sin_errores` | true | OK |

Todos los chequeos de consistencia devuelven `true`. No se encontraron discrepancias entre el informe A1 y el estado observado en producción.

---

## 4. Evidencias y resultados

Todas las consultas se ejecutaron con `exit status 0` y sin errores en stderr. Los resultados completos se conservan en el output del comando SSM (Command ID: `0f6c251d-43ea-4b21-94fb-a2f41324142c`).

**Principales evidencias:**

1. El rol `turnobot_metrics_ro` existe con `NOLOGIN` (`rolcanlogin = FALSE`).
2. El rol no tiene privilegios de tabla completa (`has_table_privilege = FALSE` para todas las operaciones).
3. El rol tiene exactamente 10 grants por columna (6 en `appointments`, 4 en `schema_migrations`).
4. Todas las 10 columnas PII y no concedidas devuelven `FALSE`.
5. No hay membresías, ni sesiones activas del rol.
6. La configuración por rol/base coincide exactamente con A1.
7. No hay funciones `SECURITY DEFINER`, ni RLS, ni políticas que puedan exponer información.
8. `pg_hba.conf` no tiene errores (0 errores en `pg_hba_file_rules`).

---

## 5. Hallazgos clasificados por severidad

### Sin hallazgos críticos o altos

No se encontraron hallazgos que comprometan la seguridad de la base de datos.

### Observaciones (baja / informativa)

| # | Hallazgo | Severidad | Descripción | Accion recomendada |
|---|---|---|---|---|
| 1 | `db_temp = TRUE` (heredado de PUBLIC) | Informativa | El rol hereda `TEMP` de `PUBLIC` en la base `turnobot`. Esto es un riesgo residual aceptado documentalmente (D2). El rol no puede leer PII mediante tablas temporales. | Aceptar con controles operativos (pool <=2, un proceso, timeouts, supervisión de disco). Abrir C solo si el propietario exige "sin TEMP". |
| 2 | `db_connect = TRUE` (heredado de PUBLIC) | Informativa | El rol hereda `CONNECT` de `PUBLIC`. El aislamiento efectivo a la base `turnobot` depende de la autorización B (bloque HBA específico). | Pendiente de autorización B. Sin B, no se puede afirmar aislamiento por base. |
| 3 | 118 funciones `pg_trgm` ejecutables | Informativa | Todas son funciones de extensión `pg_trgm` con `prosecdef = FALSE`. No son `SECURITY DEFINER` y no exponen información personal. | Ninguna. No representan riesgo de escalamiento. |
| 4 | `search_path = public` | Informativa | El rol tiene `search_path = public` configurado. Las consultas A-G usan nombres calificados `public.*`. | Ninguna. Las consultas usan nombres calificados. |

---

## 6. Riesgos pendientes

Estos riesgos no son resultado de A1, sino condiciones preexistentes o pendientes de fases futuras:

| # | Riesgo | Fase responsable | Estado |
|---|---|---|---|
| 1 | `PUBLIC CONNECT` permite conexión a otras bases si B no se aplica | B | Pendiente de autorización B |
| 2 | `PUBLIC TEMP` permite objetos temporales y consumo de recursos | D2 (aceptado) | Aceptado con controles operativos |
| 3 | `default_transaction_read_only` es reversible por la sesión | A1 (documentado) | No usado como frontera de seguridad |
| 4 | `business_id` visible individualmente (D3 aceptado) | A1 (concedido) | Control obligatorio; D/G solo agregados |
| 5 | TLS `sslmode=require` sin `verify-full` | A2 / operativo | Riesgo de identidad del servidor; aceptar por escrito o usar `verify-full` |
| 6 | Sin `LOGIN` ni contraseña asignada | A2 | Pendiente de autorización A2 (requiere B verificada primero) |

---

## 7. Comparacion con A1

| Area | Informe A1 | Auditoria independiente | Coincide |
|---|---|---|---|
| Rol existe con NOLOGIN | Si | Si | Si |
| `rolcanlogin = FALSE` | Si | Si | Si |
| `rolconnlimit = 5` | Si | Si | Si |
| Sin membresías | 0 filas | 0 filas | Si |
| Grants por columna (appointments) | 6 columnas | 6 columnas | Si |
| Grants por columna (schema_migrations) | 4 columnas | 4 columnas | Si |
| Columnas PII = FALSE | 10 columnas | 10 columnas | Si |
| `role_table_grants` = 0 | 0 filas | 0 filas | Si |
| `role_usage_grants` = 0 | 0 filas | 0 filas | Si |
| Settings por rol/base | 6 settings | 6 settings | Si |
| Sesiones activas del rol | 0 | 0 | Si |
| Errores HBA | 0 | 0 | Si |
| Funciones SECURITY DEFINER | 0 | 0 | Si |
| RLS | false | false | Si |

No se encontraron discrepancias.

---

## 8. Dictamen final

**APROBADO**

La auditoría independiente demuestra que:

- El rol `turnobot_metrics_ro` continúa siendo **NOLOGIN** (`rolcanlogin = FALSE`).
- No existen **privilegios PII** (todas las 10 columnas PII y no concedidas devuelven `FALSE`).
- Los **permisos métricos están limitados correctamente** (10 grants por columna, sin privilegios de tabla completa, sin privilegios de escritura).
- No existen **vías indirectas de exposición de información** (no hay funciones `SECURITY DEFINER`, no hay RLS, no hay políticas, no hay vistas, no hay secuencias con acceso al rol).
- No hay **escalamiento de privilegios** (no hay membresías, no hay `rolsuper`, no hay `rolcreaterole`, no hay `rolcreatedb`, no hay `rolreplication`, no hay `rolbypassrls`).
- La **configuración coincide con el diseño aprobado** (6 settings por rol/base, todos con los valores esperados).

A1 se ejecutó correctamente y dejó la base de datos en el estado de seguridad esperado.

**A-11 permanece ABIERTO.** B (pg_hba.conf y recarga) y A2 (LOGIN y contraseña) siguen pendientes de autorización expresa del propietario. No se ejecutará B ni A2 sin una nueva autorización específica.

---

## 9. Cierre

- Informe entregado: `docs/audits/IDENTIDAD_CLIENTES_A118_AUDITORIA_A1.md`
- Archivos creados: 1 (nuevo, no rastreado en Git)
- Estado de Git: archivo nuevo no rastreado; ningún archivo rastreado modificado
- Commit/push: no realizados
- Modificaciones de producción: solo las realizadas en A1 (rol `NOLOGIN` y grants por columna, autorizadas). Esta auditoría no modificó nada.
- Continuación con B ni A2: **no autorizada**. Esperar autorización expresa del propietario.

**Esta tarea fue exclusivamente una auditoría. No se autorizó ninguna modificación de producción durante esta fase.**
