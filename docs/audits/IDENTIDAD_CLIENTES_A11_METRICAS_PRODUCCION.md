# Identidad de Clientes — A-11.4: Métricas Reales de Producción (Preparación)

> **ESTADO: SUPERADO (PostgreSQL 16).** Este documento se conserva como evidencia histórica y **no debe usarse como runbook vigente**. La referencia operativa actual es PostgreSQL 18.7: [`IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md`](IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md). Sus resultados corresponden al entorno y la versión documentados; no se reinterpretan como ejecutados en 18.7.

**Fecha:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** preparación de procedimiento. **No** se ejecutó ninguna consulta ni comando contra
producción. A-11 permanece **ABIERTO**.

**Etiquetas:** **Verificado** (comprobado en el repositorio) · **Inferencia** (deducción no medida) ·
**No comprobado** (pendiente).

---

## 1. Objetivo y alcance

Preparar consultas PostgreSQL de **solo lectura** y comandos de infraestructura de **solo consulta**
para que el operador dimensione un staging PostgreSQL 16 representativo de TurnoBot: versión,
recursos EC2, tamaño de la base y de `appointments`, distribución de reservas por estado y por
comercio, y actividad reciente.

**Fuera de alcance:** conectarse a producción o staging, ejecutar SQL, AWS CLI, SSH o SSM, leer
secretos, copiar backups o modificar datos.

## 2. Tablas y columnas verificadas

**Verificado en `migrations_pg/001_initial_schema.sql` (`appointments`, líneas 148-166) y
`migrations_pg/010_customer_identity.sql` (líneas 226-229):**

| Columna | Tipo | Nota |
|---|---|---|
| `id` | BIGINT identity PK | |
| `customer_name` | TEXT NOT NULL | **PII — no consultar** |
| `phone` | TEXT | **PII — no consultar** |
| `customer_email` | TEXT | **PII — no consultar** |
| `service` | TEXT NOT NULL | |
| `appointment_date` | DATE NOT NULL | fecha del turno (NO es fecha de creación) |
| `appointment_time` | TIME NOT NULL | |
| `appointment_end` | TIME NOT NULL | |
| `duration` | INTEGER NOT NULL | |
| `status` | TEXT NOT NULL DEFAULT 'confirmed' | sin `CHECK` en PostgreSQL |
| `created_at` | TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP | **fecha real de creación** |
| `business_id` | BIGINT NOT NULL → `businesses(id)` | |
| `management_token_hash` | TEXT | secreto — no consultar |
| `resource_id` | BIGINT → `resources(id)` | |
| `idempotency_key` | TEXT | |
| `customer_id` | BIGINT → `customers(id)` | agregada en 010 |
| `hold_expires_at` | TIMESTAMPTZ | agregada en 010 |

**Relación:** `appointments.business_id → businesses.id` (verificado). `businesses` tiene `id`,
`name`, `slug`, `active`, `pending`, `created_at` (verificado en 001, líneas 100-114).

**Estados de reserva observados en el código** (la columna no tiene `CHECK`, así que el conjunto real
debe confirmarse con la consulta C de la sección 3):

- `confirmed` (creación por defecto), `cancelled` (`services/appointments.py:1477`),
  `completed` (leído en `services/loyalty.py:408`, `services/metrics.py:318`),
  `pending_verification` (fase de identidad, `migrations_pg/010_customer_identity.sql:16-17`).

**Campo temporal de creación:** `created_at`. **No** se usa `appointment_date` como proxy de
creación. **Verificado.**

**Limitación:** si existieran estados distintos a los anteriores, se obtendrán con `GROUP BY status`
(consulta C), no se asumen.

## 3. Consultas PostgreSQL de solo lectura

