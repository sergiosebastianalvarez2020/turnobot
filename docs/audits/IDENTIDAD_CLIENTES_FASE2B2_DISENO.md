# Identidad de Clientes — Fase 2B.2: Diseño de Retención, RLS e Índices

**Fecha:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**HEAD auditado:** `ab1603c3e8fb9bf4a4d988060d17810ba7211b51`
**Alcance:** auditoría de solo lectura y diseño técnico para A-06 (retención), A-10 (RLS
multi-tenant) y A-11 (índices PostgreSQL), más arquitectura preliminar de Fase 3.
**Naturaleza del trabajo:** análisis y propuesta. No se modifica código, esquema, migraciones
ni configuración. No se ejecutan migraciones. No se conecta a producción. No se inicia Fase 3.

**Etiquetas usadas en todo el documento:**

| Etiqueta | Significado |
|---|---|
| **Hecho verificado** | Comprobado en el código o las migraciones del repositorio. |
| **Inferencia** | Deducción razonada a partir de los hechos, no ejecutada ni medida. |
| **Recomendación** | Propuesta técnica sujeta a aprobación. |
| **Decisión pendiente** | Requiere aprobación de producto, operaciones o legal; no se decide aquí. |

---

## 1. Resumen ejecutivo

Los tres riesgos abiertos siguen sin resolución y **no deben considerarse mitigados** por este
documento:

| ID | Estado real | Qué falta |
|---|---|---|
| A-06 | **Abierto** | Política de retención/anonimización de evidencia y consentimientos, y decisión sobre las cascadas por `business_id`. |
| A-10 | **Abierto** | Decisión entre mantener aislamiento en aplicación o introducir RLS; no existe RLS hoy. |
| A-11 | **Abierto** | Plan de creación de índices sin bloquear producción; el runner actual no puede ejecutar `CONCURRENTLY`. |

Hallazgos técnicos nuevos de esta revisión:

1. **`whatsapp_bsuid` no es un canal admitido por el esquema.** `channels.py` lo acepta en
   `valid_channels` (`services/identity/channels.py:136`) pero el `CHECK` de `customer_channels`
   solo permite `('phone','email')` (`migrations_pg/010_customer_identity.sql:40`,
   `migrations/032_customer_identity.sql:59`). Cualquier intento de insertar ese canal falla en
   ambas bases. **Corregido en Fase 2B.2A (B2B-01).**
2. **`get_shared_channels_for_value` usa `is_shared = 1`**, que en PostgreSQL es inválido porque
   `is_shared` es `BOOLEAN` y no figura en `_BOOLEAN_COLUMNS` (`database/pg_pool.py:84`). En SQLite
   funciona; en PostgreSQL falla con `operator does not exist: boolean = integer`
   (`services/identity/channels.py:482`). **Corregido en Fase 2B.2A (B2B-02).**
3. **No existe flujo de aplicación que borre comercios.** Solo pruebas ejecutan
   `DELETE FROM businesses` (`tests/test_rate_limiting.py:243`,
   `tests/test_fase_4g_transaction_isolation.py:56`). El riesgo de cascada de A-06 es latente, no
   un flujo operativo actual.

Ninguno de estos hallazgos autoriza producción ni Fase 3. Las correcciones de B2B-01 y B2B-02 no
modifican el diseño de identidad ni resuelven A-06, A-10 ni A-11, que siguen abiertos.

---

## 2. Estado actual comprobado

### 2.1 Modelo de datos

