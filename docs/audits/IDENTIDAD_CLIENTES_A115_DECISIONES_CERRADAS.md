# Identidad de Clientes — A-11.15: Decisiones Cerradas

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** documento de cierre técnico y preparación de autorizaciones. **No** se conectó a
producción, **no** se ejecutó SQL, **no** se creó el rol, **no** se modificaron permisos,
`pg_hba.conf`, configuraciones PostgreSQL, migraciones, servicios ni infraestructura AWS.
**A-11 permanece ABIERTO.** Ninguna autorización A/B/C/D fue otorgada por este documento.

**Documentos de autorización asociados:**

- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md`
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md`

---

## 1. Objetivo y resultado

A-11.15 cierra las cinco decisiones que A-11.14 dejó planteadas para habilitar
`turnobot_metrics_ro`, y prepara dos autorizaciones independientes:

1. **Autorización A:** rol, contraseña, `CONNECT`/`USAGE`, `SELECT` por columna, límites,
   timeouts, verificaciones y métricas A–G.
2. **Autorización B:** reglas `pg_hba.conf`, validación, recarga controlada y reversión.

**Resultado:** D1–D5 quedan cerradas en su **recomendación técnica**. La aceptación formal de los
riesgos residuales y la autorización de ejecución siguen siendo del propietario. No se declara el
rol creado ni producción modificada.

**C no se propone.** Solo se abriría si el propietario exige eliminar `CONNECT` o `TEMP` de
`PUBLIC`, o cambiar configuración global.

**D no se aplica aún.** Es la autorización de revocación y `DROP ROLE`, disponible para reversión
después de A/B.

**010/011/012 no se autorizan ni se ejecutan.** Ninguna autorización A/B permite aplicarlas.

---

## 2. Fuentes y límites

### 2.1 Fuentes

- `docs/audits/IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md` — definición original de
  D1–D5; este documento la transcribe y la cierra sin cambiar sus etiquetas.
- `docs/audits/IDENTIDAD_CLIENTES_A113_PREFLIGHT_METRICAS.md` — evidencia de producción vigente.
- `docs/audits/IDENTIDAD_CLIENTES_A112_PROCEDIMIENTO_RO_CORREGIDO.md` — procedimiento base
  corregido.
- `docs/audits/IDENTIDAD_CLIENTES_A119_DISENO_METRICAS_RO.md` — consultas A–G, grants y columnas.
- `docs/audits/IDENTIDAD_CLIENTES_A119_MATRIZ_AUTORIZACIONES.md` — separación A/B/C/D.
- `migrations_pg/010_customer_identity.sql:226-248` — columnas e índice que todavía no existen en
  producción.
- `database/pg_pool.py:206-249`, `:289-371` — pool por defecto.
- `services/metrics.py:39`, `:225-611` — panel de la aplicación, no consumidor del rol read-only.

### 2.2 Límites

- No se revalidó producción en A-11.15. La evidencia es la de A-11.13 y debe revalidarse antes de
  ejecutar A o B.
- No se ejecutó ninguna consulta SQL, ni de lectura, contra producción.
- No se editó `pg_hba.conf` ni se recargó PostgreSQL.
- No se creó el rol, la contraseña, el DSN ni el pool.
- No se aplicaron 010/011/012.
- No se modificaron archivos rastreados.
- Las reglas HBA y el SQL de A/B son propuestas; no están activos.

---

## 3. Criterio de cierre

Cada decisión registra los seis campos exigidos:

1. decisión original, transcripta desde A-11.14;
2. evidencia disponible;
3. recomendación técnica;
4. riesgo residual;
5. decisión recomendada;
6. autorización requerida.

“Cerrada” significa que la recomendación técnica queda fijada y es ejecutable. No significa que el
propietario haya aceptado el riesgo ni que exista autorización para ejecutar.

---

## 4. D1 — `PUBLIC CONNECT`

### 4.1 Decisión original (A-11.14 §3.1)

> mantener `CONNECT` para `PUBLIC` y restringir el acceso del rol a `turnobot` mediante reglas
> `pg_hba.conf` específicas (autorización B).

### 4.2 Evidencia

