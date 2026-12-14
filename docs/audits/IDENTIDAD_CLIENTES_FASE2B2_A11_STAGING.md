# Identidad de Clientes — Fase A-11.1: Auditoría y Medición de Índices PostgreSQL

**Fecha:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**HEAD auditado:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**CI del commit:** SUCCESS (ejecución 48561854229)
**Alcance:** auditoría, diagnóstico y preparación de runbook para A-11 (índices PostgreSQL de
Customer Identity). No se modifica código, SQL, runner ni configuración. No se ejecuta DDL. No se
toca producción.

**Etiquetas usadas en todo el documento:**

| Etiqueta | Significado |
|---|---|
| **Hecho verificado** | Comprobado en el código o las migraciones del repositorio. |
| **Medición real** | Obtenida de una ejecución contra una base claramente identificada como staging. |
| **Inferencia** | Deducción razonada a partir de los hechos, no ejecutada ni medida. |
| **Recomendación** | Propuesta técnica sujeta a aprobación. |
| **Decisión pendiente** | Requiere aprobación de producto, operaciones o DBA; no se decide aquí. |

---

## 1. Resumen ejecutivo

- **A-11 sigue abierto.** No se pudo medir nada: no existe una conexión explícitamente configurada
  como `TURNOBOT_STAGING_PG_URL` en este entorno, y las reglas de la tarea prohíben usar
  `DATABASE_URL`, `TURNOBOT_PG_URL` o la base efímera de CI como sustituto. **Hecho verificado.**
- La mayor parte de los índices de las migraciones 010 y 012 son sobre **tablas nuevas que nacen
  vacías**, por lo que su construcción es barata. **Inferencia.**
- El riesgo real se concentra en tres índices sobre **tablas preexistentes con datos**:
  `unique_confirmed_appointment_slot` (recreado), `idx_appointments_pending_hold`,
  `idx_appointments_business_customer_date` sobre `appointments`, y `idx_audit_log_actor` sobre
  `audit_log`. **Hecho verificado.**
- **Principal riesgo:** el `DROP INDEX` + `CREATE UNIQUE INDEX` de `unique_confirmed_appointment_slot`
  dentro de la migración 010 deja `appointments` **indisponible para lecturas y escrituras** durante
  toda la construcción del índice (el `ACCESS EXCLUSIVE` del `DROP` se retiene hasta el `COMMIT`). Un
  runbook posterior a 010 **no** evita ese bloqueo. **Hecho verificado + Inferencia.**
- **Recomendación preliminar:** **I0** (ventana de mantenimiento) para la **primera** aplicación de
  010, **I2** (runbook de índices concurrentes) para mantenimiento futuro, e **I1** (runner con
  sentencias no transaccionales) como mejora posterior, sujeta a medición. **Ninguna opción está
  aprobada definitivamente.** **Recomendación condicional.**
- **Timeouts:** la sesión del runner hereda `lock_timeout=5s` y `statement_timeout=30s`, que pueden
  cancelar la migración 010 por contención de locks o por una construcción de índice superior a 30 s.
  Una ventana de mantenimiento **no** elimina estos límites. **Hecho verificado + Inferencia.**

---

## 2. Inventario de índices (010 y 012)

### 2.1 Migración 010 (`migrations_pg/010_customer_identity.sql`)

