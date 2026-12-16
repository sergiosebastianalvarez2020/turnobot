# Identidad de clientes — Fase 1: auditoría y arquitectura (revisada)

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **9 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

- **Fecha:** 2026-12-09
- **Revisión:** 2026-12-09 — decisiones D1–D5 y correcciones arquitectónicas incorporadas.
- **Rama:** `main` @ `9aa667a`
- **Alcance:** auditoría del estado actual y diseño propuesto. **No se modifica código, esquema ni datos.**
- **Estado:** arquitectura revisada para **aprobación final** antes de la Fase 2.

---

## 1. Resumen ejecutivo

TurnoBot **no tiene identidad de cliente**. Un cliente es, en la práctica, el par
`(customer_name, phone)` escrito en cada fila de `appointments`. No existe tabla de
clientes, contraseña, OTP, sesión de cliente, dispositivo confiable ni vínculo entre
reservas sucesivas de la misma persona.

La autorización pública de un turno se apoya en un **token de gestión por turno**
(`management_token_hash`, SHA-256) entregado al reservar. Ese diseño sirve para
"gestionar mi turno", pero **no es identidad**: no agrupa turnos, no habilita
"mis reservas", no distingue un cliente verificado de alguien que tecleó un teléfono, y
el token viaja en la URL.

La dirección aprobada es una **identidad global centralizada**, con estas reglas:

- La identidad tiene un **ID global propio**, independiente del teléfono.
- El teléfono es un **canal de autenticación/verificación**, no una identidad civil.
- Un mismo teléfono puede ser **compartido o reasignado**; el sistema lo contempla.
- La identidad global **no otorga acceso automático** a ningún comercio.
- Se separa **autenticación global** de **autorización por comercio**.
- La reserva con verificación pendiente queda `pending_verification` y **retiene la
  franja 5 minutos**, con liberación automática al vencer (D2, sin ambigüedad).
- Los históricos **no se fusionan** por coincidencia de teléfono (D3).
- La verificación prioriza **WhatsApp con evidencia de control**, luego SMS, luego email
  verificado (D4).
- Sesiones: **30 días** absolutos y de inactividad; dispositivo confiable **90 días**,
  configurables (D5).
- No se crea una segunda auditoría: se **amplía `audit_log`**.

La propuesta es aditiva y compatible: conserva `appointments.customer_name/phone/
management_token_hash`, y agrega identidad por capas.

---

## 2. Arquitectura actual de clientes y reservas

### 2.1 Entrada y resolución de tenant

- `app.py` crea la aplicación; las rutas se registran con `app.add_url_rule()` en
  `routes/register_*.py`, orquestadas por `routes/__init__.py`.
- El negocio se resuelve por slug/dominio en `application/tenant.py`
  (`resolve_business`, `get_current_business_id`), expuesto en `g.current_business`.
- El acceso a datos usa funciones `*_scoped(business_id, ...)` en
  `database/database.py`, con `business_id` en el `WHERE` como frontera de tenant.

### 2.2 Flujo de reserva actual

1. `templates/reservar_wizard.html` consume la API pública.
2. `POST /api/reservar` o `POST /b/<slug>/api/reservar` (`routes/public_api.py`).
3. Anti-abuso (`routes/booking_abuse.py`) + `services.appointments.create_appointment(...)`.
4. `create_appointment` valida, normaliza teléfono, aplica cupo por contacto, serializa
   con advisory lock de negocio+día, inserta y devuelve `appointment_id` + `management_token`.
5. La respuesta expone `management_token` para gestionar el turno.

### 2.3 Gestión pública actual

- `GET/POST /b/<slug>/turno/<token>?id=<appointment_id>` (`public_manage_turno`).
- Validación por `get_appointment_by_token_scoped` (SHA-256 del token vs
  `management_token_hash`). Sin token válido: 404 genérico.
- Acciones: cancelar, reprogramar, canjear puntos.

### 2.4 Consulta "mis turnos" actual

- `GET/POST /api/turnos`.
- Exige **nombre + teléfono + `management_token`** de un turno del mismo negocio.
- **Nombre+teléfono por sí solos no autorizan** (mitigación P2-01).

### 2.5 Anti-abuso y controles vigentes

- Honeypot, tiempo mínimo de formulario (`MIN_FORM_SECONDS=2`), cupo por contacto.
- Cupo: `MAX_ACTIVE_BOOKINGS_PER_CONTACT = 5`, contado en DB (compartido entre workers).
- Rate limiting en memoria por proceso (`extensions.py`, `application/rate_limit.py`):
  útil para ráfagas por instancia; **no** es cuota global ni suficiente para OTP.
- Sesiones admin: hash SHA-256 (`application/session_crypto.py`), CSRF en
  `extensions.py`.
- Producción exige `SECRET_KEY`, `ADMIN_PASSWORD_HASH` y `COOKIE_SECURE=1`.

### 2.6 Diagrama actual

```mermaid
erDiagram
    businesses ||--o{ appointments : "business_id"
    businesses ||--|| business_settings : "business_id"
    businesses ||--o{ services : "business_id"
    businesses ||--o{ weekly_schedules : "business_id"
    businesses ||--o{ resources : "business_id"
    businesses ||--o{ loyalty_accounts : "business_id + phone"
    businesses ||--o{ retention_actions : "business_id + customer_phone"
    businesses ||--o{ conversation_sessions : "business_id + customer_phone"
    businesses ||--o{ business_users : "business_id"
    users ||--o{ business_users : "user_id"
    users ||--o{ sessions : "user_id"
    appointments {
      int id PK
      string customer_name
      string phone
      string customer_email
      string service
      date appointment_date
      time appointment_time
      string status
      int business_id FK
      string management_token_hash
      string idempotency_key
      string external_customer_id
    }
```

