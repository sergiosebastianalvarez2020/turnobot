# Identidad de Clientes — A-11: Cierre Técnico

> **ESTADO: SUPERADO (PostgreSQL 16).** Este documento se conserva como evidencia histórica y **no debe usarse como runbook vigente**. La referencia operativa actual es PostgreSQL 18.7: [`IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md`](IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md). Sus resultados corresponden al entorno y la versión documentados; no se reinterpretan como ejecutados en 18.7.

**Fecha:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**SHA:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**A-11: ABIERTO.** I0/I1/I2 no aprobadas. La autorización de producción corresponde al propietario.

**Etiquetas:** **Medido** (esta revisión) · **Histórico** (informes previos) · **Verificado**
(código/PostgreSQL) · **Inferencia** · **Desconocido**.

---

## 1. Estado de Git

- Rama `feature/customer-identity-schema`, SHA `295ee59…`.
- Sin cambios rastreados. Archivos untracked preexistentes preservados.

## 2. Estado del laboratorio

- Contenedor `turnobot-a11-final-lab` **activo** (`127.0.0.1:60672`), volumen
  `turnobot-a11-final-lab-pgdata`, PostgreSQL **16.15**.
- Base principal `turnobot_a11_staging` **no modificada** en esta revisión.
- Pruebas nuevas ejecutadas sobre `turnobot_a11_restore` (copia aislada ya existente).
- No se detuvo, recreó ni eliminó nada.

## 3. Prueba A — `statement_timeout` real (Medido)

- Valor efectivo en sesión configurada con `configure_pg_session`: **`30s`**.
- Sentencia: `SELECT pg_sleep(35)` dentro de `BEGIN`.
- Duración medida hasta la cancelación: **30,005 s**.
- Error recibido: **`QueryCanceled`** (SQLSTATE 57014).
- Estado de la transacción: abortada; `ROLLBACK` la recuperó.
- Conexión reutilizable tras el rollback: **sí** (`SELECT 1` → 1).
- Base operativa después: **sí**.

Conclusión: PostgreSQL cancela la sentencia al alcanzar el límite configurado. El mecanismo queda demostrado en laboratorio.

## 4. Prueba B — Concurrencia y bloqueos (Medido)

Sobre `turnobot_a11_restore`, con una sesión que mantiene DDL sin confirmar y sondas independientes.

| Escenario | Lock en `pg_locks` | Lectura concurrente | Escritura concurrente (UPDATE) |
|---|---|---|---|
| `DROP INDEX` (sin commit) | `AccessExclusiveLock` (granted) | **Bloqueada** (timeout sonda 0,526 s) | **Bloqueada** (timeout sonda 0,527 s) |
| `CREATE INDEX` (sin commit) | `ShareLock` (granted) | **Permitida** (0,028 s) | **Bloqueada** (timeout sonda 0,530 s) |

- Tras liberar el lock del `DROP INDEX`, la lectura en espera terminó con éxito a los **2,007 s**
  (espera real). El índice anterior quedó intacto tras el rollback.
- `pg_stat_activity` mostró las sesiones bloqueadas con `wait_event_type = Lock` durante la espera.
- El índice auxiliar de la prueba CREATE desapareció tras el rollback (`to_regclass` NULL).

**Distinciones demostradas:**
- `DROP INDEX` (normal) → `ACCESS EXCLUSIVE`: bloquea lecturas y escrituras.
- `CREATE INDEX` (normal) → `SHARE`: permite lecturas, bloquea escrituras.
- Ambos locks se mantienen hasta el fin de la transacción (COMMIT/ROLLBACK).
- El lock de fila de `SELECT ... FOR UPDATE` (`ROW SHARE`) es compatible con `SHARE`; por eso la
  prueba de escritura usó `UPDATE`.

## 5. Evaluación del hardware de producción

**Datos comprobados:**
- EC2 `t3.micro`: 2 vCPU, 1 GiB RAM, x86_64, `us-east-2c`.
- EBS gp3 60 GiB, 3.000 IOPS, 125 MB/s.
- PostgreSQL 16 (el mismo major que el laboratorio).
- La aplicación TurnoBot y PostgreSQL conviven en la misma instancia.
- Documentación AWS: `t3.micro` tiene línea base de CPU del 10 % por vCPU (créditos burstables).

**Inferencias técnicas:**
- **Memoria:** 1 GiB compartido entre SO, TurnoBot y PostgreSQL es el recurso más ajustado. Una
  construcción de índice usa `maintenance_work_mem` (por defecto 64 MB) y el SO puede recurrir a
  swap. El laboratorio (host con ~6,9 GiB) no reproduce esta presión.
- **CPU:** por ser burstable, una construcción de índice sostenida puede agotar créditos y quedar
  limitada a la línea base del 10 %, alargando la operación.