| # | Índice | Tabla | Columnas / expresión | UNIQUE | Parcial | Tabla | Concurrente | Riesgo |
|---|---|---|---|---|---|---|---|---|
| 1 | `idx_customers_status` | `customers` | `status` | No | No | Nueva | No | Bajo |
| 2 | `uq_customer_channels_active` | `customer_channels` | `channel, normalized_value` | Sí | Sí (`status='active' AND is_shared=FALSE`) | Nueva | No | Bajo |
| 3 | `idx_customer_channels_customer` | `customer_channels` | `customer_id, channel` | No | No | Nueva | No | Bajo |
| 4 | `uq_business_customers_customer` | `business_customers` | `business_id, customer_id` | Sí | Sí (`customer_id IS NOT NULL`) | Nueva | No | Bajo |
| 5 | `uq_business_customers_provisional` | `business_customers` | `business_id, provisional_phone_e164` | Sí | Sí (`customer_id IS NULL`) | Nueva | No | Bajo |
| 6 | `idx_business_customers_business_status` | `business_customers` | `business_id, link_status` | No | No | Nueva | No | Bajo |
| 7 | `uq_contact_verifications_active` | `contact_verifications` | `channel, destination_normalized, purpose, COALESCE(business_id,0)` | Sí | Sí (`status='pending'`) | Nueva | No | Bajo |
| 8 | `idx_contact_verifications_customer` | `contact_verifications` | `customer_id, status` | No | No | Nueva | No | Bajo |
| 9 | `idx_contact_verifications_expiry` | `contact_verifications` | `status, expires_at` | No | No | Nueva | No | Bajo |
| 10 | `idx_customer_sessions_customer` | `customer_sessions` | `customer_id, revoked_at` | No | No | Nueva | No | Bajo |
| 11 | `idx_customer_sessions_expiry` | `customer_sessions` | `idle_expires_at` | No | Sí (`revoked_at IS NULL`) | Nueva | No | Bajo |
| 12 | `idx_trusted_devices_customer` | `trusted_devices` | `customer_id, revoked_at` | No | No | Nueva | No | Bajo |
| 13 | `idx_customer_consents_customer` | `customer_consents` | `customer_id, purpose` | No | No | Nueva | No | Bajo |
| 14 | `idx_customer_consents_business` | `customer_consents` | `business_id, purpose` | No | No | Nueva | No | Bajo |
| 15 | `uq_identity_backfill_issue` | `identity_backfill_issues` | `business_id, COALESCE(appointment_id,0), raw_phone, reason` | Sí | No | Nueva | No | Bajo |
| 16 | `idx_identity_backfill_issues_status` | `identity_backfill_issues` | `status, business_id` | No | No | Nueva | No | Bajo |
| 17 | `idx_appointments_business_customer_date` | `appointments` | `business_id, customer_id, appointment_date` | No | Sí (`customer_id IS NOT NULL`) | **Preexistente** | **Sí** | **Alto** |
| 18 | `idx_appointments_pending_hold` | `appointments` | `hold_expires_at` | No | Sí (`status='pending_verification'`) | **Preexistente** | **Sí** | **Alto** |
| 19 | `unique_confirmed_appointment_slot` | `appointments` | `business_id, appointment_date, appointment_time, COALESCE(resource_id,-1)` | Sí | Sí (`status IN ('confirmed','pending_verification')`) | **Preexistente** | **Sí (crítico)** | **Crítico** |
| 20 | `idx_audit_log_actor` | `audit_log` | `actor_type, actor_id, created_at` | No | No | **Preexistente** | **Sí** | **Medio/Alto** |

**Hecho verificado:** los índices 1–16 son sobre tablas creadas en la propia migración 010; los
índices 17–19 sobre `appointments` y el 20 sobre `audit_log`, todas preexistentes.

### 2.2 Migración 012 (`migrations_pg/012_customer_identity_enabled.sql`)

| # | Índice | Tabla | Columnas | UNIQUE | Parcial | Tabla | Concurrente | Riesgo |
|---|---|---|---|---|---|---|---|---|
| 21 | `idx_business_settings_identity_enabled` | `business_settings` | `customer_identity_enabled` | No | Sí (`= TRUE`) | **Preexistente** | Evaluable | Bajo/Medio |

**Hecho verificado:** `business_settings` es preexistente, pero el índice es parcial y filtra por una
columna nueva que nace `FALSE` para todas las filas; el número de entradas del índice será mínimo al
crearse. **Inferencia:** el costo de construcción es proporcional al tamaño de `business_settings`
(una fila por comercio), típicamente pequeño.

### 2.3 Tablas preexistentes que requieren atención

| Tabla | Índices de 010/012 | Riesgo |
|---|---|---|
| `appointments` | 17, 18, 19 | **Crítico** (19), **Alto** (17, 18) |
| `audit_log` | 20 | **Medio/Alto** |
| `business_settings` | 21 | Bajo/Medio |

---

## 3. Análisis crítico de `appointments` y `unique_confirmed_appointment_slot`

### 3.1 Definiciones

**Hecho verificado** — definición original en `migrations_pg/001_initial_schema.sql:170-172`:

```sql
CREATE UNIQUE INDEX unique_confirmed_appointment_slot
ON appointments (business_id, appointment_date, appointment_time, COALESCE(resource_id, -1))
WHERE status = 'confirmed';
```

**Hecho verificado** — definición nueva en `migrations_pg/010_customer_identity.sql:239-248`:

```sql
DROP INDEX IF EXISTS unique_confirmed_appointment_slot;

CREATE UNIQUE INDEX unique_confirmed_appointment_slot
ON appointments (
    business_id,
    appointment_date,
    appointment_time,
    COALESCE(resource_id, -1)
)
WHERE status IN ('confirmed', 'pending_verification');
```

### 3.2 Diferencias

- **Columnas/expresión:** idénticas (`business_id, appointment_date, appointment_time,
  COALESCE(resource_id, -1)`). **Hecho verificado.**
- **Predicado:** el antiguo solo cubría `status = 'confirmed'`; el nuevo cubre además
  `status = 'pending_verification'`. El conjunto indexado es un **superconjunto** del anterior.
  **Hecho verificado.**
- **Consecuencia:** si ya existen turnos con `status = 'pending_verification'` que colisionan en
  (comercio, fecha, hora, recurso) con un `confirmed` (o entre sí), la creación del índice UNIQUE
  **fallará por violación de unicidad**. **Inferencia.**

### 3.3 Qué ocurre al ejecutar `DROP INDEX` + `CREATE UNIQUE INDEX` dentro de la migración

