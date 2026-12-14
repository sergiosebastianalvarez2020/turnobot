# Identidad de Clientes — A-11: Validación Final de la Migración PostgreSQL 010

> **ESTADO: SUPERADO (PostgreSQL 16).** Este documento se conserva como evidencia histórica y **no debe usarse como runbook vigente**. La referencia operativa actual es PostgreSQL 18.7: [`IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md`](IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md). Sus resultados corresponden al entorno y la versión documentados; no se reinterpretan como ejecutados en 18.7.

**Fecha de auditoría:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**SHA:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**A-11: ABIERTO.** I0/I1/I2 no aprobadas. La decisión final queda al propietario del proyecto.

**Etiquetas:** **Medido** (esta auditoría) · **Histórico** (informes previos) · **Verificado**
(código/PostgreSQL) · **Inferencia** · **Pendiente** (no demostrado).

---

## 1. Estado inicial de Git

- Rama `feature/customer-identity-schema`, SHA `295ee59…`.
- Sin cambios rastreados (`git diff --stat` vacío).
- Archivos untracked preexistentes (informes A-11 y auxiliares) preservados sin modificar.

## 2. Entorno utilizado

- Laboratorio local exclusivo en Docker: contenedor **`turnobot-a11-final-lab`**, volumen nuevo
  **`turnobot-a11-final-lab-pgdata`**, puerto publicado solo en `127.0.0.1:60672`.
- Base de datos: `turnobot_a11_staging`; base de restauración: `turnobot_a11_restore`.
- Credenciales de laboratorio aleatorias, fuera del repositorio, nunca impresas.
- No se reutilizó ni modificó `turnobot-pg-isolated` ni ningún recurso preexistente.
- **Versión PostgreSQL:** `PostgreSQL 16.15 (Debian 16.15-1.pgdg13+2) on x86_64-pc-linux-gnu`.

## 3. Volumen máximo utilizado

**10.000 turnos sintéticos exactos** (verificado antes y después de cada prueba). No se ejecutaron
pruebas de 50.000 ni 100.000. La base restaurada es una copia del mismo conjunto de 10.000, no datos
nuevos. Distribución: 12 comercios sintéticos con pesos desiguales
(3000/1800/1200/900/700/600/500/400/350/300/150/100); estados `confirmed` 7030, `pending_verification`
1188, `cancelled` 990, `completed` 792; fechas/horas variadas; `resource_id` presente en ~20 % de filas
y NULL en el resto; `created_at` repartido en los últimos 400 días.

## 4. Pruebas históricas reutilizadas

De los informes A-11.2 previos (**Histórico**, no repetidas aquí):
- Migración normal a 10k/50k/100k; 100k: `DROP` 0,103 s, `CREATE` 0,249 s, total 0,645 s.
- Duplicados → `UniqueViolation` + rollback.
- `lock_timeout` → `LockNotAvailable` ~5,393 s + rollback.
- `CREATE UNIQUE INDEX CONCURRENTLY` válido, listo y único (100k, 0,341 s).
- `statement_timeout` efectivo 30 s (sin escenario que lo supere).

## 5. Pruebas nuevas ejecutadas (esta auditoría, 10k)

| Prueba | Resultado medido |
|---|---|
| A. Estado inicial | 10.000 filas; 0 duplicados; índice antiguo `WHERE status='confirmed'`; versiones 1..9 |
| C. Duplicados (edición de 1 fila, sin agregar filas) | Grupo `(1, 2027-01-01, 08:01:00, -1, n=2)`; `UniqueViolation` en 0,384 s; rollback; versiones 1..9; índice antiguo restaurado; `customers` ausente; 10.000 filas; duplicados 0 tras revertir |
| D1. `lock_timeout` en la migración | `LockNotAvailable` ("lock timeout") a 5,421 s; rollback; versiones 1..9 |
| B. `DROP INDEX` / `CREATE UNIQUE INDEX` | `DROP` 0,005–0,007 s; `CREATE` 0,025–0,036 s |
| B. Migración normal | Éxito en 0,405 s; índice nuevo verificado; versión 10 registrada; 10.000 filas; 0 duplicados; 0 huérfanos |
| D2. `lock_timeout` específico del `DROP INDEX` | `LockNotAvailable` a 5,041 s con bloqueador activo; índice intacto tras rollback |
| F. Concurrencia durante la migración | Máx. locks no concedidos = 2; sondas de lectura/escritura no capturaron bloqueo (ventana de 0,405 s < resolución de sonda) — **Parcial** |

