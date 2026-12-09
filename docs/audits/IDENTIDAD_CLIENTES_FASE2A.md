# Identidad de clientes — Fase 2A (esquema)

**Estado:** auditoría independiente completada. Esquema apto para aplicar de forma aditiva, pero **no aprobado para iniciar Fase 2B ni para un cutover con datos de identidad** hasta resolver los hallazgos A-01, A-02 y A-03 y obtener validación integral en CI.
**Auditoría:** 2026-12-09, solo lectura, sobre el commit `acaaed0`.
**Rama:** `feature/customer-identity-schema`
**Base:** `main` @ `9aa667a`
**Alcance:** únicamente persistencia y migraciones. No incluye endpoints, verificación pública, autenticación de clientes, envío de códigos ni cambios de comportamiento en reservas existentes.

## 1. Alcance

Esta fase agrega el modelo de identidad global de clientes sin alterar el flujo actual de reservas:

- Identidad global (`customers`) separada de la identidad por comercio (`business_customers`).
- Canales de contacto globales (`customer_channels`).
- Vínculos provisionales por comercio, sin fusión automática por teléfono.
- Estructuras para verificaciones de contacto y evidencias.
- Sesiones y dispositivos de cliente.
- Consentimientos por finalidad y comercio.
- Cola de incidencias para el backfill de datos históricos.
- Configuración de seguridad por comercio.
- Columnas aditivas en `appointments` y `audit_log`.

No se modifican migraciones históricas, no se migran datos de producción y no se despliega nada.

## 2. Archivos

| Archivo | Rol |
|---|---|
| `migrations/032_customer_identity.sql` | Migración SQLite de Fase 2A |
| `migrations_pg/010_customer_identity.sql` | Migración PostgreSQL equivalente |
| `tests/test_customer_identity_schema.py` | Pruebas SQLite del esquema y del upgrade |
| `tests_pg/test_customer_identity_schema_pg.py` | Pruebas PostgreSQL reales y migración incremental |
| `tests_pg/test_schema_live.py` | Inventario live actualizado (8 tablas y 3 FKs de `appointments`) |
| `pyproject.toml` | Nuevos tests incluidos en el alcance explícito de MyPy |

## 3. Esquema implementado

### 3.1 Identidad global

**`customers`**

- `id` PK.
- `public_id` `UNIQUE NOT NULL` (identificador público opaco; la aplicación debe generarlo).
- `display_name`, `status` (`unverified|verified|blocked|merged`), `merged_into_id` self-FK `ON DELETE SET NULL`, `anonymized_at`, timestamps.
- `CHECK (merged_into_id IS NULL OR merged_into_id <> id)`.

**`customer_channels`**

- `customer_id` FK `ON DELETE CASCADE`.
- `channel` limitado a `phone|email` (el BSUID de WhatsApp no es identidad global).
- `normalized_value`, `status` (`active|revoked`), `is_shared`.
- `verification_method` (`whatsapp|sms|email|import`), `verified_at`, `revoked_at`, `revocation_reason`.
- `uq_customer_channels_active` sobre `(channel, normalized_value)` cuando `status='active'` y `is_shared=0/FALSE`.

### 3.2 Identidad por comercio

**`business_customers`**

- `business_id` FK `ON DELETE CASCADE`.
- `customer_id` nullable, `provisional_phone_e164` nullable, `display_name`.
- `link_status` (`provisional|verified|blocked`), `security_level_override` (1..3), métricas (`bookings_count`, `no_shows_count`) y timestamps.
- XOR: o hay `customer_id`, o hay `provisional_phone_e164`, nunca ambos ni ninguno; `link_status='provisional'` exige vínculo provisional sin cliente.
- Únicos parciales por comercio para cliente y para teléfono provisional.

### 3.3 Verificación y evidencias

**`contact_verifications`**