| Hecho verificado | Evidencia |
|---|---|
| `customers` es global (sin `business_id`), con `anonymized_at` y `merged_into_id ON DELETE SET NULL`. | `migrations_pg/010_customer_identity.sql:22-33` |
| `customer_channels` cuelga de `customers` con `ON DELETE CASCADE`; `channel` solo admite `phone`/`email`; `is_shared BOOLEAN`. | `migrations_pg/010_customer_identity.sql:37-64` |
| `business_customers.business_id` es `NOT NULL` con `ON DELETE CASCADE`; `customer_id` también `ON DELETE CASCADE`. | `migrations_pg/010_customer_identity.sql:66-102` |
| `contact_verifications.business_id` es nullable y `ON DELETE CASCADE`; `customer_id` es `ON DELETE SET NULL`. | `migrations_pg/010_customer_identity.sql:104-141` |
| `customer_consents.business_id` es nullable y `ON DELETE CASCADE`; `customer_id` es `NOT NULL ON DELETE CASCADE`. | `migrations_pg/010_customer_identity.sql:181-197` |
| `customer_sessions` y `trusted_devices` **no** tienen `business_id` (autenticación global). | `migrations_pg/010_customer_identity.sql:143-179` |
| `identity_backfill_issues.business_id` es `NOT NULL ON DELETE CASCADE`. | `migrations_pg/010_customer_identity.sql:199-224` |
| `appointments.customer_id` es `ON DELETE SET NULL`; hay índice parcial por `business_id, customer_id, appointment_date`. | `migrations_pg/010_customer_identity.sql:226-237` |
| Existen triggers A-02…A-08 que validan coherencia de tenant, fusión, tiempos, formatos y estado. | `migrations_pg/011_customer_identity_hardening.sql` |
| `customer_identity_enabled` nace `FALSE` por comercio. | `migrations_pg/012_customer_identity_enabled.sql:16-21` |

### 2.2 Aislamiento y acceso

| Hecho verificado | Evidencia |
|---|---|
| **No existe RLS**: no hay `ENABLE ROW LEVEL SECURITY`, `CREATE POLICY` ni `current_setting` de tenant en el repositorio. | Búsqueda global sin coincidencias (solo `set_config` de timezone/timeouts). |
| El aislamiento depende de filtros explícitos de `business_id` en la capa de servicios y de helpers. | `database/customer_identity.py:131`, `services/identity/*.py` |
| La configuración de sesión del pool fija `TimeZone`, `lock_timeout` y `statement_timeout`, no un contexto de tenant. | `database/pg_pool.py:89-106` |
| La conexión de aplicación usa proxies (`PgConnectionProxy`) que adaptan SQL SQLite→PostgreSQL. | `database/pg_pool.py:607-711` |
| Los servicios de identidad no hacen `commit`/`rollback`; el llamador es dueño de la transacción. | `docs/audits/IDENTIDAD_CLIENTES_FASE2B.md:118-127` |
| No hay endpoint, worker ni ruta que invoque la lógica de identidad de Fase 2B. | `docs/audits/IDENTIDAD_CLIENTES_FASE2B.md:98-114` |

### 2.3 Migraciones e índices

| Hecho verificado | Evidencia |
|---|---|
| El runner aplica **una migración por transacción** y descarta `BEGIN/COMMIT/ROLLBACK` del archivo. | `database/pg_migrator.py:412-433` |
| Las migraciones PG 010/011/012 incluyen `BEGIN; … COMMIT;` y usan `CREATE INDEX` (no `CONCURRENTLY`). | `migrations_pg/010…012` |
| `DROP INDEX` + `CREATE UNIQUE INDEX` sobre `appointments` se ejecuta dentro de la transacción de 010. | `migrations_pg/010_customer_identity.sql:239-248` |
| El bootstrap PostgreSQL también ejecuta sentencias individuales dentro de una sola transacción. | `database/database.py:349-424` |
| `CREATE INDEX CONCURRENTLY` no puede ejecutarse dentro de un bloque de transacción. | Restricción documentada de PostgreSQL. |
| El `statement_timeout` de sesión es 30 s, suficiente para DDL pequeño pero no garantiza DDL largo. | `database/pg_pool.py:77` |

---

## 3. A-06 — Retención, anonimización y cascadas

### 3.1 Hechos verificados

- Al borrar un comercio (`businesses`), PostgreSQL elimina por cascada:
  `business_customers`, `contact_verifications` (las de ese comercio), `customer_consents` (las de
  ese comercio) e `identity_backfill_issues`.
- `contact_verifications` con `business_id NULL` (verificación global) **no** se borra por la
  cascada del comercio.
