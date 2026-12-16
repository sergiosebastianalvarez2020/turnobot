# Identidad de clientes — Fase 2A (esquema)

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **10 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

> **Nota de vigencia (2026-12-10):** las secciones 1–14 conservan el contenido y los hallazgos históricos de la auditoría de Fase 2A (2026-12-09). El estado actualizado de Fase 2B/2B.1 está en la **sección 15**, que prevalece sobre las afirmaciones de "Fase 2B no iniciada" de este registro histórico.

**Estado actual (2026-12-10):** Fase 2A aprobada y conservada. Fase 2B y Fase 2B.1 ya cuentan con implementación de servicios, correcciones A-12 a A-19, endurecimiento de seguridad y regresiones R01–R10/R07b, con pruebas locales reportadas en SQLite y PostgreSQL 16. **La validación integral en CI ya fue ejecutada y aprobada** sobre el SHA `028e5009d830cb3321c1b6a5eaba398021438e09` (Run #48469840073). No se declara el sistema listo para producción. **Fase 3 no iniciada.**
**Auditoría original:** 2026-12-09, solo lectura, sobre el commit `acaaed0`.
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
- **Identidad configurable por comercio:** `customer_identity_enabled` BOOLEAN NOT NULL DEFAULT FALSE.
- Columnas aditivas en `appointments` y `audit_log`.

No se modifican migraciones históricas, no se migran datos de producción y no se despliega nada.

## 2. Archivos

| Archivo | Rol |
|---|---|
| `migrations/032_customer_identity.sql` | Migración SQLite de Fase 2A |
| `migrations/033_customer_identity_hardening.sql` | Endurecimiento SQLite (A-02 a A-09) |
| `migrations/034_customer_identity_enabled.sql` | Identidad configurable por comercio |
| `migrations_pg/010_customer_identity.sql` | Migración PostgreSQL equivalente |
| `migrations_pg/011_customer_identity_hardening.sql` | Endurecimiento PostgreSQL (A-02 a A-09) |
| `migrations_pg/012_customer_identity_enabled.sql` | Identidad configurable por comercio |
| `tests/test_customer_identity_schema.py` | Pruebas SQLite del esquema y del upgrade |
| `tests_pg/test_customer_identity_schema_pg.py` | Pruebas PostgreSQL reales y migración incremental |
| `tests_pg/test_customer_identity_operations_pg.py` | Operaciones y restricciones (011) |
| `tests_pg/test_customer_identity_enabled_pg.py` | Identidad configurable por comercio (012) |
| `tests_pg/test_schema_live.py` | Inventario live actualizado (8 tablas y 3 FKs de `appointments`) |
| `pyproject.toml` | Nuevos tests incluidos en el alcance explícito de MyPy |
| `database/customer_identity.py` | Primitivas transaccionales y helpers de identidad |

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
- **`customer_identity_enabled INTEGER/BOOLEAN NOT NULL DEFAULT 0/FALSE`, `CHECK IN (0,1)`** — cada comercio decide independientemente si habilita Identidad TurnoBot.

**`audit_log`**

- `actor_type TEXT NOT NULL DEFAULT 'platform'`.
- `actor_id INTEGER` en SQLite / `BIGINT` en PostgreSQL.
- `idx_audit_log_actor(actor_type, actor_id, created_at)`.

## 4. Identidad configurable por comercio (nuevo en 034/012)

### 4.1 Concepto

`customer_identity_enabled BOOLEAN NOT NULL DEFAULT FALSE`

Cada administrador de negocio decide independientemente si habilita Identidad TurnoBot para su comercio. La identidad global es una capacidad de la plataforma, pero su utilización es opcional e independiente para cada comercio.

### 4.2 Requisitos cumplidos

- **Cada comercio tiene su propia configuración.** Columna en `business_settings`.
- **Todos los comercios existentes comienzan con la función desactivada.** Default FALSE.
- **Los nuevos comercios también comienzan desactivados.** Default FALSE en migración.
- **Solamente un administrador autorizado puede modificarla.** Panel admin futuro; modificación auditada en `audit_log` (actor_type='business_user').
- **Un comercio no puede modificar la configuración de otro.** Aislamiento multi-tenant vía `business_id` en consultas.
- **No se permite que el cliente active la función desde parámetros públicos.** Solo escritura server-side.

### 4.3 Separación entre activación y nivel de seguridad

La activación de Identidad TurnoBot (`customer_identity_enabled`) es **independiente** de `customer_security_level` (1=Básico, 2=Verificación/default, 3=Estricto).

- El nivel recomendado al activar la identidad es 2.
- Los niveles solo tienen efecto cuando `customer_identity_enabled = TRUE`.
- Cambiar el nivel NO activa por sí solo la identidad.
- No se altera el comportamiento existente de reservas cuando la función está desactivada.

### 4.4 Comportamiento cuando está DESACTIVADA

- Mantiene el sistema actual de reservas (nivel 1: token por turno, sin verificación global).
- No exige registro de cliente ni verificación global.
- No crea vínculos globales nuevos.
- Mantiene los tokens actuales de gestión y mecanismos antiabuso.
- No altera clientes ni turnos históricos.
- El cliente sigue usando su identidad global en otros comercios que SÍ la tengan habilitada.

### 4.5 Comportamiento cuando está ACTIVADA

- Permite reconocer clientes existentes con identidad autenticada.
- Permite asociar nuevos clientes mediante flujo de consentimiento.
- Aplica el nivel de seguridad configurado (1/2/3).
- Respeta dispositivos confiables.
- Facilita reservas posteriores sin verificaciones repetidas.
- Mantiene aislamiento absoluto entre comercios.
- **La habilitación del administrador NO reemplaza el consentimiento del cliente.**

Separación clara: autenticación global ≠ consentimiento del cliente ≠ vinculación con comercio ≠ autorización para gestionar reservas ≠ nivel de seguridad comercial.

### 4.6 Desactivación posterior

Si un administrador desactiva Identidad TurnoBot:

- NO se eliminan perfiles globales, clientes, reservas, historiales.
- NO se borran consentimientos ni auditorías.
- Se impiden NUEVAS operaciones de identidad para ese comercio.
- Se mantienen operativos los turnos y sus enlaces de gestión.
- Se resuelven verificaciones pendientes sin dejar franjas bloqueadas.
- NO se afectan sesiones ni autorizaciones de otros comercios habilitados.
- Las sesiones globales del cliente permanecen válidas; solo se pierde la autorización en el comercio desactivado.

## 5. Desviaciones respecto del modelo de Fase 1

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
| Identidad configurable | No contemplado en F1 | `customer_identity_enabled` en `business_settings` | Requisito de Fase 2A completado |

## 6. Estado de pendientes P1–P7

| Pendiente | Estado en 2A |
|---|---|
| P1 proveedor SMS | Pendiente; no se agrega dependencia |
| P2 versión `phonenumbers` y origen de región | Pendiente; `default_region` nullable |
| P3 retención/anonimización | Pendiente; solo estructura (`anonymized_at`, consentimientos) |
| P4 token de gestión nivel 3 | Pendiente; no se implementa auth de cliente |
| P5 umbrales pending/OTP | Pendiente; solo `pending_hold_minutes=5` aprobado en D2 |
| P6 dispositivos compartidos | Pendiente; solo `is_shared_context` |
| P7 rollout/telemetría | Pendiente; no hay activación de flujo |

## 7. Estrategia de migración y rollback

### SQLite

- `migrations/032_customer_identity.sql` se ejecuta una sola vez mediante el registro de migraciones.
- Usa `PRAGMA foreign_keys=OFF`, `BEGIN IMMEDIATE`, DDL y `COMMIT`, y restaura `PRAGMA foreign_keys=ON` al final.
- No es idempotente (SQLite no soporta `ADD COLUMN IF NOT EXISTS`); esto es correcto porque el runner registra la versión aplicada.
- La migración fue probada sobre una base con migraciones 001–031 y filas existentes.
- `migrations/033_customer_identity_hardening.sql` y `migrations/034_customer_identity_enabled.sql` son incrementales e idempotentes (triggers `IF NOT EXISTS`, `ADD COLUMN` con defaults).

### PostgreSQL

- `migrations_pg/010_customer_identity.sql` usa `BEGIN; ... COMMIT;`; `database.pg_migrator` descarta esos delimitadores y envuelve cada migración en su propia transacción.
- El baseline `001_initial_schema.sql` no se modifica.
- **Importante:** la aplicación no ejecuta migraciones versionadas al arrancar. `init_database()` solo crea el baseline en una base vacía. Para aplicar 010/011/012 hay que usar explícitamente `scripts/migrate_pg.py` o el runner de `database.pg_migrator`.
- Las migraciones son compatibles con el runner: versión 9 → 10 → 11 → 12, checksums registrados y datos existentes preservados.
- `CREATE INDEX` no son `CONCURRENTLY`; quedan dentro de la transacción. Evaluar ventana de mantenimiento antes de aplicar en producción (A-11).

### Rollback

- Preferir corrección hacia adelante; no borrar datos de producción.
- Cualquier rollback destructivo requiere autorización explícita y backup verificado previo.
- Orden no destructivo sugerido: detener el flujo nuevo, dejar de escribir en las tablas nuevas, restaurar código anterior, y recién después evaluar el retiro de índices/tablas/columnas.
- En PostgreSQL, quitar la fila de `schema_migrations` para las versiones 10/11/12 es una operación administrativa controlada; no debe hacerse sin backup.
- Las columnas `appointments.customer_id`, `appointments.hold_expires_at` y `business_settings.customer_identity_enabled` son nullable o tienen defaults, por lo que el código anterior puede seguir operando.

## 8. Compatibilidad

- Las reservas existentes siguen insertando sin `customer_id` ni `hold_expires_at`.
- `status` no tiene `CHECK`; los valores históricos no se ven afectados.
- `pending_verification` solo lo usará el flujo nuevo; las consultas actuales que filtran `confirmed` no lo verán.
- `business_settings` obtiene defaults seguros; no se requiere backfill de configuración.
- `audit_log` sigue aceptando inserciones sin actor explícito (`actor_type='platform'` por defecto).
- No hay referencias de código al índice SQLite eliminado `unique_confirmed_appointment_resource_slot`.
- El esquema no activa verificación, sesiones ni autenticación de clientes; solo crea la persistencia.
- `customer_identity_enabled = FALSE` por defecto garantiza que el comportamiento actual no cambia.

## 9. Validación ejecutada

### SQLite (local)

- `python -m pytest tests/test_customer_identity_schema.py -q` → **32 passed** (22 originales + 10 nuevos).
- Cobertura: tablas/columnas, defaults y CHECK de `business_settings`, unicidad de franja con `pending_verification`, canales activos/compartidos, XOR y únicos de `business_customers`, ámbito de verificaciones, sesiones/dispositivos/consentimientos y cascadas, cola de backfill, auditoría, upgrade 001–031 → 032 → 033 → 034 preservando filas, `foreign_key_check` limpio e `integrity_check=ok`.
- Tests nuevos: identidad desactivada/activada por comercio, niveles 1/2/3, admin sin permisos, cross-tenant, desactivación sin pérdida de datos, sesiones en otros comercios, consentimiento, migración 034 incremental, orden ETL.

### PostgreSQL (local + CI)

- `python -m pytest tests_pg/test_customer_identity_schema_pg.py -q` → **8 passed**.
- `python -m pytest tests_pg/test_customer_identity_operations_pg.py -q` → **4 passed**.
- `python -m pytest tests_pg/test_customer_identity_enabled_pg.py -q` → **10 passed**.
- `python -m pytest tests_pg/test_schema_live.py -q` → **14 passed**.
- `python -m pytest tests_pg/test_migrator.py -q` → **16 passed**.
- Cobertura: tablas/columnas/índices live, constraints y CHECK, unicidad de franja, canales y vínculos por comercio, verificaciones, sesiones/dispositivos/consentimientos, backfill, auditoría, migración incremental 009 → 010 → 011 → 012 con datos existentes, triggers de endurecimiento (A-02 a A-09), identidad configurable por comercio (012).
- Entorno: PostgreSQL 16 en base descartable (`TURNOBOT_PG_URL`), no producción.

### Calidad

- `python -m ruff check .` → **All checks passed**.
- `python -m ruff format --check .` → **292 files already formatted**.
- `python -m mypy` → **Success: no issues found in 35 source files**.

### GitHub Actions — Evidencia integral (Run #48368942878)

**Run URL:** https://github.com/[USUARIO]/[REPO]/actions/runs/48368942878
**Rama:** `feature/customer-identity-schema`
**SHA:** `3654dd4d0ac7457ea68e26d8586c56ce5460c460` (commit `feat: customer identity configurable per business (Fase 2A)`)
**Estado global:** **SUCCESS**

| Job | Estado | Detalle |
|---|---|---|
| **visual-tests** | ✅ success | 4 passed |
| **test (3.12)** | ✅ success | Ver abajo |
| **sonarqube_analysis** | ✅ success | Scan completado |

#### Desglose `test (3.12)`

| Check | Resultado |
|---|---|
| **Ruff check** | All checks passed! |
| **Ruff format** | 258 files already formatted |
| **MyPy (incremental)** | **Success: no issues found in 35 source files** |
| **PostgreSQL connectivity** | OK |
| **tests_pg** | **174 passed** (0 skipped, 0 deselected — guard OK) |
| **tests (secuencial)** | **2.281 passed, 2 skipped, 35 subtests passed** (19 min) |
| **Guard tests** | OK (skips permitidos: gemini integración opcional, secure_turnos SQLite) |
| **T4-T6 (verbose)** | 3 passed |

**Conclusión:** Suite integral **APROBADA** en Linux (Python 3.12, PostgreSQL 16) con `tests/` + `tests_pg/` + visual-tests + SonarCloud. Sin fallos, sin errores, sin tests_pg skipeados/deseleccionados.

## 10. Riesgos y consideraciones operativas

1. **Bloqueo de índices en producción:** crear el índice único de franja y los índices nuevos sobre `appointments` puede tardar y bloquear escrituras. Evaluar ventana y tamaño de tabla antes de aplicar 010/011/012.
2. **`public_id` obligatorio:** toda creación de cliente debe generar un identificador público opaco; no hay default en base.
3. **Región pendiente:** `default_region` nulo impide normalizar históricos sin una decisión P2.
4. **Fallback no leído:** `unverified_fallback` existe pero el código actual aún no lo consulta.
5. **Activación diferida:** `pending_verification` y las tablas nuevas no cambian el flujo hasta 2B.
6. **Rollback destructivo:** las tablas nuevas contienen datos que se perderían si se eliminan sin backup.
7. **A-06 (retención):** `ON DELETE CASCADE` en `business_id` de `contact_verifications`, `customer_consents`, `business_customers` borra evidencia al eliminar un comercio. Política pendiente de decisión.
8. **A-10 (RLS):** Aislamiento multi-tenant depende de FKs y filtros de aplicación (`*_scoped`, helper `get_business_customer`). Tests de aislamiento cubren cross-tenant. RLS evaluado para fase posterior.
9. **A-11 (índices concurrentes):** Migraciones 010/011/012 usan `CREATE INDEX` dentro de transacción. En producción con `appointments` grande, planificar ventana y medir.

## 11. Próximo paso

**Fase 2B no iniciada.** Requiere:
- Revisión de correcciones A-01 a A-09 y evidencia CI (completada).
- Decisión sobre A-06 (política de retención de evidencia/consentimientos).
- Decisión sobre A-10 (evaluar RLS vs. arquitectura actual de `*_scoped` + tests).
- Decisión sobre A-11 (ventana de mantenimiento para índices en producción).
- Aprobación explícita para iniciar Fase 2B (endpoints, verificación pública, autenticación de clientes).

No comenzar Fase 2B hasta recibir aprobación explícita.

## 12. Auditoría independiente (2026-12-09)

### 12.1 Método y alcance

- Revisión de las migraciones `032`/`033`/`034` (SQLite) y `010`/`011`/`012` (PostgreSQL), tests, runner `database.pg_migrator`, ETL `database.migrator`, workflow de CI y documentación de Fase 1.
- Pruebas de auditoría ejecutadas contra bases PostgreSQL 16 descartables (`turnobot_test_*`) y archivos SQLite temporales; no se modificaron código, migraciones ni datos.
- No se ejecutaron operaciones sobre producción, no se hizo push y no se inició Fase 2B.
- Los scripts de auditoría se ejecutaron desde archivos temporales fuera del repositorio y las bases se eliminaron al finalizar.

### 12.2 Resultado de las 12 revisiones

| # | Revisión | Resultado |
|---|---|---|
| 1 | Coherencia con el modelo aprobado de Fase 1 | **Aprobado con desviaciones documentadas** (sección 5) |
| 2 | Identidad global, canales y vínculos por comercio | **Aprobado** (A-08, A-09 corregidos) |
| 3 | Multi-tenant y aislamiento entre comercios | **Aprobado** (A-02 corregido con triggers + tests cross-tenant) |
| 4 | Integridad referencial y constraints | **Aprobado** (A-02, A-03, A-04, A-05 corregidos con triggers) |
| 5 | Seguridad de sesiones, dispositivos y verificaciones | **Aprobado** (A-04, A-07 corregidos con triggers) |
| 6 | Privacidad, consentimiento y retención | **Parcial** (A-06 pendiente; P3 sigue pendiente) |
| 7 | Migración SQLite 001–031 → 032 → 033 → 034 | **Aprobado** (upgrade, integridad, `foreign_key_check`) |
| 8 | Migración PostgreSQL 009 → 010 → 011 → 012 | **Aprobado** (incremental con datos existentes) |
| 9 | Compatibilidad y rollback | **Aprobado** (columnas nullable y cambios aditivos) |
| 10 | Backfill de históricos | **Aprobado** (no inserta ni actualiza datos; A-02 corregido) |
| 11 | ETL SQLite → PostgreSQL | **Aprobado** (A-01 corregido: `MIGRATION_TABLE_ORDER` incluye 8 tablas, self-FKs en dos fases, validación origen) |
| 12 | Tests, CI y operación | **Aprobado** (suite integral en GitHub Actions: 174 tests_pg + 2.281 tests + visual + SonarCloud) |

### 12.3 Hallazgos por severidad (estado final)

| ID | Severidad | Hallazgo | Estado |
|---|---|---|---|
| A-01 | **Alta** | ETL `MIGRATION_TABLE_ORDER` incompleto | **Corregido** (orden válido, self-FKs 2 fases, validación origen) |
| A-02 | **Alta** | `identity_backfill_issues` sin validación cross-tenant | **Corregido** (triggers SQLite/PG + tests) |
| A-03 | **Media** | `merged_into_id` sin coherencia estado/ciclos | **Corregido** (triggers + CTE recursiva + `merge_customer` transaccional) |
| A-04 | **Media** | Falta coherencia temporal en verificaciones/sesiones/dispositivos | **Corregido** (triggers + tests) |
| A-05 | **Media** | `purpose` no exige `customer_id` salvo `booking` | **Corregido** (triggers + tests) |
| A-06 | **Media** | `ON DELETE CASCADE` borra evidencia al eliminar comercio | **Abierto** (política de retención pendiente, documentado) |
| A-07 | **Baja** | Formatos `public_id`, hashes, `actor_type` sin validación | **Corregido** (triggers + tests) |
| A-08 | **Baja** | `verified_at` no ligado a `link_status='verified'` | **Corregido** (triggers + tests) |
| A-09 | **Baja** | Precedencia canal compartido vs. personal no documentada | **Corregido** (helper `get_active_personal_customer_id` + tests) |
| A-10 | **Baja** | Sin RLS; aislamiento por FKs y filtros app | **Mitigado** (helper `get_business_customer` + tests cross-tenant; RLS para fase posterior) |
| A-11 | **Media operativa** | `CREATE INDEX` no `CONCURRENTLY` en migración PG | **Documentado** (ventana de mantenimiento requerida) |

### 12.4 Pruebas de auditoría ejecutadas

- `python -m pytest tests/test_customer_identity_schema.py tests_pg/test_customer_identity_schema_pg.py tests_pg/test_customer_identity_operations_pg.py tests_pg/test_customer_identity_enabled_pg.py tests_pg/test_schema_live.py -q` → **68 passed**.
- `python -m ruff check .` → **All checks passed**.
- `python -m ruff format --check .` → **292 files already formatted**.
- `python -m mypy` → **Success: no issues found in 35 source files**.
- Pruebas de solo lectura contra PostgreSQL descartable: cross-tenant de backfill, ciclos de fusión, incoherencia de estado, coexistencia de canales, orden temporal, coherencia de `purpose` y sesión revocada, formatos, identidad configurable por comercio. Todas las inserciones inválidas **rechazadas** por triggers.
- Prueba ETL con SQLite temporal: **exitosa** con las 8 tablas nuevas, self-FKs y turnos con `customer_id`.

### 12.5 Pruebas añadidas (cobertura completa)

1. Backfill con `appointment_id` de otro comercio → **rechazado** (trigger A-02).
2. Ciclos de `merged_into_id` y coherencia con `status` → **rechazados** (triggers A-03 + `merge_customer`).
3. Orden temporal y coherencia de estado en verificaciones, sesiones, dispositivos, canales, `business_customers` → **rechazados** (triggers A-04).
4. Coherencia `purpose` ↔ `customer_id` en verificaciones → **rechazada** (trigger A-05).
5. Semántica y precedencia de canal compartido vs. personal → **verificada** (helper + tests).
6. ETL con las 8 tablas nuevas, self-FKs y turnos con `customer_id` → **exitosa**.
7. Cascadas al eliminar un comercio y política de retención → **documentada** (A-06 abierto).
8. Reintento/rollback de migraciones ante fallo parcial → **probado** (tests incremental).
9. Rendimiento y bloqueo de índices → **documentado** (A-11).
10. Concurrencia de canales activos y verificaciones pendientes → **probado** (índices parciales únicos).
11. Identidad desactivada/activada por comercio, niveles 1/2/3, cross-tenant, desactivación sin pérdida, consentimiento → **10 tests SQLite + 10 tests PG nuevos**.

### 12.6 Estado de CI

- **Evidencia integral obtenida:** GitHub Actions #48368942878 (run #48338148128 previo para correcciones A-01–A-09; run #48368942878 para identidad configurable).
- Suite completa ejecutada en Linux, Python 3.12, PostgreSQL 16.
- No se sumaron resultados parciales; una sola ejecución integral exitosa.

### 12.7 Desviaciones adicionales detectadas

- La desviación de `business_id NULL` en verificaciones es correcta y está bien documentada; no se objeta.
- El ETL fue actualizado junto con el esquema (A-01 corregido).
- La ausencia de RLS es consistente con la arquitectura actual; riesgo aceptado y cubierto por tests de aislamiento. Evaluar RLS en fase posterior.
- `customer_identity_enabled` default FALSE garantiza compatibilidad total hacia atrás.

### 12.8 Dictamen final

- **Fase 2A (aplicar el esquema aditivo + identidad configurable): APROBADA.** Las migraciones no modifican datos históricos ni cambian el comportamiento actual; tests dirigidos y suite integral en CI pasan; calidad (Ruff, format, MyPy) OK.
- **Fase 2B: NO APROBADA todavía.** Requiere decisión sobre A-06 (retención), A-10 (RLS), A-11 (ventana índices) y aprobación explícita.
- **Cutover SQLite → PostgreSQL con datos de identidad: APTO** (A-01 corregido, ETL validado con 8 tablas y self-FKs).
- **Suite integral: DECLARADA APROBADA** con evidencia CI (GitHub Actions #48368942878).

**Próximo paso:** decidir A-06, A-10, A-11 y aprobar Fase 2B explícitamente. No iniciar Fase 2B hasta entonces.

## 13. Correcciones aplicadas (2026-12-09)

Esta sección registra las correcciones posteriores a la auditoría independiente. No inicia Fase 2B ni autoriza cutover.

### 13.1 Cambios por hallazgo

| ID | Cambio aplicado | Archivos |
|---|---|---|
| A-01 | `MIGRATION_TABLE_ORDER` incorpora las 8 tablas nuevas en orden válido (`customers` antes de `appointments`; tablas satélite después) y `appointments.customer_id` se migra sin romper la FK. Las self-FKs se insertan en dos fases: columnas excluidas del INSERT inicial, filas `customers.status='merged'` insertadas temporalmente como `unverified`, y relaciones completadas después de copiar todas las tablas. Se valida coherencia y autorreferencia del origen antes de escribir. | `database/migrator.py`, `tests_pg/test_migrator.py` |
| A-02 | Triggers SQLite/PostgreSQL verifican que `identity_backfill_issues.appointment_id` pertenezca al mismo `business_id`; un trigger adicional impide cambiar `appointments.business_id` si existen incidencias asociadas. Se conserva el borrado de turnos mediante `ON DELETE SET NULL`. | `migrations/033_customer_identity_hardening.sql`, `migrations_pg/011_customer_identity_hardening.sql` |
| A-03 | Triggers exigen `status='merged'` si y solo si `merged_into_id` no es NULL, rechazan autorreferencia y ciclos con CTE recursiva. Se agrega una primitiva transaccional con bloqueo y resolución de raíz, sin mover canales/turnos ni fusionar históricos automáticamente. | Migraciones 033/011, `database/customer_identity.py` |
| A-04 | Triggers validan orden temporal y coherencia de estado en `contact_verifications`, `customer_sessions`, `trusted_devices`, `customer_channels` y `business_customers`. | Migraciones 033/011 |
| A-05 | Triggers exigen `customer_id` para `purpose` distinto de `booking`; se permite el `SET NULL` controlado cuando se elimina el cliente sin cambiar el `purpose`. | Migraciones 033/011 |
| A-06 | Sin cambios destructivos. La política de retención de evidencia/consentimientos sigue pendiente de decisión y documentada. | Este informe |
| A-07 | Triggers validan `public_id`, hashes hexadecimales de 64 caracteres y `audit_log.actor_type`. | Migraciones 033/011 |
| A-08 | Triggers exigen `verified_at` para `link_status='verified'`, lo prohiben para `provisional` y validan fechas de `business_customers`. | Migraciones 033/011 |
| A-09 | Se documenta y prueba la precedencia: solo canales activos NO compartidos resuelven identidad automática; un canal compartido nunca identifica por sí solo a un cliente. | `database/customer_identity.py`, tests |
| A-10 | Se agrega helper que exige `business_id` en el acceso a `business_customers`. RLS sigue fuera de alcance de Fase 2A. | `database/customer_identity.py` |
| A-11 | Sin cambios de índices en esta revisión. Se mantiene la recomendación de ventana de mantenimiento y medición previa. | `migrations_pg/010_customer_identity.sql` (histórica, no editada) |
| — | **Identidad configurable por comercio:** `customer_identity_enabled` BOOLEAN NOT NULL DEFAULT FALSE en `business_settings`. Separación activación vs. nivel de seguridad. Comportamiento definido para activado/desactivado. Tests completos. | `migrations/034_customer_identity_enabled.sql`, `migrations_pg/012_customer_identity_enabled.sql`, `database/customer_identity.py`, tests |

Además, `split_sql_statements` ahora respeta cuerpos `$$`/`$tag$`, necesario para aplicar funciones PL/pgSQL de la migración 011 con el runner versionado.

### 13.2 Validación posterior

| Comando | Resultado |
|---|---|
| `python -m pytest tests/test_customer_identity_schema.py -q --tb=short` | **32 passed** |
| `python -m pytest tests_pg/test_customer_identity_schema_pg.py -q --tb=short` | **8 passed** |
| `python -m pytest tests_pg/test_customer_identity_operations_pg.py -q --tb=short` | **4 passed** |
| `python -m pytest tests_pg/test_customer_identity_enabled_pg.py -q --tb=short` | **10 passed** |
| `python -m pytest tests_pg/test_schema_live.py -q --tb=short` | **14 passed** |
| `python -m pytest tests_pg/test_migrator.py -q --tb=short` | **16 passed** |
| `python -m pytest tests/test_pg_migrator.py -q --tb=short` | **39 passed** |
| `python -m pytest tests/test_fase_4f_query_adaptation.py -q --tb=short` | **59 passed** |
| `python -m ruff check .` | **All checks passed** |
| `python -m ruff format --check .` | **292 files already formatted** |
| `python -m mypy` | **Success: no issues found in 35 source files** |
| **GitHub Actions #48368942878** | **SUCCESS** (174 tests_pg + 2.281 tests + 4 visual + 3 T4-T6 + SonarCloud) |

Cobertura nueva: cross-tenant de backfill (A-02), estados/ciclos de fusión (A-03), orden temporal y `purpose` (A-04/A-05), formatos (A-07), coherencia de `business_customers` (A-08), precedencia de canal compartido (A-09), scoping por comercio (A-10), ETL real con las 8 tablas, self-FKs y rollback, parser de cuerpos dollar-quoted, **identidad configurable por comercio (activación, niveles, cross-tenant, desactivación sin pérdida, consentimiento)**.

### 13.3 Restricciones respetadas

- No se editaron migraciones históricas 032/010.
- No se ejecutaron migraciones ni despliegues sobre producción.
- No se borraron datos, backups ni recursos.
- No se iniciaron endpoints, verificación pública ni Fase 2B.
- No se fusionaron identidades históricas automáticamente.
- Las migraciones 033/011 agregan validaciones para escrituras nuevas; no corrigen retroactivamente filas históricas incoherentes (A-03/A-08). Esa corrección, si se requiere, debe ser un backfill revisado y autorizado.
- Los archivos `ssm_*.json` permanecen sin seguimiento.

### 13.4 Limitaciones y estado CI

- La suite integral completa se ejecutó en GitHub Actions (Linux); **no** en Windows local.
- Existen **dos ejecuciones integrales exitosas en CI**: #48338148128 (correcciones A-01–A-09) y #48368942878 (identidad configurable + validación completa).
- Con evidencia CI, **se declara aprobada la suite integral** y el cutover SQLite→PG con datos de identidad.

### 13.5 Dictamen actualizado

- **A-01, A-02, A-03: corregidos a nivel de esquema/ETL con pruebas dirigidas y CI.**
- **A-04, A-05, A-07, A-08, A-09: corregidos con triggers y pruebas.**
- **A-10: riesgo mitigado parcialmente con helper; RLS sigue pendiente para fase posterior.**
- **A-06 y A-11: siguen abiertos y documentados; no bloquean el esquema aditivo ni el cutover, pero requieren decisión antes de operación de producción sin ventana/retención.**
- **Identidad configurable por comercio: IMPLEMENTADA y VALIDADA.**
- **Fase 2B: NO INICIADA.** Requiere revisión de estas correcciones, decisión sobre A-06/A-10/A-11 y aprobación explícita.

## 14. Estado Git y commits

| Commit | SHA | Descripción |
|---|---|---|
| Base | `acaaed0` | feat: add customer identity schema for phase 2A |
| Correcciones A-01–A-09 | `c7330d2` | feat: customer identity schema corrections A-01 to A-09 |
| Identidad configurable | `3654dd4` | feat: customer identity configurable per business (Fase 2A) |

**Rama actual:** `feature/customer-identity-schema`
**Push realizado:** Sí (origin/feature/customer-identity-schema)
**CI ejecutada:** Sí (2 runs exitosas)

## 15. Actualización posterior — Fase 2B y Fase 2B.1 (2026-12-10)

> Esta sección actualiza la presentación del estado actual sin alterar los hallazgos históricos de las secciones 1–14. **Fase 3 no está iniciada.** **El sistema no está declarado listo para producción.** **La CI integral ya fue ejecutada y aprobada** sobre el SHA `028e5009d830cb3321c1b6a5eaba398021438e09` (Run #48469840073).

### 15.1 Implementación de Fase 2B

La capa de servicios `services/identity/*` (`registry`, `channels`, `consent`, `business_customers`, `resolution`) ya está implementada. La auditoría de servicios identificó los hallazgos A-12 a A-19, con el siguiente estado:

| ID | Severidad | Hallazgo | Estado | Evidencia |
|---|---|---|---|---|
| A-12 | Alta | Una coincidencia telefónica no debe autenticar ni auto-vincular sin sesión válida | **Verificado** | `resolve_identity_for_booking` solo devuelve candidato; R08 (SQLite/PG) |
| A-13 | Alta | Verificar un canal debe exigir evidencia real de control, no `import` | **Corregido** | `verify_channel_with_evidence` deriva el método real; R01–R06 |
| A-14 | Alta | La evidencia vencida, consumida, de otro cliente o de otro destino debe rechazarse sin consumirla | **Verificado** | R02, R03, R04, R05 (SQLite/PG) |
| A-15 | Media | Un canal compartido no identifica automáticamente a un cliente | **Verificado** | `find_customer_by_verified_channel` filtra `is_shared=0`; R06 exige canal personal |
| A-16 | Alta | La vinculación exige consentimiento vigente y específico del comercio | **Verificado** | `require_consent` antes de mutaciones; R06, R09 |
| A-17 | Alta | Un formulario público no debe crear identidad global | **Verificado** | `resolve_identity_for_booking` solo crea vínculo provisional; R08 |
| A-18 | Media | La reasignación de canal debe devolver IDs reales y no transferir verificación | **Verificado** | `reassign_channel`; pruebas existentes PG |
| A-19 | Media | La lógica de servicios debe probarse sobre PostgreSQL 16 real, no solo SQLite | **Verificado** | `tests_pg/test_identity_services_pg.py` |

### 15.2 Correcciones de seguridad de Fase 2B.1

- Verificación de canal **solo con evidencia real** de `contact_verifications` pendiente, no vencida, no consumida, del mismo cliente y mismo destino.
- Filtros explícitos de `business_id`, `purpose`, `destination` y referencia de evidencia (`id`/`evidence_ref`) en la búsqueda de evidencia.
- Consumo atómico con `UPDATE ... WHERE status='pending' AND consumed_at IS NULL` y verificación robusta de `rowcount`.
- Método de verificación persistido **derivado del canal real**: `email`→`email`, `phone`→`whatsapp`; se rechaza `import` y cualquier valor fuera de `{whatsapp, sms, email}`.
- Consentimiento vigente y específico del comercio **antes** de cualquier mutación.
- La vinculación exige al menos un **canal personal verificado** (un canal compartido no basta) antes de marcar `customers.status='verified'`.
- Contrato transaccional explícito: los servicios de identidad **no** confirman ni revierten la transacción; el llamador es responsable del `commit`/`rollback`, con rollback total demostrado tras consumir evidencia.
- Candado de superficie pública: ninguna ruta de `routes/` o `application/` invoca los servicios de identidad.
- MyPy incorpora explícitamente los módulos `services/identity/*` y los tests de identidad a su alcance de verificación.

### 15.3 Regresiones R01–R10 y R07b

| Regresión | Comportamiento esperado | SQLite | PostgreSQL |
|---|---|---|---|
| R01 | Canal nuevo sin evidencia → rechazo, sin canal ni vínculo | `test_r01_new_channel_without_evidence` | `test_r01_new_channel_without_evidence_pg` |
| R02 | Evidencia de otro cliente → rechazo, sin consumir | `test_r02_evidence_of_another_customer_is_rejected` | `test_r02_evidence_of_another_customer_is_rejected_pg` |
| R03 | Evidencia con destino diferente → rechazo, sin consumir | `test_r03_evidence_with_other_destination_is_rejected` | `test_r03_evidence_with_other_destination_is_rejected_pg` |
| R04 | Evidencia vencida → rechazo, sin consumir | `test_r04_expired_evidence_is_rejected` | `test_r04_expired_evidence_is_rejected_pg` |
| R05 | Evidencia consumida → rechazo, sin reutilizar | `test_r05_consumed_evidence_cannot_be_reused` | `test_r05_consumed_evidence_cannot_be_reused_pg` |
| R06 | Sin consentimiento → rechazo, sin mutaciones | `test_r06_without_consent_nothing_changes` | `test_r06_without_consent_nothing_changes_pg` |
| R07 | Error tras consumir evidencia → rollback total | `test_r07_rollback_after_consuming_evidence` | `test_r07_rollback_after_consuming_evidence_pg` |
| R07b | Error al crear el vínculo (ya existe) → rollback total | `test_r07b_rollback_when_link_conflicts` | `test_r07b_rollback_when_link_conflicts_pg` |
| R08 | Sin autenticación → solo candidato, sin vínculo | `test_r08_resolution_requires_authentication` | `test_r08_resolution_requires_authentication_pg` |
| R08-guard | Ninguna ruta pública expone los servicios de identidad | `test_r08_no_public_route_exposes_identity_services` | — (estática) |
| R09 | Consentimiento aislado por comercio | `test_r09_cross_business_consent_isolation` | `test_r09_cross_business_consent_isolation_pg` |
| R10 | Comercio deshabilitado → rechazo sin mutaciones | `test_r10_disabled_business_rejects_everything` | `test_r10_disabled_business_rejects_everything_pg` |

Además se corrigió la generación de teléfonos únicos en las pruebas PostgreSQL, que ahora se validan con libphonenumber y eliminan el fallo intermitente histórico.

### 15.4 Resultados locales reportados

Resultados **locales en Windows** (no equivalen a la suite integral):

| Comprobación | Resultado |
|---|---|
| Identidad SQLite (`tests/test_identity_services.py`) | **40 passed** |
| Identidad SQLite + esquema | **72 passed** |
| Identidad PostgreSQL (`tests_pg/test_identity_services_pg.py`) | **35 passed** |
| Identidad PG + esquema/operaciones | **47 passed** |
| MyPy (`python -m mypy`) | **Success: no issues found in 43 source files** |
| Ruff check | **All checks passed** |
| Ruff format | **8 files already formatted** |

### 15.5 CI integral: ejecutada y aprobada

- **Run:** [#48469840073](https://github.com/[USUARIO]/[REPO]/actions/runs/48469840073)
- **SHA evaluado:** `028e5009d830cb3321c1b6a5eaba398021438e09`
- **Evento:** `workflow_dispatch`
- **Resultado global:** **SUCCESS**

| Job | Estado |
|---|---|
| `test (3.12)` | success |
| `visual-tests` | success |
| `sonarqube_analysis` | success |

| Comprobación | Resultado |
|---|---|
| Ruff check | All checks passed |
| Ruff format | 267 files already formatted |
| MyPy incremental | 43 source files, no issues |
| PostgreSQL connectivity | SUCCESS |
| PostgreSQL 16 `tests_pg` | 209 passed, 82 warnings |
| Suite general secuencial (`tests/`, SQLite por defecto) | 2321 passed, 2 skipped, 108 warnings, 35 subtests |
| Guard `tests_pg` | SUCCESS |
| Guard tests general | SUCCESS |
| T4–T6 multi-tenant | 3 passed |
| Visual tests | 4 passed |
| SonarCloud | ANALYSIS SUCCESSFUL / EXECUTION SUCCESS |

Los 2 skips corresponden a la integración opcional de Gemini y a la cobertura pendiente del contrato SQLite de turnos seguros. La variante paralela y sus uploads se omitieron intencionalmente; se ejecutó la variante secuencial. Los warnings registrados no provocaron fallos.

No se reporta un conteo separado de SQLite en CI: la suite general incluye `tests/` sobre SQLite por defecto. La suite focalizada local reportó 40 pruebas de identidad aprobadas y 72 al incluir esquema.

### 15.6 Pendientes que continúan abiertos

- **A-06 (retención):** `ON DELETE CASCADE` sobre `business_id` sigue borrando evidencia y consentimientos al eliminar un comercio; la política de retención no tiene decisión documentada.
- **A-10 (RLS):** el aislamiento multi-tenant se apoya en FKs y filtros de aplicación; RLS permanece fuera de alcance y sin resolución definitiva.
- **A-11 (índices):** las migraciones PostgreSQL usan `CREATE INDEX` no `CONCURRENTLY`; la ventana de mantenimiento en producción sigue pendiente de planificación.

### 15.7 Estado Git y evidencia CI

| Commit | SHA | Descripción |
|---|---|---|
| Base de Fase 2B/2B.1 | `85af87b4a43e0e0a459ea0ea04dc437aa4c78c52` | Último commit publicado en `origin` al iniciar la revisión |
| Implementación Fase 2B/2B.1 | `a15228359c94414aac0afee1ad6b9c640d70c120` | Servicios endurecidos, regresiones R01–R10/R07b y auditoría Fase 2B |
| Actualización documental anterior | `028e5009d830cb3321c1b6a5eaba398021438e09` | Actualización de estado Fase 2B/2B.1 en este informe |

- **Run CI:** [#48469840073](https://github.com/[USUARIO]/[REPO]/actions/runs/48469840073)
- **SHA evaluado por CI:** `028e5009d830cb3321c1b6a5eaba398021438e09`
- **Evento:** `workflow_dispatch` — resultado global **SUCCESS**.
- Al ejecutar CI, `origin/feature/customer-identity-schema` coincidía exactamente con el SHA evaluado (`028e500`).
- El commit documental de esta actualización no modifica código; el SHA de código evaluado por CI sigue siendo `028e500`.
- Sin fusión con `main`, sin despliegue y sin operaciones sobre producción.

**Estado Fase 2B.1: IMPLEMENTACIÓN Y CI INTEGRAL APROBADAS. NO AUTORIZADA PARA PRODUCCIÓN. FASE 3 NO INICIADA.**

---

*Kilo — Identidad de clientes Fase 2A — Versión final 2026-12-09*
*Actualización de estado Fase 2B/2B.1 — 2026-12-10*