- `customer_id` nullable FK `ON DELETE SET NULL`.
- `channel` (`phone|email`), `destination_normalized`, `business_id` nullable.
- `business_id NULL` representa una verificación global; los índices usan `COALESCE(business_id, 0)` para que el único parcial funcione sin un centinela inválido para la FK.
- `purpose` (`booking|customer_login|manage|channel_link`).
- `code_hash` (64 caracteres), `attempts`, `max_attempts=5`, `status` (`pending|consumed|expired|locked|revoked`), expiración, consumo, IP, user-agent y `evidence_ref`.
- Único parcial de verificaciones `pending` por canal, destino, finalidad y ámbito de comercio.

### 3.4 Sesiones, dispositivos y consentimientos

**`customer_sessions`**

- `token_hash` y `csrf_hash` únicos, expiración absoluta e inactividad, `revoked_at`, `rotated_from_id`, IP y user-agent.
- `CHECK (idle_expires_at <= absolute_expires_at)`.

**`trusted_devices`**

- `device_token_hash` único, etiqueta, `is_shared_context`, expiración, último uso y revocación.

**`customer_consents`**

- `customer_id` FK `ON DELETE CASCADE`; `business_id` nullable.
- `purpose`, `policy_version`, `granted_at`, `revoked_at`, `source`.
- `CHECK (revoked_at IS NULL OR revoked_at >= granted_at)`.

### 3.5 Backfill

**`identity_backfill_issues`**

- `business_id` FK, `appointment_id` nullable FK `ON DELETE SET NULL`, `raw_phone`, `reason` (`invalid|ambiguous|missing_region`), `status` (`pending_review|resolved|ignored`), `resolution_note`, timestamps.
- Único por `(business_id, COALESCE(appointment_id, 0), raw_phone, reason)` para que el backfill sea idempotente.
- `CHECK` de coherencia entre `status='resolved'` y `resolved_at`.

### 3.6 Cambios aditivos

**`appointments`**

- `customer_id` nullable FK a `customers(id)` `ON DELETE SET NULL`.
- `hold_expires_at` nullable.
- `idx_appointments_business_customer_date` parcial cuando `customer_id IS NOT NULL`.
- `idx_appointments_pending_hold` parcial cuando `status='pending_verification'`.

**Unicidad de franja**

- Se elimina el índice SQLite redundante `unique_confirmed_appointment_resource_slot` y se recrea `unique_confirmed_appointment_slot` con:
  - `(business_id, appointment_date, appointment_time, COALESCE(resource_id, -1))`
  - `WHERE status IN ('confirmed', 'pending_verification')`
- Así una reserva pendiente de verificación retiene la franja durante la ventana configurada y no puede colisionar con una confirmación.

**`business_settings`**

- `default_region TEXT NULL` con `CHECK` de longitud 2 (sin valor por defecto; P2 pendiente).
- `customer_security_level INTEGER NOT NULL DEFAULT 2`, `CHECK IN (1,2,3)`.
- `unverified_fallback TEXT NOT NULL DEFAULT 'block_until_verified'`, `CHECK IN ('block_until_verified','allow_unverified_booking')`.
- `pending_hold_minutes INTEGER NOT NULL DEFAULT 5`, `CHECK BETWEEN 1 AND 60`.

**`audit_log`**

- `actor_type TEXT NOT NULL DEFAULT 'platform'`.
- `actor_id INTEGER` en SQLite / `BIGINT` en PostgreSQL.
- `idx_audit_log_actor(actor_type, actor_id, created_at)`.

## 4. Desviaciones respecto del modelo de Fase 1

| Punto | Modelo aprobado | Implementación 2A | Motivo |
|---|---|---|---|
| Ámbito de verificación | `business_id NOT NULL DEFAULT 0` | `business_id NULL` + único con `COALESCE(business_id, 0)` | Un centinela `0` rompe la FK a `businesses`; `NULL` representa correctamente una verificación global |
| Canal WhatsApp | Incluía BSUID como canal | Solo `phone|email`; BSUID queda en `contact_verifications.evidence_ref` | El BSUID es específico de la cuenta de WhatsApp Business, no una identidad global |
| Región por defecto | `DEFAULT 'AR'` tentativo | `default_region` nullable, sin default | P2 sigue pendiente; no se fija un país por defecto |
| Índice SQLite de recurso | Se mantenía el índice de 015 | Se elimina por redundante | La nueva unicidad de franja ya cubre `confirmed` y `pending_verification` con `COALESCE(resource_id, -1)` |
| Cupos de pending | Columnas de cuota P5 | Solo `pending_hold_minutes` | P5 no está definido; no se inventan umbrales |
| TTL por comercio | Columnas de sesión/dispositivo | Sin columnas; configuración de aplicación (D5) | Evita fijar valores operativos no aprobados |
| `appointments.status` | Nuevos valores documentados | Sin `CHECK` | No se rompe el flujo actual ni datos históricos; el enforcement queda para 2B |
| `unverified_fallback` | Sin valor operativo definido | Default `block_until_verified` | Default seguro; el código actual todavía no lo lee |