- Al borrar un cliente global, se eliminan por cascada sus canales, sesiones, dispositivos,
  consentimientos y vínculos con comercios; la evidencia de verificación sobrevive con
  `customer_id NULL`.
- `customers.anonymized_at` existe pero ningún flujo la usa todavía.
- No hay job de retención, pruning ni anonimización implementado.

### 3.2 Riesgos

| Riesgo | Impacto | Etiqueta |
|---|---|---|
| Evidencia de verificación y consentimientos se pierden si se borra un comercio. | Pérdida de trazabilidad y de prueba de consentimiento. | **Inferencia** |
| Borrar un `customer` elimina consentimientos (`ON DELETE CASCADE`) que podrían necesitarse como prueba. | Riesgo de cumplimiento. | **Inferencia** |
| No hay plazo definido de conservación ni de anonimización. | Crecimiento indefinido y posible incumplimiento. | **Decisión pendiente** |
| `anonymized_at` sin flujo puede dar falsa sensación de cobertura. | Riesgo de gobernanza. | **Hecho verificado** |

### 3.3 Opciones

| Opción | Descripción | Ventajas | Costos/riesgos |
|---|---|---|---|
| **A0 — No cambiar nada** | Mantener cascadas y agregar solo documentación. | Cero riesgo de regresión. | A-06 sigue abierto; sin plazo legal. |
| **A1 — Borrado lógico de comercio** | `businesses.deleted_at`; bloquear acceso y conservar datos; purga diferida. | Evita pérdida accidental; reversible. | Cambia consultas y reportes; requiere barrido de lecturas. |
| **A2 — Cambiar cascadas a `SET NULL` en evidencia/consentimiento** | Conservar evidencia/consentimiento con `business_id NULL`. | Preserva prueba. | Rompe la semántica “global vs comercio”; requiere migración destructiva de FK y revisión de índices. |
| **A3 — Archivo legal / legal hold** | Tabla de archivo o exportación firmada antes de purgar. | Máxima trazabilidad. | Complejidad operativa y de acceso. |
| **A4 — Anonimización programada** | Job que anonimiza `customers` y purga evidencia vencida según política. | Reduce datos personales retenidos. | Requiere política aprobada y ventana de ejecución. |

### 3.4 Recomendación

1. **No cambiar cascadas ahora.** Cualquier cambio de FK es destructivo y no debe hacerse sin
   política aprobada. **Recomendación.**
2. Implementar primero **A1 (borrado lógico)** como salvaguarda operativa, junto con un candado que
   impida `DELETE FROM businesses` desde la aplicación. **Recomendación.**
3. Definir la política de retención con legal antes de implementar **A4**. El documento no fija
   plazos porque no corresponden a criterio técnico. **Decisión pendiente.**
4. Documentar explícitamente qué se conserva y qué se anonimiza por tabla, incluyendo
   `contact_verifications`, `customer_consents`, `customer_channels` y `business_customers`.
   **Recomendación.**

### 3.5 Decisiones pendientes (A-06)

- Plazo de conservación por tipo de dato (evidencia, consentimiento, sesión, dispositivo).
- Si el borrado de comercio debe ser lógico, físico o híbrido.
- Si la evidencia/consentimiento debe sobrevivir al borrado del cliente o del comercio.
- Base legal y texto de política de privacidad aplicable.

---

## 4. A-10 — RLS multi-tenant

### 4.1 Hechos verificados y restricciones de diseño

- No hay RLS ni contexto de tenant en la sesión del pool. **Hecho verificado.**
- Las tablas globales (`customers`, `customer_channels`, `customer_sessions`, `trusted_devices`)
  **no tienen `business_id`**, por lo que no pueden filtrarse directamente por tenant.
- `business_customers` y `identity_backfill_issues` tienen `business_id NOT NULL`.
- `contact_verifications` y `customer_consents` tienen `business_id` nullable: conviven filas
  globales (`NULL`) y filas por comercio.
- La aplicación usa un pool con conexiones reutilizadas; un contexto de tenant fijado a nivel de
  sesión podría **filtrarse** a la siguiente petición si no se limpia. **Inferencia.**
