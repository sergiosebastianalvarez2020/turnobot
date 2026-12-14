# Identidad de Clientes — A-11.10: Auditoría del Runner y Aislamiento de Migraciones

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Alcance:** auditoría de solo lectura del runner y de las migraciones locales.
**Naturaleza:** no se conectó a producción, no se ejecutó ninguna migración, no se modificó
base de datos, AWS, runner ni migraciones. **A-11 permanece ABIERTO.**

**Dictamen:** **GARANTIZABLE CON CAMBIOS PREVIOS.**
El runner **no** tiene selección nativa de versión y el directorio por defecto (001–012) aplicaría
010+011+012. Con un **directorio controlado 001–010** (soportado por `--migrations-dir`, sin tocar
código) y verificación externa del checksum de 010, la ejecución aislada es posible y segura; sin esa
preparación previa, no lo es.

---

## 1. Arquitectura del runner

Dos capas:

- **CLI:** `scripts/migrate_pg.py` (162 líneas). Carga `.env`, valida URL/backend, construye el
  parser, llama a `run_migrations`, imprime un reporte saneado y traduce errores a exit code 1.
- **Motor:** `database/pg_migrator.py` (522 líneas). Descubrimiento, validación, plan, advisory
  lock, ejecución transaccional y registro en `schema_migrations`.
- **Soporte:** `database/pg_pool.py` (`normalize_database_url`, `sanitize_database_url`,
  `configure_pg_session`, `split_sql_statements`).

Flujo real (`run_migrations` → `apply_pending_migrations`):

```
validar directorio (antes de conectar)
  → conectar psycopg + configure_pg_session (TimeZone UTC, lock_timeout=5s, statement_timeout=30s)
  → advisory lock de sesión (clave compartida con el bootstrap; espera máx. 60 s)
  → discover_migrations(dir)                      # valida nombres, versiones, contigüidad, checksums
  → _load_applied(conn)                           # schema_migrations
  → _verify_applied(...)                          # contigüidad, downgrade, nombre y checksum de lo aplicado
  → plan_migrations(...)                          # to_adopt / to_apply
  → si dry_run: devolver plan (sin escribir)
  → crear schema_migrations (solo tras validar el plan)
  → por cada to_adopt: registrar sin ejecutar
  → por cada to_apply: split SQL → ejecutar sentencias → INSERT versión → COMMIT (misma transacción)
  → liberar advisory lock (finally)
```

Contrato relevante:

- Orden **numérico** por versión; no hay grafo de dependencias declarado.
- Cada migración se aplica en **su propia transacción**; `BEGIN/COMMIT/ROLLBACK` del archivo se
  descartan y se reemplazan por la transacción del runner.
- El registro de versión se inserta **en la misma transacción** que el DDL.
- `schema_migrations(version BIGINT PK, name TEXT, checksum TEXT, applied_at TIMESTAMPTZ)`.
- El advisory lock es **de sesión** y comparte clave con el bootstrap de la aplicación.
- Exit codes: `0` éxito / nada pendiente / baseline adoptado; `1` error controlado (URL, hueco,
  checksum, esquema parcial, pérdida de metadata, fallo de DDL) o excepción no controlada.

---

## 2. Mecanismo de descubrimiento

Código: `discover_migrations` (`database/pg_migrator.py:155-195`) y
`_validate_migrations_dir` (`:129-152`).

