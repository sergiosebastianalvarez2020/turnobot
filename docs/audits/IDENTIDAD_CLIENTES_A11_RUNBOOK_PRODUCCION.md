# Identidad de Clientes — A-11: Runbook de Producción para la Migración 010

> **ESTADO: SUPERADO (PostgreSQL 16).** Este documento se conserva como evidencia histórica y **no debe usarse como runbook vigente**. La referencia operativa actual es PostgreSQL 18.7: [`IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md`](IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md). Sus resultados corresponden al entorno y la versión documentados; no se reinterpretan como ejecutados en 18.7.

**Fecha:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**SHA:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**A-11: ABIERTO.** I0/I1/I2 no aprobadas. Este documento **no autoriza** ejecutar nada.

**Etiquetas:** **Verificado** (código/documentación) · **Inferencia** · **Desconocido/Pendiente**.

---

## 1. Objetivo

Procedimiento operativo revisable para una futura aplicación controlada de `migrations_pg/010_customer_identity.sql`
en producción: estado previo, duplicados, backup restaurable, ventana, memoria/swap/CPU, preflight,
criterios de continuar/abortar, recuperación y validación posterior.

## 2. Contexto técnico

- Migración principal: `migrations_pg/010_customer_identity.sql` (crea tablas de identidad, altera
  `appointments`/`business_settings`/`audit_log` y **recrea** `unique_confirmed_appointment_slot`).
- Relacionadas: `011_customer_identity_hardening.sql`, `012_customer_identity_enabled.sql`.
- Runner: `database/pg_migrator.py` / `scripts/migrate_pg.py`. Cada migración corre en **su propia
  transacción**; las sentencias `BEGIN/COMMIT/ROLLBACK` del archivo se descartan; ante error hay
  `rollback` y **no** se registra la versión. Registro en `schema_migrations(version, name, checksum, applied_at)`.
- Timeouts de sesión del runner (vía `configure_pg_session`): `lock_timeout = 5s`,
  `statement_timeout = 30s` (`database/pg_pool.py:71-77`).
- Advisory lock de esquema: clave `_PG_SCHEMA_BOOTSTRAP_LOCK` (bigint), **exclusivo**; bootstrap de
  transacción, runner de sesión (`database/pg_migrator.py:355-374`, `database/database.py:372`).
- Healthcheck: `/health` ejecuta `SELECT 1` (`routes/health.py:13-33`) → comprueba conectividad, **no**
  detecta un bloqueo sobre `appointments`.
- Servicios/timers documentados en `deploy/systemd/`: `turnobot.service` (unidad principal), más
  `turnobot-healthcheck.timer`, `turnobot-backup.timer`, `turnobot-backup-verify.timer`,
  `turnobot-backup-prune.timer`, `turnobot-reminders.timer`, `turnobot-retry-notifications.timer`.

**Inconsistencia documental (Verificado):** las unidades de `deploy/systemd/` usan
`/home/opc/proyecto/turnobot` y `/opt/turnobot/venv312/bin/python` (era OCI), mientras AGENTS/SERVERS
indican `/home/ubuntu/turnobot` en AWS. **Las rutas reales deben verificarse en el servidor**; aquí se
usan marcadores `<APP_DIR>` y `<VENV_PYTHON>`.

## 3. Estado de A-11

- A-11 **abierto**. Conclusión anterior: **APTO CON CONDICIONES**.
- I0: viable condicionalmente; I1: sin justificación; I2: alternativa futura. **Ninguna aprobada.**
- Evidencia: migración normal 0,405 s (10k), duplicados con rollback, `lock_timeout` ~5,4 s,
  `statement_timeout` real a 30,005 s, `DROP INDEX` bloquea lecturas y escrituras, `CREATE INDEX`
  permite lecturas y bloquea escrituras, backup/restauración verificados.
- Producción (antecedente, no reverificado): EC2 `t3.micro`, 2 vCPU, 1 GiB RAM, PostgreSQL 16,
  `us-east-2`, EBS gp3 60 GiB / 3.000 IOPS / 125 MB/s.

## 4. Riesgos conocidos