**Hecho verificado sobre el runner (`database/pg_migrator.py:412-433`):** cada migración se
ejecuta dentro de **una única transacción**; las sentencias `BEGIN/COMMIT/ROLLBACK` del archivo se
descartan; si una sentencia falla, se hace `rollback` de **toda** la migración y no se registra la
versión.

Consecuencias:

- **Bloqueos y disponibilidad de `appointments`.**
  - `DROP INDEX` (sin `CONCURRENTLY`) obtiene un lock **`ACCESS EXCLUSIVE`** sobre `appointments`,
    que **impide tanto lecturas como escrituras** concurrentes (SELECT, INSERT, UPDATE, DELETE).
    **Hecho verificado (semántica de PostgreSQL).**
  - `CREATE UNIQUE INDEX` (no concurrente) obtiene un lock **`SHARE`**, que **permite lecturas**
    (SELECT) pero **bloquea escrituras** (INSERT/UPDATE/DELETE) mientras se construye.
    **Hecho verificado (semántica de PostgreSQL).**
  - Como ambas sentencias corren dentro de la **misma transacción** de la migración 010, el
    `ACCESS EXCLUSIVE` del `DROP` se mantiene hasta el `COMMIT` o `ROLLBACK` final. Por lo tanto,
    durante toda la construcción posterior del índice único, `appointments` queda **indisponible
    también para lecturas** (no solo para escrituras), a diferencia de lo que ocurriría con un
    `CREATE INDEX` normal aislado. **Inferencia.**
  - Ambos locks se mantienen hasta el `COMMIT` final de la migración. **Hecho verificado (runner) +
    Inferencia.**
- **Sin ventana visible de desprotección.** Como todo ocurre en una transacción, otras sesiones no
  ven el estado intermedio (sin índice) y el DDL es atómico. **Inferencia.**
- **Si la creación falla** (p. ej. duplicados), toda la migración 010 hace rollback: el índice antiguo
  se restaura y no se registra la versión. Esto **protege** contra una ventana sin unicidad, pero
  implica que 010 no avanza hasta resolver los duplicados. **Hecho verificado (runner) + Inferencia.**
- **Duración.** El tiempo de bloqueo de escrituras equivale al tiempo de construcción del índice sobre
  `appointments`, que depende del volumen real. **Inferencia.** No hay medición disponible.

### 3.3.1 Secuencia y comportamiento ante fallo (creación normal)

**Hecho verificado (runner) + Inferencia (PostgreSQL):** la secuencia dentro de 010 es:

1. `DROP INDEX IF EXISTS unique_confirmed_appointment_slot`.
2. `CREATE UNIQUE INDEX unique_confirmed_appointment_slot`.
3. (resto de sentencias de 010: `ALTER TABLE`, índices sobre tablas nuevas, etc.).
4. `INSERT` en `schema_migrations` (misma transacción).
5. `COMMIT` si todo tuvo éxito; `ROLLBACK` ante cualquier excepción (`_execute`,
   `database/pg_migrator.py:412-433`).

Si falla la construcción del índice (duplicados, timeout, lock):

- Se revierte **todo** 010, incluido el `DROP INDEX`: el índice anterior
  (`status = 'confirmed'`) queda restaurado por el rollback.
- La migración **no** aparece como aplicada en `schema_migrations` (la inserción está en la misma
  transacción y nunca se confirma).
- El operador puede verificar tras el fallo que la versión 010 sigue pendiente y que
  `unique_confirmed_appointment_slot` existe con su definición previa.

**Diferencia con `CREATE INDEX CONCURRENTLY`:** no puede ejecutarse dentro de una transacción, por lo
que no es válido para el runner actual. Además, **no es atómico**: si falla, deja un índice inválido
(`indisvalid = false`) que debe eliminarse manualmente; no revierte automáticamente como la creación
normal. Por eso la creación normal de 010, aunque bloquea, es más fácil de razonar ante un fallo:
rollback limpio.

### 3.4 Cómo evitar duplicados antes de crear el índice

**Recomendación:** ejecutar primero un `EXPLAIN` (sin `ANALYZE`) para estimar costo y luego la
consulta de duplicados, con exactamente la misma semántica del índice nuevo.

```sql
EXPLAIN
SELECT business_id, appointment_date, appointment_time, COALESCE(resource_id, -1) AS resource_key,
       COUNT(*) AS n
FROM appointments
WHERE status IN ('confirmed', 'pending_verification')
GROUP BY 1, 2, 3, 4
HAVING COUNT(*) > 1
ORDER BY n DESC;
```

Consulta real de duplicados (ejecutar solo tras el `EXPLAIN` y en una copia/staging, nunca en
producción):

```sql
SELECT business_id, appointment_date, appointment_time, COALESCE(resource_id, -1) AS resource_key,
       COUNT(*) AS n
FROM appointments
WHERE status IN ('confirmed', 'pending_verification')
GROUP BY 1, 2, 3, 4
HAVING COUNT(*) > 1
ORDER BY n DESC;
```

