# Identidad de Clientes — A-11.8: Métricas Reales y Restauración Aislada

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** verificación de solo lectura y restauración en contenedor aislado. **No** se ejecutó
la migración 010 en producción. **No** se ejecutó SQL de escritura sobre producción. **No** se
modificó AWS, backups ni laboratorios existentes. **A-11 permanece ABIERTO.**

**Etiquetas:** **Verificado** (comprobado) · **Snapshot** (dato medido sobre la copia de backup) ·
**Pendiente** (no medido por falta de acceso autorizado).

---

## Resumen ejecutivo

| Verificación | Estado | Evidencia |
|---|---|---|
| Conexión PostgreSQL de métricas de solo lectura | **No disponible** | `TURNOBOT_METRICS_PG_URL` ausente en repo local y en `/etc/turnobot.env` / `/etc/turnobot-monitoring.env` |
| Métricas en vivo de producción | **Pendiente** | Sin DSN autorizado; no se usaron credenciales de app ni admin |
| Métricas del snapshot de producción (backup) | **Verificado (Snapshot)** | Backup restaurado localmente; 42 tablas, 23 reservas, versión 9 |
| Duplicados bajo clave del índice 010 | **0** (Snapshot) | 0 grupos, 0 filas extra |
| Índices de `appointments` | **Verificado (Snapshot)** | 9 índices, todos `valid`/`ready` |
| Checksum del backup | **Verificado** | SHA256 esperado = calculado |
| Restauración aislada | **Verificado** | `pg_restore` exit 0, sin errores ni advertencias |
| Migración 010 | **No ejecutada** (ni en producción ni en el restore) | — |

**Conclusión anticipada:** la restauración es válida y el snapshot confirma un dataset productivo
muy pequeño (23 turnos, 11 MB, versión 9). Las métricas *en vivo* siguen pendientes por ausencia de
una credencial de solo lectura. A-11 **no** debe autorizarse aún; falta crear el rol de métricas,
medir parámetros vivos y aprobar ventana.

---

## 1. Acceso disponible y permisos

### 1.1 Búsqueda de una conexión de métricas (sin leer valores)

**Verificado:**

- Repositorio local `.env`: solo existe la variable `TURNOBOT_PG_URL` (nombre). **No** existe
  `TURNOBOT_METRICS_PG_URL`.
- Servidor de producción, unidad `turnobot.service`:
  - `EnvironmentFiles=/etc/turnobot.env`
  - `EnvironmentFiles=/etc/turnobot-monitoring.env`
  - Variable `TURNOBOT_METRICS_PG_URL` **ausente** en el entorno del servicio.
- Comprobación de **presencia** (solo nombre, sin imprimir valores) en ambos `EnvironmentFiles`:
  `/etc/turnobot.env: METRICS_VAR=absent` y `/etc/turnobot-monitoring.env: METRICS_VAR=absent`.

**Resultado:** no existe una conexión PostgreSQL de métricas con permisos limitados. Por regla de la
tarea **no** se usó `TURNOBOT_PG_URL`, ni credenciales de la aplicación, ni credenciales de
administrador, y **no** se ejecutó SQL administrativo con `turnobot-operator`.

### 1.2 Permisos necesarios (mínimo privilegio)

Para obtener las métricas se requiere una **credencial dedicada de solo lectura**. Propuesta
(documentada, **NO creada ni ejecutada** en esta tarea):

```sql
-- NO EJECUTADO. Credencial gestionada fuera del repositorio.
CREATE ROLE turnobot_metrics_ro LOGIN PASSWORD '***';
GRANT CONNECT ON DATABASE turnobot TO turnobot_metrics_ro;
GRANT USAGE ON SCHEMA public TO turnobot_metrics_ro;

-- Solo columnas no personales necesarias para agregados:
GRANT SELECT (status, business_id, appointment_date, appointment_time, resource_id, created_at)
  ON public.appointments TO turnobot_metrics_ro;
GRANT SELECT (version) ON public.schema_migrations TO turnobot_metrics_ro;

ALTER ROLE turnobot_metrics_ro SET default_transaction_read_only = on;
```

Notas de mínimo privilegio:

- **No** conceder `SELECT` a nivel de tabla sobre `appointments` (anularía la restricción por columna).
- **No** conceder acceso a `customer_name`, `phone`, `customer_email`, `management_token_hash` ni
  `customer_id`.
- Usar `COUNT(status)` en lugar de `COUNT(*)` para que el conteo funcione con privilegio por columna
  (`status` es `NOT NULL`, por lo que el total coincide).
- Los tamaños (`pg_database_size`, `pg_relation_size`, `pg_indexes_size`) y los catálogos
  (`pg_class`, `pg_index`, `pg_settings`) no requieren privilegios sobre columnas personales.
