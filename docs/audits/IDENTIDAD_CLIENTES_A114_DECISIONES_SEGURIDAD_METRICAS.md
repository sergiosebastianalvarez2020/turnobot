# Identidad de Clientes — A-11.14: Decisiones de Seguridad del Rol de Métricas

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** documento de decisión y diseño. **No** se conectó a producción, **no** se ejecutó
SQL, **no** se creó el rol, **no** se modificaron permisos, `pg_hba.conf`, configuraciones
PostgreSQL, migraciones, servicios ni infraestructura AWS. **A-11 permanece ABIERTO.**

**Referencias obligatorias:**

- `docs/audits/IDENTIDAD_CLIENTES_A113_PREFLIGHT_METRICAS.md` (evidencia de producción).
- `docs/audits/IDENTIDAD_CLIENTES_A112_PROCEDIMIENTO_RO_CORREGIDO.md` (procedimiento base).
- `docs/audits/IDENTIDAD_CLIENTES_A119_DISENO_METRICAS_RO.md` (consultas y grants).
- `docs/audits/IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md` (010 e índice único).
- `docs/audits/IDENTIDAD_CLIENTES_A119_MATRIZ_AUTORIZACIONES.md` (clasificación de acciones).
- `docs/audits/IDENTIDAD_CLIENTES_A111_REVISION_PROCEDIMIENTO_ROL_METRICAS.md` (hallazgos).

---

## 1. Resumen ejecutivo

A-11.14 cierra las decisiones que A-11.13 dejó abiertas para habilitar
`turnobot_metrics_ro`. El resultado es un diseño ejecutable, pero **no autorizado ni ejecutado**:

1. **`PUBLIC CONNECT`:** no se revoca. La restricción efectiva a la base `turnobot` se logra con
   reglas `pg_hba.conf` específicas para el rol, con **allow + reject**. Una regla de allow sola
   no alcanza: si no coincide con la base solicitada, la conexión cae en las reglas generales
   `all/all` y el rol puede entrar a otras bases.
2. **`PUBLIC TEMP`:** se acepta como riesgo residual controlado. El rol no obtiene acceso a PII por
   TEMP, pero puede consumir recursos temporales. `default_transaction_read_only` es una defensa
   adicional, no una frontera: el rol puede cambiar sus valores de sesión. Si el propietario exige
   “sin TEMP”, se necesita una autorización C separada sobre `PUBLIC`, que no se propone aquí.
3. **Acceso local:** se exige loopback, base `turnobot`, TLS (`hostssl`), SCRAM-SHA-256 y rechazo
   explícito del socket Unix y de conexiones sin TLS para este rol. Las reglas se insertan antes de
   las reglas generales actuales.
4. **Pool:** no se reutiliza el pool de la aplicación. El proceso de métricas debe usar un pool
   dedicado, un solo proceso, `min_size = 1`, `max_size <= 2`, timeout de checkout y reintento con
   backoff. `create_pg_pool()` e `init_pg_pool()` usan `max_size = 10` por defecto.
5. **`business_id`:** se recomienda aceptarlo como identificador interno de comercio, no PII, con
   consultas D/G que devuelvan solo agregados. Si el propietario no acepta que el rol pueda leer
   identificadores individuales, se deben retirar D y G del alcance del rol; una vista o función
   agregada queda como fase separada, no implementada aquí.
6. **Verificación PII:** se corrigió A-11.12. Hoy no existe `customer_id` ni `hold_expires_at`
   (010 no aplicada) y faltaba `external_customer_id` en la lista de columnas no concedidas. La
   verificación se divide en fase actual y fase posterior a 010.
7. **`services/metrics.py` no es el consumidor del rol read-only.** Es el panel de la aplicación,
   usa el pool de la aplicación y consulta `phone`, `customer_name`, chat y fidelización. No se
   debe repuntar a `turnobot_metrics_ro`; sus permisos no lo permiten y no deben ampliarse para
   lograrlo.

**Dictamen:** **DISEÑO LISTO PARA AUTORIZACIÓN.** No hay bloqueo técnico absoluto, pero la
creación requiere decisiones del propietario y las autorizaciones A y B separadas. A-11 sigue
ABIERTO.

---

## 2. Base de evidencia y límites

### 2.1 Evidencia utilizada

| Elemento | Fuente |
|---|---|
| Estado de producción | A-11.13, SSM `2e5dc40b-610c-4fcb-a58f-b3ca8407ff02`, `8a031f33-895a-4228-8bb5-9dd75a31aa6f`, `6998b54d-7288-436d-8564-3f8cf05bb566`; todos `Success` |
| PostgreSQL / base | 18.7 (`180007`), base `turnobot`; migraciones 1–9 aplicadas; 010/011/012 no aplicadas |
| Columnas actuales de `appointments` | A-11.13 §4.2; incluye `external_customer_id`, no incluye `customer_id` ni `hold_expires_at` |
| ACL, RLS, roles, HBA, límites | A-11.13 §5–§9 |
| Pool real | `database/pg_pool.py:206-249`, `:289-371`; defaults `min_size=1`, `max_size=10`, `timeout=10.0` |
| Panel de métricas de la app | `services/metrics.py:39`, `:225-611`; usa `get_connection()` y columnas PII |
| Migración 010 | `migrations_pg/010_customer_identity.sql:226-248`; columnas e índice de slot |
| Procedimiento base | A-11.12 §9; A-11.9 §4, §6 |

### 2.2 Límites de este documento

- No se revalidó producción en A-11.14. Los datos de producción son los de A-11.13 y deben
  revalidarse antes de ejecutar A o B.