## 5. Estado de pendientes P1–P7

| Pendiente | Estado en 2A |
|---|---|
| P1 proveedor SMS | Pendiente; no se agrega dependencia |
| P2 versión `phonenumbers` y origen de región | Pendiente; `default_region` nullable |
| P3 retención/anonimización | Pendiente; solo estructura (`anonymized_at`, consentimientos) |
| P4 token de gestión nivel 3 | Pendiente; no se implementa auth de cliente |
| P5 umbrales pending/OTP | Pendiente; solo `pending_hold_minutes=5` aprobado en D2 |
| P6 dispositivos compartidos | Pendiente; solo `is_shared_context` |
| P7 rollout/telemetría | Pendiente; no hay activación de flujo |

## 6. Estrategia de migración y rollback

### SQLite

- `migrations/032_customer_identity.sql` se ejecuta una sola vez mediante el registro de migraciones.
- Usa `PRAGMA foreign_keys=OFF`, `BEGIN IMMEDIATE`, DDL y `COMMIT`, y restaura `PRAGMA foreign_keys=ON` al final.
- No es idempotente (SQLite no soporta `ADD COLUMN IF NOT EXISTS`); esto es correcto porque el runner registra la versión aplicada.
- La migración fue probada sobre una base con migraciones 001–031 y filas existentes.

### PostgreSQL

- `migrations_pg/010_customer_identity.sql` usa `BEGIN; ... COMMIT;`; `database.pg_migrator` descarta esos delimitadores y envuelve cada migración en su propia transacción.
- El baseline `001_initial_schema.sql` no se modifica.
- **Importante:** la aplicación no ejecuta migraciones versionadas al arrancar. `init_database()` solo crea el baseline en una base vacía. Para aplicar 010 hay que usar explícitamente `scripts/migrate_pg.py` o el runner de `database.pg_migrator`.
- La migración es compatible con el runner: versión 9 → 10, checksum registrado y datos existentes preservados.

### Rollback

- Preferir corrección hacia adelante; no borrar datos de producción.
- Cualquier rollback destructivo requiere autorización explícita y backup verificado previo.
- Orden no destructivo sugerido: detener el flujo nuevo, dejar de escribir en las tablas nuevas, restaurar código anterior, y recién después evaluar el retiro de índices/tablas/columnas.
- En PostgreSQL, quitar la fila de `schema_migrations` para la versión 10 es una operación administrativa controlada; no debe hacerse sin backup.
- Las columnas `appointments.customer_id` y `appointments.hold_expires_at` son nullable, por lo que el código anterior puede seguir operando sin ellas.

## 7. Compatibilidad

- Las reservas existentes siguen insertando sin `customer_id` ni `hold_expires_at`.
- `status` no tiene `CHECK`; los valores históricos no se ven afectados.
- `pending_verification` solo lo usará el flujo nuevo; las consultas actuales que filtran `confirmed` no lo verán.
- `business_settings` obtiene defaults seguros; no se requiere backfill de configuración.
- `audit_log` sigue aceptando inserciones sin actor explícito (`actor_type='platform'` por defecto).
- No hay referencias de código al índice SQLite eliminado `unique_confirmed_appointment_resource_slot`.
- El esquema no activa verificación, sesiones ni autenticación de clientes; solo crea la persistencia.

## 8. Validación ejecutada

### SQLite