---

## 3. Tablas actuales relevantes

### 3.1 Reservas

- `appointments`: `id, customer_name, phone, customer_email, service, appointment_date,
  appointment_time, appointment_end, duration, status, created_at, business_id,
  management_token_hash, idempotency_key, resource_id, external_customer_id`.
- Estados actuales: `confirmed | cancelled | completed | no_show`.
- Unicidad de franja: índices parciales `unique_confirmed_appointment_slot`
  (evolucionados en 001/003/004/015/022) y variante por `resource_id`.
- Índices: `idx_appointments_phone`, `idx_appointments_date_status`,
  `idx_appointments_status`, `idx_appointments_business`,
  `idx_appointments_business_external_customer` (parcial).

### 3.2 Configuración y staff

- `businesses`, `business_settings`, `services`, `weekly_schedules`, `resources`.
- `users`, `roles`, `business_users`, `sessions` (staff). **No se reutilizan para clientes.**
- `platform_users`, `platform_sessions`, `invitations`, `audit_log`.

### 3.3 Subsistemas keyed por contacto (no se migran en Fase 2)

- `loyalty_accounts/points_ledger/redemptions`: `(business_id, phone)`.
- `retention_actions`: `(business_id, customer_phone)`.
- `conversation_sessions`: `(business_id, customer_phone)`.
- `whatsapp_*`: `sender_phone`, `sender_bsuid`, `external_customer_id`.

### 3.4 Infraestructura reutilizable

- `apply_migrations()` (SQLite) y `pg_migrator.py` (PostgreSQL, `schema_migrations`,
  checksum, advisory lock).
- `database/pg_pool.py`: adaptación `?`→`%s`, sesión UTC, `lock_timeout` 5s,
  `statement_timeout` 30s.
- Cripto AES-GCM (`services/whatsapp/crypto.py`) y hash SHA-256 (`session_crypto.py`).
- `audit_log` (migración 012): columnas `id, platform_user_id, actor_email, business_id,
  action, detail, ip_address, created_at`.

---

## 4. Problemas de seguridad y limitaciones actuales

| ID | Hallazgo | Impacto |
|----|----------|---------|
| S1 | No hay identidad de cliente | Sin historial, preferencias ni "mis reservas" reales |
| S2 | Token de gestión en URL | Exposición en historial/logs/referer; `Referrer-Policy` no es `no-referrer` |
| S3 | Token por turno, sin revocación global | Compromiso acotado, pero sin cierre de sesiones |
| S4 | Rate limit en memoria | Insuficiente para cuotas OTP globales |
| S5 | Teléfono no verificado | Reservas con teléfonos de terceros y ocupación de agenda |
| S6 | Sin auditoría de acciones de cliente | Baja trazabilidad ante abuso/disputa |
| S7 | `normalize_phone` sin E.164/país | No sirve como clave canónica |
| S8 | Gestión pública sin sesión/CSRF de cliente | Riesgo acotado por token; endurecer en nivel 3 |
| S9 | BSUID solo por turno | No vincula identidad de canal entre turnos |
| S10 | Sin consentimiento/minimización | Riesgo de sobre-recolección y uso indebido |

No existe OTP, passkey, WebAuthn, dispositivo confiable, sesión de cliente ni tabla de
clientes.

---

## 5. Identidad global: dirección aprobada

### 5.1 Principios

1. **ID global propio** (`customers.id` + `public_id`) independiente de
   teléfono/email/BSUID.
2. **Teléfono = canal** de autenticación/verificación, no identidad civil.
3. **Teléfonos compartidos y reasignados** contemplados (ver §6.5).
4. **Aditivo y retrocompatible**: `appointments.customer_name/phone` se conservan;
   `customer_id` nullable.
5. **Aislamiento multi-tenant estricto**: datos operativos solo vía
   `business_customers` y consultas `*_scoped`.
6. **Autenticación global ≠ autorización por comercio**: autenticarse no da acceso a
   ningún comercio.
7. **Consentimiento y minimización** registrados por finalidad y versión.
8. **Revocación** de canales, dispositivos y sesiones, individual y global.
9. **Reutilización**: `audit_log`, advisory locks, cripto y patrón de sesiones.
10. **Una sola auditoría**: ampliar `audit_log` (no crear un sistema paralelo).

### 5.2 Capas

- `customers`: identidad global técnica.
- `business_customers`: relación y autorización **por comercio** (estado, métricas,
  preferencias, override de nivel).
- `customer_channels`: canales verificables (phone/email/whatsapp_bsuid) con estado,
  evidencia, compartición y revocación.
- `customer_consents`: consentimientos por finalidad/versión.

### 5.3 Tokens de gestión actuales: compatibilidad y límites

- Se mantienen por compatibilidad en nivel 1 y como fallback controlado.
- **No** se convierten en identidad. Límites documentados: alcance por turno, viaja en
  URL, sin revocación global, sin historial, sin sesión.
- Todo endpoint que acepte token seguirá validando `business_id` + `id` + hash con
  comparación de tiempo constante.
- En nivel 3, la sesión de cliente es la autorización principal; el token podrá
  deshabilitarse por comercio (decisión P4).