1. `DROP INDEX` + `CREATE UNIQUE INDEX` dentro de una transacción: `ACCESS EXCLUSIVE` retenido hasta
   el COMMIT → `appointments` indisponible para lecturas y escrituras durante la operación.
2. `statement_timeout=30s` puede ser insuficiente con el volumen real (no medido).
3. `lock_timeout=5s` puede abortar por contención.
4. RAM de 1 GiB compartida con la aplicación; créditos de CPU burstables de `t3.micro`.
5. Duplicados bajo el nuevo predicado abortan la migración (rollback limpio).
6. Un problema **posterior al COMMIT** no se revierte automáticamente.
7. Volume real y estado actual de producción **desconocidos** hasta verificarlos de forma autorizada.
8. Healthcheck no detecta el bloqueo de `appointments`.
9. Rutas de servicio inconsistentes entre documentación OCI y AWS.

---

## 5. Preflight SQL (solo lectura, en producción)

Ejecutar en una sesión de mantenimiento, con `\set ON_ERROR_STOP on`, dentro de:

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '5s';
-- consultas
COMMIT;
```

### A. Identificación [OBLIGATORIO]
```sql
SELECT current_database(), current_user, inet_server_addr(), inet_server_port();
SHOW server_version;
SELECT now() AS hora_servidor;
SELECT version(), COUNT(*) AS registros, MAX(version) AS version_actual
FROM schema_migrations;
```
Abortar si base/host/usuario no son los esperados o la versión no es 16.

### B. Estado del índice [OBLIGATORIO]
```sql
SELECT c.relname, i.indisunique, i.indisvalid, i.indisready, pg_get_indexdef(c.oid)
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE c.relname = 'unique_confirmed_appointment_slot';
```
Esperado: existe, único, válido, listo, definición con `WHERE (status = 'confirmed'::text)`.
Abortar si falta, no es único o su definición difiere.

### C. Duplicados [OBLIGATORIO]
```sql
SELECT business_id, appointment_date, appointment_time,
       COALESCE(resource_id, -1) AS resource_key, COUNT(*) AS n
FROM appointments
WHERE status IN ('confirmed', 'pending_verification')
GROUP BY 1, 2, 3, 4
HAVING COUNT(*) > 1
ORDER BY n DESC;
```
**Esperado: 0 filas. Si hay cualquier grupo → ABORTAR.** No corregir datos automáticamente.

### D. Estado de PostgreSQL [OBLIGATORIO]
```sql
-- transacciones abiertas / consultas largas
SELECT pid, usename, state, xact_start, now() - xact_start AS antigüedad,
       wait_event_type, wait_event, left(query, 80) AS query
FROM pg_stat_activity
WHERE datname = current_database() AND pid <> pg_backend_pid()
ORDER BY xact_start NULLS LAST;

-- bloqueos sobre appointments
SELECT l.pid, l.mode, l.granted, a.state, a.wait_event_type, a.wait_event
FROM pg_locks l LEFT JOIN pg_stat_activity a ON a.pid = l.pid
WHERE l.relation = 'appointments'::regclass
ORDER BY l.granted, l.mode;

-- advisory lock de esquema retenido
SELECT pid, granted FROM pg_locks
WHERE locktype = 'advisory'
  AND database = (SELECT oid FROM pg_database WHERE datname = current_database());
```
Abortar si hay transacciones largas, locks concedidos/en espera sobre `appointments` o el advisory
lock de esquema retenido por otro proceso.

### E. Escrituras de la aplicación suspendidas [OBLIGATORIO]
```sql
-- conexiones de la aplicación aún abiertas
SELECT usename, state, COUNT(*) FROM pg_stat_activity
WHERE datname = current_database() AND pid <> pg_backend_pid()
GROUP BY usename, state ORDER BY 3 DESC;

-- escrituras activas
SELECT COUNT(*) AS escrituras_activas FROM pg_stat_activity
WHERE datname = current_database() AND pid <> pg_backend_pid()
  AND state = 'active' AND query ~* '\m(INSERT|UPDATE|DELETE)\M';