**Índice final** (`pg_get_indexdef`):
`CREATE UNIQUE INDEX unique_confirmed_appointment_slot ON public.appointments USING btree (business_id, appointment_date, appointment_time, COALESCE(resource_id, ('-1'::integer)::bigint)) WHERE (status = ANY (ARRAY['confirmed'::text, 'pending_verification'::text]))`

## 6. Evidencia de integridad

- Índice único final definido correctamente (verificado).
- `schema_migrations` = 1..10 tras el éxito; 1..9 tras cada fallo.
- 10.000 filas antes y después de todas las pruebas.
- 0 duplicados bajo el predicado nuevo tras la migración.
- 0 reservas con `business_id` inexistente (integridad referencial).
- Tamaño `appointments` 2.456 kB; índice 416 kB (10k).

## 7. Backup y restauración local

- `pg_dump -Fc` del laboratorio → dump de 311.058 bytes (solo datos sintéticos).
- Restaurado en `turnobot_a11_restore` (base independiente, sin sobrescribir ninguna existente).
- Verificación: **48 tablas** en origen y destino; **10.000 filas**; `schema_migrations` máx. **10**;
  **hash de datos idéntico** (`a34ee5307782ff94a69b8ef046652ce3`); **definición de índice idéntica**.
- No se usaron backups de producción.

## 8. Riesgos que continúan abiertos

1. `statement_timeout` de 30 s **no demostrado** con una construcción real que lo supere (limitación de carga; no se forzó).
2. Volumen y distribución reales de producción **desconocidos** (métricas SQL pendientes en A-11.5).
3. Producción es `t3.micro` (2 vCPU/1 GiB), **más chica** que el laboratorio; los tiempos locales no son extrapolables.
4. Bloqueo de `appointments` (lecturas y escrituras) durante la migración 010: el `DROP INDEX` toma `ACCESS EXCLUSIVE` y lo retiene hasta el COMMIT.
5. En la prueba de lock de la migración, la primera sentencia `ACCESS EXCLUSIVE` sobre `appointments` es `ALTER TABLE ... ADD COLUMN` (010:226), anterior al `DROP INDEX` (010:239): el timeout pudo dispararse allí. El bloqueo específico del `DROP INDEX` se demostró aparte (5,041 s).
6. Coordinación por advisory lock para I2 sin definir.
7. Sondas de concurrencia a 10k demasiado cortas para captar bloqueos.

## 9. Evaluación I0 / I1 / I2

| | Ventajas | Riesgos | Complejidad | Impacto | Requisitos | Evidencia disponible | Evidencia faltante |
|---|---|---|---|---|---|---|---|
| **I0** normal en ventana | Simple; rápida (0,4 s a 10k); rollback atómico; probada | Bloquea `appointments` (lecturas+escrituras); `statement_timeout`/`lock_timeout` pueden abortar; duplicados abortan | Baja | Alto durante la ventana | Ventana, escrituras suspendidas, preflight, backup verificado, timeouts medidos | Migración, rollback, lock_timeout, backup/restore | Prueba de volumen real; statement_timeout >30 s |
| **I1** mejorar runner | Permite operaciones no transaccionales | Cambio de infraestructura; más superficie de error | Alta | Bajo si se diseña bien | Desarrollo + pruebas propias | Comportamiento del runner | Justificación de necesidad; diseño |
| **I2** índices concurrentes | Menos bloqueo de escrituras | `CONCURRENTLY` no corre en transacción; fallo deja índice inválido; requiere advisory lock coordinado | Media | Medio | Coordinación explícita con el migrador | Prueba concurrente histórica válida | Coordinación; recuperación verificada |

Diferencias clave: `DROP INDEX` (normal) toma `ACCESS EXCLUSIVE`; `DROP INDEX CONCURRENTLY` no puede ejecutarse dentro de una transacción. `CREATE INDEX CONCURRENTLY` tampoco. Ambos pueden dejar índices inválidos tras un fallo. Los advisory locks solo coordinan dentro de la **misma base de datos** y con **misma clave, identificador y modo incompatible**.

## 10. Procedimiento propuesto para producción (documentado, no ejecutado)

Checklist con marcadores; **ningún comando está listo para copiar y ejecutar sin revisión**:

