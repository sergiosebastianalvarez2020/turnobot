# Identidad de Clientes — A-11.16: Preparación de Autorización de Migración 010

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** ABIERTO
**Dictamen asociado:** `docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md` (APTO CON CONDICIONES; 010 NO autorizada)
**Runbook vigente:** `docs/audits/IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md` (A-11.19)

**Naturaleza:** preparación únicamente de un paquete futuro de autorización para la migración 010. No ejecuta la migración. No presenta el éxito de las fases anteriores como autorización automática. Cada etapa requiere una autorización específica del propietario.

---

## 1. Propósito

Documentar, sin ejecutar, el paquete futuro de autorización para la migración `migrations_pg/010_customer_identity.sql`, contemplando todas las condiciones previas obligatorias, el backup fresco, la restauración comprobada, la ausencia de duplicados, los recursos, la ventana, los timers, el runner aislado, el SHA256, el plan de rollback, los criterios de aborto y las verificaciones posteriores.

---

## 2. Dependencias y orden operativo (Fase E)

El orden operativo es exactamente:

**A1 → B → A2**

### 2.1 Resultado de A1 necesario para avanzar a B

- El rol `turnobot_metrics_ro` existe con `NOLOGIN`, `CONNECTION LIMIT 5`, grants por columna y settings por rol/base verificados.
- Privilegios efectivos verificados: `has_table_privilege(..., 'SELECT') = FALSE` en ambas tablas; `has_any_column_privilege(..., 'SELECT') = TRUE`; columnas no concedidas en `FALSE`; cero membresías.

### 2.2 Resultado de B necesario para avanzar a A2

- El bloque HBA específico está insertado antes de las reglas generales.
- `pg_hba_file_rules` sin errores.
- Recarga controlada ejecutada (`pg_reload_conf()` o `systemctl reload postgresql`).
- Prueba positiva a `turnobot` con TLS aprobada.
- Pruebas negativas aprobadas: otra base, sin TLS, socket Unix.

### 2.3 Puntos donde una falla obliga a detener

- A1 no verificada (rol ausente, grants incorrectos, `PUBLIC` con `SELECT`, RLS inesperado, función `SECURITY DEFINER` peligrosa).
- B no verificada (bloque fuera de orden, errores en `pg_hba_file_rules`, recarga fallida, prueba negativa con éxito).
- A2 no ejecutada con B verificada (sin `LOGIN` no hay conexión de métricas).
- C1–C7 no cerradas (gates PG16 no corregidos, D1–D5 no aceptadas, ventana no aprobada, backup fresco no restaurado, riesgos residuales no aceptados).

No ejecutar una etapa si la anterior no tiene evidencia de éxito. Cada etapa requiere una autorización específica del propietario.

---

## 3. Métricas reales posteriores (Fase F)

Preparar, sin ejecutar, el procedimiento para obtener métricas reales después de completar A1, B y A2. Las consultas deben ejecutarse con el rol `turnobot_metrics_ro`, en transacción `READ ONLY`, con `ON_ERROR_STOP`, `statement_timeout=30s` y `lock_timeout=5s`. No usar `EXPLAIN ANALYZE` en producción. No devolver PII ni identificadores de comercios. No utilizar credenciales administrativas ni de aplicación.

### 3.1 Consulta A — Versión y tamaño de base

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

### 3.2 Consulta B — Cantidad de turnos, tamaño y distribución de estados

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

### 3.3 Consulta C — Distribución temporal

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

### 3.4 Consulta D — Duplicados según la clave de 010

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

**Si aparece algún duplicado incompatible con el índice único, detener la preparación de migración y documentarlo.** No continuar con la autorización de 010 mientras existan duplicados.

### 3.5 Consulta E — Índices existentes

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

### 3.6 Consulta F — Última versión de migraciones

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

### 3.7 Consulta G — Distribución agregada por comercio (solo si D3 se acepta)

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