```
Esperado: sin conexiones de la aplicación y 0 escrituras activas. **No basta** con que no haya usuarios
en el navegador: hay que detener **procesos web, workers, tareas programadas, procesos automáticos,
conexiones persistentes y otras instancias** (sección 8).

---

## 6. Backup y restauración

Herramientas del proyecto (Verificado): `scripts/backup_postgresql.py` (pg_dump `-Fc`),
`scripts/verify_backup_postgresql.py`, `scripts/restore_postgresql.py` (restaura en base destino
aislada, con `--clean/--if-exists/--no-owner/--no-privileges`, `dropdb/createdb` sobre el destino).

Procedimiento:
1. **Identificar la base** destino y su servidor (preflight A).
2. **Espacio libre:** verificar que hay margen suficiente para el dump (sección 7).
3. **Generar el backup** con el script del proyecto en `<APP_DIR>` (el operador lo ejecuta en el servidor autorizado).
4. **Verificar el archivo:** existencia, tamaño, fecha.
5. **Verificar integridad** con `scripts/verify_backup_postgresql.py`.
6. **Restauración de prueba** en una base **aislada y separada** (nunca sobre producción) con `scripts/restore_postgresql.py`.
7. **Comprobar** tablas, índices (incluido `unique_confirmed_appointment_slot`), `schema_migrations` y conteo de filas.
8. **Registrar la evidencia** (ruta, tamaño, hash, fecha, resultado de la restauración).

No se usa un backup histórico como sustituto del backup previo a la intervención. No se restaura sobre
bases existentes ni sobre el laboratorio si eso sobrescribe información.

### Recuperación

**Caso A — migración fallida antes del COMMIT:**
- Esperado: rollback transaccional; el índice anterior se restaura; `schema_migrations` sin la versión 10.
- Comprobar: `MAX(version)`, `pg_get_indexdef`, ausencia de tablas parciales (`customers`, etc.), errores en logs.
- No restaurar backup: no hace falta. Reanudar servicio tras corregir la causa.

**Caso B — migración confirmada y problema posterior:**
- No hay rollback automático. Evaluar: errores de aplicación, healthcheck, logs, definición de índice.
- Decidir entre restaurar el backup verificado o una reconstrucción controlada del índice.
- Toda restauración o corrección requiere **autorización del propietario** y detener escrituras.
- No afirmar que una migración confirmada puede revertirse sola.

---

## 7. Verificación de infraestructura (comandos para el operador autorizado)

**No ejecutados aquí.** Agrupados por tipo.

**[LECTURA] Memoria / swap / CPU / disco:**
```bash
free -m; swapon --show; vmstat 1 5; uptime
ps -eo pid,rss,%cpu,comm --sort=-rss | head -n 15
nproc; df -hT / /home; iostat -xz 1 5   # iostat si está instalado
```
Créditos de CPU T3: requieren CloudWatch (`CPUCreditBalance`) y acceso AWS autorizado (**no** en esta tarea).

**[LECTURA] PostgreSQL durante la ventana:**
```sql
SELECT pid, state, query, now() - query_start AS duración FROM pg_stat_activity
WHERE datname = current_database() ORDER BY duración DESC;
SELECT mode, granted, COUNT(*) FROM pg_locks WHERE relation = 'appointments'::regclass GROUP BY 1,2;
SELECT pg_size_pretty(pg_database_size(current_database()));
```

**[LECTURA] Servicio y logs:**
```bash
systemctl status turnobot.service --no-pager
journalctl -u turnobot.service -n 200 --no-pager
curl -fsS http://127.0.0.1:<PUERTO>/health
```

**Umbrales:** no hay datos reales suficientes para fijar valores numéricos de memoria, swap o CPU.
Quedan **PENDIENTES de definición** con las mediciones de la ventana; no se inventan. Regla provisional:
abortar si `MemAvailable` cae a un nivel que comprometa la operación, si el swap en uso crece de forma
sostenida, o si la carga de CPU agota los créditos T3 (valores concretos a fijar con datos reales).

---

## 8. Ventana de mantenimiento (I0)

Orden propuesto (cada paso marcado por tipo):

1. **[PREPARACIÓN]** Comunicar el mantenimiento al propietario y usuarios.
2. **[MODIFICA ENTORNO]** Detener nuevas reservas (modo mantenimiento aplicativo o cierre del acceso público).
3. **[MODIFICA ENTORNO]** Detener `turnobot.service` y los timers que escriben:
   `turnobot-reminders.timer`, `turnobot-retry-notifications.timer`, `turnobot-backup.timer`
   (y demás timers `turnobot*` que puedan escribir o tomar backups). Verificar con
   `systemctl list-timers 'turnobot*'`.
4. **[LECTURA]** Verificar que no existan escrituras activas (preflight E), conexiones de la
   aplicación, ni otras instancias (procesos, workers, cron, conexiones persistentes, otras IPs).
5. **[LECTURA]** Ejecutar el preflight completo (sección 5).
6. **[PREPARACIÓN]** Backup y comprobación de restauración (sección 6).
7. **[LECTURA]** Verificar memoria, swap y CPU (sección 7).
8. **[PREPARACIÓN]** Confirmar autorización expresa del propietario.
9. **[EJECUTA MIGRACIÓN]** Aplicar la migración (sección 10).
10. **[LECTURA]** Validación posterior (sección 11).
11. **[MODIFICA ENTORNO]** Reabrir servicio y timers de forma controlada.

**Dudas a resolver en el servidor:** nombre y ruta reales de la unidad principal, puerto del healthcheck,
existencia de otros workers/cron y si el pool de la aplicación cierra sus conexiones al detener el servicio.

---

## 9. Criterios para continuar o abortar

| Condición | Acción |
|---|---|
| Duplicados encontrados | **ABORTAR** |
| Backup no restaurable | **ABORTAR** |
| Índice anterior inesperado (falta, no único, otra definición) | **ABORTAR** |
| Escrituras activas o conexiones de la app | **ABORTAR** |
| Bloqueos incompatibles sobre `appointments` | **ABORTAR** |
| Advisory lock de esquema retenido | **ABORTAR** |
| Memoria insuficiente (umbral a definir con datos) | **ABORTAR** |
| Swap o CPU en condición crítica (umbral a definir) | **ABORTAR** |
| Versión PostgreSQL distinta de 16 | **ABORTAR** |
| SHA del archivo 010 distinto del aprobado | **ABORTAR** |
| Identidad de base o servidor dudosa | **ABORTAR** |
| Espacio en disco insuficiente para backup | **ABORTAR** |
| Preflight completo y autorización expresa | **CONTINUAR** |

La decisión final corresponde siempre al propietario.

---

## 10. Procedimiento I0 (para operador autorizado)

Precondiciones: ventana aprobada, escrituras suspendidas, preflight OK, backup verificado, autorización.

Verificación del SHA de la migración (en el repositorio):
```bash
sha256sum migrations_pg/010_customer_identity.sql
```
Comparar con el valor aprobado por el propietario. Si no coincide → ABORTAR.

Comando de migración (obtenido de `scripts/migrate_pg.py`; usa `DATABASE_URL` del entorno del servicio,
nunca impresa):

> **NO EJECUTAR SIN AUTORIZACIÓN EXPRESA.**

```bash
# 1) Ensayo: calcula el plan sin escribir
<VENV_PYTHON> scripts/migrate_pg.py --dry-run

