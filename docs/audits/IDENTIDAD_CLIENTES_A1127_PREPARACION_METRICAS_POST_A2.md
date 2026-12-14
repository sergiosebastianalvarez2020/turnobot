# Identidad de Clientes — A-11.27: Preparación de Métricas Posteriores a A2

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1`
**Estado de A-11:** ABIERTO (A1 ejecutada y verificada; B ejecutada y verificada; A2 pendiente)

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` — Paquete de autorización A2
- `docs/audits/IDENTIDAD_CLIENTES_A1125_REVISION_INDEPENDIENTE_A2.md` — Revisión independiente APTO
- `docs/audits/IDENTIDAD_CLIENTES_A1126_REVISION_INTEGRAL_A116.md` — Revisión integral A-11.16
- `docs/audits/IDENTIDAD_CLIENTES_A116_PREPARACION_AUTORIZACION_010.md` — Métricas A–G y requisitos G1–G14
- `docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md` — Dictamen final de A-11
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md` — División A1/A2, consultas A–G

**Naturaleza:** preparación únicamente de las consultas que se utilizarían después de ejecutar A2. Documento de solo lectura. No se ejecutan consultas productivas en esta fase. No se conecta a producción. No se modifican roles, permisos, tablas ni datos.

---

## 1. Propósito

Preparar las consultas de métricas que se obtendrían después de completar A1, B y A2, ejecutadas con el rol `turnobot_metrics_ro`. Las consultas cubren:

- Versión y tamaño de base.
- Cantidad de turnos.
- Distribución de estados.
- Tamaño de `appointments`.
- Índices existentes.
- Última versión de migraciones.
- Duplicados según la clave de 010.

Condiciones obligatorias:

- Consultas de solo lectura.
- Sin PII (datos personales de clientes).
- Sin identificadores de comercios individuales.
- Sin datos individuales de clientes.
- Utilizando exclusivamente el rol de métricas `turnobot_metrics_ro`.
- Sin credenciales administrativas ni de aplicación.

---

## 2. Condiciones de ejecución

Antes de ejecutar cualquiera de estas consultas, deben cumplirse **todas** las siguientes precondiciones:

1. A1 ejecutada y verificada: rol `turnobot_metrics_ro` existe con `NOLOGIN` (antes de A2) o `LOGIN` (después de A2), grants por columna y settings por rol/base correctos.
2. B aplicado y verificado: bloque HBA específico activo, `pg_hba_file_rules` sin errores, pruebas positiva y negativas aprobadas.
3. A2 ejecutada y verificada: rol con `LOGIN = TRUE`, conexión positiva a `turnobot` con TLS aprobada.
4. El proceso de métricas usa un pool dedicado con `max_size <= 2`, un solo proceso, `application_name = turnobot-metrics-ro`.
5. Las consultas se ejecutan con `sslmode=require` (mínimo) o `verify-full` (preferido).
6. No se utilizan credenciales administrativas ni de aplicación.

---

## 3. Prefijo obligatorio para cada consulta

Cada bloque de consulta debe ejecutarse con:

```sql
\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
-- consulta
COMMIT;
```

Esto garantiza:

- Solo lectura (sin escritura ni DDL).
- Tiempo de sentencia acotado a 30 s.
- Tiempo de espera de bloqueo acotado a 5 s.
- Rolldown automático ante cualquier error.

No usar `EXPLAIN ANALYZE` en producción (ejecuta la consulta y puede ser costoso).

---

## 4. Consultas preparadas

### 4.1 Consulta A — Versión y tamaño de base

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

COMMIT;
```

**Resultado esperado:** nombre de base `turnobot`, usuario `turnobot_metrics_ro`, versión PostgreSQL 18.7, tamaño de base en bytes y legible.

**No devuelve PII ni identificadores de comercios.**

---

### 4.2 Consulta B — Cantidad de turnos, tamaño y distribución de estados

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

**Resultado esperado:** cantidad total de turnos, tamaño de la tabla (total, heap, índices), distribución por estados con porcentaje. Solo agregados; no devuelve identificadores de comercios ni datos personales.

**No devuelve PII ni identificadores de comercios.**

---

### 4.3 Consulta C — Distribución temporal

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

**Resultado esperado:** conteo de turnos en los últimos 30, 90 y 365 días, registro primero y último, distribución mensual. Solo agregados temporales; no devuelve datos individuales de clientes.

**No devuelve PII ni identificadores de comercios.**

---

### 4.4 Consulta D — Duplicados según la clave de 010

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

**Resultado esperado:** número de grupos duplicados, filas extra y filas involucradas. Solo contadores agregados; **no devuelve `business_id`, fechas, horas, recursos ni datos personales.**