- Endurecimiento: `Referrer-Policy: no-referrer` en rutas con token y evitar registrar
  la URL completa.

---

## 6. Modelo de datos propuesto

> DDL conceptual. **No se crean migraciones en esta fase.**

### 6.1 Diagrama ER propuesto

```mermaid
erDiagram
    customers ||--o{ customer_channels : "customer_id"
    customers ||--o{ business_customers : "customer_id"
    customers ||--o{ customer_sessions : "customer_id"
    customers ||--o{ trusted_devices : "customer_id"
    customers ||--o{ customer_consents : "customer_id"
    customers ||--o{ contact_verifications : "customer_id?"
    businesses ||--o{ business_customers : "business_id"
    businesses ||--o{ contact_verifications : "business_id"
    businesses ||--o{ appointments : "business_id"
    businesses ||--o{ identity_backfill_issues : "business_id"
    customers ||--o{ appointments : "customer_id (nullable)"

    customers {
      bigint id PK
      string public_id UK "opaco externo"
      string display_name
      string status "unverified|verified|blocked|merged"
      bigint merged_into_id FK "nullable, reconciliación"
      datetime anonymized_at
      datetime created_at
      datetime updated_at
    }
    customer_channels {
      bigint id PK
      bigint customer_id FK
      string channel "phone|email|whatsapp_bsuid"
      string normalized_value
      string status "active|revoked"
      bool is_shared
      string verification_method "whatsapp|sms|email|import"
      datetime verified_at
      datetime revoked_at
      string revocation_reason
      datetime created_at
    }
    business_customers {
      bigint id PK
      bigint business_id FK
      bigint customer_id FK "nullable (provisional)"
      string provisional_phone_e164 "nullable"
      string display_name
      string link_status "provisional|verified|blocked"
      string security_level_override "nullable"
      datetime first_seen_at
      datetime last_seen_at
      datetime verified_at
      int bookings_count
      int no_shows_count
    }
    contact_verifications {
      bigint id PK
      bigint customer_id FK "nullable"
      string channel
      string destination_normalized
      bigint business_id "0 = global"
      string purpose "booking|customer_login|manage"
      string code_hash
      int attempts
      int max_attempts
      string status "pending|consumed|expired|locked"
      datetime expires_at
      datetime consumed_at
      string requested_ip
      string requested_ua
      datetime created_at
    }
    customer_sessions {
      bigint id PK
      bigint customer_id FK
      string token_hash UK
      string csrf_hash
      datetime absolute_expires_at
      datetime idle_expires_at
      datetime created_at
      datetime last_seen_at
      datetime revoked_at
      bigint rotated_from_id FK "nullable"
      string ip
      string user_agent
    }
    trusted_devices {
      bigint id PK
      bigint customer_id FK
      string device_token_hash UK
      string label
      bool is_shared_context
      datetime expires_at
      datetime last_seen_at
      datetime revoked_at
    }
    customer_consents {
      bigint id PK
      bigint customer_id FK
      bigint business_id FK "nullable"
      string purpose
      string policy_version
      datetime granted_at
      datetime revoked_at
      string source
    }
    identity_backfill_issues {
      bigint id PK
      bigint business_id FK
      bigint appointment_id FK "nullable"
      string raw_phone
      string reason "invalid|ambiguous|missing_region"
      string status "pending_review|resolved|ignored"
      string resolution_note
      datetime created_at
      datetime resolved_at
    }
```

### 6.2 `customers` — identidad global

- `id` técnico + `public_id` opaco (UUID/ULID) para exposición externa; **el teléfono no
  identifica la fila**.
- `status`: `unverified | verified | blocked | merged`. `merged_into_id` permite
  reconciliación posterior sin borrar historial.
- `display_name` es una sugerencia global; el nombre operativo por comercio vive en
  `business_customers.display_name`.
- Sin `phone` ni `email` como columnas: los canales viven en `customer_channels`.
- `anonymized_at` para bajas/consentimiento (no se implementa en Fase 2).

### 6.3 `customer_channels` — canales y restricciones únicas

Regla central: **un canal activo no compartido pertenece a un solo cliente**.

- Índice único parcial:
  `UNIQUE (channel, normalized_value) WHERE status = 'active' AND is_shared = false`.
- Canales `is_shared = true` pueden repetirse, pero **no se aceptan como factor único
  de autenticación**; requieren segundo factor o confirmación por comercio.
- Reasignación: al verificar un teléfono ya activo en otro cliente, se **revoca** el
  canal anterior (`revoked_at`, `revocation_reason='reassigned'`) y se crea/activa para
  el nuevo. **No se fusionan** los clientes ni se mueve historial.
- Revocación individual: `status='revoked'`, conservando la fila para auditoría.
- `verification_method` registra la evidencia (`whatsapp`, `sms`, `email`, `import`).

### 6.4 `business_customers` — relación y autorización por comercio

- `customer_id` **nullable** para soportar **vínculos provisionales** (D3).
- `provisional_phone_e164` guarda la clave normalizada mientras no hay identidad
  verificada.
- Índices únicos parciales:
  - `UNIQUE (business_id, customer_id) WHERE customer_id IS NOT NULL`
  - `UNIQUE (business_id, provisional_phone_e164) WHERE customer_id IS NULL`
- `link_status`: `provisional | verified | blocked`.
- `security_level_override` permite excepciones por cliente dentro del comercio.
- `bookings_count` / `no_shows_count` son métricas por comercio; nunca se exponen
  cruzadas entre tenants.