- El contrato transaccional permite fijar el tenant al inicio de la transacción y liberarlo en
  `COMMIT/ROLLBACK`. **Inferencia.**

### 4.2 Opciones

| Opción | Descripción | Ventajas | Riesgos |
|---|---|---|---|
| **R0 — Solo aplicación + pruebas** | Mantener filtros `business_id` y tests cross-tenant. | Sin cambios de infraestructura. | Un `WHERE` olvidado expone datos. |
| **R1 — RLS en tablas de identidad con `business_id`** | `business_customers`, `identity_backfill_issues` y filas por comercio de `contact_verifications`/`customer_consents`. | Defensa en profundidad acotada. | Requiere contexto por transacción y roles. |
| **R2 — RLS en todas las tablas tenant** | Incluye `appointments`, `services`, etc. | Cobertura amplia. | Alto riesgo de romper consultas existentes. |
| **R3 — Roles de BD separados por tenant** | Un rol por comercio. | Aislamiento fuerte. | Inviable con pool compartido y muchos tenants. |

### 4.3 Diseño propuesto para R1 (PoC, no implementado)

**Recomendación:** probar R1 **solo** en tablas de identidad, en una base descartable, sin tocar
producción.

1. Variable de sesión de tenant: `app.business_id`.
2. Helper transaccional `tenant_context(conn, business_id)` que ejecute
   `SELECT set_config('app.business_id', %s, true)` (ámbito de transacción, no de sesión).
3. Políticas:
   - `business_customers` / `identity_backfill_issues`:
     `USING (business_id = NULLIF(current_setting('app.business_id', true), '')::bigint)`.
   - `contact_verifications` / `customer_consents`: permitir filas del tenant **y** filas globales
     (`business_id IS NULL`) solo mediante política separada y explícita.
   - Sin contexto (`current_setting` vacío/NULL): **denegar** por defecto.
4. Rol de aplicación sujeto a RLS; rol de migración/operación con `BYPASSRLS` (nunca usado por la
   app).
5. Todas las conexiones deben entrar a RLS con contexto; si una ruta no lo fija, no debe poder leer
   datos de tenant.
6. Índices por `business_id` en las tablas filtradas (ver A-11).

**Inferencia:** `set_config(..., true)` es transaccional y evita contaminación entre peticiones del
pool; `set_config(..., false)` sería de sesión y **no** debe usarse para tenant.

### 4.4 Matriz conceptual de pruebas RLS (PoC)

| Caso | Preparación | Resultado esperado |
|---|---|---|
| A vs B, lectura | Contexto A; filas de A y B | Solo filas de A. |
| Sin contexto | Sin `app.business_id` | Cero filas / error de política. |
| Contexto vacío | `''` | Cero filas / error. |
| Reutilización de pool | Request A → `COMMIT` → Request B | B no ve datos de A. |
| `ROLLBACK` | Fijar A, revertir, nueva transacción sin contexto | Cero filas. |
| Escritura cruzada | Contexto A, insertar `business_id=B` | Rechazo. |
| Fila global | Contexto A, leer `business_id NULL` en consentimiento/verificación | Permitido solo si la política lo declara. |
| Administración | Rol con `BYPASSRLS` | Acceso total y auditado. |
| Migración | Rol de migración | Puede operar sin contexto de tenant. |
| Identidad global | Lectura de `customers`/`customer_channels` | Política propia; no se resuelve por tenant. |

### 4.5 Decisiones pendientes (A-10)

- ¿Se adopta RLS o se mantiene R0 con pruebas y revisión de código?
- ¿Qué tablas entran en la primera fase y cuáles quedan fuera?
- ¿Cómo se gestiona el acceso administrativo y de soporte?
- ¿Se acepta el costo de mantener contexto de tenant en cada transacción?

---

## 5. A-11 — Índices PostgreSQL

### 5.1 Hechos verificados

- Las migraciones 010/011/012 crean índices con `CREATE INDEX` dentro de transacción.
- El runner descarta `BEGIN/COMMIT` y ejecuta todo en una transacción propia por migración
  (`database/pg_migrator.py:412-433`).