**Criterio de detención:** si `grupos_duplicados > 0`, detener la preparación de migración y documentarlo. No continuar con la autorización de migración 010 mientras existan duplicados incompatibles con el índice único.

**No devuelve PII ni identificadores de comercios.**

---

### 4.5 Consulta E — Índices existentes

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

**Resultado esperado:** lista de índices de `appointments` con indicador de único, válido, listo y definición. Metadatos de esquema; no devuelve datos de tablas.

**No devuelve PII ni identificadores de comercios.**

---

### 4.6 Consulta F — Última versión de migraciones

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

**Resultado esperado:** versión máxima aplicada, detalle de versiones 9 y 10, booleano de si 010 está aplicada. Metadatos de migraciones; no devuelve datos de tablas de negocio.

**No devuelve PII ni identificadores de comercios.**

---

### 4.7 Consulta G — Distribución agregada por comercio (solo si D3 se acepta)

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

**Resultado esperado:** cantidad de negocios con turnos, promedio, mediana, p90, p95 y máximo de turnos por negocio. Solo agregados estadísticos; **no devuelve `business_id` ni datos individuales de comercios.**

**Condición:** si D3 se rechaza (el propietario no acepta `business_id` como identificador interno), **no ejecutar D ni G con este rol**. La verificación de duplicados previa a 010 puede ejecutarla el administrador de migraciones con un rol autorizado.

**No devuelve identificadores de comercios.**

---

## 5. Limitaciones y criterios de detención

| # | Limitación / criterio | Acción |
|---|---|---|
| 1 | D3 rechazada (sin `business_id`) | No ejecutar consultas D ni G con este rol |
| 2 | Duplicados bajo clave de 010 > 0 | Detener la preparación de migración 010 y documentarlo |
| 3 | Error de conexión o autenticación | Detener; verificar B y A2 |
| 4 | `statement_timeout` o `lock_timeout` excedido | Detener; revisar carga del servidor |
| 5 | `schema_migrations != 9` antes de 010 | Detener; reauditar estado de migraciones |
| 6 | Versión de PostgreSQL distinta de 18.7 | Detener; no proceder con métricas de producción |
| 7 | Cualquier error SQL | `ON_ERROR_STOP` detiene la transacción; revisar y documentar |

---

## 6. Protección de datos y PII

Ninguna de las consultas A–G devuelve:

- Datos personales de clientes (nombres, teléfonos, correos).
- Identificadores de comercios individuales (`business_id` solo como agrupación interna en D/G cuando D3 se acepta, pero el resultado es agregado).
- Datos individuales de clientes (filas sueltas de `appointments`).
- Secretos, tokens ni claves de gestión.

Las columnas PII y sensibles permanecen sin concesión (`has_column_privilege = FALSE`):

- `customer_name`, `phone`, `customer_email`, `management_token_hash`, `idempotency_key`, `external_customer_id`, `id`, `service`, `appointment_end`, `duration`.
- `customer_id` y `hold_expires_at` solo existen después de 010; si se aplicara 010, deben permanecer en `FALSE`.

---

## 7. Evidencia que debe conservarse

Tras ejecutar las consultas (después de A2), conservar:

- SHA y rama del repositorio; estado de Git; hash del presente documento.
- Identidad del operador, fecha/hora y autorización A2.
- Resultado de cada consulta A–G (solo agregados; sin PII).
- Confirmación de que `grupos_duplicados = 0` o documentación de duplicados encontrados.
- Confirmación de que no se expusieron contraseñas ni secretos.

---

## 8. Camino posterior

1. Presentación de A2 al responsable (documento `IDENTIDAD_CLIENTES_A1127_PRESENTACION_AUTORIZACION_A2.md`).
2. Autorización expresa del propietario.
3. Ejecución controlada de A2.
4. Verificaciones posteriores a A2 (conexión positiva, atributos, sesiones activas).
5. Obtención de métricas reales con las consultas A–G de este documento.
6. Evaluación de duplicados y condiciones de migración (consulta D).
7. Preparación de autorización independiente para migración 010.
8. Evaluación de migraciones 011 y 012 y sus dependencias.
9. Autorización y despliegue controlados.

**Esta secuencia no es autorización anticipada.** Cada etapa requiere autorización específica del propietario.

---

## 8. Estado Git y confirmación de no intervención

- No se conectó a AWS ni a producción.
- No se ejecutaron consultas productivas.
- No se modificaron roles, permisos, tablas ni datos.
- No se modificó `pg_hba.conf` ni se recargó PostgreSQL.
- No se ejecutaron migraciones.
- No se realizó commit ni push.
- Archivo nuevo no rastreado: `docs/audits/IDENTIDAD_CLIENTES_A1127_PREPARACION_METRICAS_POST_A2.md`.

**A2 continúa SIN AUTORIZACIÓN hasta recibir aprobación expresa del propietario.**