### 6.5 Teléfonos compartidos y reasignados

- **Reasignado:** la verificación demuestra control actual. Se revoca el canal del
  cliente anterior y se activa en el nuevo. El historial del cliente anterior conserva
  su `customer_id`; no se reescribe. La persona anterior puede re-verificar por otro
  canal si corresponde.
- **Compartido:** se marca `is_shared = true`. No sirve como único factor: el login
  requiere un segundo factor (email verificado) o confirmación del comercio. No se
  fusionan clientes por compartir número.
- En ambos casos, `appointments` históricos **no se modifican** salvo reconciliación
  explícita y auditada.

### 6.6 `contact_verifications` — OTP

- `code_hash` = HMAC-SHA256(código, pepper derivado de `SECRET_KEY`); nunca el código en
  claro.
- `status` controla ciclo de vida; `attempts`/`max_attempts` limitan fuerza bruta.
- TTL alineado a la retención de la franja (5 min).
- `business_id` es **NOT NULL DEFAULT 0**, donde `0` significa "global" (login de
  cliente sin comercio); así el índice único parcial de OTP activo es efectivo y no
  depende del tratamiento de `NULL` en índices.
- Un registro activo por `(destination_normalized, purpose, business_id)`; al emitir uno
  nuevo, el anterior pasa a `expired`.
- Se guardan `requested_ip` y `requested_ua` para cuotas y auditoría (no el código).

### 6.7 `customer_sessions` — autenticación global

- **Sin `business_id`**: la sesión autentica al cliente globalmente; la autorización se
  resuelve por comercio en cada request contra `business_customers`.
- `token_hash`/`csrf_hash` (nunca en claro); `absolute_expires_at` (30 días) e
  `idle_expires_at` (30 días), configurables.
- `rotated_from_id` permite rotación de tokens con trazabilidad.
- Revocación individual y global (`revoked_at`), logout y "cerrar todas las sesiones".
- Reautenticación ante cambios de riesgo: nuevo canal, reasignación de teléfono, cambio
  de dispositivo, o política del comercio.

### 6.8 `trusted_devices`

- Token de dispositivo hasheado, `expires_at` 90 días (configurable), revocable.
- Si el contexto es compartido, `is_shared_context = true` y no exime de segundo factor.

### 6.9 `customer_consents`

- Consentimiento por finalidad (`operacion`, `marketing`, etc.), versión de política,
  origen y revocación. Minimización: solo se recolecta lo necesario y no se comparte PII
  entre comercios.

### 6.10 `identity_backfill_issues` — casos no normalizables o ambiguos

- Registra cada valor histórico que **no** puede convertirse a E.164 con seguridad:
  `business_id`, `appointment_id` (nullable), `raw_phone`, `reason`
  (`invalid | ambiguous | missing_region`), `status` (`pending_review | resolved |
  ignored`), `resolution_note`, timestamps.
- **No** se usa para autenticar; es una cola de reconciliación manual.
- No duplica `appointments`: solo referencia el caso para revisión posterior.

### 6.11 Cambios en tablas existentes

| Tabla | Cambio |
|-------|--------|
| `appointments` | `customer_id` nullable (+ índice `(business_id, customer_id, appointment_date)`), `hold_expires_at` nullable, nuevos estados `pending_verification` y `expired` |
| `business_settings` | `default_region CHAR(2) NOT NULL DEFAULT 'AR'`, `customer_security_level INT NOT NULL DEFAULT 2` (`CHECK IN (1,2,3)`), `unverified_fallback` explícito (`block_until_verified` \| `allow_unverified_booking`), cuotas de pending/OTP |
| `audit_log` | columnas aditivas `actor_type TEXT NOT NULL DEFAULT 'platform'`, `actor_id INTEGER`; `detail` puede contener JSON estructurado |

### 6.12 Índices/constraints clave y su propósito

| Constraint | Propósito |
|------------|-----------|
| `customers.public_id` único | Identificador externo opaco |
| `customer_channels` único parcial (activo, no compartido) | Un canal activo ↔ un cliente; permite historial revocado |
| `business_customers` único parcial `(business_id, customer_id)` | Una relación por cliente/comercio |
| `business_customers` único parcial `(business_id, provisional_phone_e164)` | Un provisional por teléfono/comercio, sin fusionar globalmente |
| `customer_sessions.token_hash` único | Sesión válida, sin token en claro |
| `trusted_devices.device_token_hash` único | Dispositivo confiable revocable |
| `contact_verifications` índice activo por destino/purpose/negocio | Un OTP vigente a la vez |
| `appointments` único parcial de franja **incluyendo `pending_verification`** | Retención de 5 min sin doble reserva |
| `appointments` índice `(business_id, external_customer_id)` | Resolución BSUID (existente) |

---

## 7. Compatibilidad con el sistema actual