- No se ejecutó ninguna consulta SQL, ni siquiera de lectura, contra producción.
- No se editó `pg_hba.conf` ni se recargó PostgreSQL.
- No se creó ni modificó el rol, la contraseña, el DSN ni el pool.
- No se aplicaron 010/011/012.
- No se modificaron archivos rastreados; en esta fase se creó este documento y se corrigió
  `docs/audits/IDENTIDAD_CLIENTES_A112_PROCEDIMIENTO_RO_CORREGIDO.md`.
- Las reglas de `pg_hba.conf` propuestas son texto de diseño; no están activas.

---

## 3. Decisiones de seguridad

### 3.1 A14-D1 — `PUBLIC CONNECT`: no revocar; restringir por HBA

**Decisión propuesta:** mantener `CONNECT` para `PUBLIC` y restringir el acceso del rol a
`turnobot` mediante reglas `pg_hba.conf` específicas (autorización B).

**Motivos:**

- `PUBLIC` conserva `CONNECT` en `turnobot` y en otras bases. El rol hereda ese privilegio.
- `GRANT CONNECT ON DATABASE turnobot TO turnobot_metrics_ro` es explícito y útil, pero **no
  limita** el acceso a otras bases.
- `REVOKE CONNECT ON DATABASE turnobot FROM turnobot_metrics_ro` no elimina el grant heredado de
  `PUBLIC`; sería un no-op para el objetivo de aislamiento.
- `REVOKE CONNECT ... FROM PUBLIC` es un cambio global que afecta a todos los roles y bases. Es
  una autorización C, no propuesta en esta fase.
- La única forma dirigida de impedir que este rol entre a otras bases, sin tocar `PUBLIC`, es una
  regla HBA que lo permita solo para `turnobot` y lo rechace para las demás bases.
- `pg_hba.conf` se evalúa por primera coincidencia. Por eso la regla de allow debe ir antes de las
  reglas generales y debe existir un **reject explícito** para las demás bases. Sin el reject, la
  conexión a otra base no coincide con el allow y cae en `host all all ...`, que sí la permite.

**Consecuencia:** si B no se autoriza, no se puede afirmar que el rol esté limitado a `turnobot`.
En ese caso el propietario debe aceptar por escrito que el rol puede conectarse a otras bases con
`PUBLIC CONNECT` y las reglas generales actuales.

### 3.2 A14-D2 — `PUBLIC TEMP`: aceptar con controles; C solo si se exige “sin TEMP”

**Decisión propuesta:** aceptar el privilegio `TEMP` heredado de `PUBLIC`, documentarlo como riesgo
residual y controlarlo con límites operativos. No revocar `PUBLIC TEMP` en esta fase.

**Análisis:**

- `REVOKE TEMP ON DATABASE turnobot FROM turnobot_metrics_ro` no elimina el privilegio heredado de
  `PUBLIC`; no resuelve el requisito.
- `REVOKE TEMP ... FROM PUBLIC` afecta a todos los roles y requiere autorización C.
- `TEMP` no concede `SELECT` sobre columnas PII. Con los grants por columna, el rol no puede leer
  `customer_name`, `phone`, `customer_email`, `external_customer_id` ni secretos.
- `default_transaction_read_only = on` es una defensa adicional, no una frontera de seguridad:
  PostgreSQL permite al rol cambiar sus propios valores de sesión, y la configuración
  `ALTER ROLE ... IN DATABASE ... SET` es solo un valor por defecto. Además, el modo read-only no
  impide todas las operaciones sobre objetos temporales: las escrituras DML sobre tablas
  temporales existentes están permitidas y el rol puede desactivar el default de su sesión.
- El riesgo real es operativo: creación de objetos temporales, consumo de disco, presión de
  memoria y posible agotamiento de conexiones. Se controla con `CONNECTION LIMIT`, timeouts,
  un pool acotado, un solo proceso y supervisión; no se elimina por completo.

**Condición:** si el propietario exige que el rol no pueda crear ni usar objetos temporales, se
debe abrir una autorización C para revocar `TEMP` a `PUBLIC` y evaluar el impacto en la aplicación
y en otros roles. No se propone hacerlo en A-11.14.

### 3.3 A14-D3 — `business_id`: aceptar como identificador interno o retirar D/G

**Decisión propuesta:** aceptar `business_id` como identificador interno de comercio, no PII de
cliente, y concederlo solo por columna. Las consultas D y G deben devolver únicamente agregados.

**Por qué se necesita:**

- La consulta D reproduce la clave exacta del índice de 010:
  `business_id, appointment_date, appointment_time, COALESCE(resource_id, -1)` con
  `status IN ('confirmed', 'pending_verification')`.
- La consulta G agrupa por `business_id` para calcular cantidad de negocios con turnos, promedio,
  mediana, p90, p95 y máximo.
- Sin `SELECT (business_id)`, el rol no puede ejecutar D ni G tal como están diseñadas.

**Corrección documental importante:**

- A-11.9 §6.D **no devuelve** `business_id`: devuelve `grupos_duplicados`, `filas_extra` y
  `filas_involucradas`.
- A-11.9 §6.G **tampoco devuelve** `business_id`: devuelve solo agregados.
- La versión anterior de A-11.12 §2 #12 y §6.3 afirmaba que “G devuelve `business_id`”; era
  incorrecta y ya fue corregida. El requisito real es el privilegio de columna para agrupar, no un
  valor devuelto. A-11.13 §9 ya corrigió esta lectura; A-11.14 la deja cerrada.

**Riesgo:** aunque D/G no lo devuelvan, con `SELECT (business_id)` el rol puede consultar
identificadores individuales de comercio. No es PII de cliente, pero puede ser información
sensible para el negocio. La aceptación debe ser explícita.

**Alternativa si el propietario no acepta identificadores individuales:**

1. **Recomendada:** retirar D y G del alcance del rol. La verificación de duplicados previa a 010
   puede ejecutarla el administrador de migraciones con un rol autorizado, no el rol de métricas.