- `python -m pytest tests/test_customer_identity_schema.py -q` → **11 passed**.
- Cobertura de: tablas/columnas, defaults y CHECK de `business_settings`, unicidad de franja con `pending_verification`, canales activos/compartidos, XOR y únicos de `business_customers`, ámbito de verificaciones, sesiones/dispositivos/consentimientos y cascadas, cola de backfill, auditoría, upgrade 001–031 → 032 preservando filas, `foreign_key_check` limpio e `integrity_check=ok`.

### PostgreSQL

- `python -m pytest tests_pg/test_customer_identity_schema_pg.py -q` → **8 passed**.
- `python -m pytest tests_pg/test_schema_live.py -q` → **14 passed**.
- Cobertura de: tablas/columnas/índices live, constraints y CHECK, unicidad de franja, canales y vínculos por comercio, verificaciones, sesiones/dispositivos/consentimientos, backfill, auditoría y migración incremental 009 → 010 con datos existentes.
- Entorno: PostgreSQL 16 en base descartable (`TURNOBOT_PG_URL`), no producción.

### Calidad

- `python -m ruff check` sobre los archivos modificados → **All checks passed**.
- `python -m ruff format --check` → archivos formateados.
- `python -m mypy` → **Success: no issues found in 33 source files**.

### Limitaciones

- La suite integral no se completó en Windows: el intento `python -m pytest tests/ tests_pg/` excedió 25 minutos y fue interrumpido. No se declara aprobada. La validación integral debe hacerse en GitHub Actions con Linux/PostgreSQL 16.
- La migración no se probó sobre una copia de producción ni con el volumen real de `appointments`.
- Los `CREATE INDEX` de PostgreSQL no son `CONCURRENTLY` y quedan dentro de la transacción de la migración; en una tabla grande pueden bloquear escrituras. Planificar ventana de mantenimiento antes de aplicar en producción.

## 9. Riesgos y consideraciones operativas

1. **Bloqueo de índices en producción:** crear el índice único de franja y los índices nuevos sobre `appointments` puede tardar y bloquear escrituras. Evaluar ventana y tamaño de tabla antes de aplicar 010.
2. **`public_id` obligatorio:** toda creación de cliente debe generar un identificador público opaco; no hay default en base.
3. **Región pendiente:** `default_region` nulo impide normalizar históricos sin una decisión P2.
4. **Fallback no leído:** `unverified_fallback` existe pero el código actual aún no lo consulta.
5. **Activación diferida:** `pending_verification` y las tablas nuevas no cambian el flujo hasta 2B.
6. **Rollback destructivo:** las tablas nuevas contienen datos que se perderían si se eliminan sin backup.

## 10. Próximo paso

Fase 2B no iniciada. Antes de continuar se requiere aprobación explícita de este esquema y de las desviaciones documentadas.

## 11. Estado Git

- Rama: `feature/customer-identity-schema`.
- Archivos nuevos: migraciones 032/010, tests SQLite/PostgreSQL y este documento.
- Archivo modificado: `tests_pg/test_schema_live.py`, `pyproject.toml`.
- Sin push ni despliegue.

## 12. Auditoría independiente (2026-12-09)

### 12.1 Método y alcance

- Revisión de las migraciones `032` (SQLite) y `010` (PostgreSQL), tests, runner `database.pg_migrator`, ETL `database.migrator`, workflow de CI y documentación de Fase 1.
- Pruebas de auditoría ejecutadas contra bases PostgreSQL 16 descartables (`turnobot_test_*`) y archivos SQLite temporales; no se modificaron código, migraciones ni datos.
- No se ejecutaron operaciones sobre producción, no se hizo push y no se inició Fase 2B.
- Los scripts de auditoría se ejecutaron desde archivos temporales fuera del repositorio y las bases se eliminaron al finalizar.

### 12.2 Resultado de las 12 revisiones

