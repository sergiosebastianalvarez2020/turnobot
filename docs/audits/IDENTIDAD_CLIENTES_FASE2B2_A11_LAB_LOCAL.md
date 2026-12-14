# Identidad de Clientes — A-11.2: Laboratorio Aislado PostgreSQL 16

**Fecha:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** medición técnica local y descartable. **No** es staging representativo ni autoriza
despliegue. A-11 permanece **ABIERTO**. I0/I1/I2 **sin aprobación definitiva**.

**Etiquetas:** **Observado** (medido en el laboratorio) · **Verificado** (comprobado en código o en
PostgreSQL) · **Inferencia** (deducción no medida) · **No comprobado** (pendiente).

---

## 1. Entorno utilizado

| Elemento | Valor |
|---|---|
| Host | Windows, PowerShell 5.1 |
| Docker Engine | 29.8.0 |
| Imagen | `postgres:16` (ya descargada; no se descargó nada) |
| Contenedor | `turnobot-a11-lab-07c1f5` (creado para esta ejecución) |
| Publicación | únicamente `127.0.0.1:61574 -> 5432/tcp` (puerto dinámico) |
| Almacenamiento | sistema de archivos efímero del contenedor, sin volúmenes |
| Credenciales | usuario/password aleatorios de prueba, guardados fuera del repositorio y **no impresos** |
| Python | 3.12.10, `psycopg` del entorno del proyecto |

**Versión exacta de PostgreSQL (observada en el contenedor):**
`PostgreSQL 16.15 (Debian 16.15-1.pgdg13+2) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit`

**Aislamiento:** todas las conexiones se dirigieron exclusivamente a `127.0.0.1:61574`. No se usaron
`DATABASE_URL`, `TURNOBOT_PG_URL` ni credenciales de producción. No hubo acceso a AWS, SSM, SSH,
staging existente ni backups de S3. El contenedor preexistente `turnobot-pg-isolated` **no** fue
tocado.

## 2. Recursos disponibles

- CPUs: 4.
- Memoria total del daemon Docker: ~6.9 GiB (7.244.206.080 bytes).
- Espacio libre en disco C:: ~5.0 GB.

Suficiente para los volúmenes de prueba usados; no se superaron los 100.000 turnos.

## 3. Procedimiento reproducible

1. Contenedor PostgreSQL 16 descartable con puerto dinámico en `127.0.0.1` (sección 1).
2. Base descartable por escenario (`CREATE DATABASE`).
3. Aplicación de las migraciones **001–009** con el runner real (`database.pg_migrator.run_migrations`)
   apuntando a un directorio temporal con copias **verbatim** de esos archivos (mismo contenido ⇒
   mismo checksum; los originales no se modificaron).
4. Generación de datos sintéticos con `generate_series`.
5. Medición por separado de `DROP INDEX` y `CREATE UNIQUE INDEX` en una transacción que luego se
   revierte (no altera el esquema).
6. Aplicación de la migración **010** con el runner real (directorio temporal con copias 001–010;
   `allow_external=True`). El runner fija `lock_timeout=5s` y `statement_timeout=30s`.
7. Sondas concurrentes (lector, escritor y muestreo de `pg_locks`) durante la migración.
8. Verificación del estado (`schema_migrations`, `pg_get_indexdef`, tamaños).

Datos sintéticos: un comercio (`businesses.id=1`), turnos `confirmed` con fecha/hora únicas por
combinación `(business_id, appointment_date, appointment_time, COALESCE(resource_id,-1))`.

## 4. Volumen de datos por escenario

| Escenario | Descripción | Filas en `appointments` |
|---|---|---|
| A (10k) | Migración normal | 10.000 |
| A (50k) | Migración normal | 50.000 |
| A (100k) | Migración normal | 100.000 |
| C | Duplicado incompatible con el índice nuevo | 10.001 |
| D | Contención de lock sobre `appointments` | 1.000 |
| G | `CREATE UNIQUE INDEX CONCURRENTLY` | 100.000 |

## 5. Resultados medidos (escenario A)

| Métrica | 10k | 50k | 100k |
|---|---|---|---|
| Tamaño `appointments` (antes) | 2.760 kB | 13 MB | 25 MB |
| `DROP INDEX` (s) | 0,004 | 0,005 | 0,103 |
| `CREATE UNIQUE INDEX` (s) | 0,027 | 0,103 | 0,249 |
| Migración 010 total (s) | 0,43 | 0,556 | 0,645 |
| Tamaño índice resultante | 504 kB | 2.448 kB | 4.872 kB |
| Duplicados detectados | 0 | 0 | 0 |
| Última versión en `schema_migrations` | 10 | 10 | 10 |

Definición exacta del índice (`pg_get_indexdef`, idéntica en los tres escenarios):

```
CREATE UNIQUE INDEX unique_confirmed_appointment_slot ON public.appointments USING btree
(business_id, appointment_date, appointment_time,
 COALESCE(resource_id, ('-1'::integer)::bigint))
WHERE (status = ANY (ARRAY['confirmed'::text, 'pending_verification'::text]))
```

**Nota:** los tiempos de `DROP`/`CREATE` se midieron en una transacción separada revertida, no dentro
de la migración real; la duración total sí corresponde a la ejecución real del runner.

## 6. Bloqueos y timeouts observados

- **Valores efectivos (verificados en sesión configurada):** `lock_timeout=5s`,
  `statement_timeout=30s`.
