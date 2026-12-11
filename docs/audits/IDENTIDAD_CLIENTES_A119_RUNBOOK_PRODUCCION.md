# Identidad de Clientes — A-11.9: Runbook de Producción (Migración 010)

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Migración:** `migrations_pg/010_customer_identity.sql`
**SHA256 de 010:** `4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556`
**Naturaleza:** preparación. **No** se ejecutó la migración, **no** se detuvieron servicios, **no** se
tocaron backups ni producción. **A-11 permanece ABIERTO.**

> Todas las operaciones de este runbook son **futuras** y requieren autorización explícita del
> propietario. Las consultas marcadas como “solo lectura” pueden ejecutarse antes de la ventana con
> un rol autorizado. **No ejecutar nada de la sección 5–7 en A-11.9.**

---

## 1. Qué hace la migración 010 (alcance real)

`migrations_pg/010_customer_identity.sql` ejecuta, dentro de **una sola transacción** (el runner
descarta los `BEGIN/COMMIT` del archivo y envuelve todo):

- Crea 8 tablas: `customers`, `customer_channels`, `business_customers`,
  `contact_verifications`, `customer_sessions`, `trusted_devices`, `customer_consents`,
  `identity_backfill_issues`, con sus índices.
- Agrega columnas a `appointments`: `customer_id`, `hold_expires_at`.
- Crea índices en `appointments`: `idx_appointments_business_customer_date`,
  `idx_appointments_pending_hold`.
- **Reemplaza** el índice único de slot:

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

- Agrega columnas a `business_settings` (`default_region`, `customer_security_level`).

**Bloqueo esperado:** `DROP INDEX` toma `ACCESS EXCLUSIVE` sobre `appointments` (bloquea lectura y
escritura); `CREATE UNIQUE INDEX` toma `SHARE` (permite lectura, bloquea escritura). `ALTER TABLE
... ADD COLUMN` sin default calculado es rápido, pero también toma `ACCESS EXCLUSIVE` brevemente.
Con el snapshot medido (**23 filas / 152 kB**) la duración esperada es subsegundo, pero **no** es una
garantía de producción.

---

## 2. Advertencia crítica: el runner aplica TODAS las pendientes

`scripts/migrate_pg.py` → `run_migrations` aplica **todas** las migraciones pendientes del
directorio, no solo la 010. Si el directorio contiene también `011_customer_identity_hardening.sql`
y `012_customer_identity_enabled.sql`, la ventana aplicaría **010 + 011 + 012**, lo cual excede el
alcance aprobado.

Antes de ejecutar, el **plan (`--dry-run`) debe listar únicamente la versión 10 como pendiente**.
Si aparecen 011/012:

- **Abortar** y ejecutar con un directorio controlado que contenga exclusivamente `001`–`010`
  (copias byte-idénticas; el runner valida versión contigua y checksums), usando `--migrations-dir`;
  o
- desplegar un checkout limitado a 001–010 (acción de despliegue separada y autorizada).

Un directorio **dentro** del repositorio no requiere `--allow-external-migrations-dir`; ese flag es
para rutas externas y está descrito para tests/desarrollo.

---

## 3. Datos de referencia (snapshot 2026-12-10)

| Dato | Valor | Fuente |
|---|---|---|
| Versión PostgreSQL | 18.7 | Dump / A-11.8 |
| Versión de migraciones | **9** | Snapshot restaurado |
| Turnos | **23** | Snapshot |
| Tamaño de base | 11 MB | Snapshot |
| Tamaño `appointments` | 152 kB | Snapshot |
| Duplicados (clave 010) | **0** | Snapshot |
| Tablas de 010 existentes | **Ninguna** (las 8 ausentes) | Snapshot |
| Índice actual | `unique_confirmed_appointment_slot` con `WHERE status = 'confirmed'` | Snapshot |
| Instancia | `t3.micro`, 2 vCPU, 1024 MiB RAM, 2 GiB swap, 60 GiB gp3 | A-11.6 |
| Disco libre | ~51 GiB | A-11.6 |
| RAM disponible | ~498 MiB | A-11.6 |
| Swap usado | ~136 MiB | A-11.6 |
| CPUCreditBalance | ~288 | A-11.6 |

Estos valores son de un snapshot de 1 día; **revalidar en la ventana**.

---

## 4. Antes de la ventana (checklist)

### 4.1 Aprobación y coordinación