- Verificar privilegios **efectivos** antes de usar el rol (membresías y herencia), con
  `has_table_privilege`/`has_column_privilege` y `information_schema.role_column_grants`.
- El rol debe ejecutarse en transacciones `READ ONLY` con `statement_timeout=30s` y `lock_timeout=5s`.

**Requiere autorización explícita** crear el rol y otorgar estos permisos. No se solicita ni se
ejecuta en A-11.8.

---

## 2. Métricas reales verificadas

### 2.1 Producción en vivo

**Pendiente.** Sin `TURNOBOT_METRICS_PG_URL` no se realizó ninguna conexión a producción. No se
sortearon restricciones ni se usaron credenciales de la aplicación o administrador.

### 2.2 Snapshot de producción (backup restaurado)

Los siguientes valores se midieron sobre la **copia restaurada** del backup
`turnobot-pg-20261210-033055.dump` (creado **2026-12-10 03:30:55 UTC**). Son un **snapshot** de
producción, no una lectura en vivo.

| Dato | Valor | Fuente |
|---|---|---|
| Versión PostgreSQL del origen | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` | Cabecera del dump |
| Tamaño total de la base | **11 MB** | `pg_database_size` |
| Tamaño de `appointments` (total) | **152 kB** | `pg_total_relation_size` |
| Cantidad total de turnos | **23** | `COUNT(*)` sobre la copia |
| Tablas base en `public` | **42** | `information_schema.tables` |
| Comercios (`businesses`) | **2** | `COUNT(*)` sobre la copia |
| Versión de migraciones registrada | **9** | `max(schema_migrations.version)` |
| Extensiones | `btree_gin`, `pg_trgm`, `plpgsql` | `pg_extension` |

**Distribución por estado de `appointments` (snapshot):**

| Estado | Turnos |
|---|---|
| `cancelled` | 11 |
| `confirmed` | 9 |
| `completed` | 3 |
| `pending_verification` | 0 |

**Conteos por tabla con filas > 0 (snapshot, solo agregados):**

| Tabla | Filas |
|---|---|
| conversation_messages | 155 |
| sessions | 34 |
| audit_log | 27 |
| appointments | 23 |
| platform_sessions | 16 |
| weekly_schedules | 14 |
| conversation_analytics | 13 |
| conversation_sessions | 10 |
| schema_migrations | 9 |
| roles | 4 |
| platform_ai_providers | 3 |
| services | 3 |
| business_settings | 2 |
| business_users | 2 |
| business_visual_identity | 2 |
| businesses | 2 |
| invitations | 2 |
| loyalty_settings | 2 |
| notification_log | 2 |
| users | 2 |
| password_reset_tokens | 1 |
| platform_users | 1 |
| schema_version | 1 |

Las 19 tablas restantes están vacías (0 filas). **No se consultó ni se muestra PII.**

---

## 3. Duplicados

Consulta sobre la clave **exacta** del índice 010, restringida a los estados que el índice cubre
(`confirmed` y `pending_verification`), en el snapshot:

```sql
SELECT business_id, appointment_date, appointment_time,
       COALESCE(resource_id, -1) AS rid, count(*) AS n