No devuelve `business_id`; solo agregados. Si D3 se rechaza, no ejecutar D ni G con este rol.

---

## 4. Paquete futuro de autorización de migración 010 (Fase G)

Este paquete se prepara para una decisión futura del propietario. No se ejecuta en esta fase.

### 4.1 Requisitos previos obligatorios

| # | Requisito | Evidencia necesaria |
|---|---|---|
| G1 | Métricas reales aprobadas | Resultados de consultas A–G con el rol dedicado |
| G2 | Backup fresco y checksum verificado | Backup nuevo de `turnobot`, SHA256, sidecar conservado |
| G3 | Restauración comprobada | `pg_restore -l` exit 0; restore en base aislada; versión, tablas, turnos y duplicados verificados |
| G4 | PostgreSQL 18 confirmado | `server_version_num = 180007` en producción |
| G5 | Ausencia de duplicados | Consulta D con resultado `grupos_duplicados = 0` |
| G6 | Recursos suficientes | CPU, memoria, disco y conexiones dentro de umbrales aprobados |
| G7 | Ventana de mantenimiento aprobada | Documento firmado por el propietario con ventana, umbrales y autoridad de aborto |
| G8 | Escrituras suspendidas de forma controlada | `turnobot.service` detenido; timers/automatizaciones de escritura detenidos; sin escritores ni sesiones de la app |
| G9 | Timers tratados | Timers identificados, detenidos y plan de reactivación documentado |
| G10 | Runner aislado exclusivamente a 001–010 | Directorio controlado con solo 001–010; dry-run muestra solo 010; 011/012 excluidas |
| G11 | SHA256 completo validado | Checksums individuales de 001–010 verificados contra el runner normalizado |
| G12 | Plan de rollback | Backup verificado; procedimiento de restauración; no DDL manual correctiva después de `COMMIT` |
| G13 | Criterios de aborto | Umbrales preflight y ejecución definidos; autoridad de aborto identificada |
| G14 | Verificaciones posteriores | `schema_migrations=10`; tablas, columnas, índices y duplicados verificados; `/health` aprobado |

### 4.2 Ejecución de la ventana (solo referencia, no ejecutar)

1. Confirmar versión PostgreSQL **18.7 / 18.x**.
2. Confirmar `max(version)=9` y 010 ausente.
3. Confirmar 0 duplicados bajo la clave 010.
4. Detener `turnobot.service`.
5. Detener timers/automatizaciones de escritura.
6. Confirmar que no hay escritores ni sesiones de la app.
7. Ejecutar dry-run con directorio 001–010; el plan debe mostrar **solo 010**.
8. Ejecutar 010 con el runner.
9. Verificar `schema_migrations=10`.
10. Verificar tablas, columnas, índices y duplicados.
11. Ejecutar `/health`.
12. Reactivar servicio y timers.
13. Observar logs y errores.
14. Conservar backup y evidencia.

Si el servicio no puede detenerse, la ventana no debe ejecutarse sin una decisión explícita del propietario y un análisis de concurrencia.

### 4.3 Criterios de aborto

**Antes de ejecutar:**
- No hay backup fresco restaurado.
- No hay autorización A/B o de 010.
- El rol no existe o no tiene los privilegios previstos.
- El HBA no tiene el bloque específico o conserva reglas inseguras.
- El pool dedicado no está configurado.
- Hay duplicados bajo la clave 010.
- Hay escritores o timers activos.
- La versión no es 18.7/18.x.
- El dry-run no muestra solo 010.
- El disco, memoria o swap están fuera de umbral.
- Hay errores de conexión o autenticación.

**Durante la ejecución:**
- Lock wait mayor a 5 s.
- Sentencia mayor a 30 s.
- Error SQL o pérdida de conexión.
- Plan inesperado o migración distinta de 010.
- Fallo de salud del servicio.
- Agotamiento de disco, memoria o conexiones.