2. **Fase separada, no implementada aquí:** crear una vista o función agregada propiedad de
   `postgres` que agrupe internamente y exponga solo los agregados, sin conceder
   `SELECT (business_id)` al rol. Requiere revisión de permisos de la vista, `search_path`,
   `SECURITY DEFINER` si se usa función y una autorización de DDL distinta. No se implementa en
   A-11.14.

### 3.4 A14-D4 — Pool dedicado y acotado

**Decisión propuesta:** el rol se usa desde un proceso de métricas dedicado, con un pool propio.
No se reutiliza el pool de la aplicación ni el DSN de la aplicación.

**Hechos del repositorio:**

- `create_pg_pool()` y `init_pg_pool()` tienen `min_size=1`, `max_size=10`, `timeout=10.0` por
  defecto (`database/pg_pool.py:206-249`, `:289-371`).
- `configure_pg_session()` fija `TimeZone=UTC`, `lock_timeout=5s` y `statement_timeout=30s`; no fija
  `default_transaction_read_only` ni `idle_in_transaction_session_timeout` (`:89-106`).
- `services/metrics.py` usa `get_connection()` de la aplicación, no un pool de solo lectura
  (`services/metrics.py:39`, `:225-611`). El panel necesita columnas PII y tablas de chat y
  fidelización; no puede funcionar con los grants de `turnobot_metrics_ro`.
- No existe un DSN de métricas dedicado (`TURNOBOT_METRICS_PG_URL` no está configurada).

**Consecuencia:** el proceso de métricas read-only debe ser un componente separado, con pool
`min_size=1`, `max_size<=2`, timeout de checkout y backoff. Si se usa el pool de la app, el
`max_size=10` supera el `CONNECTION LIMIT 5` del rol y puede producir fallos intermitentes.

### 3.5 A14-D5 — Verificación PII corregida

**Decisión propuesta:** reemplazar la verificación literal de A-11.12 por dos fases:

1. **Fase actual (sin 010):** verificar solo columnas existentes y añadir `external_customer_id`
   como columna no concedida.
2. **Fase posterior a 010:** añadir `customer_id` y `hold_expires_at` a las columnas que deben dar
   `FALSE`.

**Correcciones:**

- A-11.12 incluía `customer_id` en la consulta de PII, pero esa columna no existe hasta 010; la
  consulta habría fallado por columna inexistente. Ya se corrigió para separar la fase posterior a 010.
- A-11.12 no incluía `external_customer_id`, que proviene de 009 y es un BSUID sensible. Ya se
  agregó como identificador sensible no concedido.
- `id`, `service`, `appointment_end` y `duration` tampoco se conceden, aunque no sean PII directa.

---

## 4. Diseño de acceso local

### 4.1 Estado actual observado

| Elemento | Valor |
|---|---|
| `listen_addresses` | `localhost` |
| `ssl` | `on` |
| `password_encryption` | `scram-sha-256` |
| Archivo HBA | `/etc/postgresql/18/main/pg_hba.conf` |
| Reglas generales | `local all all peer` (línea 123); `host all all 127.0.0.1/32 scram-sha-256` (125); `host all all ::1/128 scram-sha-256` (127) |
| Socket Unix | `/var/run/postgresql` |
| Regla específica para el rol | no existe |

La aplicación se documentó previamente como TCP local. El rol de métricas debe usar TCP loopback
con TLS; no necesita socket Unix. Si se usara socket, `peer` requeriría un usuario OS homónimo o
una regla `local` específica con SCRAM, y el socket no estaría cubierto por las reglas `host`/
`hostssl`.

### 4.2 Propiedades exigidas

1. **Origen:** solo loopback (`127.0.0.1/32` y `::1/128`). Nunca `0.0.0.0/0`.
2. **Base:** solo `turnobot`. Las demás bases deben ser rechazadas explícitamente.
3. **Transporte:** TLS obligatorio con `hostssl`. Si se acepta no-TLS, debe ser una decisión
   explícita y documentada; no es la recomendación.
4. **Autenticación:** SCRAM-SHA-256.
5. **Socket Unix:** rechazado para este rol, salvo que se decida explícitamente usar socket y se
   agregue una regla `local` con SCRAM.
6. **Orden:** todas las reglas específicas antes de las reglas generales que también coincidan.
7. **Sin cambios globales:** no se modifica `listen_addresses`, `ssl`, `password_encryption` ni
   privilegios de `PUBLIC` en esta fase.

### 4.3 Bloque HBA propuesto

Insertar el bloque **después de la regla `local all postgres peer` (actual línea 118) y antes de
`local all all peer` (actual línea 123)**. Así el rechazo de socket y las reglas TCP quedan antes
de las reglas generales. Las líneas pueden desplazarse; usar las reglas como anclas, no los números.

```text
# A-11.14 - turnobot_metrics_ro: solo turnobot, loopback y TLS.
# Rechazar socket Unix para este rol.
local       all         turnobot_metrics_ro                   reject

# Permitir TLS a turnobot desde loopback IPv4/IPv6.
hostssl     turnobot    turnobot_metrics_ro  127.0.0.1/32     scram-sha-256
hostssl     turnobot    turnobot_metrics_ro  ::1/128          scram-sha-256

# Rechazar TLS a cualquier otra base.
hostssl     all         turnobot_metrics_ro  127.0.0.1/32     reject
hostssl     all         turnobot_metrics_ro  ::1/128          reject

# Rechazar conexiones sin TLS para este rol.
hostnossl   all         turnobot_metrics_ro  127.0.0.1/32     reject
hostnossl   all         turnobot_metrics_ro  ::1/128          reject
```

**Por qué el orden es este:**