| Aspecto | Comportamiento real |
|---|---|
| Directorio | `--migrations-dir`; por defecto `BASE_DIR/migrations_pg` (`:51-52`). |
| Contención | `Path.resolve()`; debe estar dentro de `BASE_DIR` salvo `--allow-external-migrations-dir` (`:142-151`). Se valida **antes** de conectar (`:453-454`, `:508-509`). |
| Búsqueda | `directory.glob("*.sql")`, **no recursiva**; subdirectorios se ignoran. |
| Nombre | Regex `^(\d{3,})_([A-Za-z][A-Za-z0-9_]*)\.sql$` (`:69`): ≥3 dígitos, nombre empieza con letra ASCII. Un `.sql` que no cumpla **aborta** (no se ignora). |
| Versión | `int(grupo 1)`; se ordena ascendente (`:183`). |
| Duplicados | Error si hay versiones repetidas (`:188-189`). |
| Contigüidad | Debe ser exactamente `1..N` (`:190-194`); cualquier hueco aborta. |
| Checksum | SHA-256 de `path.read_text(encoding="utf-8").encode("utf-8")` (`:125-126`, `:179`). **No** es SHA-256 de bytes crudos. |
| Saltos de línea | `read_text` usa newline universal: CRLF/CR se normalizan a LF antes del hash. BOM UTF-8, si existiera, se incluye. |
| Vacío | Error si no hay `.sql` (`:184-185`). |

### 2.1 Checksums: hallazgo importante

El checksum del runner **no coincide con el SHA-256 de bytes** en archivos con CRLF. Verificado
localmente:

| Archivo | SHA-256 bytes (12) | SHA-256 runner (12) | ¿Iguales? | CRLF |
|---|---|---|---|---|
| 001_initial_schema.sql | `ec50c033fd07` | `ec50c033fd07` | Sí | 0 |
| 002_notification_retry_policy.sql | `422bdcd6b5d2` | `57dd8e92ded9` | **No** | 6 |
| 003_business_domains.sql | `827c5d309e13` | `21569cd375a4` | **No** | 39 |
| 004_business_visual_identity.sql | `eb21908c6577` | `77aff896a660` | **No** | 10 |
| 005_platform_ai_providers.sql | `7dd61aeed109` | `b8ea24bf5a10` | **No** | 20 |
| 006_ai_encryption_key_version.sql | `a0c8e4ad09c3` | `6107cd5815c9` | **No** | 10 |
| 007_whatsapp_foundation.sql | `f5e7f5df2ec9` | `5c991e32740e` | **No** | 77 |
| 008_whatsapp_embedded_signup.sql | `26e017ebf6ea` | `fd6aa4f4ce47` | **No** | 43 |
| 009_whatsapp_phase3.sql | `cdd3ca6682ba` | `f4f7d337e6cb` | **No** | 104 |
| **010_customer_identity.sql** | **`4df164a74da2`** | **`4df164a74da2`** | **Sí** | **0** |
| 011_customer_identity_hardening.sql | `ab4e87f40c57` | `d6a1b3ecf0f9` | **No** | 448 |
| 012_customer_identity_enabled.sql | `8ed8a31e7ab4` | `8ed8a31e7ab4` | Sí | 0 |

Consecuencia: cualquier verificación previa debe **replicar el algoritmo del runner**
(`read_text(encoding="utf-8")` + SHA-256 de UTF-8), no `Get-FileHash`/`sha256sum` de bytes. Para
**010** ambos coinciden porque el archivo es LF puro, pero para 002–009 y 011 no.

### 2.2 Comportamiento ante casos límite

| Caso | Resultado |
|---|---|
| Falta una versión intermedia (p. ej. 009) | Error de contigüidad **antes** de tocar la base. |
| Falta la versión más alta esperada (p. ej. directorio 001–009 y base en 9) | **No hay error**: `to_apply=[]`, el runner reporta “Sin migraciones pendientes” y **exit 0**. No puede saber que se pretendía aplicar 010. |
| La base tiene una versión que no está en el directorio | Error “migraciones que el código no conoce” (`:285-290`). |
| La base tiene huecos en `schema_migrations` | Error de registro no contiguo (`:280-283`). |
| Se modifica una migración **ya aplicada** | Error de **checksum** (o de nombre si se renombró) antes de cualquier DDL (`:292-307`). |
| Se modifica una migración **pendiente** | **No se detecta**: no hay checksum de referencia; se aplica y se registra el nuevo checksum. |
| Hay metadata pero el esquema físico está incompleto | **No se detecta**: `plan_migrations` con `applied` no vacío no ejecuta `_classify_against_baseline`; confía en `schema_migrations`. |
| No hay metadata y el esquema 001 está completo con más migraciones | Error de pérdida de metadata (`:338-345`). |
| Nombre inválido o `.sql` extraño en el directorio | Error antes de conectar (`:167-173`). |