# 2) Aplicación real
<VENV_PYTHON> scripts/migrate_pg.py
```

- Ejecutar desde `<APP_DIR>` con el entorno del servicio (sin imprimir la URL).
- Timeout aplicable: `lock_timeout=5s`, `statement_timeout=30s` del runner.
- No modificar la migración ni el migrador.

Comprobaciones posteriores: sección 11.

---

## 11. Validación posterior

```sql
BEGIN TRANSACTION READ ONLY;
SELECT MAX(version) AS version, COUNT(*) FROM schema_migrations;           -- 10 presente
SELECT pg_get_indexdef('unique_confirmed_appointment_slot'::regclass);      -- definición nueva
SELECT i.indisunique, i.indisvalid, i.indisready FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = 'unique_confirmed_appointment_slot';
SELECT business_id, appointment_date, appointment_time, COALESCE(resource_id,-1), COUNT(*)
FROM appointments WHERE status IN ('confirmed','pending_verification')
GROUP BY 1,2,3,4 HAVING COUNT(*) > 1;                                        -- 0 filas
SELECT pid, state, wait_event_type, wait_event FROM pg_stat_activity
WHERE datname = current_database() ORDER BY state;
COMMIT;
```

Además: `/health` responde 200, logs sin errores nuevos, reserva de prueba, panel administrativo y
ausencia de errores en `journalctl`.

**Si la migración termina bien pero la aplicación falla:** no hay rollback automático. Detener
escrituras, recopilar evidencia (logs, health, definición de índice) y decidir con el propietario entre
corrección o restauración del backup.

---

## 12. Plan de contingencia (resumen)

| Escenario | Resultado esperado | Acción |
|---|---|---|
| Falla antes del COMMIT | Rollback; versión 9; índice antiguo | Corregir causa y reintentar |
| `lock_timeout` | `LockNotAvailable`; rollback | Identificar bloqueador; reprogramar |
| `statement_timeout` | `QueryCanceled`; rollback | Reprogramar con configuración medida |
| Pérdida de conexión | Transacción abortada; versión 9 | Reconectar, verificar, reintentar |
| Migración OK, app falla | Versión 10 confirmada | Detener escrituras; decidir con el propietario |
| Índice nuevo incorrecto | Definición distinta | Detener escrituras; corrección autorizada |

---

## 13. Comandos que requieren autorización

- `systemctl stop/start/restart` de servicios y timers de TurnoBot.
- Cualquier comando que modifique `/etc/turnobot.env` o la configuración de PostgreSQL.
- La ejecución del migrador (real).
- La restauración de un backup o el `DROP`/`CREATE` de índices.
- Acceso AWS (CloudWatch, EC2) para créditos de CPU o recursos.
- Cualquier operación sobre `appointments` que no sea lectura.

## 14. Lista de aprobación del propietario

- [ ] SHA de la migración 010 aprobado.
- [ ] Ventana de mantenimiento y duración máxima aprobadas.
- [ ] Duplicados = 0 confirmado.
- [ ] Backup verificado y restaurado en entorno aislado.
- [ ] Umbrales de memoria/swap/CPU definidos con datos reales.
- [ ] Procedimiento de contingencia aceptado.
- [ ] Autorización expresa para ejecutar.

## 15. Evidencia pendiente

- Volumen y distribución reales de `appointments` (métricas SQL de producción).
- Estado real del servidor (versión, rutas, servicios, timers, puerto healthcheck).
- Memoria/swap/CPU reales en la ventana.
- Valor numérico de umbrales.
- Medición con volumen representativo (staging).
- Créditos de CPU T3 (requiere CloudWatch).

---

## Checklist operativo

**Solo lectura**
- [ ] Preflight A–E ejecutado sin condiciones de aborto.
- [ ] `pg_get_indexdef`, `indisvalid/indisready/indisunique` verificados.
- [ ] Duplicados = 0.
- [ ] `pg_locks`/`pg_stat_activity` revisados.
- [ ] Memoria/swap/CPU registrados.

**Preparación**
- [ ] SHA de 010 verificado.
- [ ] Backup generado y verificado.
- [ ] Restauración de prueba en base aislada verificada.
- [ ] Comunicación del mantenimiento realizada.

**Modifica el entorno**
- [ ] `turnobot.service` detenido.
- [ ] Timers que escriben detenidos.
- [ ] Sin conexiones de la aplicación (verificado en BD).

**Ejecuta la migración**
- [ ] `--dry-run` revisado.
- [ ] Ejecución real **con autorización expresa**.

**Recuperación**
- [ ] Estado post-ejecución documentado.
- [ ] Plan de contingencia aceptado.

---

## Conclusión

### LISTO PARA REVISIÓN DEL PROPIETARIO

El procedimiento está completo como documento, pero **no es ejecutable** hasta reunir la evidencia
pendiente y obtener autorización expresa. **No se declara producción preparada**: el estado real del
servidor no se verificó en esta tarea.

**A-11 ABIERTO. No se ejecutó ninguna migración. No se accedió a producción.**