| Área | Contrato actual | Estrategia |
|------|-----------------|------------|
| `create_appointment` | Firma con `email`, `resource_id`, `idempotency_key`, `enforce_contact_limit`, `external_customer_id` | Agregar `customer_id=None` (keyword-only); resolver identidad internamente; no romper llamadas |
| Respuesta de reserva | Devuelve `appointment_id` y `management_token` | Se conserva; se agrega `customer_id` (si hay), `requires_verification`, `verification_id`, `hold_expires_at` |
| `GET /api/turnos` | Nombre+teléfono+token | Se mantiene; con sesión de cliente puede listarse por `customer_id` **en el comercio actual** |
| `/b/<slug>/turno/<token>` | Token por turno | Se mantiene como fallback; nivel 3 puede exigir sesión |
| `PUBLIC_APPOINTMENT_COLUMNS` | Excluye `management_token_hash` | Añadir `customer_id`; nunca exponer PII de otros turnos |
| Fidelización | `(business_id, phone)` | Sin cambios; se resuelve el teléfono desde el turno/canal |
| Retención | `retention_actions.customer_phone` | Sin cambios en Fase 2 |
| Conversaciones | `conversation_sessions.customer_phone` | Sin cambios; opcional `customer_id` en Fase 4 |
| WhatsApp | `external_customer_id` por turno | Se copia a `customer_channels` al verificar/crear |
| Admin/staff | `sessions`, `business_users` | Sin cambios; clientes nunca usan `sessions` |
| Auditoría | `audit_log` | Se amplía con `actor_type`/`actor_id`; sin tabla paralela |

**SQLite/PostgreSQL:** el código usa `?` y `PgConnectionProxy` traduce a `%s`. Migraciones
separadas en `migrations/` (SQLite) y `migrations_pg/` (PG); `pg_migrator` descarta
`BEGIN/COMMIT` y aplica cada migración en una transacción.

---

## 8. Aislamiento multi-tenant

1. Toda función nueva es `*_scoped(business_id, ...)`.
2. `customers` es global; **ninguna vista pública** lista turnos/datos de otro
   `business_id`.
3. "Mis turnos" se filtra por `(customer_id, business_id)` cuando hay contexto de
   negocio; el `business_id` proviene del slug/tenant, nunca del body.
4. `business_customers` es la única puerta a métricas por comercio.
5. `customer_sessions` autentica globalmente; **cada lectura** exige relación activa en
   el comercio actual.
6. Tokens y códigos se guardan hasheados; comparación con `secrets.compare_digest`.
7. `audit_log` registra `business_id`, `actor_type`, `actor_id`, `action`, `ip`,
   `created_at`; nunca OTP ni tokens en claro.

Pruebas obligatorias:
- Cliente del negocio 1 no accede a turnos del negocio 2.
- Verificación en negocio 1 no crea autorización en negocio 2.
- Un `customer_id` inyectado en payload se ignora (se deriva de token/sesión).
- BSUID/teléfono de un tenant no resuelve datos de otro.

---

## 9. Flujo de identificación y reserva (D2 en detalle)

### 9.1 Resolución de la inconsistencia anterior

El documento previo decía a la vez que el pendiente no ocupaba franja y que se
revalidaba al confirmar. **Se resuelve así:** la reserva `pending_verification`
**retiene la franja durante 5 minutos** mediante una **retención con vencimiento**
(`hold_expires_at`). Al vencer, la fila pasa a `expired` y la franja se libera. La
unicidad de franja incluye `pending_verification` **y** `confirmed`, de modo que una
retención vigente impide otra reserva; una retención vencida no, porque primero se
expira dentro de la misma transacción antes de intentar insertar.

### 9.2 Diagrama

```mermaid
sequenceDiagram
    participant C as Cliente
    participant API as /api/reservar
    participant DB as DB (tx + lock día)
    participant V as Verificación
    C->>API: nombre, teléfono, servicio, fecha/hora
    API->>DB: expirar holds vencidos; contar cupos pending; advisory lock
    API->>DB: INSERT turno pending_verification (hold_expires_at = now + 5min)
    API->>V: emitir OTP (WhatsApp > SMS > email, según canal disponible)
    API-->>C: 202 pending_verification + verification_id + hold_expires_at
    C->>V: envía código
    V->>DB: BEGIN; lock día; expirar holds vencidos
    V->>DB: validar OTP (hash, intentos, TTL) y que el hold siga vigente
    alt hold vigente y franja disponible
        V->>DB: UPDATE confirmed; customer/channel/business_customer/device; audit
        V-->>C: 200 confirmado
    else hold vencido o franja tomada
        V->>DB: UPDATE expired
        V-->>C: 409 ofrecer alternativas
    end
```

### 9.3 Transacción de creación del pendiente

1. `BEGIN IMMEDIATE` (SQLite) o transacción (PG).
2. Advisory lock del día: `(business_id, appointment_day_ordinal(fecha))`.
3. Expirar holds vencidos del día (`status='pending_verification' AND hold_expires_at <= now`).
4. Verificar cupos: contacto/identidad y pendientes por IP/negocio (configurables).
5. `INSERT` con `pending_verification` y `hold_expires_at`.
6. `COMMIT`.

El índice único de franja es la **barrera final** ante carreras; si colisiona, se
devuelve "franja ocupada" sin exponer datos.

### 9.4 Confirmación

1. Transacción + advisory lock del día.
2. Expirar holds vencidos.
3. Cargar el turno `pending_verification` y validar `hold_expires_at > now`.
4. Consumir el OTP (hash, intentos, TTL) de forma atómica.
5. Revalidar servicio/recurso activos y que la franja siga asignada a ese turno.
6. `UPDATE status='confirmed', hold_expires_at=NULL`.
7. Crear/vincular identidad **solo dentro de ese comercio** (ver §9.6).
8. Registrar en `audit_log`.
9. `COMMIT`.

### 9.5 Vencimiento y liberación

- Expiración oportunista en cada creación/confirmación bajo lock.
- Tarea periódica de respaldo (reutilizar timer/worker existente si cubre tareas
  periódicas; si no, agregar uno).