- **Sondas concurrentes durante la migración (A):**
  - 10k / 50k: no se capturó bloqueo (ventana más corta que la resolución de la sonda).
  - 100k: 1 intento de lectura bloqueado y 1 de escritura bloqueado; espera medida ≈ 0,203 s
    (es el límite de la sonda de 200 ms, por lo que es una **cota inferior**).
  - Máximo de locks no concedidos observado: 2.
- **Prueba D (lock_timeout):** con una transacción bloqueante que retenía `ACCESS SHARE` sobre
  `appointments`, la migración falló con `LockNotAvailable` ("canceling statement due to lock
  timeout") tras **5,393 s**. Resultado: rollback; `schema_migrations` quedó en 1..9; el índice
  conservó la definición antigua (`status = 'confirmed'`); `appointments` mantuvo sus 1.000 filas.
- **Prueba E (statement_timeout):** el valor real es 30 s. Las construcciones medidas
  (≤ 0,249 s a 100k) quedaron muy por debajo. **No se demostró** un escenario que supere 30 s; forzarlo
  habría requerido carga artificial destructiva, que se evitó por indicación explícita.

## 7. Duplicados y rollback (escenario C)

- Preflight (agrupación exacta `business_id, appointment_date, appointment_time,
  COALESCE(resource_id,-1)` con `status IN ('confirmed','pending_verification')`) detectó un grupo de
  duplicados: `(business_id=1, 2026-01-01, 08:01:00, resource_key=-1, n=2)`.
- Al aplicar 010: **`UniqueViolation`** ("could not create unique index
  \"unique_confirmed_appointment_slot\"") tras 0,49 s.
- Consecuencias verificadas:
  - Rollback completo: `schema_migrations` = 1..9 (010 **no** registrada).
  - El índice anterior quedó **restaurado** con `WHERE status = 'confirmed'`.
  - La tabla `customers` (creada dentro de 010) **no existe** tras el rollback.
  - La base queda consistente; no se repararon datos ni se modificó la migración.

## 8. Comparación: índice normal vs `CONCURRENTLY` (escenario G)

| Aspecto | Normal (dentro de 010) | `CONCURRENTLY` |
|---|---|---|
| Duración (100k) | 0,249 s (solo el índice) | 0,341 s |
| Transacción | Obligatoria | **Prohibida** (fuera de transacción) |
| `indisvalid` / `indisready` / `indisunique` | (n/a, atómico) | `true` / `true` / `true` |
| Ante fallo | Rollback limpio de toda la migración | Puede dejar índice inválido que debe eliminarse |
| Bloqueo de escrituras | Sí, durante la construcción (`SHARE`) | Reducido (no bloquea escrituras durante la mayor parte) |

Definición concurrente resultante (`pg_get_indexdef`):
`CREATE UNIQUE INDEX uq_conc_test ON public.appointments USING btree (business_id, appointment_date, appointment_time, COALESCE(resource_id, ('-1'::integer)::bigint)) WHERE (status = ANY (ARRAY['confirmed'::text, 'pending_verification'::text]))`

## 9. Limitaciones del laboratorio

- Datos **sintéticos y uniformes**: un solo comercio, filas regulares, sin la distribución real ni
  el volumen de producción. Los tiempos **no** son extrapolables.
- Sondas de bloqueo con resolución de 200 ms: las esperas son cotas inferiores.
- `CREATE INDEX` medido sobre almacenamiento local del contenedor; difiere de producción.
- No se reprodujo un `statement_timeout` real (no comprobado).
- `CONCURRENTLY` se midió en una base separada sin el índice antiguo coexistente.
- Las mediciones de `DROP`/`CREATE` por separado no incluyen el resto de sentencias de 010.
- Un solo equipo y una sola ejecución: sin repetibilidad estadística.

## 10. Recomendación técnica basada en la evidencia

- Con los volúmenes medidos (≤ 100k), la construcción normal del índice tomó ≤ 0,25 s: el
  `statement_timeout` de 30 s no fue un factor en el laboratorio, pero el margen frente a datos reales
  **no está comprobado**.
- El `lock_timeout` de 5 s **sí** se demostró como causa de fallo bajo contención (prueba D): la
  migración revierte limpiamente, pero requiere una ventana con escrituras suspendidas y una
  configuración de timeouts controlada para una futura aplicación.
- La creación normal de 010 mantiene `appointments` bloqueada (incluidas lecturas, por el
  `ACCESS EXCLUSIVE` del `DROP`) durante el DDL; `CONCURRENTLY` reduce ese bloqueo pero no corre en la
  transacción del runner y no es atómico.
- **A-11 sigue abierto.** I0 es una opción provisional (ventana + timeouts medidos + preflight);
  I2 sigue siendo alternativa para mantenimiento futuro; I1 no está justificado aún. **Ninguna opción
  se aprueba aquí.**

## 11. Próximos pasos para un staging representativo

1. Disponer de una base de staging explícitamente identificada (`TURNOBOT_STAGING_PG_URL`) con volumen
   representativo.
2. Ejecutar las consultas de solo lectura de la auditoría A-11 principal (tamaños, estadísticas,
   estado de índices).
3. Correr el preflight de duplicados con la semántica exacta y confirmar ausencia de conflictos.
4. Medir `CREATE INDEX` normal y `CONCURRENTLY` sobre la copia, registrando duración, locks y
   `pg_stat_progress_create_index`.
5. Decidir I0/I1/I2 con esos datos y valores de timeout justificados.

---

**Estado: A-11 ABIERTO. Laboratorio local completado; no equivale a staging ni autoriza despliegue. Sin aprobación definitiva de I0/I1/I2. Sin cambios de esquema en producción.**
