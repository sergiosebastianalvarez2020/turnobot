# Identidad de Clientes — A-11.7: Validación de la Migración 010 en PostgreSQL 18

**Fecha:** 2026-12-11 (UTC). **Rama / SHA:** `feature/customer-identity-schema` / `295ee593155c6239b4018cee398ded2cb93d12a6`.
**Ámbito:** laboratorio local y aislado. Sin acceso a producción, sin AWS, sin credenciales productivas.
**A-11 permanece ABIERTO.** Este informe solo acredita compatibilidad técnica en laboratorio; no autoriza ejecutar en producción.

---

## 1. Entorno y versión exacta

| Elemento | Valor |
|---|---|
| Motor | `PostgreSQL 18.7 (Debian 18.7-1.pgdg13+5) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit` |
| `server_version_num` | `180007` |
| Contenedor | `turnobot-a117-pg18-lab` (nuevo, exclusivo) |
| Imagen | `postgres:18` (digest `sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328`) |
| Volumen | `turnobot-a117-pg18-lab-pgdata` (nuevo, exclusivo) |
| Montaje (PG18) | `/var/lib/postgresql` (nuevo layout de la imagen 18+) |
| Puerto | `127.0.0.1:60718` (solo localhost, sin exposición pública) |
| Recursos previos | `turnobot-a11-final-lab` (16.15) y `turnobot-pg-isolated` **intactos, no tocados** |

Bases en el mismo contenedor (todas sintéticas): `a117_normal`, `a117_time`, `a117_dup`, `a117_partial`, `a117_lock`, `a117_stmt`, `a117_conc`.

## 2. Configuración y mecanismo

- **Migración real, sin reescritura.** Se usó `migrations_pg/010_customer_identity.sql` byte a byte. SHA256 de origen y copia: `4DF164A74DA221478092080249EE4D848233EAC446DACE35CFE6D5939FD5B556` (idénticos).
- **Runner real:** `scripts/migrate_pg.py` / `database.pg_migrator.run_migrations`, con la sesión configurada por `configure_pg_session` (`lock_timeout=5s`, `statement_timeout=30s`).
- Para **aislar 010** se preparó el esquema con copias sin modificar de 001–009 (versión 9) y luego se aplicó 001–010 en un directorio temporal: el runner reportó `Aplicadas: 10 (010_customer_identity.sql)` únicamente. Las copias se validaron por checksum.
- Directorios temporales: `%TEMP%\opencode\a117\mig_001_009` y `mig_001_010` (fuera del repo).

## 3. Datos sintéticos (≤10.000 por escenario)

| Escenario | Base | Filas | Composición |
|---|---|---|---|
| Normal (cubre nulos, estados incluidos/excluidos, multi-negocio) | `a117_normal`, `a117_time` | **9.996** | 12 negocios; 5.016 confirmed, 996 pending_verification, 996 c/u cancelled/completed/no_show/expired; `resource_id` NULL en 1/3 |
| Duplicados incompatibles | `a117_dup`, `a117_partial` | **502** | 500 confirmed + **2 pending_verification en el mismo slot** (el índice viejo los permite; el de 010 no) |
| Lock/statement/concurrencia | `a117_lock`, `a117_stmt`, `a117_conc` | **2.000** | 1 negocio, confirmed en slots únicos |

Estado "antes" del índice (tras 001–009): clave `(business_id, appointment_date, appointment_time, COALESCE(resource_id, -1))`, predicado **`status = 'confirmed'`**.
Estado "después" (tras 010): misma clave, predicado **`status IN ('confirmed','pending_verification')`**.

## 4. Resultados por escenario