- [ ] Aprobación escrita del propietario (fecha, hora, duración máxima, autoridad de aborto).
- [ ] Ventana en horario de baja actividad; responsable y observador definidos.
- [ ] Decisión aprobada: **detener** `turnobot.service` o **mantener** la app con bloqueo breve.
- [ ] Plan de comunicación a usuarios si hay indisponibilidad.

### 4.2 Estado de PostgreSQL (solo lectura)

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

SELECT current_database(), current_user,
       current_setting('server_version'), current_setting('server_version_num');

SELECT max(version) AS version_actual FROM public.schema_migrations;
SELECT version, name, checksum, applied_at
FROM public.schema_migrations ORDER BY version;

SELECT status, count(*) FROM public.appointments GROUP BY status ORDER BY 2 DESC;

SELECT c.relname, i.indisunique, i.indisvalid, i.indisready, pg_get_indexdef(c.oid)
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indrelid = 'public.appointments'::regclass
ORDER BY c.relname;

COMMIT;
```

**Esperado:** versión 18.x, `schema_migrations` máxima = **9**, sin versión 10, 23 turnos
(revalidar), índice de slot con predicado `status = 'confirmed'`, todos válidos.

### 4.3 Duplicados (debe ser 0)

Ejecutar la consulta D de
`IDENTIDAD_CLIENTES_A119_DISENO_METRICAS_RO.md` (clave exacta + `status IN
('confirmed','pending_verification')`). **Si `grupos_duplicados > 0`, abortar.**

### 4.4 Integridad de migraciones

- [ ] Los checksums registrados de 001–009 coinciden con los archivos del directorio usado (el
      runner lo verifica y aborta si difieren).
- [ ] SHA256 de `010_customer_identity.sql` =
      `4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556`.
- [ ] `--dry-run` muestra **solo la versión 10** pendiente (ver sección 2).

### 4.5 Backup fresco y restauración

- [ ] Ejecutar backup autorizado (`scripts/backup_postgresql.py`) inmediatamente antes de la ventana.
- [ ] Verificar sidecar `.sha256` (coincide) y `pg_restore -l` del dump (sin errores).
- [ ] Confirmar que existe un procedimiento de restauración probado (A-11.8 validó uno de 2026-12-10).
- [ ] Confirmar que el backup es accesible y no se eliminará durante la ventana.

### 4.6 Recursos del servidor (solo lectura)

```bash
date -u
free -m
df -hT /
df -hT /home
nproc
systemctl status turnobot.service --no-pager
systemctl list-timers 'turnobot*' --all --no-pager
crontab -l 2>/dev/null    # y para root si aplica
```

- [ ] Disco libre ≥ 2 GiB (ver umbrales).
- [ ] RAM disponible ≥ 300 MiB; swap usado < 50 %.
- [ ] Servicio `turnobot.service` activo; sin reinicios recientes.
- [ ] Sin timers de escritura inminentes (backup 03:30 UTC, reminders, retry-notifications).

### 4.7 Sin operaciones incompatibles en curso

```sql
SELECT pid, usename, state, backend_type, wait_event_type, wait_event,
       now() - xact_start AS xact_age, now() - query_start AS query_age, left(query, 80) AS query
FROM pg_stat_activity
WHERE datname = current_database()
ORDER BY xact_age DESC NULLS LAST;

SELECT pid, locktype, mode, granted, relation::regclass
FROM pg_locks
WHERE relation = 'public.appointments'::regclass;
```

- [ ] Sin `idle in transaction` ni transacciones largas sobre `appointments`.
- [ ] Sin `pg_dump`/backup en curso (toma `ACCESS SHARE` y bloquearía el `DROP INDEX`).
- [ ] Sin `autovacuum` activo sobre `appointments` (esperar a que termine).
- [ ] Sin locks retenidos sobre `appointments`.

### 4.8 Logs

```bash
journalctl -u turnobot.service --since '1 hour ago' --no-pager | tail -n 100
# PostgreSQL (verificar ruta real): /var/log/postgresql/postgresql-18-main.log
```

- [ ] Sin errores recurrentes de aplicación ni de base.
- [ ] Sin avisos de disco/memoria.

---

## 5. Inicio de ventana

> Requiere autorización. **No ejecutar en A-11.9.**

1. **Registrar hora UTC de inicio** (`date -u`) y el responsable.
2. **Suspender escrituras.** Opción aprobada:
   - **A. Indisponibilidad controlada (recomendada):** `systemctl stop turnobot.service`.
   - **B. Mantener app (solo si se aprueba):** aceptar que el `DROP INDEX` bloquee lecturas y
     escrituras durante la operación; requiere garantizar que no haya lectores largos.
3. **Pausar tareas que escriben o compiten por locks** (solo las activas; verificar antes):
   ```bash
   systemctl list-timers 'turnobot*' --all --no-pager
   # Ejemplos (según estado real; requieren autorización):
   # systemctl stop turnobot-backup.timer
   # systemctl stop turnobot-reminders.timer
   # systemctl stop turnobot-retry-notifications.timer
   ```
   - `turnobot-healthcheck.timer` solo hace `SELECT 1`; puede dejarse (generará alertas si la app
     está detenida) o pausarse.
   - `turnobot-backup-verify` y `turnobot-backup-s3-recovery` operan sobre archivos, no sobre la
     base; verificar que no haya un `pg_dump` en curso.
4. **Verificar que no queden escritores ni locks** (repetir 4.7): sin `idle in transaction`, sin
   transacciones abiertas, sin `autovacuum`, sin `pg_dump`.
5. **Confirmar backup disponible** y checksum verificado.
6. **Registrar estado de partida:** versión 9, definición del índice actual, conteo de turnos.

---

## 6. Ejecución futura

> Runner real del proyecto. **No** reemplazar por SQL manual.

```bash
cd /home/ubuntu/turnobot
date -u