**Prefijo obligatorio para cada bloque** (transacción de solo lectura + límites de tiempo). En `psql`:
`\set ON_ERROR_STOP on`.

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
-- ... consulta ...
COMMIT;
```

`SET LOCAL` no escribe datos y la transacción `READ ONLY` rechaza cualquier INSERT/UPDATE/DELETE/DDL
accidental. Extra de seguridad opcional para la sesión: `SET default_transaction_read_only = on;`.

Si una consulta supera `statement_timeout` (30 s) o `lock_timeout` (5 s), **detener la recopilación y
reportarlo**; no aumentar los timeouts automáticamente.

### A. Versión y configuración (obligatoria)

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
SHOW server_version;
SHOW server_version_num;
SELECT version();
SELECT current_database(), current_user, inet_server_addr(), inet_server_port();
SELECT name, setting, unit
FROM pg_settings
WHERE name IN (
    'server_version', 'max_connections', 'superuser_reserved_connections',
    'shared_buffers', 'work_mem', 'maintenance_work_mem', 'effective_cache_size',
    'max_wal_size', 'checkpoint_timeout',
    'statement_timeout', 'lock_timeout', 'idle_in_transaction_session_timeout',
    'TimeZone', 'standard_conforming_strings'
)
ORDER BY name;
COMMIT;
```

### B. Tamaño (obligatoria)

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
SELECT pg_size_pretty(pg_database_size(current_database())) AS db_total,
       pg_database_size(current_database()) AS db_total_bytes;
SELECT pg_size_pretty(pg_total_relation_size('public.appointments')) AS appointments_total,
       pg_size_pretty(pg_relation_size('public.appointments'))     AS heap,
       pg_size_pretty(pg_indexes_size('public.appointments'))      AS indexes;
SELECT c.relname AS index_name,
       pg_size_pretty(pg_relation_size(c.oid)) AS size,
       i.indisunique, i.indisvalid, i.indisready,
       pg_get_indexdef(c.oid) AS definition
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indrelid = 'public.appointments'::regclass
ORDER BY pg_relation_size(c.oid) DESC;
SELECT relname, pg_size_pretty(pg_total_relation_size(relid)) AS total
FROM pg_stat_user_tables
WHERE relname IN (
    'appointments', 'customers', 'customer_channels', 'business_customers',
    'contact_verifications', 'customer_consents', 'customer_sessions',
    'trusted_devices', 'notification_log', 'businesses'
)
ORDER BY pg_total_relation_size(relid) DESC;
COMMIT;
```

`pg_stat_user_tables` solo devuelve tablas existentes (seguro si alguna aún no existe).

### C. Reservas (obligatoria)

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
SELECT COUNT(status) AS total FROM appointments;  -- status NOT NULL: mismo total que COUNT(*)
SELECT status, COUNT(*) AS n,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS pct
FROM appointments
GROUP BY status
ORDER BY n DESC;
SELECT COUNT(*) FILTER (WHERE status = 'confirmed')           AS confirmed,
       COUNT(*) FILTER (WHERE status = 'pending_verification') AS pending_verification,
       COUNT(*) FILTER (WHERE status = 'cancelled')            AS cancelled,
       COUNT(*) FILTER (WHERE status = 'completed')            AS completed,
       COUNT(*) FILTER (WHERE status NOT IN
           ('confirmed', 'pending_verification', 'cancelled', 'completed')) AS otros
FROM appointments;
COMMIT;
```

### D. Distribución por comercio (obligatoria, agregada sin identificadores)

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
WITH per_business AS (
    SELECT business_id, COUNT(*) AS n
    FROM appointments
    GROUP BY business_id
)
SELECT COUNT(*)                                   AS negocios_con_reservas,
       ROUND(AVG(n), 2)                            AS promedio,
       PERCENTILE_CONT(0.5)  WITHIN GROUP (ORDER BY n) AS mediana,
       PERCENTILE_CONT(0.9)  WITHIN GROUP (ORDER BY n) AS p90,
       PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY n) AS p95,
       MAX(n)                                     AS maximo
FROM per_business;
COMMIT;
```

La salida no contiene `business_id`, nombres, slugs ni datos de clientes; el identificador solo se usa
internamente para agrupar.

### E. Actividad reciente (obligatoria; usa `created_at`)

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
SELECT COUNT(*) FILTER (WHERE created_at >= now() - INTERVAL '30 days')  AS ultimos_30d,
       COUNT(*) FILTER (WHERE created_at >= now() - INTERVAL '90 days')  AS ultimos_90d,
       COUNT(*) FILTER (WHERE created_at >= now() - INTERVAL '365 days') AS ultimos_365d,
       COUNT(*)                                                          AS total,
       MIN(created_at)                                                   AS primer_registro,
       MAX(created_at)                                                   AS ultimo_registro
FROM appointments;
COMMIT;
```