- `CREATE INDEX CONCURRENTLY` **no puede** ejecutarse dentro de una transacción; por lo tanto, el
  runner actual no puede aplicarlo tal cual. **Hecho verificado por restricción de PostgreSQL.**
- El índice más riesgoso es el reemplazo de `unique_confirmed_appointment_slot` sobre
  `appointments`, una tabla con datos históricos. **Inferencia.**
- Los índices sobre tablas nuevas (`customers`, `customer_channels`, etc.) son baratos porque las
  tablas nacen vacías. **Inferencia.**
- No se dispone de métricas de volumen de producción y no deben obtenerse conectándose a
  producción. **Hecho verificado (restricción de la tarea).**

### 5.2 Inventario relevante de índices (010/012)

| Índice | Tabla | Tipo |
|---|---|---|
| `idx_customers_status` | `customers` | normal |
| `uq_customer_channels_active` | `customer_channels` | único parcial |
| `idx_customer_channels_customer` | `customer_channels` | normal |
| `uq_business_customers_customer` | `business_customers` | único parcial |
| `uq_business_customers_provisional` | `business_customers` | único parcial |
| `idx_business_customers_business_status` | `business_customers` | normal |
| `uq_contact_verifications_active` | `contact_verifications` | único parcial |
| `idx_contact_verifications_customer` | `contact_verifications` | normal |
| `idx_contact_verifications_expiry` | `contact_verifications` | normal |
| `idx_customer_sessions_customer` | `customer_sessions` | normal |
| `idx_customer_sessions_expiry` | `customer_sessions` | parcial |
| `idx_trusted_devices_customer` | `trusted_devices` | normal |
| `idx_customer_consents_customer` | `customer_consents` | normal |
| `idx_customer_consents_business` | `customer_consents` | normal |
| `uq_identity_backfill_issue` | `identity_backfill_issues` | único |
| `idx_identity_backfill_issues_status` | `identity_backfill_issues` | normal |
| `idx_appointments_business_customer_date` | `appointments` | parcial |
| `idx_appointments_pending_hold` | `appointments` | parcial |
| `unique_confirmed_appointment_slot` | `appointments` | único parcial (recreado) |
| `idx_business_settings_identity_enabled` | `business_settings` | parcial |

### 5.3 Opciones

| Opción | Descripción | Ventajas | Riesgos |
|---|---|---|---|
| **I0 — Ventana de mantenimiento** | Aplicar 010/011/012 con bloqueo planificado. | Simple, sin cambios de runner. | Bloqueo de escrituras; requiere ventana y medición. |
| **I1 — Runner con sentencias fuera de transacción** | Extender el runner para ejecutar `CREATE INDEX CONCURRENTLY` en autocommit. | Sin bloqueo prolongado. | Cambio de infraestructura de migraciones; el índice puede quedar inválido si falla. |
| **I2 — Runbook manual de índices concurrentes** | Migración de tablas sin índices + script/runbook aparte para `CONCURRENTLY`. | Control operativo explícito. | Proceso manual; riesgo de deriva entre entornos. |
| **I3 — Herramienta externa** | `pg_repack` u otra. | Online. | Dependencia externa no disponible hoy. |

### 5.4 Procedimiento de medición en staging (sin producción)

**Recomendación:** medir sobre una **copia restaurada** o base de staging con volumen
representativo, nunca sobre producción:

1. Registrar `pg_total_relation_size` y conteo de filas de `appointments` y tablas de identidad.
2. Ejecutar el DDL en staging con `\timing` y registrar duración y locks
   (`pg_stat_activity`, `pg_locks`).
3. Repetir con `CONCURRENTLY` fuera de transacción y comparar.
4. Verificar `pg_index.indisvalid` tras `CONCURRENTLY`.
5. Documentar el volumen medido como criterio para elegir I0/I1/I2.

### 5.5 Recomendación

- Para **tablas nuevas vacías**, `CREATE INDEX` normal es suficiente. **Recomendación.**
- Para **`appointments`** y cualquier tabla existente grande, usar **I2** primero (runbook
  explícito con `CONCURRENTLY`) y evaluar **I1** como mejora del runner. **Recomendación.**