**Después:**
- `schema_migrations != 10`.
- Tablas/columnas/índices faltantes.
- Duplicados > 0.
- `/health` falla.

### 4.4 Recuperación

- Antes de `COMMIT`: `ROLLBACK` y restaurar el estado del servicio.
- Después de `COMMIT`: no existe rollback automático. Recuperar desde backup verificado o aplicar una intervención manual autorizada.
- No ejecutar DDL manual “correctiva” ni `ROLLBACK` después de `COMMIT`.
- No borrar el backup ni los logs.
- Documentar hora, SQLSTATE, mensaje, estado de la transacción y acciones.
- Comunicar el resultado al propietario antes de reintentar.

### 4.5 Checksums del runner (001–010)

| Versión | Archivo | SHA-256 |
|---|---|---|
| 001 | `001_initial_schema.sql` | `ec50c033fd07fbd528467311734c5d0b1282495609c6320a791123f37de1a75e` |
| 002 | `002_notification_retry_policy.sql` | `57dd8e92ded98957e51cfa85202d3b968007c1cc73a1a769f0f410ec25de6ac7` |
| 003 | `003_business_domains.sql` | `21569cd375a410262965edf662b43098847851ca0feec91fe7b21f2adfd3141f` |
| 004 | `004_business_visual_identity.sql` | `77aff896a6601f264e17061c1b8c72303dbf67f534dbed013961ece7a2b5c4c9` |
| 005 | `005_platform_ai_providers.sql` | `b8ea24bf5a1073b1b874318da7a74cffafcf41a0fb82885ebeb4d34b9839ad86` |
| 006 | `006_ai_encryption_key_version.sql` | `6107cd5815c9b9030cf2e4c757a859219154b3926b41eae402abcfefe7fcb210` |
| 007 | `007_whatsapp_foundation.sql` | `5c991e32740e1a8bc9df0437b8d79b3339280e388c54e432bd365ac064e61a1f` |
| 008 | `008_whatsapp_embedded_signup.sql` | `fd6aa4f4ce47a9dbcc9e9980ebddd4c916ba53cd24b7ba9305fedd91fa61c680` |
| 009 | `009_whatsapp_phase3.sql` | `f4f7d337e6cbdf6a609aa78d81323c828b2796e7f1a151c57bf4b0d0e831dc10` |
| 010 | `010_customer_identity.sql` | `4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556` |

Nota: el archivo local de 009 tiene CRLF. El hash del runner es el del texto normalizado a LF; el hash de bytes crudos no es el valor que usa el runner.

---

## 5. No ejecutado y no autorizado

- No se ejecutó la migración 010.
- No se aplicaron 011/012.
- No se creó backup productivo nuevo.
- No se detuvo `turnobot.service` ni timers.
- No se modificaron tablas, índices ni datos.
- No se modificó infraestructura AWS, IAM, SSM, EC2, S3, EBS ni red.
- No se modificaron archivos rastreados.
- No se hizo commit ni push.

---

## 6. Dictamen

**A-11.16 se considera completado cuando:**

- Todas las condiciones del dictamen están identificadas (matriz de fase A).
- A1 está preparado (autorización A1).
- B está preparado (autorización B).
- A2 está preparado (autorización A2).
- El orden está verificado (A1 → B → A2).
- Las dependencias están identificadas (resultados de A1 para B; resultados de B para A2; puntos de detención).
- La futura autorización 010 está documentada (paquete futuro de fase G).
- No existen contradicciones entre los procedimientos.

**A-11 permanece ABIERTO.** La migración 010 permanece sin autorización. El éxito de las fases anteriores no es autorización automática para 010.

**No se realizaron cambios productivos.** Archivo nuevo no rastreado `docs/audits/IDENTIDAD_CLIENTES_A116_PREPARACION_AUTORIZACION_010.md`.

**Estado de Git:** archivo nuevo no rastreado.