### 2.3 Selección de versión y directorio alternativo

- **Selección de versión: no existe.** No hay `--target`, `--to`, `--only` ni equivalente. Solo se
  puede limitar el conjunto **filtrando el directorio**.
- **Directorio alternativo: sí**, `--migrations-dir` (`scripts/migrate_pg.py:110-114`), con
  contención al repositorio salvo `--allow-external-migrations-dir`.
- **Dependencias: no se modelan.** El runner solo ordena por número. No valida que 010 requiera 001,
  ni que 011 requiera 010; eso es responsabilidad del contenido SQL y del orden.

### 2.4 `--lock-timeout` no es `lock_timeout`

Hallazgo de nomenclatura: `--lock-timeout` (`scripts/migrate_pg.py:97-106`) controla **solo la
espera del advisory lock** (por defecto 60 s). **No** cambia el `lock_timeout` de PostgreSQL, que
`configure_pg_session` fija en **5 s**, ni el `statement_timeout`, fijo en **30 s**
(`database/pg_pool.py:56,71,77,89-106`). No asumir que el flag protege el `DROP INDEX`; esa
protección es el `lock_timeout=5s` de sesión.

---

## 3. Auditoría de `--dry-run`

Código: `apply_pending_migrations(dry_run=True)` (`:461-468`), reporte
(`scripts/migrate_pg.py:58-74`).

| Pregunta | Resultado |
|---|---|
| ¿Qué archivos descubre? | Exactamente los del `--migrations-dir` mediante `discover_migrations`; mismo regex/glob/contigüidad. |
| ¿Mismo mecanismo que la ejecución real? | **Sí**: ambas rutas pasan por `plan_migrations` → `discover_migrations` (`:459`). |
| ¿Muestra todas las pendientes? | Sí: `pending = to_adopt + to_apply` (`:466`). En una base con metadata 1–9, equivale a `to_apply`. |
| ¿Valida checksums? | **Solo de las aplicadas** (`_verify_applied`). **No** valida el checksum de una migración pendiente (no hay referencia). |
| ¿Valida SQL/sintaxis? | **No**. No ejecuta ni parsea el DDL; no detecta errores de sintaxis, locks ni duración. |
| ¿Escribe algo? | No crea `schema_migrations` ni ejecuta DDL. Sí abre conexión, fija la sesión y adquiere/libera el advisory lock (`pg_try_advisory_lock`), con `commit()`. |
| ¿Garantiza el mismo conjunto en la ejecución real? | **No por sí solo**. Es una foto en un proceso distinto: entre dry-run y ejecución pueden cambiar archivos, otro runner puede aplicar, o el directorio puede apuntar a otro sitio. El lock no se mantiene entre ambos. |
| ¿La “versión resultante” del reporte es la posterior? | **No en dry-run**: `current_version` es la versión actual de la base (9), no 10; la etiqueta “resultante” es engañosa. La línea `Pendientes` es la autoritativa. |

**Conclusión:** `--dry-run` es necesario pero **no suficiente** para proteger una ejecución limitada a
010. Debe combinarse con: directorio exacto 001–010, verificación externa del checksum de 010,
verificación de versión 9 y ejecución inmediata bajo las mismas condiciones.

---

## 4. Evaluación de alternativas