| # | Revisión | Resultado |
|---|---|---|
| 1 | Coherencia con el modelo aprobado de Fase 1 | **Aprobado con desviaciones documentadas** (sección 4) |
| 2 | Identidad global, canales y vínculos por comercio | **Aprobado con observaciones** (A-08, A-09) |
| 3 | Multi-tenant y aislamiento entre comercios | **Parcial** (A-02; sin RLS, ver A-10) |
| 4 | Integridad referencial y constraints | **Parcial** (A-02, A-03, A-04, A-05) |
| 5 | Seguridad de sesiones, dispositivos y verificaciones | **Aprobado con observaciones** (A-04, A-07) |
| 6 | Privacidad, consentimiento y retención | **Parcial** (A-06; P3 sigue pendiente) |
| 7 | Migración SQLite 001–031 → 032 | **Aprobado** (upgrade, integridad y `foreign_key_check`) |
| 8 | Migración PostgreSQL 009 → 010 | **Aprobado** (incremental con datos existentes; ver A-11) |
| 9 | Compatibilidad y rollback | **Aprobado** (columnas nullable y cambios aditivos) |
| 10 | Backfill de históricos | **Aprobado** (no inserta ni actualiza datos; ver A-02) |
| 11 | ETL SQLite → PostgreSQL | **No aprobado** (A-01) |
| 12 | Tests, CI y operación | **Parcial** (33 tests dirigidos OK; suite integral sin evidencia CI) |

### 12.3 Hallazgos por severidad

| ID | Severidad | Hallazgo | Evidencia | Impacto | Recomendación |
|---|---|---|---|---|---|
| A-01 | **Alta** | El ETL `MIGRATION_TABLE_ORDER` no incluye ninguna de las 8 tablas nuevas y `appointments.customer_id` sí se copia por ser columna común. | `database/migrator.py:60` (26 tablas, ninguna nueva). Prueba: SQLite con 1 `customers` y 1 turno con `customer_id` → `MigrationError`: `appointments_customer_id_fkey` no existe el cliente; rollback total. | Hoy no rompe aplicar 010 porque no hay `customer_id` poblados. Después de 2B, un cutover SQLite→PG falla completo o pierde datos de identidad si se omite la columna. | Antes de 2B: agregar `customers` antes de `appointments`; luego `customer_channels`, `business_customers`, `contact_verifications`, `customer_sessions`, `trusted_devices`, `customer_consents` e `identity_backfill_issues` después de `appointments`. Manejar self-FKs (`customers.merged_into_id`, `customer_sessions.rotated_from_id`) con constraints diferidos o actualización en dos fases. Agregar tests ETL. Alternativa mínima: bloquear el ETL si las tablas nuevas tienen datos. |
| A-02 | **Alta** | `identity_backfill_issues` no garantiza que `appointment_id` pertenezca al mismo `business_id`. | Prueba de auditoría: incidencia con `business_id=A` y turno de `B` → aceptada. | Consistencia cross-tenant en la cola de backfill; riesgo de diagnosticar o resolver sobre el turno de otro comercio. | FK compuesta `(appointment_id, business_id) → appointments(id, business_id)` con índice único auxiliar, o trigger de validación. Agregar test cross-tenant. |
| A-03 | **Media** | `customers.merged_into_id` solo evita self-reference; no evita ciclos ni exige coherencia con `status='merged'`. | Pruebas: ciclo `c1→c2→c1` aceptado; `merged_into_id` no nulo con `status='unverified'` aceptado. | Bucles en resolución de identidad y estados de fusión incoherentes. | `CHECK (merged_into_id IS NULL OR status='merged')` y validación/trigger de ciclos. Agregar tests. |
| A-04 | **Media** | Faltan CHECK de orden temporal y coherencia de estado: `contact_verifications.expires_at > created_at`, `customer_sessions.revoked_at >= created_at`, coherencia de `consumed_at`, `trusted_devices.expires_at > created_at`, `rotated_from_id <> id`. | Pruebas: verificación con `expires_at` anterior a `created_at` aceptada; sesión revocada antes de crearse aceptada. | Filas inválidas si la aplicación falla; auditoría y expiración poco confiables. | Agregar CHECK deterministas y pruebas; dejar en aplicación lo que dependa de reloj/negocio. |
| A-05 | **Media** | `contact_verifications` no fuerza coherencia entre `purpose` y `customer_id`: `customer_login` sin cliente y `booking` con cliente son aceptados. | Pruebas de auditoría: ambas inserciones aceptadas. | Semántica de verificación ambigua; difícil auditar a quién se verificó. | CHECK o trigger por `purpose`; como mínimo documentar y probar la regla. |
| A-06 | **Media** | `contact_verifications.business_id`, `customer_consents.business_id` y `business_customers.business_id` usan `ON DELETE CASCADE`: borrar un comercio elimina evidencia de verificación, consentimientos y vínculos. | Definición de `migrations/032` y `migrations_pg/010`. | Posible pérdida de evidencia/consentimiento necesaria para auditoría o reclamos; a la vez puede ser minimización deseada. | Decidir política de retención: `SET NULL`/anonimización para evidencia, o soft delete; documentar y probar. |
| A-07 | **Baja** | `audit_log.actor_type` no tiene CHECK; `public_id` solo exige no vacío; `code_hash`/tokens solo exigen longitud 64, no formato hexadecimal. | Definición de esquema. | Valores inválidos dependen por completo de la aplicación. | CHECK de valores/formatos o tests de aplicación que garanticen generación correcta. |
| A-08 | **Baja** | `business_customers.verified_at` no está ligado a `link_status='verified'`; puede haber `verified` sin fecha o `blocked` con fecha. | Definición de esquema. | Métricas y auditoría de verificación inconsistentes. | CHECK de coherencia o regla de aplicación documentada. |
| A-09 | **Baja** | Coexistencia de canal activo compartido y no compartido para el mismo teléfono. | Prueba: se aceptan ambos. | Puede ser intencional (teléfono propio y compartido), pero la resolución no está documentada ni probada. | Documentar la precedencia y agregar test; si no se desea, endurecer el índice parcial. |
| A-10 | **Baja** | No hay RLS; el aislamiento multi-tenant depende de FKs y filtros de aplicación. | Esquema y código actual. | Una consulta sin `business_id` puede exponer datos entre comercios. | Revisar repositorios y tests de aislamiento; evaluar RLS en una fase posterior. |
| A-11 | **Media operativa** | Los `CREATE INDEX` de PostgreSQL no son `CONCURRENTLY` y corren dentro de la transacción de la migración. | `migrations_pg/010_customer_identity.sql:241` y siguientes. | Bloqueo de escrituras sobre `appointments` en tablas grandes durante el despliegue. | Ventana de mantenimiento, medición de tamaño y backup verificado; evaluar migración de índice en dos pasos fuera de transacción. |