**Nota de costo:** el índice parcial antiguo (`status='confirmed'`) no cubre las filas
`pending_verification`, por lo que el planificador probablemente elija un escaneo secuencial con
agregación. Su costo crece con el tamaño de `appointments`; por eso se debe evaluar primero con
`EXPLAIN`. **Inferencia.**

**Semántica exacta exigida:** el preflight debe agrupar **exactamente** por `business_id`,
`appointment_date`, `appointment_time`, `COALESCE(resource_id, -1)` y filtrar
`status IN ('confirmed', 'pending_verification')`; cualquier otra semántica no demuestra la ausencia de
duplicados que romperían el índice nuevo. **Hecho verificado** (coincide con
`migrations_pg/010_customer_identity.sql:241-248`).

**Riesgo de carrera:** si el preflight se ejecuta mientras siguen entrando escrituras, un turno
nuevo puede crear un duplicado **después** de la consulta y **antes** de construir el índice; entonces
el índice fallaría igual. **Inferencia.**

**Exigencia para I0:** la suspensión de escrituras sobre `appointments` debe mantenerse **desde el
preflight hasta la finalización y validación** de la migración (no reabrir escrituras entre ambos
pasos). El preflight contra producción **no** se ejecuta en esta tarea.

---

## 4. Análisis del runner de migraciones

**Hechos verificados (`database/pg_migrator.py`):**

- **Transacción:** cada migración se aplica en su propia transacción (`_execute`, líneas 412-433).
  Se ejecutan las sentencias y luego `INSERT` en `schema_migrations`, todo en la misma transacción,
  con un único `commit`; ante error, `rollback` y la versión no queda registrada.
- **Registro:** tabla `schema_migrations(version, name, checksum, applied_at)` (líneas 74-82).
- **Checksums:** `_checksum` usa SHA-256 sobre el contenido del archivo (línea 125). `_verify_applied`
  detecta checksum cambiado de una migración ya aplicada y falla (líneas 272-305). **Implicación:**
  editar una migración histórica rompe la validación en cualquier entorno donde ya esté registrada.
- **Fallos y rollback:** `_execute` revierte la transacción completa de la migración fallida.
- **Advisory lock:** `_acquire_lock` usa `pg_try_advisory_lock` con reintentos acotados (60 s por
  defecto, líneas 355-374); `_release_lock` libera el lock de sesión de forma best-effort
  (líneas 377-397). La clave comparte el espacio del bootstrap (`_PG_SCHEMA_BOOTSTRAP_LOCK`,
  `database/database.py:19`).
- **Sentencias fuera de transacción:** **el runner no lo permite hoy**. Descarta `BEGIN/COMMIT/ROLLBACK`
  y ejecuta todo dentro de su transacción. `CREATE INDEX CONCURRENTLY` fallaría por ejecutarse dentro
  de un bloque de transacción (restricción de PostgreSQL).
- **Timeouts:** `run_migrations` abre `psycopg.connect(normalized)` y **llama a
  `configure_pg_session(conn)` antes de `apply_pending_migrations`** (`database/pg_migrator.py:514-516`).
  `configure_pg_session` fija en la sesión `lock_timeout = '5s'` y `statement_timeout = '30s'`
  (`database/pg_pool.py:71-77, 89-106`). Por lo tanto, **esos límites aplican también a la conexión
  del runner** y a cada sentencia de las migraciones. **Hecho verificado.**

### 4.1 Alternativas

| Opción | Descripción | Ventajas | Riesgos |
|---|---|---|---|
| **I0** | Ventana de mantenimiento; se aplican 010/011/012 con los índices normales. | Simple, sin cambios de runner. | Bloquea escrituras sobre `appointments`/`audit_log` durante la construcción; requiere ventana medida y backup previo. |
| **I1** | Extender el runner para ejecutar sentencias no transaccionales (autocommit) y admitir `CONCURRENTLY`. | Sin bloqueo prolongado; automatizable a futuro. | Cambio de infraestructura de migraciones; un `CONCURRENTLY` fallido deja índice inválido; requiere pruebas propias. |
| **I2** | Runbook operativo: índices concurrentes aplicados fuera del runner, con verificación posterior. | Sin cambios de código; control explícito. | Proceso manual; deriva entre entornos; **no resuelve el `CREATE UNIQUE INDEX` que ya está dentro de 010**. |

### 4.2 Punto crítico: el bloqueo ocurre dentro de 010

**Hecho verificado:** el `DROP INDEX` + `CREATE UNIQUE INDEX` de `unique_confirmed_appointment_slot`
está en el cuerpo de 010 (`migrations_pg/010_customer_identity.sql:239-248`), que el runner ejecuta en
una transacción. Un runbook posterior a 010 **no** evita ese bloqueo: cuando 010 se aplique, el
bloqueo ya habrá ocurrido.

**Cómo resolverlo sin cambiar todavía el runner ni editar migraciones históricas:**