| Criterio | A. Runner normal (001–012) | B. Límite nativo de versión | C. Directorio 001–010 | D. Checkout 001–010 | E. Futuro `--target-version` |
|---|---|---|---|---|---|
| Disponible hoy | Sí | **No existe** | Sí (`--migrations-dir`) | Sí (Git) | No (requiere código) |
| Seguridad de aislamiento | **Baja** | — | **Alta** | Alta | Alta (si se implementa bien) |
| Aplica 011/012 | **Sí, siempre** | — | **No** | No | No (≤ target) |
| Integridad de checksums 1–9 | Verificada por runner | — | Verificada por runner | Verificada por runner | Verificada por runner |
| Checksum de 010 | Calculado, no validado | — | Calculado, no validado → verificación externa | Igual | Podría validarse contra manifiesto |
| Riesgo de error operativo | Alto (scope) | — | Medio (preparar dir exacto) | Alto (Git/deploy) | Bajo (una bandera) |
| Complejidad | Baja | — | Media | Alta | Baja de uso / media de desarrollo |
| Recomendación | **Rechazar** para 010 aislado | No aplica | **Recomendada** | Solo si ya se despliega un commit fijado | Backlog; no implementar ahora |

Detalle:

- **A. Normal:** con el repositorio actual descubre 12 versiones y aplica `[10,11,12]`. Viola el
  alcance. Solo aceptable si se aprueba 010+011+012 en conjunto.
- **B. Límite nativo:** no existe. `scripts/migrate_pg.py` no expone ninguna bandera de versión.
- **C. Directorio controlado 001–010:** el runner lo soporta sin cambios. El conjunto queda limitado
  por el contenido del directorio. Riesgos: crear el directorio con archivos exactos, sin 011/012 ni
  `.sql` extra, y verificar el checksum de 010 externamente. **No se creó en A-11.10.**
- **D. Checkout temporal:** equivalente en aislamiento, pero implica operaciones Git/despliegue y
  puede arrastrar dependencias/código. No usar comandos destructivos. Solo tiene sentido si ya se va
  a desplegar un commit que no contenga 011/012.
- **E. `--target-version`:** la solución de fondo. Debería aplicar solo versiones `≤ target` y
  **rechazar** un directorio con versiones `> target` o, al menos, ignorarlas explícitamente con un
  mensaje claro. Requiere tests (target ausente, target no aplicado, target ya aplicado, 011/012
  presentes, checksum). No se implementa en A-11.10.

---

## 5. Verificación específica de la migración 010

### 5.1 Integridad

| Comprobación | Resultado |
|---|---|
| SHA-256 bytes | `4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556` |
| SHA-256 runner (texto UTF-8) | `4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556` |
| ¿Coincide con el esperado? | **Sí** |
| ¿Igual a HEAD? | **Sí** (`git diff --quiet HEAD -- migrations_pg/010_customer_identity.sql`) |
| CRLF / BOM | 0 CRLF / sin BOM |
| Estado Git de `migrations_pg/` | Limpio, sin archivos modificados |

### 5.2 Dependencias verificadas (por inspección de código)

010 crea 8 tablas nuevas y altera 4 tablas existentes. Todo lo que referencia existe en **001**:

| Referencia de 010 | Origen | Verificación |
|---|---|---|
| `businesses(id)` | 001, `CREATE TABLE businesses` (`:39-40`) | Existe, `BIGINT` PK |
| `appointments(id)` | 001 (`:148-149`) | Existe, `BIGINT` PK |
| `appointments(business_id, appointment_date, appointment_time, status, resource_id, created_at)` | 001 (`:148-166`) | Columnas existen; `resource_id BIGINT` |
| `business_settings` | 001 (`:84-93`) | Existe |
| `audit_log.created_at` | 001 (`:238-247`) | Existe |
| `unique_confirmed_appointment_slot` (índice viejo) | 001 (`:170-172`) | Existe, predicado `status = 'confirmed'` |
| 8 tablas nuevas de 010 | 010 (`:22-224`) | **Ninguna** existe en 001–009 (sin colisión) |

010 **no** referencia identificadores de 011/012: sin `identity_is_hex64`,
`customer_identity_enabled`, `idx_business_settings_identity_enabled`, funciones ni triggers
(verificado por búsqueda). 011, en cambio, **depende de 010**: crea triggers sobre
`customers`, `customer_channels`, `business_customers`, `contact_verifications`,
`customer_sessions`, `trusted_devices`, `identity_backfill_issues`, `audit_log` y usa columnas
creadas por 010 (`merged_into_id`, etc.). 012 agrega una columna independiente a
`business_settings` y un índice; no es requisito de 010.