### 12.4 Pruebas de auditoría ejecutadas

- `python -m pytest tests/test_customer_identity_schema.py tests_pg/test_customer_identity_schema_pg.py tests_pg/test_schema_live.py -q --no-cov` → **33 passed**.
- `python -m ruff check .` → **All checks passed**.
- `python -m ruff format --check .` → **290 files already formatted**.
- `python -m mypy` → **Success: no issues found in 33 source files**.
- Pruebas de solo lectura contra PostgreSQL descartable: cross-tenant de backfill, ciclos de fusión, incoherencia de estado, coexistencia de canales, orden temporal, coherencia de `purpose` y sesión revocada. Todas las inserciones inválidas fueron **aceptadas** por el esquema (A-02 a A-05).
- Prueba ETL con SQLite temporal: falló con `appointments_customer_id_fkey` y rollback total al existir un turno con `customer_id` (A-01).

### 12.5 Pruebas faltantes

1. Backfill con `appointment_id` de otro comercio.
2. Ciclos de `merged_into_id` y coherencia con `status`.
3. Orden temporal y coherencia de estado en verificaciones, sesiones y dispositivos.
4. Coherencia `purpose` ↔ `customer_id` en verificaciones.
5. Semántica y precedencia de canal compartido vs. personal.
6. ETL con las 8 tablas nuevas, self-FKs y turnos con `customer_id`.
7. Cascadas al eliminar un comercio y política de retención de evidencia/consentimientos.
8. Reintento/rollback de migraciones ante fallo parcial.
9. Rendimiento y bloqueo de índices sobre una copia representativa de `appointments`.
10. Concurrencia de canales activos y verificaciones pendientes.

### 12.6 Estado de CI