1. **Determinar primero si 010 ya fue aplicada en algún entorno.** Si está registrada en
   `schema_migrations` con su checksum, **no puede editarse** sin romper la validación (sección 4).
   **Hecho verificado.**
2. **Primera aplicación (entorno nuevo):** aplicar 010 en una **ventana de mantenimiento (I0)**,
   con backup previo, preflight de duplicados y medición sobre una copia representativa. El bloqueo
   se acepta una sola vez.
3. **Mantenimiento futuro** de ese índice (recreaciones, reindex): usar **I2** con `CONCURRENTLY`
   fuera del runner.
4. **Mejora de runner (I1):** evaluar después, con evidencia, para futuras migraciones que requieran
   operaciones no transaccionales.
5. **Alternativa a evaluar (no implementada):** una migración **nueva** posterior que cree un índice
   equivalente con `CONCURRENTLY` fuera del runner y luego elimine el antiguo en ventana corta;
   requiere aprobación y no se edita nada histórico. **Recomendación sujeta a decisión.**

**No se asume que la migración histórica pueda editarse.** La decisión de tocar checksums depende de
los registros persistidos en cada entorno y no se toma aquí. **Decisión pendiente.**

### 4.3 Impacto de los timeouts en la migración 010

**Hecho verificado:** la sesión del runner tiene `lock_timeout = 5s` y `statement_timeout = 30s`
(`database/pg_pool.py:71-77`, aplicados vía `configure_pg_session` en
`database/pg_migrator.py:515`).

**Diferencia entre ambos límites:**

- `lock_timeout` acota **cuánto se espera para adquirir un lock**, no la duración de la sentencia. Si
  `DROP INDEX` o `CREATE INDEX` no pueden obtener su lock en 5 s (porque otra sesión tiene una
  transacción abierta sobre `appointments`), PostgreSQL cancela la sentencia con `LockNotAvailable`
  (55P03). **Hecho verificado (semántica de PostgreSQL).**
- `statement_timeout` acota **la duración total de la sentencia**, incluida la construcción del
  índice. Si `CREATE UNIQUE INDEX` tarda más de 30 s, PostgreSQL lo cancela (57014 `query_canceled`).
  **Hecho verificado (semántica de PostgreSQL).**

**Riesgos para 010:**

- **`lock_timeout=5s`:** en una base con tráfico, el `DROP INDEX` (que requiere `ACCESS EXCLUSIVE`
  sobre `appointments`) puede no obtener el lock en 5 s si existe cualquier transacción activa que
  lea o escriba esa tabla → la migración falla y hace rollback.
- **`statement_timeout=30s`:** si la construcción del índice UNIQUE sobre `appointments` supera 30 s
  por volumen, la sentencia se cancela → rollback completo de 010. En una ventana de mantenimiento
  con tablas grandes, 30 s puede ser insuficiente. **Inferencia** (no hay medición).

**Por qué la ventana de mantenimiento no elimina estos límites:** una ventana reduce la contención
(ayuda al `lock_timeout`), pero **no** amplía el `statement_timeout`. El índice seguirá cancelándose
a los 30 s aunque no haya nadie escribiendo. Por eso la ventana debe ir acompañada de una
configuración de timeouts adecuada.

**Configuración controlada que necesitaría una futura ejecución de mantenimiento (no implementada):**

- Aplicar la migración desde una sesión dedicada con valores explícitos, por ejemplo
  `SET statement_timeout = '0'` o un valor medido holgado, y `lock_timeout` razonable para no quedar
  esperando indefinidamente un lock.
- Mantener `lock_timeout` acotado (no ilimitado): evita colas de locks prolongadas.
- Justificar cada valor con mediciones reales de la sección 8, no con supuestos.

**No se recomienda eliminar los timeouts globales** (protegen la aplicación) **ni fijar valores
ilimitados**. La configuración específica de sesión para migraciones largas es una **Recomendación**
sujeta a medición y aprobación; no se implementa.

### 4.4 Coordinación mediante advisory lock (para la futura estrategia I2)

**Hecho verificado:** el runner adquiere un advisory lock **exclusivo de sesión** con clave
`_PG_SCHEMA_LOCK` (`database/pg_migrator.py:355-374`, vía `pg_try_advisory_lock`), que comparte la
clave del bootstrap (`_PG_SCHEMA_BOOTSTRAP_LOCK`, `database/database.py:19`); el bootstrap usa
`pg_advisory_xact_lock` **exclusivo de transacción** con la misma clave
(`database/database.py:372`).

#### 4.4.1 Semántica de los advisory locks (PostgreSQL 16)

Un advisory lock se define por **cuatro dimensiones independientes**:

1. **Espacio e identificador de la clave.** El identificador puede construirse con **una clave
   `BIGINT`** (`pg_advisory_lock(bigint)`) o con **dos claves `INTEGER`**
   (`pg_advisory_lock(int, int)`). Ambos **espacios de claves son independientes**: un lock sobre
   `(1)` como bigint no colisiona con `(0, 1)` como par de enteros. Dentro de un mismo espacio, la
   clave identifica el recurso. **Hecho verificado (semántica de PostgreSQL).**