### 5.3 Coherencia con el esquema en versión 9

- El snapshot restaurado (A-11.8) muestra versión **9**, 23 turnos y **0** `pending_verification`.
- El índice viejo ya garantiza unicidad entre `confirmed`; 010 amplía el predicado a
  `pending_verification`, que hoy está vacío. El riesgo de duplicado nuevo es bajo, pero **debe
  revalidarse en producción** antes de la ventana.
- 010 no elimina ni renombra columnas; solo agrega. `DROP INDEX` + `CREATE UNIQUE INDEX` es
  transaccional.

### 5.4 Supuestos (no verificados en A-11.10)

- La base de producción está en **9** y su esquema físico coincide con 001–009 (no se consultó
  producción).
- Los checksums registrados de 001–009 coinciden con los archivos del directorio controlado (lo
  verificará el runner; no se pre-verificó contra la base).
- No existen objetos manuales con los nombres de las 8 tablas/índices de 010 (no se consultó
  producción).
- No hay transacciones largas, `pg_dump`, `autovacuum` ni locks sobre `appointments` en la ventana.
- El código desplegado no invoca los servicios de identidad (ver 6, R10).
- PostgreSQL 18.7 soporta la sintaxis usada (verificado en A-11.7/A-11.8).

---

## 6. Riesgos de ejecución

| # | Riesgo | Severidad | Mitigación |
|---|---|---|---|
| R1 | Ejecutar el directorio por defecto aplica 010+011+012 | **Alta** | Usar directorio 001–010 y verificar el plan |
| R2 | `--dry-run` no garantiza el conjunto real (TOCTOU; lock liberado) | Media | Ejecutar inmediatamente, re-verificar hashes y permisos, registrar salida |
| R3 | El runner **no** valida el checksum de 010 (pendiente) | **Alta** | Verificación externa con algoritmo del runner + directorio inmutable + Git limpio |
| R4 | Directorio con `.sql` extra, 011/012 o nombre inválido | Media | Lista exacta de 10 archivos; assert de versiones `[1..10]`; abortar si no |
| R5 | Base con metadata 1–9 pero esquema físico incompleto | Media | Preflight de objetos/columnas/índice; el runner no lo detecta |
| R6 | Lectores largos, `pg_dump` o `autovacuum` bloquean el `DROP INDEX` | Media | Preflight `pg_stat_activity`/`pg_locks`; pausar escrituras; backup terminado |
| R7 | `statement_timeout=30s` o `lock_timeout=5s` abortan la migración | Baja/Media | 23 filas; ventana sin contención; aborto seguro y reintento |
| R8 | Duplicados bajo el predicado nuevo | Baja | Consulta de duplicados (0 esperado); abortar si > 0 |
| R9 | Objetos preexistentes con nombres de 010 (`IF NOT EXISTS` los acepta) | Baja | Preflight `to_regclass` de las 8 tablas; abortar si alguna existe |
| R10 | Código de HEAD contiene servicios que consultan `customer_identity_enabled` (012) | Media si se activan | Hoy **ninguna ruta** importa `services.identity`; no habilitar identidad; no desplegar wiring que la use |
| R11 | `--allow-external-migrations-dir` permite directorios fuera del repo | Media | No usarlo en producción; mantener el directorio dentro del repo |
| R12 | El advisory lock compite con el bootstrap de la app | Baja | Ventana con app detenida o sin reinicios; el lock aborta a los 60 s |
| R13 | `DROP INDEX` (ACCESS EXCLUSIVE) y `CREATE INDEX` (SHARE) bloquean | Media | Ventana/indisponibilidad; duración subsegundo con 23 filas |
| R14 | Verificar con SHA-256 de bytes en vez del algoritmo del runner | Baja | Usar `read_text` + SHA-256; para 010 coinciden, para 002–009 no |
| R15 | Archivo 010 modificado entre dry-run y ejecución | Media | Hash externo inmediato + permisos de solo lectura + ejecución inmediata |