| # | Escenario | Resultado | Duración (server-side) |
|---|---|---|---|
| 1 | Migración normal 010 (9.996 turnos) | **Éxito**, versión 10, índice nuevo verificado, 9.996 filas intactas | **0,2724 s** |
| 2 | Duplicados incompatibles | **Fallo controlado** `UniqueViolation` (23505) al crear el índice | **0,1914 s** |
| 3 | `lock_timeout=5s` (ACCESS EXCLUSIVE externo) | **Fallo controlado** `LockNotAvailable` (55P03) | **5,3432 s** |
| 4 | `statement_timeout=30s` (sobre `DROP INDEX` real) | **Cancelación** `QueryCanceled` (57014) | **30,023 s** |
| 5 | Error controlado a mitad de transacción | Cubierto por (2): falla **después** de crear 8 tablas y de `DROP INDEX`, dentro de la transacción | 0,1914 s |

Cronometraje: `run_migrations` in-process (incluye apertura de conexión, excluye arranque de Python). Para CLI, el total incluye ~1 s de arranque: normal 1,277 s; duplicados 1,676 s; lock 6,329 s.

### Índice final (verificación exacta)
`pg_indexes.indexdef` tras 010:
```
CREATE UNIQUE INDEX unique_confirmed_appointment_slot ON public.appointments
USING btree (business_id, appointment_date, appointment_time, COALESCE(resource_id, ('-1'::integer)::bigint))
WHERE (status = ANY (ARRAY['confirmed'::text, 'pending_verification'::text]))
```
Equivale exactamente a la especificación del proyecto: clave `business_id, appointment_date, appointment_time, COALESCE(resource_id, -1)`; predicado `status IN ('confirmed','pending_verification')` (PostgreSQL canonicaliza `IN` como `= ANY(ARRAY[...])`). `indisvalid=true`, `indisready=true`.

## 5. Evidencia de rollback (todos los fallos)

Tras cada fallo se verificó, por consulta directa:

| Verificación | Duplicados (`a117_dup`, `a117_partial`) | `lock_timeout` (`a117_lock`) |
|---|---|---|
| `schema_migrations` | 1..9 (**sin** versión 10) | 1..9 (**sin** versión 10) |
| Índice | **viejo** `WHERE status='confirmed'`, válido | **viejo** `WHERE status='confirmed'`, válido |
| Tablas de identidad (8) | **ausentes** (DDL parcial revertido) | **ausentes** |
| Filas | 502 intactas | 2.000 intactas |
| Estados parciales | ninguno | ninguno |

El caso de duplicados demuestra el rollback de **DDL parcial**: la transacción ya había creado `customers`, `customer_channels`, `business_customers`, `contact_verifications`, `customer_sessions`, `trusted_devices`, `customer_consents`, `identity_backfill_issues` y había ejecutado `DROP INDEX`; al fallar `CREATE UNIQUE INDEX`, todo se revirtió y el índice viejo quedó restaurado y válido.

La conexión del migrador se reutilizó correctamente tras la cancelación de `statement_timeout` (`SELECT 1` OK).

## 6. Concurrencia y bloqueos

Método: se retiene el DDL en una transacción (5 s) y se mide una sonda independiente con `statement_timeout=30s`. Para `CREATE` se usó un índice sonda con **misma expresión y predicado** y otro nombre (el modo de bloqueo no depende del nombre), para no destruir el índice real.

| Caso | Duración sonda | ¿Bloqueó? | Resultado |
|---|---|---|---|
| Lectura durante `DROP INDEX` | 5,010 s | **Sí** | `DROP` toma `ACCESS EXCLUSIVE` → bloquea lecturas |
| Escritura durante `DROP INDEX` | 5,017 s | **Sí** | bloquea escrituras |
| Lectura durante `CREATE UNIQUE INDEX` | 0,010 s | **No** | `CREATE` toma `SHARE` → permite lecturas |
| Escritura durante `CREATE UNIQUE INDEX` | 5,009 s | **Sí** | bloquea escrituras |

El índice real quedó intacto y válido tras las pruebas; no quedaron índices sonda.

## 7. Comparación PostgreSQL 16.15 vs 18.7

Referencia PG16: `docs/audits/IDENTIDAD_CLIENTES_A11_VALIDACION_FINAL.md` y `IDENTIDAD_CLIENTES_A11_CIERRE_TECNICO.md`.