- `expired` no participa del índice único de franja.
- Una reserva pendiente **nunca** bloquea indefinidamente: 5 min duros, sin extensión por
  reenvíos.

### 9.6 Vinculación de identidad al verificar (D3)

1. Normalizar el destino a E.164 con `phonenumbers` (región del comercio si es local).
2. Buscar canal activo verificado para ese número.
   - **No existe:** crear `customers` (`unverified`→`verified` al consumir OTP), crear
     `customer_channels` con evidencia, vincular los `business_customers` provisionales
     **de ese comercio** y, de forma idempotente y auditada, completar
     `appointments.customer_id` de ese comercio con el mismo teléfono normalizado.
   - **Existe en otro cliente:** tratarlo como **reasignación** (no fusión): revocar el
     canal anterior con motivo, activarlo en el nuevo cliente, vincular solo los
     provisionales de **este** comercio, auditar. El historial del cliente anterior no se
     toca.
3. No se vinculan provisionales de otros comercios.

### 9.7 Canales de verificación (D4)

Prioridad y evidencia exigida:

1. **WhatsApp — control demostrado.** Solo cuenta si el cliente **envía** el código
   generado desde ese número al WhatsApp del comercio (webhook con `sender_phone`
   coincidente y ventana de tiempo), o completa un Flow iniciado por él. La mera
   existencia de una cuenta WhatsApp Business del comercio **no** prueba que el cliente
   controle el número ingresado en la web.
2. **SMS** al número declarado (requiere proveedor; ver P1).
3. **Email verificado** (enlace/código al correo; usar infraestructura de notificaciones).

Si no hay canal disponible: **no se degrada en silencio**. El comercio debe tener una
alternativa explícita configurada:

- `block_until_verified` (rechaza la reserva con mensaje y canal de contacto), o
- `allow_unverified_booking` (comportamiento nivel 1, claramente rotulado, sin crear
  identidad verificada).

### 9.8 Sesión de cliente (D5)

- Cookie `HttpOnly`, `Secure` en producción, `SameSite=Lax`; hash en DB.
- Expiración absoluta 30 días e inactividad 30 días (configurables).
- Rotación de token en login/reauth y ante cambios de riesgo.
- Revocación individual (dispositivo/sesión) y global ("cerrar todas").
- Reautenticación ante: nuevo canal, reasignación de teléfono, dispositivo nuevo no
  confiable, o exigencia del comercio.

---

## 10. Niveles de seguridad por comercio

| Nivel | Reserva | Gestión | Identidad | Uso |
|-------|---------|---------|-----------|-----|
| **1 — Enlace** | Sin verificación; token por turno | Token en URL | No se crea identidad | Negocios pequeños |
| **2 — Verificación (default)** | `pending_verification` + retención 5 min + OTP | Token y/o sesión | Cliente verificado al consumir OTP | Recomendado |
| **3 — Sesión de cliente** | Sesión o verificación en el acto | Exige sesión; token como fallback configurable | Identidad fuerte + dispositivos | Reincidencia/abuso |

- `business_settings.customer_security_level` default **2**.
- `unverified_fallback` define qué pasa sin canal (nunca degradación implícita).
- `business_customers.security_level_override` para excepciones por cliente.
- Cambiar de nivel no altera turnos pasados.
- El nivel **no** concede acceso cross-tenant.

---

## 11. Archivos y servicios a modificar/crear

### 11.1 Nuevos

| Archivo | Responsabilidad |
|---------|-----------------|
| `application/identity.py` | Normalización E.164 (`phonenumbers`), resolución/creación de cliente, vínculo de canal |
| `services/identity/verification.py` | Emisión/validación OTP, cuotas, anti-enumeración |
| `services/identity/delivery.py` | Canales WhatsApp (webhook + outbox), SMS (proveedor), email (notificaciones) |
| `services/identity/sessions.py` | Sesiones globales, CSRF, rotación, revocación, dispositivos |
| `services/identity/slot_holds.py` | Expiración/limpieza de holds y revalidación |
| `routes/customer_identity.py` | Endpoints verificación/login/logout/mis turnos |
| `routes/register_customer_identity.py` | Registro vía `app.add_url_rule()` |
| `templates/verificar_telefono.html` | UI de código |
| `templates/mis_turnos.html` | Historial y gestión con sesión |
| `tools/backfill_identity.py` | Backfill idempotente y reporte de casos no normalizables |

### 11.2 Modificados

| Archivo | Cambio |
|---------|--------|
| `requirements.txt` | `phonenumbers` (versión fijada); proveedor SMS si se aprueba |
| `services/appointments.py` | `customer_id` opcional; `pending_verification`/`expired`; holds; confirmación atómica |
| `database/database.py` | `*_scoped` de clientes, canales, sesiones, dispositivos, consentimientos; holds |
| `routes/public_api.py` | Sesión de cliente en "mis turnos"; `requires_verification` |
| `routes/public.py` | Wizard: verificación y TTL |
| `routes/booking_abuse.py` | Cuotas persistentes de pending/OTP |
| `application/requests.py` | Validación de payloads de verificación |
| `application/config.py` | Pepper OTP, TTL, cuotas, sesión/dispositivo, región, canal |
| `application/security.py` | `Referrer-Policy: no-referrer` en token; CSP de nuevas vistas |
| `templates/reservar_wizard.html` | Estados de verificación |
| `docs/ARCHITECTURE.md`, `docs/SECURITY.md` | Identidad, amenazas, retención |