FROM public.appointments
WHERE status IN ('confirmed','pending_verification')
GROUP BY 1,2,3,4
HAVING count(*) > 1;
```

**Resultado (Snapshot):** **0 grupos duplicados**, **0 filas extra**.

Observación: en el snapshot no existen filas `pending_verification`, por lo que el resultado es
idéntico bajo el predicado actual (`status = 'confirmed'`) y bajo el predicado de 010
(`status IN ('confirmed','pending_verification')`). No habría conflicto al crear el nuevo índice
único.

---

## 4. Estado de índices (snapshot)

`appointments` tiene **9 índices**, todos `indisvalid = true` e `indisready = true`:

| Índice | Único | Definición (resumen) |
|---|---|---|
| `appointments_pkey` | Sí | `(id)` |
| `unique_confirmed_appointment_slot` | Sí | `(business_id, appointment_date, appointment_time, COALESCE(resource_id,-1)) WHERE status = 'confirmed'` |
| `unique_appointment_idempotency_key` | Sí | `(business_id, idempotency_key) WHERE idempotency_key IS NOT NULL` |
| `idx_appointments_business` | No | `(business_id)` |
| `idx_appointments_business_external_customer` | No | `(business_id, external_customer_id) WHERE external_customer_id IS NOT NULL` |
| `idx_appointments_date_status` | No | `(appointment_date, status)` |
| `idx_appointments_management_token` | No | `(management_token_hash)` |
| `idx_appointments_phone` | No | `(phone)` |
| `idx_appointments_status` | No | `(status)` |

El índice que la migración 010 reemplaza es `unique_confirmed_appointment_slot` (predicado
`status='confirmed'`). El nuevo índice usará
`(business_id, appointment_date, appointment_time, COALESCE(resource_id, -1))`
`WHERE status IN ('confirmed','pending_verification')`.

---

## 5. Parámetros PostgreSQL

**Producción en vivo: Pendiente.** No se pudo leer `pg_settings` (sin DSN autorizado).

**Aclaración importante:** el dump `pg_dump -Fc` **no** incluye `postgresql.conf` ni la configuración
del servidor. Por lo tanto, los `pg_settings` del contenedor de restauración corresponden a los
valores por defecto de la imagen `postgres:18`, **no** a producción, y no se usan como sustituto.

Los timeouts de sesión `lock_timeout=5s` y `statement_timeout=30s` documentados en A-11 provienen del
código (`configure_pg_session` en `database/pg_pool.py`), no de la configuración del servidor. Los
parámetros efectivos del servidor de producción siguen **sin verificar**.

---

## 6. Backup y checksum

**Objeto S3 (solo lectura):**

| Campo | Valor |
|---|---|
| Bucket | `turnobot-backups-528120377808-us-east-2-an` |
| Key | `postgres/2026/12/turnobot-pg-20261210-033055.dump` |
| Tamaño | **177.776 bytes** |
| Última modificación | `2026-12-10T03:30:58+00:00` |
| Cifrado en reposo | `AES256` (SSE-S3) |
| ETag | `22267d586c9db0666001bf60540b0663` |
| Sidecar SHA256 | `postgres/2026/12/turnobot-pg-20261210-033055.dump.sha256` (99 bytes) |

**Integridad:**

- SHA256 esperado (sidecar): `3fe2fa9ecb6eaf586dd9afa8d1a75b39f9e9ed08a5afbf2b318d4d6371be2ffa`
- SHA256 calculado local: `3fe2fa9ecb6eaf586dd9afa8d1a75b39f9e9ed08a5afbf2b318d4d6371be2ffa`
- **Coincide.**

**Metadatos del dump (cabecera `pg_restore -l`):**

- `Format: CUSTOM`, `Compression: gzip`, `Dump Version: 1.16-0`
- `dbname: turnobot`, `TOC Entries: 457`
- `Dumped from database version: 18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)`
- `Dumped by pg_dump version: 18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)`

El backup **no fue modificado ni eliminado**. Se descargó una copia local en un directorio temporal
protegido para la prueba; contiene datos reales y no debe publicarse ni commitearse.

---

## 7. Resultado de la restauración

### 7.1 Entorno

| Elemento | Valor |
|---|---|
| Contenedor | `turnobot-a118-restore-pg18-lab` |
| Imagen | `postgres:18` (`sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328`) |
| Volumen | `turnobot-a118-restore-pgdata` (exclusivo) |
| Red | `none` (sin red; sin puertos publicados) |
| Base destino | `turnobot_restore_a118` |
| Versión destino | `PostgreSQL 18.7 (Debian 18.7-1.pgdg13+5)` |
| Laboratorios previos | No usados (`turnobot-a11-final-lab`, `turnobot-a117-pg18-lab`, `turnobot-pg-isolated` intactos) |

### 7.2 Ejecución

Comando equivalente al del proyecto (`scripts/restore_postgresql.py`):

```
pg_restore --clean --if-exists --no-owner --no-privileges \
  --dbname=turnobot_restore_a118 /tmp/restore.dump