**Compatibilidad de código (R10), evidencia:** `database/customer_identity.py:151` consulta
`customer_identity_enabled` (columna de **012**). `services/identity/` usa esos helpers. Sin embargo,
**ninguna ruta** (`routes/`) importa `services.identity`; solo lo hacen tests y los propios módulos
de identidad. Por tanto, aplicar solo 010 **no rompe** el runtime actual de las rutas, pero:
- los tests que esperan 011/012 fallarán contra una base en 010 (esperado);
- cualquier trabajo futuro que conecte identidad a rutas requerirá 012 (y probablemente 011);
- no debe habilitarse la identidad tras aplicar solo 010.

---

## 7. Procedimiento recomendado (futuro; **no ejecutado**)

> Requiere autorización expresa del propietario. No ejecutar en A-11.10.

### Fase 0 — Aprobación

- [ ] Autorización escrita: solo 010; **011 y 012 prohibidas**; ventana y autoridad de aborto.
- [ ] Confirmar que no se habilitará identidad ni se desplegará código que dependa de 012.

### Fase 1 — Preparar directorio controlado (cambio previo)

En el host de producción, desde el árbol desplegado y limpio:

```bash
cd /home/ubuntu/turnobot
git rev-parse HEAD
git status --porcelain          # debe estar limpio (o solo untracked ajenos)

mkdir -p migrations_pg_010
for n in 001 002 003 004 005 006 007 008 009 010; do
  cp -p "migrations_pg/${n}"*.sql "migrations_pg_010/"
done
chmod -R a-w migrations_pg_010
ls -1 migrations_pg_010
```

- [ ] Exactamente **10** archivos `001..010`; **ningún** 011, 012 ni `.sql` extra.
- [ ] El directorio está dentro del repo (no requiere `--allow-external`).
- [ ] No ejecutar `git clean` mientras exista el directorio.

### Fase 2 — Verificación con el algoritmo real del runner

```bash
cd /home/ubuntu/turnobot
.venv312/bin/python - <<'PY'
from database.pg_migrator import discover_migrations
ms = discover_migrations("migrations_pg_010")
assert [m.version for m in ms] == list(range(1, 11)), [m.version for m in ms]
for m in ms:
    print(m.version, m.name, m.checksum)
assert ms[9].checksum == "4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556"
print("OK: 10 migraciones contiguas; 010 con checksum esperado")
PY
```

- [ ] Versiones exactamente `[1..10]`.
- [ ] Checksum de 010 = `4df164a7…b556`.
- [ ] Comparar los checksums de 001–009 con `schema_migrations` (lectura) para detectar drift antes
      de la ventana.

### Fase 3 — Verificación de la base (solo lectura)

- [ ] `max(version) = 9`; filas 1–9 contiguas; sin 10–12.
- [ ] Las 8 tablas de 010 **no** existen (`to_regclass` NULL).
- [ ] `unique_confirmed_appointment_slot` existe con predicado `status = 'confirmed'`.
- [ ] Duplicados bajo la clave nueva = **0**.
- [ ] `/health` = 200; sin transacciones largas, `pg_dump`, `autovacuum` ni locks sobre
      `appointments`.
- [ ] Backup fresco verificado (sidecar `.sha256` y `pg_restore -l`).

### Fase 4 — Simulación

```bash
.venv312/bin/python scripts/migrate_pg.py --dry-run \
  --migrations-dir migrations_pg_010 --url "$DATABASE_URL"
```

Criterio **obligatorio**: la línea `Pendientes` debe ser exactamente
`10 (010_customer_identity.sql)` y no debe haber `Baseline adoptado`. Ignorar la etiqueta
“Versión de esquema resultante: 9” (es la actual, no la posterior).

- [ ] Guard: abortar si `Pendientes` incluye cualquier versión distinta de 10, o si aparece 11/12.
- [ ] Guard: abortar si el directorio no tiene exactamente 001–010.

### Fase 5 — Ejecución