- No aplicar 010/011/012 en producción sin la medición previa de 5.4. **Decisión pendiente.**

---

## 6. Alternativas comparadas (resumen)

| Riesgo | Opción mínima | Opción recomendada | Opción de mayor costo |
|---|---|---|---|
| A-06 | A0 documentar | A1 borrado lógico + candado | A2/A3/A4 con archivo y anonimización |
| A-10 | R0 filtros + tests | R1 PoC en identidad | R2 RLS global |
| A-11 | I0 ventana | I2 runbook concurrente | I1 runner extendido |

---

## 7. Recomendación por riesgo (orden de prioridad)

1. **A-11:** medir en staging y preparar el runbook de índices. Es el riesgo operativo más
   inmediato si se aplica el esquema en producción. **Recomendación.**
2. **A-06:** decisión de política y salvaguarda de borrado lógico. **Decisión pendiente + recomendación.**
3. **A-10:** PoC de RLS acotada a identidad; no adoptar RLS global sin evidencia. **Recomendación.**
4. ~~Corregir los hallazgos 1 y 2 de la sección 1 en una fase posterior autorizada (no en 2B.2).~~
   **Hecho en Fase 2B.2A:** B2B-01 y B2B-02 corregidos y probados (sección 13). No afecta a A-06,
   A-10 ni A-11, que siguen abiertos.

---

## 8. Riesgos y limitaciones

1. **Sin métricas de producción:** no se puede decidir el método de índice solo con el repositorio.
2. **Cambios de FK son destructivos:** A-06 no debe resolverse con una migración apresurada.
3. **RLS puede degradar rendimiento** si no se indexa `business_id` y si se fija contexto por
   sentencia en lugar de por transacción.
4. **Contaminación de pool:** usar `set_config(..., false)` para tenant sería un defecto grave;
   solo `true` (transaccional).
5. **`whatsapp_bsuid` aceptado por código pero rechazado por el `CHECK`** del esquema.
   **Resuelto en Fase 2B.2A (B2B-01):** el código ahora rechaza `whatsapp_bsuid` (sección 13.1).
6. **Hallazgo histórico:** antes de Fase 2B.2A, `get_shared_channels_for_value` utilizaba
   `is_shared = 1`, incompatible con PostgreSQL, y no estaba cubierto por una prueba específica.
   **Resuelto en Fase 2B.2A (B2B-02):** consulta adaptada por backend y pruebas SQLite/PostgreSQL
   incorporadas (sección 13.2).
7. **Unicidad de evidencia:** `uq_contact_verifications_active` no incluye `customer_id`; dos
   clientes no pueden tener evidencia pendiente simultánea para el mismo canal/destino/comercio.
8. **Vinculación solo con teléfono verificado:** un cliente que solo verifica email no completa
   vínculo verificado.
9. **Validez de índices concurrentes:** un `CONCURRENTLY` fallido puede dejar un índice inválido que
   debe eliminarse y recrearse.

---

## 9. Decisiones que requieren aprobación

| Tema | Responsable sugerido | Estado |
|---|---|---|
| Plazos de retención y base legal | Producto + legal | **Pendiente** |
| Borrado lógico vs. físico de comercios | Producto + operaciones | **Pendiente** |
| Adopción de RLS (R0 vs. R1) | Arquitectura + operaciones | **Pendiente** |
| Método de índice por tabla (I0/I1/I2) | Operaciones + DBA | **Pendiente** |
| Autorización para aplicar 010/011/012 en producción | Producto + operaciones | **Pendiente** |
| Inicio de Fase 3 | Producto | **Pendiente** |

---

## 10. Secuencia propuesta

1. Aprobar o rechazar A-06, A-10 y A-11 (sección 9).
2. Medir índices en staging y ejecutar el runbook de A-11.
3. Definir y aprobar la política de retención (A-06).
4. PoC de RLS acotada (A-10) con la matriz de 4.4.
5. ~~Corregir los dos hallazgos de código de la sección 1 en una tarea autorizada.~~
   **Completado en Fase 2B.2A:** B2B-01 y B2B-02 corregidos y probados (sección 13).