- La primera regla que coincide gana.
- El allow de `turnobot` debe ir antes del reject a `all`; de lo contrario el reject también
  rechazaría la base correcta.
- El reject a `all` debe ir antes de las reglas generales `host all all ...`; de lo contrario la
  conexión a otra base caería en la regla general y sería aceptada.
- `hostnossl ... reject` impide que un cliente con `sslmode=disable` o `sslmode=prefer` evite TLS
  cayendo en la regla general `host`.
- `local ... reject` impide que una conexión por socket evite las reglas TCP. El rol es
  `NOREPLICATION`; las reglas de replicación no aplican, pero si se cambiara ese atributo habría
  que reauditar.

### 4.4 Variante si se necesita socket Unix

Solo si el proceso de métricas no puede usar TCP, reemplazar el rechazo local por:

```text
local       turnobot    turnobot_metrics_ro                   scram-sha-256
local       all         turnobot_metrics_ro                   reject
```

El allow local debe ir antes del reject y antes de la regla general `local all all peer`. Esta
variante no está recomendada: agrega una vía de conexión y no aporta ventaja sobre TCP loopback con
TLS.

### 4.5 TLS, DSN y verificación de certificado

- `ssl=on` permite `hostssl`, pero no demuestra que el certificado sea válido para el nombre usado.
- Mínimo propuesto: `sslmode=require` en el DSN, sin contraseña embebida.
- Preferido: `sslmode=verify-full` con `sslrootcert` configurado y nombre de host verificable. Si el
  certificado local no permite `verify-full`, debe aceptarse por escrito el riesgo residual de
  cifrado sin verificación de identidad. No se debe presentar `require` como equivalente a
  `verify-full`.
- `sslmode=prefer` no es aceptable: si TLS falla, libpq intenta sin TLS y el HBA lo rechazará; el
  proceso debe fallar de forma explícita, no degradar silenciosamente.
- DSN propuesto, sin secreto:
  `postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require&connect_timeout=5&application_name=turnobot-metrics-ro`
- La contraseña se gestiona en `.pgpass` o `PGPASSFILE` con permisos `0600`, fuera del repositorio.
  No se incluye en `TURNOBOT_METRICS_PG_URL`, en Git, en logs ni en este documento.

### 4.6 Aplicación y reversión (autorización B)

1. Respaldar `pg_hba.conf` con permisos y metadatos preservados.
2. Insertar el bloque antes de las reglas generales.
3. Validar sintaxis y orden con `pg_hba_file_rules`; confirmar que no hay `error`.
4. Recargar configuración con `SELECT pg_reload_conf()` o `systemctl reload postgresql`, sin
   reiniciar el servicio. Registrar el resultado.
5. Probar conexión positiva a `turnobot` y negativa a otra base, sin TLS y por socket.
6. Si algo falla, restaurar el respaldo, recargar y verificar que las reglas generales vuelven a
   estar activas.

La edición y la recarga requieren B. La creación del rol y los grants requieren A. Se recomienda
aplicar B antes de habilitar `LOGIN`, o crear el rol con `NOLOGIN` hasta que B esté verificado.

---

## 5. Diseño del pool de métricas

### 5.1 Comparación con la implementación real

| Aspecto | Repositorio actual | Requerimiento para el rol |
|---|---|---|
| Pool | `create_pg_pool()` / `init_pg_pool()` con `max_size=10` por defecto | Pool dedicado con `max_size<=2` |
| Consumidor | `services/metrics.py` usa `get_connection()` de la app | Proceso separado; no reutilizar el panel |
| Timeout de checkout | `10.0 s` | `5 s`, fallo rápido y backoff |
| Timeouts de sesión | `lock_timeout=5s`, `statement_timeout=30s` | Mantener; agregar `idle_in_transaction_session_timeout=60s` por rol/base |
| Read-only | No configurado en el pool | `default_transaction_read_only=on` por rol/base, como defensa adicional |
| DSN | No existe `TURNOBOT_METRICS_PG_URL` | DSN sin contraseña, `.pgpass` con `0600` |
| Conexiones | `CONNECTION LIMIT 5` propuesto | Un solo proceso; máximo agregado <=5 |

### 5.2 Parámetros propuestos

| Parámetro | Valor | Justificación |
|---|---|---|
| `min_size` | `1` | Una conexión base; evita abrir conexiones innecesarias |
| `max_size` | `2` | Suficiente para un proceso secuencial; deja margen dentro del límite 5 |
| `timeout` | `5.0 s` | Checkout acotado; falla rápido si el pool está ocupado |
| `max_idle` | `60.0 s` | Libera conexiones ociosas |
| `max_lifetime` | `300.0 s` | Rotación periódica; no acumula sesiones indefinidamente |
| `connect_timeout` | `5 s` (en el DSN) | Acota la conexión TCP/TLS |
| Procesos | `1` | El límite es por rol; varios workers pueden superar 5 |
| `application_name` | `turnobot-metrics-ro` | Observabilidad en `pg_stat_activity` |
| `sslmode` | `require` mínimo; `verify-full` preferido | TLS obligatorio por HBA |

`create_pg_pool()` ya aplica `configure_pg_session` por cada conexión nueva, fijando UTC,
`lock_timeout` y `statement_timeout`. El pool dedicado debe llamarse directamente con estos
parámetros, no mediante el pool global de la app, y cerrarse al terminar el proceso.

### 5.3 Reintentos y backoff

- Reintentar solo errores transitorios de adquisición (`PoolTimeout`, fallo de conexión) y, si se
  decide, errores de conexión TLS, nunca errores de permisos, SQL inválido ni `QueryCanceled`.
- Máximo 3 intentos, con espera exponencial con jitter (por ejemplo 0.5 s, 1 s, 2 s).
- No reintentar una consulta ya enviada si no se puede demostrar que es idempotente; las consultas
  A–G son de solo lectura y pueden repetirse, pero el proceso debe evitar duplicar trabajo y
  saturar el pool.