```bash
date -u
.venv312/bin/python scripts/migrate_pg.py \
  --migrations-dir migrations_pg_010 --url "$DATABASE_URL" \
  2>&1 | tee "/tmp/turnobot-migrate-010-$(date -u +%Y%m%dT%H%M%SZ).log"
```

- [ ] Ventana iniciada; escrituras suspendidas o aceptadas; timers de escritura pausados si aplica.
- [ ] Re-verificar hashes del directorio inmediatamente antes.
- [ ] Registrar hora, salida, exit code y checksum.

### Fase 6 — Verificación posterior

- [ ] `schema_migrations`: `max(version)=10`; fila 10 con checksum `4df164a7…b556`; filas 1–10
      contiguas; **sin 11/12**.
- [ ] Las 8 tablas existen.
- [ ] Índice `unique_confirmed_appointment_slot` con clave y predicado nuevos,
      `indisvalid=true`, `indisready=true`.
- [ ] Duplicados = 0.
- [ ] **011 no aplicada**: `to_regprocedure('public.identity_is_hex64(text)')` es NULL.
- [ ] **012 no aplicada**: no existe la columna `business_settings.customer_identity_enabled`.
- [ ] `/health` = 200; logs limpios 15–30 min.
- [ ] Escrituras/timers reanudados según plan.

### Fase 7 — Cierre

- [ ] Retirar `migrations_pg_010` o archivarlo fuera del repo con manifiesto de hashes; no
      commitearlo.
- [ ] Conservar backup y logs de la ventana hasta confirmación del propietario.
- [ ] 011 y 012 quedan como fases separadas, cada una con su propio plan y autorización.

---

## 8. Criterios de aborto

| Condición | Detección | Acción |
|---|---|---|
| El directorio no contiene exactamente 001–010 | `ls`/assert de versiones | No ejecutar |
| Aparece 011, 012 o un `.sql` extra | Listado/assert | No ejecutar |
| Checksum de 010 distinto de `4df164a7…b556` | Verificación Fase 2 | No ejecutar |
| Checksums 001–009 no coinciden con `schema_migrations` | Runner / comparación | No ejecutar; investigar |
| `max(version) != 9` o filas no contiguas | Fase 3 | No ejecutar |
| Las 8 tablas ya existen | `to_regclass` | No ejecutar; investigar |
| Duplicados > 0 | Consulta | No ejecutar |
| `--dry-run` muestra algo distinto de solo 10 | Salida | No ejecutar |
| Backup no disponible o checksum inválido | Fase 3 | No ejecutar |
| Locks/transacciones largas/`pg_dump`/`autovacuum` | `pg_stat_activity`/`pg_locks` | Esperar o abortar |
| Timeout de advisory lock (60 s) | Error del runner | Abortar |
| Timeout de lock (5 s) o de sentencia (30 s) | Error del runner | Abortar; rollback automático |
| Error de DDL | Salida del runner | Abortar; rollback automático |
| Índice `indisvalid=false`/`indisready=false` | Verificación posterior | Intervención técnica |
| `/health` degradado | HTTP/logs | No iniciar o revertir ventana |
| Se detecta 011/012 aplicada | `schema_migrations`/objetos | Incidente; no continuar |

---

## 9. Evidencia de código y archivos inspeccionados