6. Solo entonces evaluar Fase 3.

**Ningún paso de esta secuencia está autorizado por este documento.** Los pasos 1–4 y 6 siguen
pendientes; el paso 5 ya se completó en Fase 2B.2A.

---

## 11. Arquitectura preliminar de Fase 3 (no iniciada)

**Hecho verificado:** Fase 3 no está implementada; no hay `verification.py`, emisión de OTP, rutas
de sesión de cliente ni endpoints públicos de identidad.

**Propuesta preliminar (Recomendación, no vinculante):**

| Componente | Responsabilidad | Reutiliza |
|---|---|---|
| `services/identity/verification.py` | Emisión/validación de OTP, cuotas, anti-enumeración. | `contact_verifications`. |
| `services/identity/session.py` | Crear/rotar/revocar sesiones y dispositivos. | `customer_sessions`, `trusted_devices`. |
| `services/identity/holds.py` | Retención de franja y expiración. | `appointments.hold_expires_at`, `pending_hold_minutes`. |
| Rutas de cliente | Login, mis turnos, gestión. | Sesión + CSRF; nunca confiar en `customer_id` del payload. |
| Rutas de reserva | Resolver identidad con evidencia. | `resolve_identity_for_booking`. |

Reglas de diseño:

- Un `customer_id` enviado por el cliente se ignora; se deriva de sesión/evidencia.
- Toda lectura de datos por comercio exige vínculo verificado.
- OTP nunca en claro; hashes y comparación constante.
- Cuotas persistentes por teléfono/IP/comercio.
- Feature flag por comercio (`customer_identity_enabled`, default `FALSE`).
- Sin endpoints públicos hasta que existan autenticación y autorización.
- RLS, si se adopta, se aplica antes de exponer rutas.

---

## 12. Pruebas necesarias antes de avanzar

| Área | Prueba |
|---|---|
| A-06 | Borrado lógico no elimina datos; candado impide `DELETE FROM businesses`; anonimización respeta política. |
| A-06 | Cascadas documentadas y probadas para cliente y comercio. |
| A-10 | Matriz RLS de 4.4 (A/B, sin contexto, pool, rollback, escritura cruzada, global, admin). |
| A-11 | Medición de locks y duración en staging; `indisvalid` tras `CONCURRENTLY`; verificación de índices. |
| Código | `whatsapp_bsuid` rechazado como canal global; `is_shared` adaptado en PostgreSQL. **Ejecutado en Fase 2B.2A** (2 pruebas SQLite + 2 PostgreSQL, sección 13.3). |
| Integridad | Evidencia única, vinculación por teléfono, consentimiento por comercio. |
| Regresión | Suite SQLite y PostgreSQL integral en CI, sin sumar resultados parciales. |

---

## 13. Correcciones de compatibilidad SQLite/PostgreSQL (Fase 2B.2A)

Alcance: solo `services/identity/channels.py` y pruebas. No se modifican migraciones,
`database/pg_pool.py` ni `database/pg_migrator.py`. No se inicia Fase 3.

### 13.1 B2B-01 — `whatsapp_bsuid` no es un canal global

- **Hallazgo.** `add_channel()` aceptaba `whatsapp_bsuid` en `valid_channels`, pero el `CHECK` de
  `customer_channels` solo admite `('phone','email')` en ambas bases
  (`migrations_pg/010_customer_identity.sql:40`, `migrations/032_customer_identity.sql:59`).
- **Causa.** La lista de canales del código no estaba alineada con el esquema; el intento de
  inserción habría fallado siempre por la restricción de integridad.
- **Decisión de diseño.** Un BSUID es específico de la cuenta de WhatsApp Business y no
  identifica por sí solo a un cliente global. No debe convertirse en un canal global de identidad.
- **Corrección.** `add_channel()` ahora acepta exactamente `phone` y `email`; cualquier otro canal
  (`whatsapp_bsuid` incluido) lanza `ChannelError`. Se actualizaron el docstring del módulo, el de
  `add_channel()` y el mensaje de validación. **No se amplió el `CHECK` de las migraciones.**