### F. Opcionales (baratas)

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
-- Estimación rápida de filas (sin escanear la tabla):
SELECT reltuples::bigint AS estimacion_filas, relpages
FROM pg_class WHERE oid = 'public.appointments'::regclass;
-- Histograma mensual de creación (13 meses):
SELECT date_trunc('month', created_at) AS mes, COUNT(*) AS n
FROM appointments
GROUP BY 1 ORDER BY 1 DESC LIMIT 13;
COMMIT;
```

### 3.1 Secuencia recomendada de ejecución

Ejecutar **secuencialmente, nunca en paralelo** sobre producción:

1. **Primero (baratas, en cualquier momento):**
   - A. Versión y configuración.
   - B. Tamaños de tablas e índices.
   - Metadatos de infraestructura (comandos AWS de la sección 4).
2. **Después, en horario de baja actividad:**
   - C. Reservas por estado.
   - D. Distribución por comercio.
   - E. Actividad de los últimos 30, 90 y 365 días.

Si una consulta necesita plan de ejecución, usar **`EXPLAIN` normal**. **No usar `EXPLAIN ANALYZE` en
producción** (ejecuta realmente la consulta y agrega carga). Si una consulta supera `statement_timeout`
(30 s), **detener la recopilación y reportarlo**; no aumentar los timeouts automáticamente.

## 4. Comandos AWS de solo lectura

Región documentada `us-east-2`; **verificarla** antes de usarla. Perfil de solo lectura
`turnobot-readonly` (AGENTS.md); **no se asume que sus permisos sigan vigentes**: si falla, reportar el
error y no cambiar de perfil sin autorización. No ejecutar durante esta fase.

```powershell
aws sts get-caller-identity --profile turnobot-readonly --region us-east-2
aws configure get region --profile turnobot-readonly

# Tipo de instancia, estado y zona (instancia de producción documentada en SERVERS.md)
aws ec2 describe-instances --profile turnobot-readonly --region us-east-2 `
  --instance-ids i-008fce10e17156007 `
  --query "Reservations[].Instances[].{InstanceType:InstanceType,State:State.Name,AZ:Placement.AvailabilityZone,LaunchTime:LaunchTime}" `
  --output table

# vCPU y memoria del tipo de instancia detectado arriba (reemplazar <TIPO>)
aws ec2 describe-instance-types --profile turnobot-readonly --region us-east-2 `
  --instance-types <TIPO> `
  --query "InstanceTypes[].{Type:InstanceType,vCPU:VCpuInfo.DefaultVCpus,MemMiB:MemoryInfo.SizeInMiB}" `
  --output table

# Volúmenes EBS asociados: tamaño, tipo, IOPS, throughput y estado
aws ec2 describe-volumes --profile turnobot-readonly --region us-east-2 `
  --filters "Name=attachment.instance-id,Values=i-008fce10e17156007" `
  --query "Volumes[].{Id:VolumeId,SizeGiB:Size,Type:VolumeType,IOPS:Iops,Throughput:Throughput,State:State,AZ:AvailabilityZone}" `
  --output table
```

## 5. Comandos de inspección del sistema operativo

Solo lectura. **No forman parte de los permisos recomendados de esta tarea:** ejecutarlos requiere
acceso de shell del operador (por ejemplo EC2 Instance Connect o SSH), que **no** se autoriza aquí.
**No se recomienda SSM para esta tarea** (ver sección 6.2). **No ejecutados.**

```bash
# Recursos
nproc
free -h
df -hT /
df -hT /home
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT
# Sistema
uname -a
cat /etc/os-release
# Versión de PostgreSQL instalada
sudo -u postgres psql -Atc "SHOW server_version;"
sudo -u postgres psql -Atc "SELECT pg_size_pretty(pg_database_size(current_database()));"
```

Los dos últimos comandos son de solo lectura; recalcar que `psql -c` ejecuta una sola sentencia sin
transacción explícita, por eso para las métricas detalladas se prefiere el bloque `READ ONLY` de la
sección 3.