2. **Modo de bloqueo: compartido o exclusivo.** Los bloqueos **compartidos**
   (`pg_advisory_lock_shared`) **no se excluyen entre sí**: varios procesos pueden tenerlo a la vez.
   Para garantizar **serialización**, los procesos deben adquirir modos **incompatibles**; lo
   habitual es el modo **exclusivo** (`pg_advisory_lock`), que no coexiste con otro exclusivo ni con
   uno compartido sobre la misma clave. **Hecho verificado (semántica de PostgreSQL).**
3. **Duración: sesión o transacción.** Los locks de **sesión** (`pg_advisory_lock`) se mantienen
   hasta liberarlos explícitamente o cerrar la sesión; los de **transacción**
   (`pg_advisory_xact_lock`) se liberan al `COMMIT`/`ROLLBACK`. **Ambas duraciones se coordinan entre
   sí sobre el mismo identificador y modo**: un lock de sesión y uno de transacción sobre la misma
   clave exclusiva se excluyen mutuamente. **No es obligatorio que ambos procesos usen la misma
   modalidad de duración** para coordinarse. **Hecho verificado (semántica de PostgreSQL).**
4. **Alcance: base de datos.** Los advisory locks de PostgreSQL tienen alcance **dentro de una base
   de datos específica**; **no** son bloqueos globales para todo el servidor PostgreSQL. Dos sesiones
   conectadas a **bases de datos diferentes** del mismo servidor **no se bloquean entre sí** aunque
   usen el mismo identificador de advisory lock. Por eso, para que la coordinación entre bootstrap y
   migrador funcione, ambos deben conectarse a la **misma base de datos**, usar el **mismo espacio de
   claves e identificador** y adquirir **modos incompatibles**. **Hecho verificado (semántica de
   PostgreSQL).**

**Ejemplo del propio repositorio:** el bootstrap toma un lock **de transacción**
(`pg_advisory_xact_lock`) y el runner uno **de sesión** (`pg_try_advisory_lock`), ambos
**exclusivos**, sobre la **misma clave bigint** (`_PG_SCHEMA_BOOTSTRAP_LOCK`, variante de un
argumento) y dentro de la **misma base PostgreSQL**; por eso se serializan pese a la distinta
duración. Esta coordinación protege frente a ejecuciones concurrentes **dentro de esa base de
datos**, pero **no** coordina automáticamente operaciones realizadas en **otras bases del mismo
servidor**. **Hecho verificado.**

#### 4.4.2 Matices para la futura estrategia I2

- **Un advisory lock solo coordina procesos que coinciden en base de datos, espacio de clave,
  identificador y modo (incompatible).** Si una sesión manual usa otra base, otra clave, otra
  variante (`int, int` en vez de `bigint`) o un modo compartido, **no** se serializa con el migrador.
  **Hecho verificado (semántica de PostgreSQL) + Inferencia.**
- **No alcanza con que una sesión manual adquiera un advisory lock** si `pg_migrator` no adquiere
  ese **mismo** bloqueo: la exclusión mutua requiere que ambas partes participen de la coordinación.
  **Inferencia.**
- **La futura estrategia I2 deberá definir explícitamente:** el **identificador común** (clave y
  espacio), el **modo de bloqueo** (exclusivo para serializar) y su **duración** (sesión o
  transacción), asegurando que **tanto el procedimiento manual como el migrador** participen. También
  debe definir qué hacer si la espera supera el `lock_timeout`. **Decisión pendiente.**
- **`CREATE INDEX CONCURRENTLY` y `DROP INDEX CONCURRENTLY` no pueden ejecutarse dentro del bloque
  transaccional actual** del runner; requerirían una conexión/sesión fuera de la transacción de la
  migración. **Hecho verificado (restricción de PostgreSQL + runner).**
- **No se implementan todavía advisory locks ni se modifica el migrador.** **Recomendación.**

---

## 5. Evidencia de staging disponible

**Hecho verificado:** se buscó `TURNOBOT_STAGING_PG_URL` (variable de entorno y referencias en el
repositorio). No existe tal variable configurada en este entorno. Las menciones de "staging" en el
repositorio son de otras áreas (multimedia, backups, restauración) y no identifican una base
PostgreSQL de staging.

**Reglas respetadas:** no se usó `DATABASE_URL` ni `TURNOBOT_PG_URL` como sustituto; no se conectó a
producción; no se usó SSM; no se restauraron backups; no se creó infraestructura ni base de datos; no
se usó la base efímera de CI como sustituto de staging representativo.

**Conclusión:** **no existe un staging verificable**. La medición real queda **pendiente**.
**Medición real: ninguna.** Qué falta para medir: una base PostgreSQL identificada explícitamente como
staging (o una copia descartable restaurada con volumen representativo) y su cadena de conexión
configurada como `TURNOBOT_STAGING_PG_URL`.

---

## 6. Mediciones reales