| Archivo | Líneas | Qué evidencia |
|---|---|---|
| `scripts/migrate_pg.py` | 58-74 | Reporte; `pending` en dry-run |
| `scripts/migrate_pg.py` | 90-120 | Flags: `--url`, `--lock-timeout`, `--dry-run`, `--migrations-dir`, `--allow-external-migrations-dir` |
| `scripts/migrate_pg.py` | 123-158 | Flujo, manejo de errores, exit codes |
| `database/pg_migrator.py` | 51-55 | `BASE_DIR`, `MIGRATIONS_PG_DIR`, baseline y metadata |
| `database/pg_migrator.py` | 60-72 | Lock compartido, timeouts, regex de nombres |
| `database/pg_migrator.py` | 129-152 | Validación de directorio/contiención |
| `database/pg_migrator.py` | 155-195 | Descubrimiento, orden, duplicados, contigüidad, checksum |
| `database/pg_migrator.py` | 198-222 | Metadata, aplicadas, versión actual |
| `database/pg_migrator.py` | 249-269 | Clasificación baseline (solo nombres) |
| `database/pg_migrator.py` | 272-307 | Verificación de aplicadas (nombre/checksum/downgrade) |
| `database/pg_migrator.py` | 310-352 | Plan; pérdida de metadata; `to_apply` |
| `database/pg_migrator.py` | 355-397 | Advisory lock (try + polling + liberación) |
| `database/pg_migrator.py` | 400-433 | Registro y ejecución transaccional; descarte de `BEGIN/COMMIT` |
| `database/pg_migrator.py` | 436-492 | `apply_pending_migrations`; dry-run; metadata post-plan |
| `database/pg_migrator.py` | 495-522 | `run_migrations`; conexión y sesión |
| `database/pg_pool.py` | 56,71,77,89-106 | `TimeZone`, `lock_timeout=5s`, `statement_timeout=30s` |
| `database/pg_pool.py` | 491-573 | Parser de sentencias (literales, comentarios, dollar-quotes, `;`) |
| `migrations_pg/001_initial_schema.sql` | 39-40, 84-93, 148-172, 238-247 | `businesses`, `business_settings`, `appointments`, índice viejo, `audit_log` |
| `migrations_pg/010_customer_identity.sql` | 20, 22-270 | `BEGIN`, 8 tablas, columnas, índices, `DROP/CREATE` del slot |
| `migrations_pg/011_customer_identity_hardening.sql` | 21-446 | Funciones/triggers; depende de tablas/columnas de 010 |
| `migrations_pg/012_customer_identity_enabled.sql` | 16-21 | Columna/índice de `business_settings` |
| `database/customer_identity.py` | 151 | Consulta `customer_identity_enabled` (012) |
| `services/identity/*`, `routes/*` | — | Servicios existen; ninguna ruta importa `services.identity` |

**Estado Git verificado:** `migrations_pg/` limpio; `010` idéntico a HEAD; sin cambios rastreados.
**A-11.10 no creó** el directorio 001–010, no ejecutó migraciones, no se conectó a producción, no usó
AWS y no modificó el runner ni las migraciones.

---

## 10. Dictamen

**GARANTIZABLE CON CAMBIOS PREVIOS.**

- **No** es garantizable “tal cual” con el directorio por defecto: el runner descubre 001–012 y
  aplicaría 010+011+012 en una sola ejecución.
- **No** existe límite nativo de versión; `--dry-run` no es una garantía (misma lógica de
  descubrimiento, pero sin mantener el lock ni el conjunto entre procesos, y sin validar el checksum
  de la pendiente).
- **Sí** es garantizable con un **cambio previo operativo**: un directorio controlado con exactamente
  001–010, verificado con el algoritmo real del runner, con el checksum de 010 comprobado
  externamente, la base en versión 9 y el plan mostrando únicamente la 10. Con eso, 011/012 no están
  en el directorio y no pueden ejecutarse; un archivo extra o una versión distinta hace abortar el
  preflight.
- **Mejora futura recomendada:** `--target-version` en el runner (aplicar solo `≤ target`, rechazar
  versiones superiores, tests de aislamiento). No se implementa en A-11.10.

---

## 11. Cierre

| Verificación | Resultado |
|---|---|
| Migraciones ejecutadas | **Ninguna** |
| Conexión a producción | **Ninguna** |
| Cambios en base de datos | **Ninguno** |
| Cambios en AWS | **Ninguno** |
| Cambios en el runner | **Ninguno** |
| Cambios en migraciones/checksums | **Ninguno** |
| Archivos rastreados modificados | **Ninguno** |
| Directorio 001–010 creado | **No** (solo propuesto) |
| Commit / push | **No realizados** |
| Archivos nuevos | `docs/audits/IDENTIDAD_CLIENTES_A110_AUDITORIA_RUNNER.md` (este documento) |

**A-11 permanece ABIERTO.**