- `turnobot` conserva `CONNECT` y `TEMP` para `PUBLIC`; el futuro rol los hereda (A-11.13 §6.1).
- El rol no existe; no hay grants propios que lo limiten (A-11.13 §5).
- Las reglas HBA generales permiten `host all all` por loopback (A-11.13 §7).
- Existen bases adicionales (`turnobot_migration_test`, `turnobot_test_validation`) con `CONNECT`
  para `PUBLIC` (A-11.13 §6.1).
- `REVOKE CONNECT ... FROM turnobot_metrics_ro` no elimina el grant heredado de `PUBLIC`; sería un
  no-op para el aislamiento.
- Una regla de allow sola no alcanza: la primera coincidencia gana y, si la base solicitada no
  coincide, la conexión cae en las reglas generales `all/all`.

### 4.3 Recomendación técnica

Aceptar D1 y no revocar `PUBLIC CONNECT`. El aislamiento se logra con **B**:

- `local all turnobot_metrics_ro reject` para rechazar socket Unix;
- `hostssl turnobot turnobot_metrics_ro` desde `127.0.0.1/32` y `::1/128` con `scram-sha-256`;
- `hostssl all turnobot_metrics_ro` desde loopback con `reject` para otras bases;
- `hostnossl all turnobot_metrics_ro` desde loopback con `reject` para impedir fallback sin TLS;
- bloque insertado antes de las reglas generales.

Las reglas exactas, el orden y la recarga están en
`docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md`.

### 4.4 Riesgo residual

**Medio/Alto.** Si B no se autoriza, se aplica en el orden incorrecto o se revierte, el rol puede
conectarse a otras bases mediante `PUBLIC CONNECT` y las reglas generales. No hay aislamiento
efectivo por base sin B.

### 4.5 Decisión recomendada

**Aceptar D1.** `PUBLIC CONNECT` se mantiene; B es obligatoria para el objetivo de aislamiento. No
usar C para resolver un requisito que B cubre. Si B no se autoriza, el propietario debe aceptar por
escrito que el rol puede conectarse a otras bases.

### 4.6 Autorización requerida

- **B:** reglas HBA y recarga.
- **A:** `GRANT CONNECT` explícito y `GRANT USAGE` explícito, sin cambiar `PUBLIC`.
- **C:** no propuesta.
- **D:** no aplica aún.

---

## 5. D2 — `PUBLIC TEMP`

### 5.1 Decisión original (A-11.14 §3.2)

> aceptar el privilegio `TEMP` heredado de `PUBLIC`, documentarlo como riesgo residual y
> controlarlo con límites operativos. No revocar `PUBLIC TEMP` en esta fase.

Condición original:

> si el propietario exige que el rol no pueda crear ni usar objetos temporales, se debe abrir una
> autorización C para revocar `TEMP` a `PUBLIC` y evaluar el impacto en la aplicación y en otros
> roles.

### 5.2 Evidencia

- `PUBLIC` conserva `TEMP` en `turnobot`; el rol lo hereda (A-11.13 §6.1).
- `REVOKE TEMP ... FROM turnobot_metrics_ro` no elimina el privilegio heredado de `PUBLIC`.
- `REVOKE TEMP ... FROM PUBLIC` afecta a todos los roles y bases; es C.
- `default_transaction_read_only = on` es una defensa adicional, no una frontera: es un valor por
  defecto y el rol puede cambiarlo en su sesión.
- El modo read-only no elimina todas las operaciones sobre objetos temporales.
- `TEMP` no concede `SELECT` sobre PII; los grants por columna siguen siendo la protección de datos.
- El riesgo real es operativo: objetos temporales, disco, memoria y conexiones.

### 5.3 Recomendación técnica

Aceptar `TEMP` como riesgo residual controlado. Controles:

- `CONNECTION LIMIT 5` en el rol.
- Un solo proceso de métricas, pool dedicado `min_size=1`, `max_size<=2`, `timeout=5s`.
- `statement_timeout=30s`, `lock_timeout=5s`, `idle_in_transaction_session_timeout=60s`.
- `default_transaction_read_only=on` como defensa, no como frontera.
- `temp_file_limit='128MB'` por rol/base, como límite inicial de archivos temporales de ejecución.
  Este parámetro **no limita tablas temporales explícitas**; solo los archivos temporales usados por
  la ejecución de consultas. Requiere superusuario para fijarlo mediante `ALTER ROLE`; el rol no
  recibe privilegio `SET` para cambiarlo.