- **Ubicación futura.** Si la integración de WhatsApp necesita el BSUID, su lugar es el modelo
  específico de esa integración (no implementado todavía), nunca `customer_channels`.
- **Dependencia funcional.** La búsqueda global de `whatsapp_bsuid` no encontró código de
  producción que dependa de almacenarlo en `customer_channels`; solo pruebas del `CHECK` y
  documentación.
- **Pruebas.** `tests/test_identity_services.py::TestChannels::test_add_channel_rejects_whatsapp_bsuid`
  y `tests_pg/test_identity_services_pg.py::TestChannelsPG::test_add_channel_rejects_whatsapp_bsuid_pg`
  verifican que se rechaza con `ChannelError` y que no se crea ninguna fila.

### 13.2 B2B-02 — `get_shared_channels_for_value` en PostgreSQL

- **Hallazgo.** La consulta filtraba con `is_shared = 1`. En PostgreSQL `is_shared` es `BOOLEAN`,
  por lo que el literal entero es inválido (`operator does not exist: boolean = integer`).
- **Causa.** Se asumió la representación `0/1` de SQLite para una columna que en PostgreSQL es
  booleana y no pasa por las adaptaciones de `_BOOLEAN_COLUMNS`.
- **Corrección.** Se elige un literal explícito por backend (`1` en SQLite, `TRUE` en PostgreSQL)
  usando el helper `_is_sqlite(conn)` ya existente en el módulo. Es la misma estrategia que usa
  `database/customer_identity.py` para `is_shared = FALSE`. **No se ampliaron las transformaciones
  globales de SQL** ni se tocó `database/pg_pool.py`.
- **Pruebas.** `tests/test_identity_services.py::TestChannels::test_get_shared_channels_for_value`
  y `tests_pg/test_identity_services_pg.py::TestChannelsPG::test_get_shared_channels_for_value_pg`
  cubren: canal compartido activo presente; canal personal ausente; canal revocado ausente; dos
  clientes que comparten el valor aparecen; consulta sin resultados devuelve lista vacía.

### 13.3 Validación ejecutada

| Validación | Resultado |
|---|---|
| `tests/test_identity_services.py` + `tests/test_customer_identity_schema.py` (SQLite) | 74 passed |
| `tests_pg/test_identity_services_pg.py` (PostgreSQL 16.15) | 37 passed |
| Identidad SQLite+PG combinada (`test_identity_services`, `test_customer_identity_schema`, `test_identity_services_pg`, `test_customer_identity_schema_pg`, `test_customer_identity_operations_pg`) | 123 passed |
| Regresiones R01–R10 y R07b (SQLite+PG) | 23 passed |
| `tests/test_public_identity_wiring.py` | 7 passed |
| Ruff check | OK |
| Ruff format | OK |
| MyPy | Success (43 source files) |

Desglose de las 123 pruebas combinadas (obtenido de la recolección/ejecución de cada suite):

| Suite | Pruebas |
|---|---|
| `tests/test_identity_services.py` (SQLite) | 42 |
| `tests/test_customer_identity_schema.py` (SQLite) | 32 |
| `tests_pg/test_identity_services_pg.py` (PostgreSQL) | 37 |
| `tests_pg/test_customer_identity_schema_pg.py` (PostgreSQL) | 8 |
| `tests_pg/test_customer_identity_operations_pg.py` (PostgreSQL) | 4 |
| **Total** | **123** |

Las 4 pruebas nuevas (2 SQLite, 2 PostgreSQL) se ejecutaron por separado: `4 passed`. Las pruebas
PostgreSQL se ejecutaron contra el contenedor `turnobot-pg-isolated` (PostgreSQL 16.15).

**A-06, A-10 y A-11 siguen abiertos.**

---

**Estado Fase 2B.2: AUDITORÍA Y DISEÑO ENTREGADOS. A-06, A-10 Y A-11 SIGUEN ABIERTOS. NO AUTORIZADA PARA PRODUCCIÓN. FASE 3 NO INICIADA.**