- **Almacenamiento:** gp3 con 3.000 IOPS/125 MB/s es razonable, pero con más latencia que un SSD local.
- **Bloqueo:** durante 010, `appointments` queda con `ACCESS EXCLUSIVE` retenido hasta el COMMIT;
  el healthcheck de TurnoBot podría fallar si consulta esa tabla.
- **Riesgo de demora:** una operación puede demorar más en producción que en laboratorio.

**Desconocido:** volumen real de `appointments`, tiempo real de construcción, uso de swap, memoria
libre en la ventana, tráfico concurrente real.

**Conclusión:** el hardware **no obliga a redimensionar la EC2**, pero refuerza que I0 exige ventana de
mantenimiento con escrituras (y tráfico) suspendidos, monitoreo de memoria y verificación previa de
swap/espacio. No se recomienda ampliar la instancia automáticamente.

## 6. Preflight propuesto (inmediatamente antes de 010)

Todas las consultas dentro de `BEGIN TRANSACTION READ ONLY; SET LOCAL statement_timeout='30s';
SET LOCAL lock_timeout='5s';` salvo donde se indique. **No ejecutadas contra producción.**

```sql
-- 1. Identidad inequívoca del servidor y la base  [OBLIGATORIO]
SELECT current_database() AS db, current_user AS usr,
       inet_server_addr() AS host, inet_server_port() AS puerto,
       version() AS version_completa;

-- 2. Versión PostgreSQL  [OBLIGATORIO]
SHOW server_version;  -- debe ser 16.x

-- 3. Versión de migraciones  [OBLIGATORIO]
SELECT COALESCE(MAX(version), 0) AS version_actual, COUNT(*) AS registros
FROM schema_migrations;

-- 4. Definición del índice anterior  [OBLIGATORIO]
SELECT pg_get_indexdef('unique_confirmed_appointment_slot'::regclass);
-- Debe contener: WHERE (status = 'confirmed'::text)

-- 5. Duplicados con la semántica EXACTA del índice nuevo  [OBLIGATORIO]
SELECT business_id, appointment_date, appointment_time,
       COALESCE(resource_id, -1) AS resource_key, COUNT(*) AS n
FROM appointments
WHERE status IN ('confirmed', 'pending_verification')
GROUP BY 1, 2, 3, 4
HAVING COUNT(*) > 1
ORDER BY n DESC;
-- Debe devolver 0 filas.

-- 6. Transacciones activas / antiguas  [OBLIGATORIO]
SELECT pid, state, xact_start, now() - xact_start AS antigüedad, left(query, 80) AS query
FROM pg_stat_activity
WHERE datname = current_database() AND pid <> pg_backend_pid()
ORDER BY xact_start NULLS LAST;

-- 7. Bloqueos sobre appointments  [OBLIGATORIO]
SELECT l.pid, l.mode, l.granted, a.state, a.wait_event_type, a.wait_event
FROM pg_locks l LEFT JOIN pg_stat_activity a ON a.pid = l.pid
WHERE l.relation = 'appointments'::regclass
ORDER BY l.granted, l.mode;

-- 8. Escrituras suspendidas  [OBLIGATORIO: además de detener la app y vaciar el pool]
SELECT COUNT(*) AS escrituras_activas
FROM pg_stat_activity
WHERE datname = current_database() AND pid <> pg_backend_pid()
  AND state = 'active' AND query ~* '\m(INSERT|UPDATE|DELETE)\M';

-- 9. Referencia de backup reciente  [OBLIGATORIO por checklist, no basta SQL]
SELECT pg_current_wal_lsn() AS lsn_actual,
       pg_size_pretty(pg_database_size(current_database())) AS tamaño_db;
-- El operador debe confirmar: backup terminado, con tamaño/fecha consistentes y RESTAURADO con éxito en base aislada.

-- 10. Disponibilidad de recuperación  [OBLIGATORIO por checklist]
-- Confirmar: backup restaurable verificado, espacio libre suficiente, acceso al servidor y al equipo de guardia.
```

**Condiciones de ABORTAR:**
- Base/host/usuario distintos de los esperados.
- Versión de PostgreSQL distinta de 16.
- `schema_migrations` distinto del estado previsto.
- Índice anterior ausente o con definición distinta.
- **Un solo grupo de duplicados.**
- Transacciones largas o locks concedidos/en espera sobre `appointments`.
- Escrituras activas o pool de aplicación no drenado.
- Backup no verificado como restaurable.
- Espacio en disco insuficiente.

Clasificación: 1–8 y 10 **obligatorios**; 9 **obligatorio por checklist**; tamaño/LSN **informativo**.

## 7. Procedimiento de recuperación