- Supervisión de disco, `pg_stat_activity` y duración de consultas.
- No usar `CREATE TEMP TABLE` como prueba única de seguridad: el comportamiento depende de
  `default_transaction_read_only` y de `TEMP` heredado.

Si el propietario exige “sin TEMP”, la única vía es C sobre `PUBLIC`, con análisis de impacto y
reversión. No se propone en A-11.15.

### 5.4 Riesgo residual

**Medio.** El rol puede crear o usar objetos temporales y consumir recursos; no accede a PII por
`TEMP`. `default_transaction_read_only` es reversible por el rol y no debe presentarse como frontera
de seguridad. El consumo de disco/memoria puede afectar a la instancia si no se monitorea.

### 5.5 Decisión recomendada

**Aceptar D2 con controles.** Mantener `TEMP` heredado; no abrir C. Si el requisito del propietario
es “sin objetos temporales”, **no aceptar D2** y abrir C antes de crear el rol.

### 5.6 Autorización requerida

- **A:** `CONNECTION LIMIT`, settings de sesión y `temp_file_limit`.
- **B:** no aplica a `TEMP`.
- **C:** solo si se revoca `TEMP` a `PUBLIC`.
- **D:** no aplica aún.

---

## 6. D3 — `business_id`

### 6.1 Decisión original (A-11.14 §3.3)

> aceptar `business_id` como identificador interno de comercio, no PII de cliente, y concederlo solo
> por columna. Las consultas D y G deben devolver únicamente agregados.

### 6.2 Evidencia

- D reproduce la clave del índice de 010: `business_id, appointment_date, appointment_time,
  COALESCE(resource_id, -1)` con `status IN ('confirmed', 'pending_verification')`.
- G agrupa por `business_id` para calcular cantidad de negocios, promedio, mediana, p90, p95 y
  máximo.
- Ni D ni G devuelven `business_id` en el resultado; devuelven solo agregados. La corrección de
  A-11.12 §2 #12 y §6.3 ya está aplicada.
- Sin `SELECT (business_id)`, el rol no puede ejecutar D ni G tal como están diseñadas.
- `business_id` no es PII directa de cliente, pero es un identificador interno del comercio.

### 6.3 Recomendación técnica

Aceptar D3 y conceder solo `SELECT (business_id)` por columna, con D/G devolviendo únicamente
agregados. No conceder `SELECT` de tabla completa ni acceso a `businesses`.

**Control obligatorio:** `GRANT SELECT (business_id)` permite consultar el identificador
directamente, aunque D/G no lo devuelvan. La autorización A debe verificar que el privilegio existe
y que una consulta directa como `SELECT business_id FROM public.appointments LIMIT 1` funciona en un
entorno aislado con los mismos grants. En producción, el rol solo debe ejecutar A–G; no se autoriza
la extracción de identificadores individuales en informes o exportaciones.

**Alternativa si el propietario no acepta identificadores individuales:**

1. **Recomendada:** retirar D y G del alcance del rol. La verificación de duplicados previa a 010
   puede ejecutarla el administrador de migraciones con un rol autorizado.
2. **Fase separada, no implementada aquí:** crear una vista o función agregada propiedad de
   `postgres` que agrupe internamente y exponga solo los agregados, sin conceder
   `SELECT (business_id)` al rol. Requiere revisión de permisos de la vista, `search_path`,
   `security_barrier`/`security_invoker`, `SECURITY DEFINER` si se usa función y una autorización de
   DDL distinta. No se crea ninguna vista ni función en A-11.15.

### 6.4 Riesgo residual

**Bajo/Medio.** El rol puede leer identificadores individuales de comercio. No son PII de cliente,
pero pueden ser información sensible para el negocio y permitir inferencias por frecuencia o
agregación. El riesgo se acepta explícitamente o se elimina retirando D/G.

### 6.5 Decisión recomendada

**Aceptar D3 con control obligatorio** si el propietario acepta el identificador interno. Si no lo
acepta, **retirar D y G** y omitir `business_id` del grant; no crear vista/función en esta fase.

### 6.6 Autorización requerida