- Si B no está aplicado o el rol está `NOLOGIN`, el fallo debe ser explícito y detener el proceso;
  no debe caer al pool de la aplicación.

### 5.4 Consultas y `search_path`

- Usar nombres calificados (`public.appointments`, `public.schema_migrations`) para evitar que una
  tabla temporal con el mismo nombre las eclipse. El esquema temporal se busca primero de forma
  implícita en PostgreSQL, aunque `search_path` no lo incluya.
- Ejecutar las consultas A–G en `BEGIN TRANSACTION READ ONLY` con `SET LOCAL statement_timeout` y
  `SET LOCAL lock_timeout`.
- No ejecutar `EXPLAIN ANALYZE` en producción; ejecuta la consulta y puede ser costoso.
- Las consultas D/G solo se incluyen si el propietario acepta `business_id`.

### 5.5 Límite de conexiones y operación

- `CONNECTION LIMIT 5` es por rol, no por base ni por proceso. No hay cola: las conexiones
  adicionales fallan al conectar.
- Un solo proceso con `max_size=2` deja margen para una sesión administrativa o una reconexión.
- Si se ejecutan varios procesos, el máximo agregado debe ser <=5; se recomienda no hacerlo.
- `idle_in_transaction_session_timeout=60s` evita que una transacción ociosa retenga una conexión.
- Supervisar `pg_stat_activity` y el disco; TEMP puede consumir recursos aunque no acceda a PII.

---

## 6. Alcance de datos, `business_id` y verificación PII

### 6.1 Columnas de `appointments`

| Clase | Columnas | Grant |
|---|---|---|
| Métricas necesarias | `status`, `business_id` (si se aprueba), `appointment_date`, `appointment_time`, `resource_id`, `created_at` | `SELECT` por columna |
| PII directa | `customer_name`, `phone`, `customer_email` | No |
| Identificador sensible | `external_customer_id` (BSUID de WhatsApp, 009) | No |
| Secretos / identificadores | `management_token_hash`, `idempotency_key` | No |
| Otros datos no necesarios | `id`, `service`, `appointment_end`, `duration` | No |
| Añadidas por 010 | `customer_id`, `hold_expires_at` | No; verificar solo después de 010 |

### 6.2 Consultas D y G

- **D (duplicados):** requiere `status`, `business_id`, `appointment_date`, `appointment_time`,
  `resource_id`. Devuelve solo `grupos_duplicados`, `filas_extra` y `filas_involucradas`.
- **G (distribución por comercio):** requiere `business_id` para agrupar. Devuelve solo
  `negocios_con_turnos`, `promedio`, `mediana`, `p90`, `p95` y `maximo`; no devuelve
  `business_id`.
- Si no se concede `business_id`, D y G no se ejecutan con este rol. La verificación de duplicados
  previa a 010 puede ejecutarla el administrador de migraciones.

### 6.3 Verificación PII — fase actual (sin 010)

Todas las columnas no concedidas deben dar `FALSE`; las concedidas, `TRUE`. No usar
`has_column_privilege` con `customer_id` ni `hold_expires_at` hasta que existan.

```sql
SELECT has_table_privilege('turnobot_metrics_ro', 'public.appointments', 'SELECT')
           AS appointments_table_select,
       has_any_column_privilege('turnobot_metrics_ro', 'public.appointments', 'SELECT')
           AS appointments_any_column_select,
       has_table_privilege('turnobot_metrics_ro', 'public.schema_migrations', 'SELECT')
           AS migrations_table_select,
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

SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_name', 'SELECT')
           AS customer_name,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'phone', 'SELECT')
           AS phone,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_email', 'SELECT')
           AS customer_email,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'management_token_hash', 'SELECT')
           AS management_token_hash,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'idempotency_key', 'SELECT')
           AS idempotency_key,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'external_customer_id', 'SELECT')
           AS external_customer_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'id', 'SELECT')
           AS id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'service', 'SELECT')
           AS service,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'appointment_end', 'SELECT')
           AS appointment_end,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'duration', 'SELECT')
           AS duration;
```

Esperado:

- `appointments_table_select = FALSE`, `migrations_table_select = FALSE`.
- `appointments_any_column_select = TRUE`, `migrations_any_column_select = TRUE`.
- Seis columnas concedidas en `TRUE`; todas las demás en `FALSE`.
- `external_customer_id = FALSE` es obligatorio.

### 6.4 Verificación PII — fase posterior a 010

Solo después de que existan las columnas:

```sql
SELECT has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'customer_id', 'SELECT')
           AS customer_id,
       has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'hold_expires_at', 'SELECT')
           AS hold_expires_at;
```

Ambas deben ser `FALSE`. Si 010 no está aplicada, no ejecutar esta consulta.

### 6.5 Grants efectivos y ACL

```sql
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

SELECT has_database_privilege('turnobot_metrics_ro', 'turnobot', 'CONNECT') AS connect_turnobot,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'TEMP')    AS temp_turnobot,
       has_database_privilege('turnobot_metrics_ro', 'turnobot', 'CREATE')  AS create_turnobot;

SELECT has_schema_privilege('turnobot_metrics_ro', 'public', 'USAGE')  AS usage_public,
       has_schema_privilege('turnobot_metrics_ro', 'public', 'CREATE') AS create_public;
```

Interpretación:

- `connect_turnobot = TRUE` y `temp_turnobot = TRUE` por `PUBLIC`; no son grants explícitos.
- `create_turnobot = FALSE` y `create_public = FALSE`.
- No debe haber grants de escritura, `TRIGGER`, `REFERENCES`, `TRUNCATE` ni privilegios sobre
  tablas distintas de las autorizadas.