## 6. Permisos necesarios (mínimo privilegio)

### 6.1 PostgreSQL

**Columnas realmente usadas por las consultas de la sección 3:**

| Tabla | Columnas necesarias | Consultas |
|---|---|---|
| `appointments` | `status` | C, y filtros de C |
| `appointments` | `business_id` | D (agrupación) |
| `appointments` | `created_at` | E, F |
| `businesses` | **ninguna** | Solo aparece por nombre en catálogo (`pg_stat_user_tables`); no se lee ninguna columna |

Los catálogos (`pg_settings`, `pg_class`, `pg_index`, `pg_stat_user_tables`) se leen sin privilegios
especiales sobre las tablas. **No se requiere acceso a `customer_name`, `phone`, `customer_email` ni
`management_token_hash`.**

**GRANT recomendado (documentado; NO ejecutado):**

```sql
-- Crear un rol dedicado (NO ejecutar desde este documento)
-- CREATE ROLE turnobot_metrics_ro LOGIN PASSWORD '...';  -- credencial gestionada fuera del repo
GRANT CONNECT ON DATABASE <base> TO turnobot_metrics_ro;
GRANT USAGE ON SCHEMA public TO turnobot_metrics_ro;
-- Asegurar que no haya privilegios amplios heredados/directos:
REVOKE ALL ON public.appointments FROM turnobot_metrics_ro;
-- Solo las columnas necesarias:
GRANT SELECT (status, business_id, created_at) ON public.appointments TO turnobot_metrics_ro;
ALTER ROLE turnobot_metrics_ro SET default_transaction_read_only = on;
```

**Prohibido (no documentar como permiso):** `GRANT SELECT ON public.appointments` (tabla completa);
`INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `CREATE`; privilegios de propietario (`ALTER`, `DROP`,
`REFERENCES`, `TRIGGER`); cualquier columna personal (`customer_name`, `phone`, `customer_email`,
`management_token_hash`).

**Herencia de privilegios:** un `GRANT` por columna **no restringe** si el rol es superusuario
(`rolsuper`) o es miembro de otro rol que tenga `SELECT` a nivel de tabla sobre `appointments`.
Verificar membresías y privilegios **efectivos** antes de ejecutar:

```sql
BEGIN TRANSACTION READ ONLY;
-- Membresías directas (¿hereda un rol con acceso amplio?)
SELECT otorgado.rolname AS rol_otorgado, otorgado.rolsuper, otorgado.rolinherit,
       am.admin_option
FROM pg_auth_members am
JOIN pg_roles otorgado ON otorgado.oid = am.roleid
JOIN pg_roles miembro  ON miembro.oid  = am.member
WHERE miembro.rolname = 'turnobot_metrics_ro';

-- Privilegios a nivel de tabla concedidos en public.appointments
SELECT grantee, privilege_type, is_grantable
FROM information_schema.role_table_grants
WHERE table_schema = 'public' AND table_name = 'appointments'
ORDER BY grantee, privilege_type;

-- Privilegios por columna del rol
SELECT grantee, column_name, privilege_type
FROM information_schema.role_column_grants
WHERE table_schema = 'public' AND table_name = 'appointments'
  AND grantee = 'turnobot_metrics_ro'
ORDER BY column_name;

-- Comprobación efectiva
SELECT has_table_privilege('turnobot_metrics_ro','public.appointments','SELECT') AS select_tabla,
       has_column_privilege('turnobot_metrics_ro','public.appointments','status','SELECT')      AS status,
       has_column_privilege('turnobot_metrics_ro','public.appointments','business_id','SELECT') AS business_id,
       has_column_privilege('turnobot_metrics_ro','public.appointments','created_at','SELECT')  AS created_at,
       has_column_privilege('turnobot_metrics_ro','public.appointments','customer_name','SELECT') AS pii; -- debe ser false