- **A:** `GRANT SELECT (business_id)` por columna y verificación de exposición directa.
- **B:** no aplica.
- **C:** no aplica.
- **DDL separada:** solo si se elige la vista/función alternativa; no es A/B y no se ejecuta aquí.

---

## 7. D4 — Pool dedicado y acotado

### 7.1 Decisión original (A-11.14 §3.4)

> el rol se usa desde un proceso de métricas dedicado, con un pool propio. No se reutiliza el pool
> de la aplicación ni el DSN de la aplicación.

### 7.2 Evidencia

- `create_pg_pool()` e `init_pg_pool()` usan `min_size=1`, `max_size=10`, `timeout=10.0` por
  defecto (`database/pg_pool.py:206-249`, `:289-371`).
- `configure_pg_session()` fija `TimeZone=UTC`, `lock_timeout=5s` y `statement_timeout=30s`; no fija
  `default_transaction_read_only` ni `idle_in_transaction_session_timeout` (`database/pg_pool.py:89-106`).
- `services/metrics.py` usa `get_connection()` de la aplicación y consulta PII, chat y fidelización;
  no es compatible con los grants de `turnobot_metrics_ro`.
- No existe un DSN de métricas dedicado (`TURNOBOT_METRICS_PG_URL` no está configurada).
- `max_size=10` supera `CONNECTION LIMIT 5`; varias instancias comparten el mismo límite.

### 7.3 Recomendación técnica

- Un solo proceso de métricas.
- Pool dedicado, no el pool global de la app.
- `min_size=1`, `max_size<=2`, `timeout=5.0s`, `max_idle=60.0s`, `max_lifetime=300.0s`.
- `connect_timeout=5` en el DSN.
- `CONNECTION LIMIT 5` en el rol.
- Máximo 3 reintentos con backoff y jitter para errores transitorios de adquisición; no reintentar
  errores de permisos, SQL inválido ni `QueryCanceled`.
- Cerrar el pool al terminar el proceso.
- DSN sin contraseña, `.pgpass`/`PGPASSFILE` con `0600`, `application_name=turnobot-metrics-ro`.
- `sslmode=require` mínimo; `verify-full` preferido si el certificado lo permite. `prefer` no es
  aceptable porque puede degradar a no-TLS.
- No instalar ni configurar el pool en A-11.15. Es un paso operativo separado.

### 7.4 Riesgo residual

**Alto operativo si se ignora.** Usar el pool de la app o varios workers puede superar el límite de
5 conexiones y producir fallos intermitentes; las conexiones adicionales no se encolan. Un DSN con
contraseña embebida o un `.pgpass` con permisos laxos expone el secreto. `max_size<=2` deja margen
para una reconexión o una sesión administrativa, pero no para varios procesos.

### 7.5 Decisión recomendada

**Aceptar D4.** Pool dedicado, un proceso, `max_size<=2`, timeout y backoff. No reutilizar
`services/metrics.py` ni el pool de la aplicación.

### 7.6 Autorización requerida

- **A:** `CONNECTION LIMIT 5` y settings del rol.
- **B:** no aplica.
- **Operativa separada:** implementación del pool, DSN y `.pgpass`; requiere aprobación del
  propietario y revisión de código/despliegue. No se ejecuta en A-11.15.
- **C/D:** no aplican.

---

## 8. D5 — Verificación PII

### 8.1 Decisión original (A-11.14 §3.5)

> reemplazar la verificación literal de A-11.12 por dos fases:
>
> 1. **Fase actual (sin 010):** verificar solo columnas existentes y añadir
>    `external_customer_id` como columna no concedida.
> 2. **Fase posterior a 010:** añadir `customer_id` y `hold_expires_at` a las columnas que deben dar
>    `FALSE`.

### 8.2 Evidencia

- Producción tiene 1–9 aplicadas; 010 no está aplicada (A-11.13 §4.4).
- `appointments` actual incluye `external_customer_id`; no incluye `customer_id` ni
  `hold_expires_at` (A-11.13 §4.2).
- `external_customer_id` proviene de 009 y es un BSUID de WhatsApp; debe tratarse como identificador
  sensible no concedido.
- La consulta literal de A-11.12 con `customer_id` fallaría hoy por columna inexistente; ya fue
  corregida.