```

- Código de salida: **0**
- Errores: **0**
- Advertencias: **0**
- Salida: vacía.

Nota operativa: el primer intento falló únicamente porque `docker exec` ejecutó `pg_restore` como
`root` (`FATAL: role "root" does not exist`), antes de tocar datos. Se repitió con `-U postgres` y
terminó correctamente.

### 7.3 Verificación posterior

| Verificación | Resultado |
|---|---|
| PostgreSQL inicia | Sí (`pg_isready` OK) |
| Restauración sin errores | Sí (exit 0, 0 errores, 0 advertencias) |
| Tablas base en `public` | **42** |
| Extensiones restauradas | `btree_gin`, `pg_trgm`, `plpgsql` |
| `schema_migrations` | 9 filas; **versión máxima = 9** |
| `appointments` | 23 filas |
| Duplicados (clave 010) | 0 |
| Índices de `appointments` | 9, todos válidos y listos |
| Tablas creadas por 010 | **Las 8 ausentes** (producción está en versión 9) |
| Migración 010 sobre el restore | **No ejecutada** |

Las 8 tablas que crea `migrations_pg/010_customer_identity.sql` —`customers`,
`customer_channels`, `business_customers`, `contact_verifications`, `customer_sessions`,
`trusted_devices`, `customer_consents`, `identity_backfill_issues`— **no existen** en el snapshot,
confirmando que producción no tiene aplicada la migración 010. `notification_log` sí existe, pero es
anterior a 010 (2 filas).

---

## 8. Limitaciones

- **Sin métricas en vivo:** no hay DSN de solo lectura; los valores son de un snapshot.
- **Antigüedad del snapshot:** el backup es del **2026-12-10 03:30:55 UTC** (≈1 día). No refleja
  cambios posteriores.
- **Parámetros del servidor no verificados:** el dump no incluye `postgresql.conf`; los
  `pg_settings` del contenedor no representan producción.
- **Destino Debian vs origen Ubuntu:** misma versión mayor/menor (18.7) pero distinto empaquetado
  (`pgdg13+5` vs `0ubuntu0.26.04.1`). No se observaron diferencias.
- **Sin estadísticas del planificador:** no se ejecutó `ANALYZE`; los conteos se hicieron con
  `COUNT(*)`, no con estimaciones.
- **No se probó la aplicación contra el restore** ni conexiones de red (contenedor sin red, por
  diseño).
- **Datos reales presentes:** el dump restaurado contiene información productiva; se mantiene local
  y no se expuso PII.

---

## 9. Riesgos restantes

1. **Migración 010 aún no aplicada.** El snapshot está en versión 9; la ventana sigue pendiente.
2. **Bloqueo durante el cambio de índice.** 010 hace `DROP INDEX` + `CREATE UNIQUE INDEX` (no
   `CONCURRENTLY`) dentro de la migración; el `DROP` toma `ACCESS EXCLUSIVE` y bloquea lectura y
   escritura de `appointments` durante la operación. Con **23 filas / 152 kB**, la duración esperada
   es subsegundo, pero el bloqueo existe y debe planificarse en ventana.
3. **Sin duplicados preexistentes** en el snapshot; si producción creciera con `pending_verification`
   antes de la ventana, debe revalidarse el conteo.
4. **Sin rol de métricas** ⇒ monitoreo/métricas vivas bloqueadas; la próxima revalidación seguirá
   dependiendo de snapshots.
5. **Contexto IAM:** el perfil `turnobot-operator` tiene `AdministratorAccess`. Para métricas debe
   usarse exclusivamente el rol PostgreSQL de solo lectura; no usar el perfil operativo para SQL
   administrativo.
6. **RPO/backups:** la restauración se validó, pero no se verificó la cadencia de backups ni la
   retención; falta tomar un backup fresco inmediatamente antes de la ventana.
7. **Migraciones 011/012** (hardening y activación) siguen fuera de alcance y no se evaluaron aquí.

---

## 10. Recomendación sobre A-11

**A-11 debe permanecer ABIERTO. No autorizar ni ejecutar la migración 010 todavía.**

La evidencia técnica es favorable:

- Restauración del backup **verificada** (checksum + restore sin errores).
- Producción en **versión 9**, sin las 8 tablas de identidad.
- Dataset **muy pequeño** (23 turnos, 11 MB) y **0 duplicados** bajo la clave del índice 010.
- Todos los índices existentes válidos.

Condiciones para cerrar A-11 (en orden):

1. **Autorizar y crear** el rol `turnobot_metrics_ro` con los permisos de la sección 1.2 (cambio
   fuera de esta tarea).
2. **Recolectar métricas en vivo** con ese rol: versión, tamaños, conteos, distribución,
   duplicados, índices, `schema_migrations` y **parámetros efectivos** (`statement_timeout`,
   `lock_timeout`, conexiones).
3. **Aprobar ventana** de mantenimiento y tomar **backup fresco** con checksum verificado.
4. **Ejecutar 010** con monitoreo y timeouts; verificar post-estado: versión 10, índice nuevo con
   predicado `IN ('confirmed','pending_verification')`, sin duplicados.
5. Tratar **011/012** como fases separadas con su propia validación.

---

## 11. Cierre de seguridad

| Verificación | Estado |
|---|---|
| Cambios en producción | **Ninguno** (solo lectura/SSM de inspección) |
| SQL de escritura en producción | **Ninguno** |
| Migración 010 ejecutada | **No** |
| Cambios en AWS (recursos) | **Ninguno** (solo `head-object`, `S3 GET`, inspección SSM de solo lectura) |
| Backups modificados/eliminados | **Ninguno** |
| Laboratorios previos | **Intactos** (`a11-final-lab`, `a117-pg18-lab`, `pg-isolated`) |
| Nuevo laboratorio | `turnobot-a118-restore-pg18-lab` (sin red, sin puertos, volumen exclusivo) |
| Archivos rastreados modificados | **Ninguno** |
| Archivos nuevos no rastreados | Este documento |

**A-11 ABIERTO. Sin autorización para ejecutar la migración.**