**Ninguna.** No se dispone de staging verificable (sección 5). No se inventan métricas. Una vez
existente el staging, las consultas de la sección 7 permitirán obtenerlas de forma segura (solo
lectura).

---

## 7. Consultas de diagnóstico preparadas (solo lectura)

Para ejecutar en staging, dentro de una transacción `READ ONLY`, una vez identificado el entorno.

### 7.1 Verificación de entorno

```sql
BEGIN READ ONLY;
SELECT current_database(), current_user, version(), current_setting('transaction_read_only');
SHOW statement_timeout;
SET statement_timeout = '30s';
SELECT inet_server_addr(), inet_server_port();
```

### 7.2 Tamaño de tablas

```sql
SELECT relname,
       pg_size_pretty(pg_total_relation_size(relid)) AS total,
       pg_size_pretty(pg_relation_size(relid))      AS heap,
       n_live_tup, n_dead_tup, last_analyze, last_autoanalyze
FROM pg_stat_user_tables
WHERE relname IN ('appointments','audit_log','business_settings',
                  'customers','customer_channels','business_customers',
                  'contact_verifications','customer_sessions','trusted_devices',
                  'customer_consents','identity_backfill_issues')
ORDER BY pg_total_relation_size(relid) DESC;
```

**Nota:** `n_live_tup`/`n_dead_tup` son **estimaciones estadísticas**, no conteos exactos.

### 7.3 Tamaño y estado de índices

```sql
SELECT c.relname AS index_name,
       t.relname AS table_name,
       pg_size_pretty(pg_relation_size(c.oid)) AS index_size,
       i.indisunique, i.indisvalid, i.indisready,
       pg_get_indexdef(c.oid) AS definition
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
JOIN pg_class t ON t.oid = i.indrelid
WHERE t.relname IN ('appointments','audit_log','business_settings')
ORDER BY t.relname, pg_relation_size(c.oid) DESC;
```

```sql
SELECT relname AS index_name, idx_scan, idx_tup_read, idx_tup_fetch
FROM pg_stat_user_indexes
WHERE relname IN ('unique_confirmed_appointment_slot')
   OR relname LIKE 'idx_appointments%'
   OR relname LIKE 'idx_audit_log%';
```

**Restricciones respetadas:** no se ejecuta `CREATE INDEX`, `DROP INDEX`, `REINDEX`, `ALTER TABLE`,
`ANALYZE`, `VACUUM` ni DML; tampoco pruebas de carga ni agregaciones costosas.

---

## 8. Runbook de medición (para una copia descartable de staging)

Procedimiento para cuando exista una base de prueba descartable con volumen representativo. **No se
ejecuta en esta tarea.**

1. **Requisitos de la base de prueba.** Copia restaurada de staging (o dump representativo),
   descartable, aislada, con `TURNOBOT_STAGING_PG_URL` explícita; backup verificado antes de tocar.
2. **Verificar versión de PostgreSQL.** `SELECT version();` (debe ser la misma major que producción).
3. **Registrar volumen y tamaños.** `pg_total_relation_size`, conteo de filas de `appointments`,
   `audit_log` y tamaño de índices existentes (consultas 7.2/7.3).
4. **Preflight de duplicados** para el índice UNIQUE (sección 3.4). Si hay duplicados, detenerse.
5. **Medición de construcción normal.** En la copia: `\timing` + `CREATE UNIQUE INDEX ...` con la
   misma definición de 010; registrar duración y locks.
6. **Medición de construcción concurrente.** `CREATE UNIQUE INDEX CONCURRENTLY ...` fuera de
   transacción; registrar duración.
7. **Registrar duración, CPU, I/O y locks.** `pg_stat_activity`, `pg_locks`, `EXPLAIN (ANALYZE)` de la
   consulta de duplicados, y métricas del SO si están disponibles.
8. **Progreso.** Consultar `pg_stat_progress_create_index` durante la construcción.
9. **Verificación de estado.** Tras construir: `SELECT indisvalid, indisready FROM pg_index WHERE
   indexrelid = '<índice>'::regclass;` (ambos deben ser `true`).
10. **Recuperación ante `CONCURRENTLY` fallido (índices UNIQUE).** Antes de eliminar o recrear:
    - Inspeccionar `SELECT indisvalid, indisready, indisunique FROM pg_index WHERE indexrelid =
      '<índice>'::regclass;`. Un índice concurrente fallido suele quedar con `indisvalid = false`.
    - **Tener presente que un índice UNIQUE concurrente fallido puede seguir imponiendo unicidad**
      sobre las filas ya insertadas aunque figure inválido: eliminarlo es un paso deliberado con
      revisión previa.
    - Confirmar la definición real con `pg_get_indexdef('<índice>'::regclass)` antes de decidir.
    - **No asumir que `IF NOT EXISTS` garantiza que el índice existente sea el correcto:** si quedó un
      índice inválido con el mismo nombre, `IF NOT EXISTS` lo omite y no se corrige nada.
    - Documentar el fallo, eliminar el índice inválido y recrearlo; verificar `indisvalid` e
      `indisready = true` al final.