- `customer_id` y `hold_expires_at` se añaden en `migrations_pg/010_customer_identity.sql:226-229`.
- 010 no está autorizada.

### 8.3 Recomendación técnica

- Fase actual: verificar solo columnas existentes. Todas las no concedidas deben dar `FALSE`,
  incluida `external_customer_id`.
- Fase posterior a 010: verificar `customer_id` y `hold_expires_at`; ambas deben dar `FALSE`.
- No ejecutar la consulta de 010 antes de que las columnas existan.
- Reauditar grants, `pg_default_acl` y funciones `SECURITY DEFINER` después de 010/011.
- Las consultas A–G usan solo columnas existentes; no requieren `customer_id` ni
  `hold_expires_at`.

### 8.4 Riesgo residual

**Medio si se omite.** Una verificación incompleta puede dejar `external_customer_id` fuera del
control de PII o fallar por columnas inexistentes. Si 010 se aplica después, los grants y la
verificación deben repetirse; no se presume que sigan siendo válidos.

### 8.5 Decisión recomendada

**Aceptar D5.** Verificación en dos fases, con `external_customer_id` en la fase actual y
`customer_id`/`hold_expires_at` solo después de 010. No aplicar 010 como parte de A/B.

### 8.6 Autorización requerida

- **A:** verificación de privilegios efectivos y PII.
- **B:** no aplica.
- **010:** autorización expresa del propietario, separada y no otorgada.
- **D:** no aplica aún.

---

## 9. Cuadro de cierre

| ID | Decisión | Estado | Autorización |
|---|---|---|---|
| D1 | `PUBLIC CONNECT`: no revocar; aislar por HBA con allow + reject | Recomendación cerrada; aceptación del propietario pendiente | B obligatoria; A para grants explícitos; C no propuesta |
| D2 | `PUBLIC TEMP`: aceptar con controles; C solo si “sin TEMP” | Recomendación cerrada; aceptación del propietario pendiente | A para límites/settings; C solo si se revoca |
| D3 | `business_id`: aceptar como identificador interno con control, o retirar D/G | Recomendación cerrada; aceptación del propietario pendiente | A para grant por columna; DDL separada si se elige vista/función |
| D4 | Pool dedicado, un proceso, `max_size<=2`, timeout, backoff | Recomendación cerrada | A para `CONNECTION LIMIT`; operativa separada para pool/DSN |
| D5 | Verificación PII en dos fases, con `external_customer_id` | Recomendación cerrada | A para verificación; 010 separada y no autorizada |

**Las cinco decisiones quedan cerradas documentalmente. Ninguna se declara aceptada por el
propietario ni ejecutada.**

---

## 10. Verificación de las consultas A–G

Las consultas A–G de `docs/audits/IDENTIDAD_CLIENTES_A119_DISENO_METRICAS_RO.md` §6 se mantienen.
No se ejecutaron en A-11.15.

| Consulta | Columnas/tablas | Devuelve | PII | `business_id` devuelto |
|---|---|---|---|---|
| A | Catálogo, `pg_settings`, `pg_stat_activity` | Identidad, tamaño, parámetros, conexiones | No | No |
| B | `appointments.status`, tamaños | Total, tamaño, distribución por estado | No | No |
| C | `appointments.created_at`, `status` | Distribución temporal y totales | No | No |
| D | `status`, `business_id`, `appointment_date`, `appointment_time`, `resource_id` | Duplicados agregados | No | No |
| E | Catálogo de índices | Índices de `appointments` | No | No |
| F | `schema_migrations.version/name/checksum/applied_at` | Versión y estado de 010 | No | No |
| G | `business_id` | Distribución agregada por comercio | No | No |

Comprobaciones:

- Ninguna devuelve `customer_name`, `phone`, `customer_email`, `external_customer_id`,
  `management_token_hash`, `idempotency_key`, `id`, `service`, `appointment_end` ni `duration`.
- D y G no devuelven `business_id`; solo lo usan para agrupar.
- G requiere `SELECT (business_id)`; si D3 se rechaza, G y D salen del alcance.
- A–G usan nombres calificados `public.*` y transacción `READ ONLY`.
- No se ejecuta `EXPLAIN ANALYZE` en producción.