1. Verificar identidad del servidor y de la base (host, base, usuario) antes de tocar nada.
2. Tomar backup y **comprobar que se puede restaurar** en una base aislada.
3. Ejecutar el preflight de duplicados con la semántica exacta; si hay resultados, **detenerse**.
4. Declarar la ventana de mantenimiento y **suspender escrituras** desde el preflight hasta la validación final.
5. Verificar locks activos y que no haya transacciones largas sobre `appointments`.
6. Aplicar la migración con el runner, con timeouts controlados y medidos.
7. Verificar `pg_get_indexdef`, `indisvalid/indisready/indisunique`.
8. Verificar `schema_migrations` (versión 10 presente y checksum correcta).
9. Healthcheck de TurnoBot y verificación de logs.
10. Contingencia: si falla, restaurar desde backup verificado y documentar.

## 11. Plan de recuperación por escenario

| Escenario | Qué podría suceder | Evidencia de detección | Recuperación | Intervención manual |
|---|---|---|---|---|
| Falla antes del COMMIT | Rollback completo; índice anterior restaurado; 010 no registrada | Runner devuelve excepción; `schema_migrations` en 1..9 | Corregir causa y reintentar | Sí (analizar error) |
| Se alcanza `lock_timeout` | `LockNotAvailable`; rollback | Mensaje "lock timeout"; 5,4 s | Liberar contención, reprogramar | Sí |
| Se alcanza `statement_timeout` | `query_canceled`; rollback | Mensaje 57014 | Reprogramar con configuración medida | Sí |
| Pérdida de conexión | Transacción abortada por el servidor; rollback | Error de conexión; 010 no registrada | Reconectar y verificar estado | Sí |
| Migración OK pero la app falla | Versión 10 registrada; posible incompatibilidad de aplicación | Logs/healthcheck | Revisar compatibilidad; rollback no trivial | Sí (decisión) |
| Problema **después** del COMMIT | La migración ya está aplicada; no hay rollback automático | `schema_migrations` con 10; errores posteriores | Restaurar backup o migración correctiva | Sí (crítico) |

**El rollback automático NO es una garantía universal:** cubre fallos dentro de la transacción, no problemas posteriores al COMMIT ni un índice `CONCURRENTLY` inválido.

## 12. Comparación con el laboratorio histórico

Los resultados a 10k son coherentes con los históricos (migración rápida, rollback limpio, lock_timeout ~5 s). A 100k el laboratorio mostró mayor duración; no se repitió por el límite de 10k. Producción es más pequeña en hardware, por lo que el laboratorio no representa un techo optimista seguro.

## 13. Limitaciones del laboratorio

- 10.000 turnos sintéticos, uniformes salvo el peso por comercio y la mezcla de estados.
- Un único host Docker (4 vCPU, ~6,9 GiB), no comparable a `t3.micro` de producción.
- Sondas de concurrencia con resolución de 200 ms; no captaron bloqueo a 10k.
- `statement_timeout=30s` verificado como valor, no disparado.
- Sin staging representativo.

## 14. Tabla de controles

| Control | Resultado | Evidencia |
|---|---|---|
| Migración normal | **OK** | 0,405 s; versión 10; índice nuevo verificado |
| Duplicados | **OK** | `UniqueViolation`; rollback; índice antiguo restaurado |
| Lock timeout | **OK** | `LockNotAvailable` a 5,421 s (migración) y 5,041 s (`DROP INDEX`) |
| Statement timeout | **Parcial** | Valor 30 s verificado; no disparado |
| Concurrencia | **Parcial** | Máx. 2 locks no concedidos; sondas sin captura |
| Backup local | **OK** | Dump de 311.058 bytes |
| Restauración local | **OK** | 48 tablas, 10.000 filas, hash idéntico |
| Integridad del índice | **OK** | `pg_get_indexdef`, único |
| Estado de migraciones | **OK** | 1..10 tras éxito; 1..9 tras fallos |
| Límite de 10.000 turnos | **OK** | 10.000 exactos en todo momento |

## 15. Conclusión final

### APTO CON CONDICIONES

Los controles esenciales de ejecución y recuperación están demostrados en el laboratorio. Quedan
condiciones pendientes antes de ejecutar en producción:

- Confirmar volumen real y preflight de duplicados sin conflictos.
- Ventana de mantenimiento aprobada con **escrituras suspendidas**.
- Timeouts de sesión medidos y justificados (el `statement_timeout` de 30 s no está demostrado con carga real).
- Backup verificado como restaurable.
- Aceptar que producción es `t3.micro` (1 GiB) y puede comportarse peor que el laboratorio.

Estar preparado para ejecutar **no** equivale a tener autorización. La decisión final queda al
propietario del proyecto.

---

**A-11 ABIERTO. No se desplegó nada. No se modificó producción ni se crearon/modificaron recursos AWS.**