- `has_database_privilege` sobre otras bases puede dar `TRUE` por `PUBLIC`; la prueba real de
  aislamiento es la conexión rechazada por HBA, no esta función.

---

## 7. Riesgos residuales

| # | Riesgo | Severidad | Mitigación | Aceptación |
|---|---|---|---|---|
| 1 | `PUBLIC CONNECT` permite otras bases si B no se aplica o el orden HBA es incorrecto | Media/Alta | Bloque HBA con allow + reject; prueba de conexión negativa | Explícita; B obligatoria para el objetivo de aislamiento |
| 2 | `PUBLIC TEMP` permite objetos temporales y consumo de recursos | Media | Pool <=2, un proceso, timeouts, `CONNECTION LIMIT`, supervisión de disco | Explícita; C si se exige “sin TEMP” |
| 3 | `default_transaction_read_only` es reversible por el rol | Media | No usarlo como frontera; grants por columna; auditoría | Explícita |
| 4 | `business_id` visible individualmente | Baja/Media | D/G solo agregados; sin joins a `businesses`; alternativa de retirar D/G | Explícita; D3 |
| 5 | `services/metrics.py` necesita PII y no es compatible con el rol | Alta si se repunta | Proceso separado; no reutilizar el panel ni el pool | Diseño D4 |
| 6 | Pool por defecto `max_size=10` supera `CONNECTION LIMIT 5` | Alta operativa | Pool dedicado `max_size<=2`; un proceso | D4 |
| 7 | HBA mal editado puede bloquear al rol o a otros | Media | Respaldo, `pg_hba_file_rules`, recarga, reversión | B |
| 8 | TLS sin verificación de identidad (`require`) | Baja/Media | `verify-full` si es posible; aceptar `require` por escrito si no | Explícita |
| 9 | Rol puede cambiar timeouts de sesión | Baja | Grants como frontera; monitoreo; no confiar en GUC | Explícita |
| 10 | Varios procesos de métricas agotan conexiones | Media | Un solo proceso; límite agregado <=5; alertas | Operativa |
| 11 | 010/011/012 agregan columnas o funciones | Media | Reauditar grants y `SECURITY DEFINER` después de cada migración | Antes de aplicar migraciones |
| 12 | `pg_default_acl` o grants futuros amplían acceso | Media | Revisar `pg_default_acl` y `role_column_grants` después de cambios | Periódica |
| 13 | Sin RLS, la protección depende solo de grants | Media | No conceder tabla completa; verificar columnas; reauditar | Diseño |
| 14 | `pg_temp` implícito puede eclipsar tablas no calificadas | Baja | Consultas con `public.`; no crear objetos temporales | D4 |

---

## 8. Matriz de autorizaciones A/B/C/D

### 8.1 Autorización A — rol, contraseña, grants y configuración por rol/base

Incluye, en una o dos etapas según el orden elegido:

- Crear `turnobot_metrics_ro` con `NOLOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`,
  `NOREPLICATION`, `NOBYPASSRLS`, `NOINHERIT`, `CONNECTION LIMIT 5`.
- `GRANT CONNECT` en `turnobot` y `GRANT USAGE` en `public`.
- `GRANT SELECT` por columna en `appointments` y `schema_migrations`.
- `ALTER ROLE ... IN DATABASE turnobot SET ...` para read-only, timeouts y `search_path`.
- Generar/rotar contraseña con SCRAM y habilitar `LOGIN` cuando B esté verificado.
- No incluye cambios en `PUBLIC`, HBA ni configuración global.

### 8.2 Autorización B — `pg_hba.conf` y recarga

- Respaldar, editar e insertar el bloque de §4.3 antes de las reglas generales.
- Recargar PostgreSQL sin reiniciar.
- Verificar `pg_hba_file_rules`, orden, ausencia de errores y pruebas de conexión.
- Incluye la reversión del bloque si la verificación falla.
- Debe aplicarse antes de habilitar `LOGIN` o, como mínimo, antes de la primera conexión real.

### 8.3 Autorización C — cambios globales o sobre `PUBLIC`

No propuesta en A-11.14. Incluye:

- `REVOKE CONNECT` o `REVOKE TEMP` a `PUBLIC` en `turnobot` u otras bases.
- Cambios globales de `password_encryption`, `ssl`, `listen_addresses` o timeouts.
- Cualquier cambio que afecte a otros roles o bases.

Requiere análisis de impacto, autorización crítica y un plan de reversión. No se debe usar C para
resolver un requisito que B puede cubrir.

### 8.4 Autorización D — revocación y `DROP ROLE`

- `ALTER ROLE ... NOLOGIN`.
- Terminar sesiones activas del rol, si corresponde.
- Revocar primero los `SELECT` por columna y después los privilegios de tabla.
- `ALTER ROLE ... IN DATABASE turnobot RESET ALL`.
- Retirar la regla HBA y recargar (B).
- Eliminar `.pgpass`/DSN.
- `DROP ROLE` solo después de verificar cero sesiones, cero dependencias, grants por columna
  revocados y configuraciones reseteadas. No usar `DROP OWNED BY` como atajo.

### 8.5 Paso operativo separado — pool y DSN

La implementación del proceso de métricas, el pool dedicado, `TURNOBOT_METRICS_PG_URL` y
`.pgpass` no es una autorización A/B/C/D de base de datos. Requiere aprobación operativa del
propietario y revisión de código/despliegue. No se implementa en A-11.14.

### 8.6 Orden recomendado