La autorización A incluye el SQL exacto de A–G y las verificaciones; la autorización B no ejecuta
métricas.

---

## 11. Control obligatorio de `business_id`

El control no es “D/G no lo devuelven”. El control es que el privilegio de columna permite
consultarlo directamente:

```sql
-- Verificación de privilegio (solo después de A).
SELECT has_column_privilege(
    'turnobot_metrics_ro',
    'public.appointments',
    'business_id',
    'SELECT'
) AS business_id_select;
```

Esperado: `TRUE` si D3 se acepta.

```sql
-- Prueba de exposición directa, solo en entorno aislado con los mismos grants.
SELECT business_id FROM public.appointments LIMIT 1;
```

Esperado: la consulta funciona si se concedió `SELECT (business_id)`. No ejecutarla en producción
como extracción; en producción solo se autorizan A–G.

Si el propietario no acepta esta exposición, se debe omitir `business_id` del grant y retirar D/G.
La vista/función agregada es una fase separada con autorización DDL; no se implementa aquí.

---

## 12. Verificación PII

### 12.1 Fase actual (sin 010)

Todas las columnas no concedidas deben dar `FALSE`; las concedidas, `TRUE`. No consultar
`customer_id` ni `hold_expires_at` hasta que existan.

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

Esperado: todas `FALSE`.

### 12.2 Fase posterior a 010

Solo después de que existan las columnas:

```sql
SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_id', 'SELECT')     AS customer_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'hold_expires_at', 'SELECT') AS hold_expires_at;
```

Esperado: ambas `FALSE`. Si 010 no está aplicada, no ejecutar esta consulta.

---

## 13. Riesgos residuales consolidados

| # | Riesgo | Severidad | Control | Aceptación |
|---|---|---|---|---|
| 1 | `PUBLIC CONNECT` permite otras bases si B falla o se ordena mal | Media/Alta | HBA allow + reject, pruebas negativas, reversión | Explícita; B obligatoria |
| 2 | `PUBLIC TEMP` permite objetos temporales y consumo de recursos | Media | `CONNECTION LIMIT`, pool, timeouts, `temp_file_limit`, supervisión | Explícita; C si “sin TEMP” |
| 3 | `default_transaction_read_only` es reversible por el rol | Media | No usarlo como frontera; grants por columna; auditoría | Explícita |
| 4 | `business_id` visible individualmente | Baja/Media | D/G solo agregados; control directo; alternativa retirar D/G | Explícita; D3 |
| 5 | `services/metrics.py` requiere PII y no es compatible | Alta si se repunta | Proceso separado; no reutilizar panel/pool | D4 |
| 6 | Pool por defecto `max_size=10` supera `CONNECTION LIMIT 5` | Alta operativa | Pool dedicado `max_size<=2`; un proceso | D4 |
| 7 | HBA mal editado puede bloquear conexiones | Media | Respaldo, `pg_hba_file_rules`, recarga, reversión | B |
| 8 | TLS `require` no verifica identidad del servidor | Baja/Media | `verify-full` si es posible; aceptar `require` por escrito | Explícita |
| 9 | Rol puede cambiar timeouts de sesión | Baja | Grants como frontera; monitoreo; no confiar en GUC | Explícita |
| 10 | Varios procesos agotan conexiones | Media | Un proceso; límite agregado <=5; alertas | Operativa |
| 11 | 010/011/012 agregan columnas o funciones | Media | Reauditar grants y `SECURITY DEFINER` después de cada migración | Antes de migrar |
| 12 | `pg_default_acl` o grants futuros amplían acceso | Media | Revisar `pg_default_acl` y `role_column_grants` | Periódica |
| 13 | Sin RLS, la protección depende de grants | Media | No conceder tabla completa; verificar columnas; reauditar | Diseño |
| 14 | `pg_temp` implícito puede eclipsar tablas no calificadas | Baja | Consultas con `public.`; no crear objetos temporales | D4 |

Los 14 riesgos de A-11.14 §7 se mantienen; esta tabla consolida los principales. No se elimina
ninguno por el cierre documental de D1–D5.

---

## 14. Separación A/B/C/D y orden

### 14.1 Autorización A — rol y permisos