# 1) Plan (no escribe): debe mostrar SOLO la versión 10 pendiente.
.venv312/bin/python scripts/migrate_pg.py --dry-run --url "$DATABASE_URL"

# 2) Ejecución real (si el plan es correcto y hay autorización).
#    Si se usa un directorio controlado 001–010:
#    --migrations-dir /home/ubuntu/turnobot/migrations_pg_010
time .venv312/bin/python scripts/migrate_pg.py --url "$DATABASE_URL" \
   2>&1 | tee /tmp/turnobot-migrate-010-$(date -u +%Y%m%dT%H%M%SZ).log
```

Notas:

- El runner adquiere un advisory lock de esquema (espera máx. 60 s por defecto; ajustable con
  `--lock-timeout`) y aplica la migración en **una transacción**; registra la versión en la misma
  transacción.
- La sesión del runner tiene `lock_timeout=5s` y `statement_timeout=30s`. Si el `DROP INDEX` no
  obtiene el lock en 5 s, **falla y revierte** (comportamiento seguro).
- Registrar: hora de inicio/fin, duración, salida, código de retorno y checksum aplicado.

---

## 7. Verificación posterior

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';

-- 1) Versión registrada
SELECT max(version) AS version_actual FROM public.schema_migrations;
SELECT version, name, checksum, applied_at FROM public.schema_migrations WHERE version = 10;

-- 2) Ocho tablas esperadas
SELECT t.name, (to_regclass('public.'||t.name) IS NOT NULL) AS presente
FROM (VALUES ('customers'),('customer_channels'),('business_customers'),
             ('contact_verifications'),('customer_sessions'),('trusted_devices'),
             ('customer_consents'),('identity_backfill_issues')) AS t(name)
ORDER BY t.name;

-- 3) Índice único exacto y estado
SELECT c.relname, i.indisunique, i.indisvalid, i.indisready, pg_get_indexdef(c.oid)
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indrelid = 'public.appointments'::regclass
  AND c.relname = 'unique_confirmed_appointment_slot';

-- 4) Duplicados (debe ser 0) — misma consulta D del diseño
COMMIT;
```

**Criterios de éxito:**

- [ ] `schema_migrations` incluye versión **10** con el checksum de 010.
- [ ] Las **8** tablas existen.
- [ ] `unique_confirmed_appointment_slot` tiene predicado
      `status IN ('confirmed','pending_verification')` y clave
      `(business_id, appointment_date, appointment_time, COALESCE(resource_id,-1))`.
- [ ] `indisvalid = true` e `indisready = true`.
- [ ] Duplicados = 0.
- [ ] App responde `GET /health` → **200** `{"status":"ok","database":"ok"}` (Waitress en
      `127.0.0.1:5000`).
- [ ] Escrituras reanudadas (`systemctl start turnobot.service`, timers reactivados) y sin errores.
- [ ] Observación de 15–30 min: logs limpios, sin errores de índice ni de aplicación.

---

## 8. Aborto y recuperación

### 8.1 Cuándo abortar (criterios objetivos)