1. Revalidar la evidencia de A-11.13 antes de cualquier cambio.
2. Obtener decisiones D1–D5 y autorizaciones A y B.
3. Aplicar B (HBA allow + reject) y verificar; si no se puede, crear el rol con `NOLOGIN`.
4. Aplicar A1: rol `NOLOGIN`, grants y configuración; verificar privilegios efectivos.
5. Aplicar A2: contraseña y `LOGIN` solo con B verificado.
6. Probar conexión positiva/negativa y ejecutar A–G en solo lectura.
7. Implementar el pool/DSN dedicado como paso operativo separado.
8. Monitorear y, si se revoca, ejecutar D.

---

## 9. SQL propuesto actualizado (NO EJECUTAR)

> Todo este bloque es una propuesta. Requiere autorización A/B y ejecución por un administrador
> autorizado. No se ejecutó en A-11.14.

### 9.1 A1 — rol `NOLOGIN`, grants y configuración

```sql
-- NO EJECUTAR SIN AUTORIZACION A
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

-- business_id solo si el propietario aprueba D3.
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
    SET search_path = public;
```

Si D3 se rechaza, omitir `business_id` del `GRANT` y retirar D/G del alcance del rol.

### 9.2 A2 — contraseña y `LOGIN` (solo con B verificado)

```sql
-- NO EJECUTAR SIN AUTORIZACION A Y B VERIFICADO
SHOW password_encryption;              -- debe ser scram-sha-256
SET password_encryption = 'scram-sha-256';
\password turnobot_metrics_ro
ALTER ROLE turnobot_metrics_ro LOGIN;
```

La contraseña se ingresa por el prompt de `\password`; no se escribe en SQL, historial, informe,
Git ni DSN. Se guarda en `.pgpass`/`PGPASSFILE` con `0600`, fuera del repositorio.

### 9.3 Bloque HBA (autorización B; texto, no SQL)

Ver §4.3. Insertar antes de las reglas generales y recargar. No editar en A-11.14.

### 9.4 Verificación posterior a A1 (sin `LOGIN`)

```sql
SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb,
       rolcanlogin, rolreplication, rolbypassrls, rolconnlimit
FROM pg_roles
WHERE rolname = 'turnobot_metrics_ro';

SELECT r.rolname AS rol_otorgado, m.admin_option
FROM pg_auth_members m
JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');

SELECT d.datname, s.setconfig
FROM pg_db_role_setting s
JOIN pg_database d ON d.oid = s.setdatabase
WHERE s.setrole = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');

SELECT n.nspname, p.proname, p.prosecdef, p.proacl
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
  AND p.prosecdef;
```

Esperado: rol con `LOGIN = FALSE` en A1, atributos peligrosos en `FALSE`, `rolconnlimit = 5`, cero
membresías, configuración por base correcta y ninguna función `SECURITY DEFINER` ejecutable
peligrosa. Si el rol ya existe al empezar, detenerse.

### 9.5 Verificación de conexión (solo con A2 y B)

```bash
# Positiva: debe conectar a turnobot con TLS.
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require" \
     -c "SELECT current_user, current_database(), current_setting('transaction_read_only');"

# Negativa: otra base debe fallar por HBA.
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot_migration_test?sslmode=require" \
     -c "SELECT 1;"

# Negativa: sin TLS debe fallar.
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=disable" \
     -c "SELECT 1;"

# Negativa: socket debe fallar si se eligió rechazo local.
psql "postgresql://turnobot_metrics_ro@/turnobot?host=/var/run/postgresql" \
     -c "SELECT 1;"
```

No usar `PGPASSWORD`; usar `.pgpass` o el prompt de libpq. Las pruebas negativas de conexión no
modifican datos, pero requieren autorización porque usan el rol y producción.

### 9.6 Pruebas negativas de privilegios (entorno aislado)

Ejecutar con una copia/entorno aislado con los mismos grants, no en producción:

- `SELECT customer_name, phone, customer_email FROM public.appointments;` → debe fallar.
- `SELECT external_customer_id FROM public.appointments;` → debe fallar.
- `SELECT * FROM public.appointments;` → debe fallar.
- `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE` sobre `appointments` → deben fallar.
- `CREATE TABLE ...` → debe fallar.
- `CREATE TEMP TABLE ...` → **no usar como criterio único**: puede fallar por el modo read-only
  por defecto y puede tener éxito si el rol desactiva ese default y `PUBLIC` conserva `TEMP`.
  Registrar el comportamiento y la aceptación del riesgo D2.
- `SELECT` sobre tablas no autorizadas → debe fallar.

### 9.7 Revocación D

```sql
-- NO EJECUTAR SIN AUTORIZACION D
ALTER ROLE turnobot_metrics_ro NOLOGIN;

SELECT pid, usename, datname, state, backend_start, query_start
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro';

SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro'
  AND pid <> pg_backend_pid();

REVOKE SELECT (status, business_id, appointment_date, appointment_time, resource_id, created_at)
ON TABLE public.appointments FROM turnobot_metrics_ro;

REVOKE SELECT (version, name, checksum, applied_at)
ON TABLE public.schema_migrations FROM turnobot_metrics_ro;

REVOKE ALL PRIVILEGES ON TABLE public.appointments FROM turnobot_metrics_ro;
REVOKE ALL PRIVILEGES ON TABLE public.schema_migrations FROM turnobot_metrics_ro;

REVOKE USAGE ON SCHEMA public FROM turnobot_metrics_ro;
REVOKE CONNECT ON DATABASE turnobot FROM turnobot_metrics_ro;

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot RESET ALL;
```

Después: retirar la regla HBA y recargar (B), eliminar `.pgpass`/DSN, verificar cero sesiones y
cero dependencias, y solo entonces `DROP ROLE`. No usar `DROP OWNED BY`.

---

## 10. Criterios para autorizar la creación

La creación no debe autorizarse hasta que se cumplan **todos** estos puntos:

1. **Evidencia vigente:** revalidar o aceptar formalmente la evidencia de A-11.13; si producción
   cambió, repetir el preflight de solo lectura.