Incluye A1 y A2:

- A1: crear `turnobot_metrics_ro` `NOLOGIN` con atributos seguros, `CONNECTION LIMIT 5`, grants
  explícitos, `SELECT` por columna y settings por rol/base, incluido `temp_file_limit`.
- A2: contraseña SCRAM, `.pgpass` `0600` y `ALTER ROLE ... LOGIN` solo con B verificado.

No incluye HBA, cambios en `PUBLIC`, configuración global, migraciones ni pool/DSN operativo.

### 14.2 Autorización B — `pg_hba.conf` y recarga

Incluye respaldo, bloque HBA, validación, recarga controlada, pruebas de conexión y reversión. No
incluye rol, grants, contraseña, `PUBLIC` ni migraciones. Se detalla en
`docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md`.

### 14.3 Autorización C — `PUBLIC`/global

No propuesta. Solo para revocar `CONNECT`/`TEMP` a `PUBLIC`, cambiar `ssl`, `listen_addresses`,
`password_encryption` o timeouts globales. Requiere análisis de impacto y plan de reversión.

### 14.4 Autorización D — revocación

`NOLOGIN`, terminación de sesiones, revocación de columnas antes de tabla, `RESET ALL`, retiro de
HBA, `.pgpass`/DSN y `DROP ROLE` solo tras verificar cero sesiones, cero grants y cero
dependencias. No usar `DROP OWNED BY` como atajo.

### 14.5 Orden recomendado

1. Revalidar A-11.13 antes de cualquier cambio.
2. Obtener aceptación de D1–D5 y autorizaciones A/B separadas.
3. A1: rol `NOLOGIN`, grants y settings; verificar.
4. B: HBA allow + reject, validar y recargar; probar conexiones.
5. A2: contraseña y `LOGIN` solo con B verificado.
6. Verificar privilegios, ejecutar A–G en solo lectura y pruebas negativas en entorno aislado.
7. Implementar pool/DSN dedicado como paso operativo separado.
8. Monitorear; si se revoca, ejecutar D.

**Ninguna autorización A/B permite aplicar 010/011/012.**

---

## 15. No ejecutado y no autorizado

- No se conectó a producción.
- No se ejecutó SQL.
- No se creó `turnobot_metrics_ro`.
- No se generó ni guardó contraseña.
- No se otorgaron ni revocaron permisos.
- No se modificó `pg_hba.conf`, `postgresql.conf` ni se recargó PostgreSQL.
- No se configuró `TURNOBOT_METRICS_PG_URL`, `.pgpass` ni pool.
- No se aplicaron 010, 011 ni 012.
- No se modificó AWS, IAM, SSM, EC2, S3 ni backups.
- No se modificaron archivos rastreados.
- No se hizo commit ni push.
- A/B no están autorizadas; C no se propone; D no aplica aún.

---

## 16. Dictamen

**LISTO PARA AUTORIZAR A Y B POR SEPARADO.**

Condiciones:

- El propietario acepta D1–D5, o retira D/G si no acepta `business_id`, o abre C si exige “sin
  `CONNECT`/`TEMP`”.
- B se aplica antes de habilitar `LOGIN` (A2) y se valida con `pg_hba_file_rules` y pruebas
  negativas.
- A1 se aplica con `NOLOGIN`; A2 solo después de B verificado.
- La evidencia de A-11.13 se revalida antes de ejecutar A/B.
- 010/011/012 siguen fuera de alcance y no autorizadas.
- El pool/DSN dedicado es un paso operativo separado.

Si el propietario no acepta los riesgos residuales o no autoriza B, el dictamen debe cambiar a
**REQUIERE CORRECCIONES ANTES DE CUALQUIER AUTORIZACIÓN**. No se declara el rol habilitado ni
producción modificada.

---

## 17. Estado de Git y archivos

**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`

- Archivos rastreados modificados: **ninguno**.
- Archivos nuevos no rastreados de A-11.15:
  - `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md`
  - `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md`
  - `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md`
- Archivos no rastreados previos: A-11.10–A-11.14, documentación/manuales y utilidades locales;
  no se modificaron en esta fase.
- Commit/push: **no realizados**.
- Producción/AWS: **sin cambios**.

**A-11 permanece ABIERTO.**