| Condición | Detección | Acción |
|---|---|---|
| Duplicados > 0 antes de migrar | Consulta D | No iniciar |
| Timeout de sentencia (30 s) | Error del runner | Abortar; rollback automático |
| Timeout de lock (5 s) | Error del runner | Abortar; rollback automático |
| Bloqueo inesperado / espera > 5 s | Error del runner | Abortar |
| Falta de espacio | `df`, error de PostgreSQL | Abortar antes o al fallar |
| Memoria insuficiente / swap alto | `free`, `vmstat` | No iniciar / abortar |
| Error del migrador | Salida distinta de éxito | Abortar |
| Índice inconsistente (`indisvalid=false`) | Verificación | Intervención técnica |
| Backup no disponible | Verificación | No iniciar |
| Salud de la app degradada | `/health`, logs | No iniciar / revertir ventana |

### 8.2 Rollback transaccional (preferido)

- Cualquier error **dentro** del runner produce `ROLLBACK` de la transacción: no se registra la
  versión 10 y se revierte todo el DDL (PostgreSQL soporta DDL transaccional).
- Si el proceso se interrumpe o la conexión cae, la transacción se revierte; el advisory lock se
  libera al terminar la sesión.
- Tras un fallo, verificar: versión = 9, índice antiguo (`status='confirmed'`) válido, 8 tablas
  ausentes, datos intactos.

### 8.3 Requiere intervención técnica

- Caída del servidor o corrupción: recuperación de PostgreSQL/WAL.
- Índice inválido por intervención manual o ejecución fuera del runner: `REINDEX INDEX
  CONCURRENTLY` o `DROP`/`CREATE` en ventana (autorizado).
- Migración aplicada parcialmente por haber usado SQL manual (no recomendado): evaluar manualmente.

### 8.4 Restauración desde backup (último recurso)

- Requiere autorización expresa y detener escrituras.
- **No es instantánea** y **pierde todas las escrituras posteriores al backup**. El RPO real depende
  de la última copia válida (backup diario 03:30 UTC) y de si existe archivado WAL; el archivado WAL
  / PITR **no está confirmado** en esta fase.
- Procedimiento: detener app → restaurar en la misma instancia (destructivo) o en instancia nueva →
  validar → repuntar → verificar. Documentar pérdida de datos aceptada.
- No prometer cero pérdida ni recuperación inmediata.

---

## 9. Umbrales operativos

Clasificación: **[E]** respaldado por pruebas/código · **[P]** provisional propuesto ·
**[A]** requiere aprobación del propietario.

| Umbral | Valor propuesto | Clase | Nota |
|---|---|---|---|
| Espacio libre en disco | ≥ 2 GiB; abortar < 1 GiB | P/A | DB 11 MB; margen amplio |
| RAM disponible | ≥ 300 MiB; abortar < 200 MiB | P/A | Actual ~498 MiB |
| Swap usado | < 50 %; abortar > 75 % | P/A | Actual ~136 MiB de 2 GiB |
| CPU / créditos T3 | CPU < 70 %; créditos > 100; abortar < 50 | P/A | Actual créditos ~288 |
| Espera de lock | ≤ 5 s (lock_timeout) | E | Código `configure_pg_session` |
| Timeout por sentencia | 30 s (statement_timeout) | E | Código |
| Duración total 010 | objetivo < 10 s; investigar > 60 s | P/A | Lab: 0,27–0,41 s con 10k filas |
| Duración total de ventana | ≤ 15 min (aprobación) | A | Incluye parada/arranque |
| Conexiones activas | < 50 % de `max_connections`; abortar > 80 % | P | Medir en ventana |
| `idle in transaction` | 0 | E/P | Bloquea el DROP |
| Errores PostgreSQL de la migración | 0; abortar ante cualquier ERROR/FATAL | E | |
| Deadlocks | 0 | E/P | Abortar e investigar |
| Salud HTTP | 200 en < 2 s; 0 fallos 5 min post | P/A | `GET /health` |

**Nota:** los tiempos de laboratorio (PG 16.15/18.7 con 10.000 filas) **no** son garantía de
producción; producción tiene 23 filas, pero el hardware es t3.micro y compartido.

---

## 10. Después de la ventana

- Registrar en el informe: versión final, duración, checksums, incidencias, métricas observadas.
- Revisar `/health` y logs durante 15–30 min.
- **011 y 012 son fases separadas**: no se ejecutan como parte de 010. Cada una requiere su propio
  plan, validación y autorización.
- Mantener el backup de la ventana hasta confirmación del propietario; no eliminarlo.

---

## 11. Estado

**Runbook preparado. Nada ejecutado.** No se detuvieron servicios ni timers, no se ejecutó la
migración, no se creó backup productivo. **A-11 ABIERTO.**