### 11.3 No se toca en Fase 2

Fidelización, retención, conversaciones, staff/plataforma, esquema de reservas más allá
de lo indicado.

---

## 12. Migraciones y backfill histórico

### 12.1 Estrategia (no ejecutada en Fase 1)

1. **SQLite:** `migrations/032_customer_identity.sql`, formato actual
   (`BEGIN IMMEDIATE; ... COMMIT;`), idempotente, sin borrar datos.
2. **PostgreSQL:** `migrations_pg/010_customer_identity.sql`, sintaxis PG
   (`BIGINT ... IDENTITY`, `TIMESTAMPTZ`, `BOOLEAN`); `pg_migrator` descarta
   `BEGIN/COMMIT` y aplica en una transacción.
3. **Índices de franja:** nueva migración que **reemplaza** los índices parciales
   `unique_confirmed_appointment_slot` y su variante por recurso para incluir
   `status IN ('confirmed','pending_verification')`.
   **Antes de reemplazarlos, leer sus definiciones reales** (001/003/004/015/022) y
   confirmar si coexisten restricciones global y por recurso; la migración debe dejar
   **una** semántica clara para no duplicar ni endurecer de más la unicidad.
4. **Rollback:** no destructivo; columnas/tablas nuevas quedan y el código las ignora.
   `customer_id` nullable permite revertir sin pérdida.
5. **Producción:** base aislada de restauración → staging → producción con autorización.

### 12.2 Backfill sin fusión (D3)

1. Leer `appointments` y normalizar con `phonenumbers` usando la región del comercio
   para números locales. **No se reescribe `appointments.phone`.**
2. Crear `business_customers` **provisionales** por `(business_id, teléfono E.164)`
   cuando el número sea válido; `customer_id = NULL`,
   `link_status='provisional'`, sin marcar verificación.
3. Casos inválidos/ambiguos se registran en `identity_backfill_issues`
   (`business_id`, `appointment_id`, `raw_phone`, `reason`, `status='pending_review'`):
   no se descartan ni se inventan conversiones.
4. **No se crean `customers` globales** ni se fusiona entre comercios en el backfill.
5. **No se completa `appointments.customer_id`** en el backfill.
6. Al verificar un contacto, se vinculan los provisionales **de ese comercio** y se
   completa `customer_id` de ese comercio de forma idempotente y auditada (§9.6).
7. Reconciliación posterior (fusionar/dividir) es una operación explícita, auditada y
   con posibilidad de revertir vía `merged_into_id`; nunca automática.

### 12.3 Orden de despliegue

1. Esquema + índices (sin backfill).
2. Código que escribe identidad en reservas nuevas (feature flag apagado).
3. Backfill idempotente y reporte.
4. Activación gradual del nivel 2 por comercio.
5. Limpieza periódica de `contact_verifications` y holds vencidos.

### 12.4 Checksums

`pg_migrator` guarda checksum por archivo: **no editar migraciones aplicadas**; todo
cambio va en archivos nuevos.

---

## 13. Estrategia de pruebas

### 13.1 Unitarias
- E.164 con `phonenumbers`: región del comercio, local/internacional, inválidos,
  ambigüedad; casos no normalizables reportados.
- OTP: hash, TTL, intentos, reenvío, cuotas, comparación constante.
- Anti-enumeración: misma respuesta exista o no el teléfono.
- Sesiones: expiración absoluta/inactividad, rotación, revocación, CSRF.
- Dispositivos: 90 días, revocación, segundo factor en contexto compartido.

### 13.2 Integración (SQLite)
- Nivel 1: sin OTP, token vigente.
- Nivel 2: pending retiene 5 min; confirmación dentro del hold; vencimiento libera;
  creación posterior reutiliza la franja.
- Carrera: dos pendientes simultáneos → uno gana, el otro recibe "franja ocupada".
- Carrera: pendiente vence y otro confirma antes de la verificación → 409 y alternativas.
- Confirmación con OTP inválido/expirado/bloqueado.
- Backfill: provisionales por comercio, **sin** `customer_id`, sin fusión; issues
  registrados.
- Verificación: vincula solo el comercio actual; no toca otros.
- Reasignación: revoca canal anterior, no fusiona, historial anterior intacto.
- Compartido: `is_shared` no autentica solo; exige segundo factor.
- Aislamiento: negocio 1 vs 2; `customer_id` inyectado se ignora.
- Idempotencia: misma `idempotency_key` no duplica turno ni OTP.

### 13.3 PostgreSQL (`tests_pg/`)
- Suites equivalentes sobre backend real.
- Migración 010 desde cero y sobre esquema existente.
- Índices parciales de franja con `pending_verification` bajo concurrencia.
- Advisory locks y expiración de holds.

### 13.4 Seguridad/abuso
- Fuerza bruta OTP bloqueada.
- Cuotas por teléfono/IP/negocio (reloj/fakes).
- Tokens/OTP ausentes en logs y en columnas públicas.
- `Referrer-Policy` en rutas con token.

### 13.5 E2E/visual
- Wizard completo en niveles 1/2/3 (Playwright).
- Regresión visual de wizard, `gestionar_turno.html`, `mis_turnos.html`.

### 13.6 Criterios de aceptación
- Cero regresiones en `tests/` + `tests_pg/`.
- Ruff check/format y MyPy OK en archivos modificados.
- Validación integral en GitHub Actions (Linux, PostgreSQL, Python 3.12), sin sumar
  ejecuciones parciales.