11. **Comparación de impacto.** Medir latencia de lecturas y bloqueos de escrituras bajo ambas
    estrategias (normal vs concurrente) en la copia.
12. **Criterios para elegir I0/I1/I2.** Con las mediciones: si el bloqueo normal cabe en una ventana
    aceptable → I0; si la ventana es inviable y se requiere automatizar → evaluar I1; si se prefiere
    operación manual controlada → I2.

**Advertencias documentadas:**
- `CREATE INDEX CONCURRENTLY` **no** puede ejecutarse dentro de un bloque de transacción.
- Su fallo puede dejar un índice **inválido** (`indisvalid = false`) que debe eliminarse y recrearse.

**No se establecen umbrales de tamaño o duración** sin mediciones reales. **Decisión pendiente.**

---

## 9. Comparación I0 / I1 / I2

| Criterio | I0 (ventana) | I1 (runner no transaccional) | I2 (runbook concurrente) |
|---|---|---|---|
| Cambia código/runner | No | Sí | No |
| Resuelve el bloqueo de 010 | Sí (lo acepta en ventana) | Sí (a futuro) | **No** |
| Complejidad operativa | Media (ventana + backup) | Alta (desarrollo + pruebas) | Media (manual) |
| Riesgo de deriva entre entornos | Bajo | Bajo | Medio |
| Timeouts de sesión (lock/statement) | Requiere ajuste explícito medido | Configurable por sentencia | Configurable por sesión |
| Estado del índice ante fallo | Rollback atómico (transacción) | Puede quedar inválido | Puede quedar inválido |

---

## 10. Recomendación técnica (reevaluada, condicional)

**Ninguna opción se declara definitivamente aprobada.** Sin staging ni mediciones reales, A-11 sigue
abierto.

1. **No editar migraciones históricas** (010) sin antes verificar `schema_migrations` en cada
   entorno; el checksum lo impediría. **Recomendación.**
2. **I0 (ventana de mantenimiento) para la primera aplicación de 010:** opción **provisional**,
   condicionada a: staging representativo, preflight de duplicados **sin resultados** (con semántica
   exacta de la sección 3.4), ventana aprobada con suspensión de escrituras continua desde el
   preflight hasta la validación, **y timeouts de sesión adecuados** (ver 4.3). Una ventana sola no
   basta: con `statement_timeout=30s` el índice puede cancelarse igualmente. **Recomendación
   condicional.**
3. **I2 (runbook concurrente) para mantenimiento futuro:** alternativa operativa con `CONCURRENTLY`
   fuera del runner, considerando la **coordinación con migraciones** (no ejecutar en paralelo con el
   runner que retiene el advisory lock) y la verificación de `indisvalid`/`indisready`. **Recomendación
   condicional.**
4. **I1 (runner no transaccional):** posible evolución, sujeta a evidencia que justifique la
   complejidad; no ahora. **Recomendación.**
5. Realizar las mediciones de la sección 8 cuando exista staging verificable antes de fijar umbrales
   o timeouts. **Decisión pendiente.**

---

## 11. Riesgos pendientes y decisiones que requieren aprobación

| Riesgo / tema | Estado |
|---|---|
| Bloqueo de escrituras en `appointments` al aplicar 010 | **Abierto** (A-11) |
| Posibles duplicados bajo el nuevo predicado del índice UNIQUE | **Por verificar** con la consulta 3.4 |
| Carrera entre preflight y escrituras durante la migración | **Abierto**, exige suspensión de escrituras |
| `lock_timeout=5s` puede cancelar el `DROP/CREATE INDEX` por contención | **Abierto** (sección 4.3) |
| `statement_timeout=30s` puede cancelar un índice de más de 30 s | **Abierto** (sección 4.3) |
| `idx_audit_log_actor` sobre `audit_log` preexistente | **Abierto**, requiere medición |
| Ausencia de staging verificable | **Abierto**, bloquea la medición |
| Edición de migración histórica vs. checksum | **Decisión pendiente** |
| Elección I0/I1/I2 | **Decisión pendiente** (provisional, condicional: I0 + I2) |
| Umbrales de tamaño/duración y valores de timeout | **Decisión pendiente** (requiere medición) |
| Índice UNIQUE concurrente inválido que aún impone unicidad | **Abierto**, inspección antes de eliminar |
| Coordinación advisory lock entre operación manual e I2 | **Decisión pendiente**, requiere definir clave y tipo de lock |

**A-06 y A-10 no se abordan aquí.** A-11 sigue abierto.

**Estado: AUDITORÍA ENTREGADA. MEDICIÓN PENDIENTE (SIN STAGING). NO SE EJECUTÓ DDL. NO HAY CAMBIOS DE CÓDIGO. ESPERANDO REVISIÓN Y AUTORIZACIÓN EXPRESA ANTES DE IMPLEMENTAR.**