2. **D1:** aceptar `PUBLIC CONNECT` y aprobar B con allow + reject, o aceptar por escrito el riesgo
   de conexión a otras bases.
3. **D2:** aceptar `PUBLIC TEMP` con controles, o aprobar C para revocarlo globalmente.
4. **D3:** aceptar `business_id` para D/G, o retirar D/G y no conceder la columna.
5. **D4:** aceptar el pool dedicado `min_size=1`, `max_size<=2`, timeout y backoff; confirmar un
   solo proceso.
6. **D5:** aceptar la verificación PII corregida, incluida `external_customer_id` y la fase
   posterior a 010.
7. **Rol ausente:** `turnobot_metrics_ro` no existe; si existe, detenerse e investigar.
8. **Sin grants peligrosos:** `PUBLIC` no tiene `SELECT` sobre las tablas/columnas de métricas.
9. **Sin RLS inesperado:** `appointments`/`schema_migrations` sin RLS o con políticas evaluadas; el
   rol no tiene `BYPASSRLS`.
10. **Sin funciones peligrosas:** ninguna función `SECURITY DEFINER` ejecutable que escriba o
    exponga PII; revisar de nuevo después de 011.
11. **SCRAM y TLS:** `password_encryption=scram-sha-256`, `ssl=on`, `listen_addresses=localhost`;
    plan de certificado (`require` o `verify-full`) aceptado.
12. **HBA listo:** bloque con allow + reject, orden correcto, respaldo y plan de recarga/reversión.
13. **Pool listo:** parámetros acotados y proceso separado; no reutilizar el pool de la app.
14. **PII y columnas:** grants exactos; `external_customer_id` no concedido; `customer_id` y
    `hold_expires_at` solo se verifican después de 010.
15. **Pruebas negativas:** definidas en entorno aislado, no en producción.
16. **Autorizaciones:** A y B otorgadas por separado; C no se usa para evitar B; D disponible para
    reversión.

**Criterios de aborto inmediato:**

- El rol ya existe sin origen conocido.
- `PUBLIC` tiene `SELECT` sobre tablas/columnas de métricas.
- Hay RLS sin política evaluada o el rol podría omitir políticas.
- Hay una función `SECURITY DEFINER` peligrosa ejecutable.
- El HBA no puede colocarse antes de las reglas generales, tiene error de sintaxis o la recarga
  falla.
- `password_encryption` no es SCRAM y no se autoriza el ajuste de sesión.
- SSL no está activo y no hay una decisión explícita de aceptar no-TLS.
- El pool no puede limitarse a `max_size<=2` o se pretenden varios procesos sin control.
- No hay decisión sobre `business_id`.
- Aparecen membresías, ownership o privilegios no previstos.
- Se intenta aplicar 010/011/012 o desplegar como parte de esta habilitación.
- Se requiere modificar `PUBLIC` o configuración global sin C.

---

## 11. Reversión y recuperación

### 11.1 Reversión de HBA (B)

1. Restaurar el respaldo de `pg_hba.conf`.
2. Recargar PostgreSQL.
3. Verificar `pg_hba_file_rules` sin errores y que las reglas generales volvieron a estar activas.
4. Confirmar que el rol no tiene sesiones activas si se va a retirar.

### 11.2 Reversión de rol y grants (D)

1. `ALTER ROLE ... NOLOGIN`.
2. Terminar sesiones del rol con autorización D.
3. Revocar `SELECT` por columna antes de los privilegios de tabla.
4. Revocar `USAGE` y `CONNECT` explícitos.
5. `ALTER ROLE ... IN DATABASE turnobot RESET ALL`.
6. Retirar HBA (B), `.pgpass` y DSN.
7. Verificar dependencias; recién entonces `DROP ROLE`.

### 11.3 Reversión del pool/DSN (operativa)

- Detener el proceso de métricas.
- Cerrar el pool dedicado.
- Eliminar la variable de entorno y el archivo `.pgpass` del usuario del servicio.
- Verificar que no queden sesiones del rol.

---

## 12. Cierre de esta fase

- No se conectó a producción.
- No se ejecutó SQL.
- No se creó `turnobot_metrics_ro`.
- No se otorgaron ni revocaron permisos.
- No se modificó `pg_hba.conf`, `postgresql.conf` ni se recargó PostgreSQL.
- No se aplicaron 010, 011 ni 012.
- No se modificó AWS, IAM, SSM, EC2 ni backups.
- No se modificaron archivos rastreados.
- Nuevo archivo no rastreado:
  `docs/audits/IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md`.
- Archivo actualizado no rastreado:
  `docs/audits/IDENTIDAD_CLIENTES_A112_PROCEDIMIENTO_RO_CORREGIDO.md`.
- No se hizo commit ni push.

**A-11 permanece ABIERTO.** La creación y cualquier cambio de HBA, `PUBLIC` o configuración
requieren las autorizaciones A/B/C/D correspondientes.

---

## 13. Dictamen

**DISEÑO LISTO PARA AUTORIZACIÓN.**

El diseño queda técnicamente completo para que el propietario decida. Las condiciones abiertas son
de aceptación explícita y de autorización, no fallas del esquema:

- D1/D2: aceptar `PUBLIC CONNECT`/`TEMP` con B y controles, o abrir C.
- D3: aceptar `business_id` para D/G, o retirar D/G.
- D4: pool dedicado y un solo proceso.
- D5: verificación PII corregida.
- B antes de `LOGIN`; A y B separadas; D para revertir.

Si el propietario no acepta los riesgos residuales o no autoriza B, el dictamen debe cambiar a
**REQUIERE CORRECCIONES** antes de crear el rol. No se declara el rol habilitado ni se afirma que
producción esté modificada.
