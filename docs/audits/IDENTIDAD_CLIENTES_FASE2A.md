# Identidad de clientes — Fase 2A (esquema)

**Estado:** esquema SQLite/PostgreSQL implementado y validado localmente. Pendiente de revisión y aprobación antes de iniciar Fase 2B.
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