| Aspecto | PG 16.15 | PG 18.7 (este informe) | Diferencia |
|---|---|---|---|
| Sintaxis de 010 | Aplica | Aplica | Ninguna |
| Resultado migración normal | Éxito, versión 10, índice nuevo | Éxito, versión 10, índice nuevo | Ninguna |
| Duración normal (10k) | 0,405 s | **0,272 s** | PG18 algo más rápido (entorno/dataset distintos) |
| Duplicados | `UniqueViolation` 0,384 s | `UniqueViolation` 0,191 s | Igual comportamiento; tiempo menor |
| `lock_timeout` | `LockNotAvailable` 5,421 s | `LockNotAvailable` **5,343 s** | Equivalente (≈5 s) |
| `statement_timeout` | `QueryCanceled` 30,005 s, conexión recuperable | `QueryCanceled` **30,023 s**, conexión recuperable | Equivalente (≈30 s) |
| `DROP INDEX` | `ACCESS EXCLUSIVE`; bloquea lectura y escritura | `ACCESS EXCLUSIVE`; bloquea lectura y escritura | Ninguna |
| `CREATE INDEX` | `SHARE`; permite lectura, bloquea escritura | `SHARE`; permite lectura, bloquea escritura | Ninguna |
| Rollback | Total; sin versión; índice viejo restaurado | Total; sin versión; índice viejo restaurado; tablas ausentes | Ninguna |
| `DROP`/`CREATE` (10k) | 0,005–0,007 s / 0,025–0,036 s | Dentro de 010 normal (0,272 s total) | Consistente (no aislado por separado) |

**Conclusión de compatibilidad:** no se observaron diferencias de comportamiento entre 16.15 y 18.7. Los tiempos no son extrapolables a producción (hardware, almacenamiento y volumen reales distintos).

## 8. Limitaciones de la prueba

1. Laboratorio local (contenedor, filesystem del host), **no** producción ni hardware/EBS reales.
2. ≤10.000 turnos por escenario; **no** se repitió el caso de 100.000 (límite de la tarea).
3. El bloqueo de `CREATE` se midió con un índice sonda de igual definición y distinto nombre (el modo de lock es independiente del nombre); el índice real no se destruyó.
4. `statement_timeout` se aisló desactivando `lock_timeout` **solo en la sesión de prueba**: en el migrador real (`lock_timeout=5s`), una espera por lock aborta a los ~5 s antes de llegar a 30 s.
5. La concurrencia se reprodujo reteniendo el DDL 5 s (la migración real dura ~0,27 s, ventana demasiado corta para sondear de forma fiable).
6. Datos y resultados son sintéticos; no prueban el volumen ni la distribución real de producción.

## 9. Recomendación para A-11

**Dictamen: APROBADO CON OBSERVACIONES.**

- La migración 010 es **compatible con PostgreSQL 18.7**: sintaxis, resultado, índice (expresión y predicado exactos), rollback y semántica de bloqueos/timeouts coinciden con 16.15.
- Esto satisface la condición #1 de A-11 (validar en PG18) **a nivel de laboratorio**.
- **A-11 sigue ABIERTO.** Persisten las condiciones operativas: métricas reales de producción con DSN de solo lectura, verificación de restauración de backup, plan de ventana con escrituras/cron suspendidos, revisión de logs con acceso autorizado y umbrales numéricos aprobados por el propietario.

## 10. Cierre

- `turnobot-a11-final-lab` (16.15): **intacto** (no detenido ni modificado).
- `turnobot-pg-isolated`: **intacto**.
- Producción: **no contactada**. AWS: **no modificado**.
- Archivos rastreados del repo: **sin cambios** (`git status` solo muestra untracked).
- Nuevo laboratorio preservado: `turnobot-a117-pg18-lab` + volumen `turnobot-a117-pg18-lab-pgdata`.
- Nuevo entregable: `docs/audits/IDENTIDAD_CLIENTES_A117_VALIDACION_POSTGRESQL18.md`.