- El workflow `.github/workflows/tests.yml` se dispara con push/PR a `main` y con `workflow_dispatch`; **no** se dispara con push a `feature/customer-identity-schema`.
- `gh run list --branch feature/customer-identity-schema` y `gh run list --commit acaaed0` no devolvieron ejecuciones.
- Por lo tanto, **no existe evidencia de suite integral en CI** para este commit. La validación local dirigida (33 tests) no reemplaza la suite completa.
- Para obtener evidencia: abrir PR hacia `main` o ejecutar `workflow_dispatch` sobre la rama, con PostgreSQL 16 y Linux. No se realizó por ser una auditoría de solo lectura.

### 12.7 Desviaciones adicionales detectadas

- La desviación de `business_id NULL` en verificaciones es correcta y está bien documentada; no se objeta.
- El ETL no fue actualizado junto con el esquema; es la desviación operativa más relevante (A-01).
- La ausencia de RLS es consistente con la arquitectura actual, pero debe quedar explícita como riesgo aceptado y cubierta por tests de aislamiento.

### 12.8 Dictamen

- **Fase 2A (aplicar el esquema aditivo): aprobada con condiciones.** Las migraciones no modifican datos históricos ni cambian el comportamiento actual; los tests dirigidos y las herramientas de calidad pasan.
- **Fase 2B: no aprobada todavía.** Requiere resolver A-01, A-02 y A-03, agregar las pruebas faltantes y obtener una ejecución integral exitosa en GitHub Actions.
- **Cutover SQLite → PostgreSQL con datos de identidad: no apto** hasta completar A-01.
- **Suite integral: no declarada aprobada** por falta de evidencia CI.

**Próximo paso:** corregir los hallazgos A-01 a A-05, agregar los tests de la sección 12.5 y ejecutar la suite completa en CI. No iniciar Fase 2B hasta completar esas condiciones.

## 13. Correcciones aplicadas (2026-12-09)

Esta seccion registra las correcciones posteriores a la auditoria independiente. No inicia Fase 2B ni autoriza cutover.

### 13.1 Cambios por hallazgo

| ID | Cambio aplicado | Archivos |
|---|---|---|
| A-01 | `MIGRATION_TABLE_ORDER` incorpora las 8 tablas nuevas en orden valido (`customers` antes de `appointments`; tablas satelite despues) y `appointments.customer_id` se migra sin romper la FK. Las self-FKs se insertan en dos fases: columnas excluidas del INSERT inicial, filas `customers.status='merged'` insertadas temporalmente como `unverified`, y relaciones completadas despues de copiar todas las tablas. Se valida coherencia y autorreferencia del origen antes de escribir. | `database/migrator.py`, `tests_pg/test_migrator.py` |
| A-02 | Triggers SQLite/PostgreSQL verifican que `identity_backfill_issues.appointment_id` pertenezca al mismo `business_id`; un trigger adicional impide cambiar `appointments.business_id` si existen incidencias asociadas. Se conserva el borrado de turnos mediante `ON DELETE SET NULL`. | `migrations/033_customer_identity_hardening.sql`, `migrations_pg/011_customer_identity_hardening.sql` |
| A-03 | Triggers exigen `status='merged'` si y solo si `merged_into_id` no es NULL, rechazan autorreferencia y ciclos con CTE recursiva. Se agrega una primitiva transaccional con bloqueo y resolucion de raiz, sin mover canales/turnos ni fusionar historicos automaticamente. | Migraciones 033/011, `database/customer_identity.py` |
| A-04 | Triggers validan orden temporal y coherencia de estado en `contact_verifications`, `customer_sessions`, `trusted_devices`, `customer_channels` y `business_customers`. | Migraciones 033/011 |
| A-05 | Triggers exigen `customer_id` para `purpose` distinto de `booking`; se permite el `SET NULL` controlado cuando se elimina el cliente sin cambiar el `purpose`. | Migraciones 033/011 |
| A-06 | Sin cambios destructivos. La politica de retencion de evidencia/consentimientos sigue pendiente de decision y documentada. | Este informe |
| A-07 | Triggers validan `public_id`, hashes hexadecimales de 64 caracteres y `audit_log.actor_type`. | Migraciones 033/011 |
| A-08 | Triggers exigen `verified_at` para `link_status='verified'`, lo prohiben para `provisional` y validan fechas de `business_customers`. | Migraciones 033/011 |
| A-09 | Se documenta y prueba la precedencia: solo canales activos NO compartidos resuelven identidad automatica; un canal compartido nunca identifica por si solo a un cliente. | `database/customer_identity.py`, tests |
| A-10 | Se agrega helper que exige `business_id` en el acceso a `business_customers`. RLS sigue fuera de alcance de Fase 2A. | `database/customer_identity.py` |
| A-11 | Sin cambios de indices en esta revision. Se mantiene la recomendacion de ventana de mantenimiento y medicion previa. | `migrations_pg/010_customer_identity.sql` (historica, no editada) |