| Escenario | Qué comprobar / consultar | Resultado esperado | Acciones seguras | Requiere autorización | Backup / servicio |
|---|---|---|---|---|---|
| **1. Falla antes del COMMIT** | Excepción del runner; `SELECT MAX(version) FROM schema_migrations;`; `pg_get_indexdef` | Versión 9; índice antiguo presente; sin tablas parciales | Analizar el error; reintentar tras corregir | Reintentar en ventana | No restaurar; servicio puede reanudarse |
| **2. `lock_timeout`** | Mensaje "lock timeout"; locks en `appointments` | Rollback completo; versión 9 | Identificar bloqueador; reprogramar | Sí, nueva ventana | No restaurar; reanudar servicio |
| **3. `statement_timeout`** | Error 57014; duración | Rollback completo; versión 9 | Reprogramar con configuración medida | Sí | No restaurar; reanudar servicio |
| **4. Pérdida de conexión** | Error de conexión; `pg_stat_activity`; versión | Transacción abortada; versión 9 | Reconectar y verificar estado | Sí si el estado es ambiguo | No restaurar salvo estado incierto |
| **5. Migración OK pero TurnoBot falla** | Healthcheck, logs, errores de aplicación | Versión 10 aplicada | Revisar compatibilidad; no hay rollback automático | **Sí** (decisión de rollback/restauración) | Restaurar solo con decisión; detener escrituras |
| **6. Índice nuevo con definición incorrecta** | `pg_get_indexdef`; `indisvalid/indisready/indisunique` | Definición esperada | Detener escrituras; no tocar el índice a ciegas | **Sí** (DROP/CREATE correctivo) | Backup antes de corregir |

**Rollback transaccional** (escenarios 1–4) es automático dentro de la transacción. **Recuperación
posterior al COMMIT** (escenarios 5–6) **no** es automática: exige intervención y, posiblemente,
restauración desde backup. Una migración confirmada **no** puede deshacerse sola.

## 8. Evaluación final de I0

I0 (migración normal en ventana con escrituras suspendidas) **sigue siendo técnicamente viable con
condiciones**:

- **Condiciones obligatorias:** preflight sin duplicados; escrituras y tráfico suspendidos durante
  toda la operación; backup verificado como restaurable; timeouts de sesión medidos y justificados;
  monitoreo de memoria/swap; verificación posterior del índice y de `schema_migrations`.
- **Riesgos que permanecen:** bloqueo de `appointments`; posible agotamiento de créditos de CPU;
  presión de memoria con 1 GiB; `statement_timeout` de 30 s (demostrado que cancela, no que sea
  suficiente para el volumen real); problema posterior al COMMIT sin rollback.
- **Controles de mitigación:** ventana aprobada, servicio detenido, pool drenado, logs y healthcheck
  monitoreados, equipo de guardia, backup restaurado de prueba.
- **Evidencia faltante:** medición con volumen representativo de producción; confirmación de swap y
  memoria libre en la ventana.
- **Ensayo adicional:** recomendable en staging representativo antes de producción (A-11.3/A-11.4).

I2 sigue como alternativa futura; I1 no tiene justificación suficiente.

## 9. Riesgos pendientes

1. Volumen real de producción desconocido.
2. `statement_timeout` de 30 s puede ser insuficiente con volumen real (no medido).
3. EC2 `t3.micro` con 1 GiB compartido.
4. Sin staging representativo.
5. Coordinación de advisory locks para I2 no definida.
6. Problemas posteriores al COMMIT sin rollback automático.

## 10. Condiciones de aprobación

Para declarar I0 listo para ejecución controlada:
- Staging representativo medido (o autorización explícita para prescindir de él).
- Preflight completo sin duplicados.
- Backup restaurado de prueba.
- Ventana aprobada y procedimiento de reversión aceptado.
- Timeouts y monitoreo definidos.
- Aprobación del propietario.

## 11. Tabla de controles

| Control | Estado | Evidencia |
|---|---|---|
| Statement timeout real | **OK** | `30s`; cancelado a 30,005 s (`QueryCanceled`); conexión recuperable |
| Lecturas concurrentes | **OK** | `DROP`: bloqueada 0,526 s; `CREATE`: permitida 0,028 s |
| Escrituras concurrentes | **OK** | `DROP`: bloqueada 0,527 s; `CREATE`: bloqueada 0,530 s |
| Locks observados | **OK** | `AccessExclusiveLock` y `ShareLock` en `pg_locks`; espera real 2,007 s |
| Evaluación t3.micro | **Análisis (Inferencia)** | 2 vCPU/1 GiB/60 GiB gp3; sin medición real |
| Preflight documentado | **OK** | §6 del documento |
| Plan de recuperación | **Documentado** | §7; 6 escenarios |
| Viabilidad I0 | **Condicional** | §8; requiere condiciones listadas |

## 12. Conclusión

### APTO CON CONDICIONES

Las incertidumbres técnicas principales de ejecución y recuperación quedan reducidas y demostradas en
laboratorio (timeout real, semántica de locks, rollback, backup/restauración). Persisten condiciones
que dependen de datos reales y de la ventana de mantenimiento; no hay evidencia suficiente para declarar I0 aprobado.

**A-11 ABIERTO. No se ejecutó ninguna migración en producción. No se modificó AWS.**