---

## 14. Riesgos y plan por fases

### 14.1 Riesgos

| ID | Riesgo | Mitigación |
|----|--------|------------|
| R1 | Normalización E.164 incorrecta | `phonenumbers` + región del comercio + pruebas + issues para casos dudosos |
| R2 | Colisión de identidad | No fusión automática; verificación; reasignación explícita; auditoría |
| R3 | Doble reserva durante hold | Retención 5 min + índice único que incluye pending + lock por día |
| R4 | Holds que bloquean la agenda | Vencimiento duro + expiración oportunista + tarea periódica |
| R5 | Fricción/costo OTP | WhatsApp/SMS/email priorizados; dispositivos confiables; nivel 1 |
| R6 | Abuso de OTP (bombing) | Cuotas persistentes por teléfono/IP/negocio + cooldown |
| R7 | Teléfonos compartidos | `is_shared` sin factor único; segundo factor; sin fusión |
| R8 | Teléfonos reasignados | Revocación/transferencia con auditoría; historial intacto |
| R9 | Fuga de PII entre tenants | `business_customers`, `*_scoped`, pruebas de aislamiento |
| R10 | Tokens en URL/logs | `no-referrer`, no loguear URL, sesión en nivel 3 |
| R11 | Rate limit en memoria | Contadores OTP persistentes en DB |
| R12 | Cambios en producción | Staging + restore aislado + autorización explícita |

### 14.2 Fases

- **F1 (esta):** auditoría y arquitectura. Entregable: este documento. Sin cambios.
- **F2:** esquema/índices + backfill provisional + feature flag; nivel 1 intacto.
- **F3:** OTP + canales + nivel 2 en staging + holds + cuotas persistentes.
- **F4:** sesiones globales + nivel 3 + "mis turnos" + dispositivos + consentimientos.
- **F5:** endurecimiento, reconciliación, métricas, documentación y rollout gradual.

---

## 15. Matriz final de decisiones

### 15.1 Aprobadas

| ID | Decisión | Estado |
|----|----------|--------|
| A1 | Identidad global centralizada con ID propio (`customers.id` + `public_id`) | Aprobada |
| A2 | Teléfono como canal, no identidad civil | Aprobada |
| A3 | `phonenumbers` para E.164; región del comercio; no tocar históricos sin validar | Aprobada (D1) |
| A4 | `pending_verification` con retención de franja 5 min, liberación automática | Aprobada (D2) |
| A5 | Unicidad de franja incluye pending; transacciones + lock + revalidación | Aprobada (D2) |
| A6 | Sin fusión automática de históricos; vínculos provisionales; `customer_id` post-verificación | Aprobada (D3) |
| A7 | Verificación: WhatsApp con control > SMS > email; sin degradación implícita | Aprobada (D4) |
| A8 | Sesión 30 d / inactividad 30 d / dispositivo 90 d; revocación y rotación | Aprobada (D5) |
| A9 | Autenticación global separada de autorización por comercio | Aprobada |
| A10 | Multi-tenant estricto y revocación de canales/dispositivos | Aprobada |
| A11 | Consentimiento y minimización | Aprobada |
| A12 | Reutilizar/ampliar `audit_log`; sin segunda auditoría | Aprobada |
| A13 | Tokens de gestión se mantienen compatibles y acotados; no son identidad | Aprobada |
| A14 | Teléfonos compartidos/reasignados contemplados sin fusión | Aprobada |

### 15.2 Pendientes (requieren decisión antes de implementarse)

| ID | Decisión pendiente | Opciones / recomendación |
|----|--------------------|--------------------------|
| P1 | Proveedor SMS y credenciales | Twilio u otro; sin proveedor, SMS no está disponible y rige el fallback explícito |
| P2 | Versión exacta de `phonenumbers` y origen de la región | Fijar versión; `business_settings.default_region` poblado desde el país del comercio |
| P3 | Retención/anonimización de datos de identidad | Plazos por finalidad; mínimo necesario; borrado/anonimización auditada |
| P4 | Token de gestión en nivel 3 | Mantener como fallback vs. deshabilitar por comercio |
| P5 | Umbrales de cuotas (pending/OTP por contacto/IP/negocio) | Valores iniciales medidos en staging |
| P6 | Política de dispositivos en contextos compartidos | Exigir segundo factor siempre en `is_shared_context` |
| P7 | Rollout y telemetría | Porcentaje por comercio, métricas de abuso y conversión |

---

## Apéndice A — Evidencia revisada

`app.py`, `application/{security,tenant,session_crypto,requests,rate_limit,config}.py`,
`routes/{public,public_api,auth,booking_abuse,register_public_api}.py`,
`services/appointments.py`, `services/whatsapp/*`, `database/{database,pg_migrator,pg_pool}.py`,
`migrations/001..031`, `migrations_pg/001..009`,
`tests/conftest.py`, `tests/test_security_operations.py`, `requirements.txt`.

## Apéndice B — Verificaciones

- `git rev-parse --short HEAD` → `9aa667a`; rama `main`; solo `ssm_*.json` sin seguimiento.
- Sin ejecución de pruebas ni migraciones (fase de auditoría).

## Apéndice C — Lo que este documento no hace

No crea/modifica tablas, no toca producción/backups/servicios, no agrega dependencias,
no implementa endpoints ni UI, no ejecuta backfill.