COMMIT;
```

Interpretación: `customer_name` y demás columnas personales deben dar `false`; si `select_tabla` es
`true`, hay un `SELECT` a nivel de tabla (heredado o directo) que **anula** la restricción por columna y
debe investigarse. En `psql`, `\dp public.appointments` muestra el ACL completo.

### 6.2 AWS IAM

- `sts:GetCallerIdentity`
- `ec2:DescribeInstances`
- `ec2:DescribeInstanceTypes`
- `ec2:DescribeVolumes`

Perfil `turnobot-readonly`; verificar la región antes de ejecutar. **No se recomienda SSM:** los
permisos `ssm:SendCommand` y `ssm:StartSession` permiten **ejecutar comandos en instancias
administradas** y obtener una shell remota; no equivalen a acceso de solo lectura. No se incluyen para
esta tarea. No se amplían permisos ni se proponen cambios IAM.

## 7. Formato para registrar resultados

| Dato | Valor obtenido | Fecha/hora | Observaciones |
|---|---|---|---|
| Versión PostgreSQL (`server_version`) | | | |
| Base de datos / usuario consultado | | | |
| Instancia EC2 (tipo) | | | |
| vCPU | | | |
| RAM (MiB) | | | |
| Volumen EBS (GiB / tipo / IOPS) | | | |
| Espacio libre en disco | | | |
| Región AWS | | | |
| Tamaño total de la base | | | |
| Tamaño `appointments` (total/heap/índices) | | | |
| Total de reservas | | | |
| Reservas `confirmed` (%) | | | |
| Reservas `pending_verification` (%) | | | |
| Reservas `cancelled` (%) | | | |
| Reservas `completed` (%) | | | |
| Otros estados | | | |
| Comercios con reservas | | | |
| Promedio reservas/comercio | | | |
| Mediana | | | |
| p90 / p95 | | | |
| Máximo por comercio | | | |
| Reservas últimos 30/90/365 días | | | |
| Primer/último `created_at` | | | |
| `statement_timeout` / `lock_timeout` del servidor | | | |

## 8. Advertencias de privacidad y rendimiento

**Privacidad:**
- No consultar ni volcar `customer_name`, `phone`, `customer_email`, `management_token_hash` ni
  contenido de reservas individuales.
- La salida debe ser exclusivamente agregada; la consulta D no muestra identificadores de comercio.
- No imprimir credenciales, claves ni contenido de `.env`.
- Si se comparte la salida, revisar que no contenga datos personales.

**Rendimiento:**
- C y D escanean `appointments` completa (agregación); E hace lo mismo con `created_at`. En tablas
  grandes puede tardar. Ejecutar en horario de baja carga y con `statement_timeout` acotado.
- Para mitigar: ejecutar primero `EXPLAIN` (sin `ANALYZE`) de cada consulta; usar la estimación F
  (`reltuples`) si el conteo exacto resulta costoso; considerar una réplica de lectura si existiera
  (no documentada).
- `pg_database_size` y los tamaños de relaciones son relativamente baratos.
- No ejecutar múltiples bloques en paralelo sobre producción.

## 9. Criterios para dimensionar el staging

Con los datos recogidos (sin inventarlos):

1. **Volumen de reservas:** staging con al menos `max(100.000, reservas_de_producción)` filas si la
   capacidad lo permite; si no, al menos el p95 de la distribución por comercio escalado para reproducir la cola.
2. **Mezcla de estados:** reproducir las proporciones de `confirmed` / `pending_verification` /
   `cancelled` / `completed` observadas (relevante para el índice parcial).
3. **Distribución multi-comercio:** usar `negocios_con_reservas`, mediana, p90 y máximo para modelar
   el sesgo (no un único comercio uniforme).
4. **Almacenamiento:** disco del staging ≥ 2× el tamaño de la base de producción (margen para índices
   temporales y `CONCURRENTLY`).
5. **Hardware:** instancia comparable a producción (misma familia o inferior documentada) para no
   subestimar el bloqueo; PostgreSQL **16**, idealmente misma minor.
6. **Actividad reciente:** si el volumen de los últimos 365 días difiere mucho del total, priorizar la
   ventana reciente como referencia operativa.

---

**Estado: A-11 ABIERTO. PROCEDIMIENTO PREPARADO. SIN CONEXIONES NI EJECUCIÓN CONTRA PRODUCCIÓN. ESPERANDO QUE EL OPERADOR RECOPILE Y COMPARTA LOS RESULTADOS.**