Ademas, `split_sql_statements` ahora respeta cuerpos `$$`/`$tag$`, necesario para aplicar funciones PL/pgSQL de la migracion 011 con el runner versionado.

### 13.2 Validacion posterior

| Comando | Resultado |
|---|---|
| `python -m pytest tests/test_customer_identity_schema.py -q --tb=short` | **22 passed** |
| `python -m pytest tests_pg/test_customer_identity_schema_pg.py -q --tb=short` | **8 passed** |
| `python -m pytest tests_pg/test_customer_identity_operations_pg.py -q --tb=short` | **4 passed** |
| `python -m pytest tests_pg/test_migrator.py -q --tb=short` | **16 passed** |
| `python -m pytest tests_pg/test_schema_live.py -q --tb=short` | **14 passed** |
| `python -m pytest tests/test_pg_migrator.py -q --tb=short` | **39 passed** |
| `python -m pytest tests/test_fase_4f_query_adaptation.py -q --tb=short` | **59 passed** |
| `python -m ruff check .` | **All checks passed** |
| `python -m ruff format --check .` | **292 files already formatted** |
| `python -m mypy` | **Success: no issues found in 35 source files** |

Cobertura nueva: cross-tenant de backfill (A-02), estados/ciclos de fusion (A-03), orden temporal y `purpose` (A-04/A-05), formatos (A-07), coherencia de `business_customers` (A-08), precedencia de canal compartido (A-09), scoping por comercio (A-10), ETL real con las 8 tablas, self-FKs y rollback, y parser de cuerpos dollar-quoted.

### 13.3 Restricciones respetadas

- No se editaron migraciones historicas 032/010.
- No se ejecutaron migraciones ni despliegues sobre produccion.
- No se borraron datos, backups ni recursos.
- No se iniciaron endpoints, verificacion publica ni Fase 2B.
- No se fusionaron identidades historicas automaticamente.
- Las migraciones 033/011 agregan validaciones para escrituras nuevas; no corrigen retroactivamente filas historicas incoherentes (A-03/A-08). Esa correccion, si se requiere, debe ser un backfill revisado y autorizado.
- Los archivos `ssm_*.json` permanecen sin seguimiento.

### 13.4 Limitaciones y estado CI

- La suite integral completa no se ejecuto localmente en Windows; los resultados anteriores son dirigidos y no reemplazan CI.
- No existe aun ejecucion de GitHub Actions para estos cambios. Para obtenerla se requiere commit/push de la rama `feature/customer-identity-schema` y `workflow_dispatch` del workflow `tests.yml` con Python 3.12, PostgreSQL 16, `tests/` y `tests_pg/`.
- Sin evidencia CI no se declara aprobada la suite integral ni el cutover.

### 13.5 Dictamen actualizado

- **A-01, A-02 y A-03: corregidos a nivel de esquema/ETL con pruebas dirigidas.**
- **A-04, A-05, A-07, A-08, A-09: corregidos con triggers y pruebas.**
- **A-10: riesgo mitigado parcialmente con helper; RLS sigue pendiente.**
- **A-06 y A-11: siguen abiertos y documentados; no bloquean el esquema aditivo, pero si una operacion de produccion sin ventana/decision de retencion.**
- **Fase 2B: no iniciada.** Requiere revision de estas correcciones y evidencia integral en GitHub Actions.
