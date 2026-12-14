-- ============================================================
-- FASE 2A - IDENTIDAD DE CLIENTES (SQLite)
-- ============================================================
--
-- Objetivo: introducir el modelo de identidad global de clientes sin
-- modificar el comportamiento de reservas existente.
--
-- 1) customers: identidad global propia (id + public_id). El telefono NO es
--    la identidad: es un canal.
-- 2) customer_channels: canales (telefono/email) con unicidad global solo
--    para canales activos y no compartidos.
-- 3) business_customers: relacion por comercio. Puede quedar PROVISIONAL
--    (customer_id NULL + provisional_phone_e164) hasta verificar control.
-- 4) contact_verifications: verificaciones de control por canal. business_id
--    NULL = verificacion global (no ligada a un comercio).
-- 5) customer_sessions / trusted_devices: autenticacion global del cliente,
--    SIN business_id (authn != authz por comercio).
-- 6) customer_consents: consentimiento y minimizacion.
-- 7) identity_backfill_issues: cola de incidencias del backfill historico.
-- 8) appointments.customer_id + hold_expires_at: vinculo global y retencion
--    temporal de franja para pending_verification (D2).
-- 9) business_settings: configuracion de seguridad por comercio.
-- 10) audit_log: actor_type/actor_id aditivos (sin segundo sistema de auditoria).
-- 11) Reemplazo del indice unico de franja para incluir pending_verification.
--
-- Notas:
-- - appointments.status NO tiene CHECK en el esquema actual; los nuevos
--   valores (pending_verification/expired) se documentan y se usan en 2B.
-- - default_region queda NULL-able: el origen de la region (P2) sigue
--   pendiente; un valor NULL obliga a reportar la incidencia en el backfill.
-- - No se agregan cuotas de pending/OTP (P5 pendiente): no se inventan
--   umbrales definitivos.
-- - No se crea ninguna tabla para SMS ni passkeys.

PRAGMA foreign_keys = OFF;
BEGIN IMMEDIATE;

-- ============================================================
-- IDENTIDAD GLOBAL
-- ============================================================
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT NOT NULL UNIQUE CHECK (public_id <> ''),
    display_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (status IN ('unverified', 'verified', 'blocked', 'merged')),
    merged_into_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    anonymized_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (merged_into_id IS NULL OR merged_into_id <> id)
);

CREATE INDEX IF NOT EXISTS idx_customers_status ON customers (status);

CREATE TABLE IF NOT EXISTS customer_channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    channel TEXT NOT NULL CHECK (channel IN ('phone', 'email')),
    normalized_value TEXT NOT NULL CHECK (normalized_value <> ''),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'revoked')),
    is_shared INTEGER NOT NULL DEFAULT 0 CHECK (is_shared IN (0, 1)),
    verification_method TEXT
        CHECK (verification_method IS NULL
               OR verification_method IN ('whatsapp', 'sms', 'email', 'import')),
    verified_at TEXT,
    revoked_at TEXT,
    revocation_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((status = 'active' AND revoked_at IS NULL)
           OR (status = 'revoked' AND revoked_at IS NOT NULL)),
    CHECK ((verified_at IS NULL AND verification_method IS NULL)
           OR (verified_at IS NOT NULL AND verification_method IS NOT NULL))
);

-- Un telefono/email activo y NO compartido identifica a un unico cliente
-- global. Un canal marcado is_shared=1 no participa del unico.
CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_channels_active
ON customer_channels (channel, normalized_value)
WHERE status = 'active' AND is_shared = 0;

CREATE INDEX IF NOT EXISTS idx_customer_channels_customer
ON customer_channels (customer_id, channel);

-- ============================================================
-- RELACION CLIENTE <-> COMERCIO (MULTI-TENANT ESTRICTO)
-- ============================================================
CREATE TABLE IF NOT EXISTS business_customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    customer_id INTEGER REFERENCES customers(id) ON DELETE CASCADE,
    provisional_phone_e164 TEXT,
    display_name TEXT NOT NULL DEFAULT '',
    link_status TEXT NOT NULL DEFAULT 'provisional'
        CHECK (link_status IN ('provisional', 'verified', 'blocked')),
    security_level_override INTEGER
        CHECK (security_level_override IS NULL
               OR security_level_override IN (1, 2, 3)),
    first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    verified_at TEXT,
    bookings_count INTEGER NOT NULL DEFAULT 0 CHECK (bookings_count >= 0),
    no_shows_count INTEGER NOT NULL DEFAULT 0 CHECK (no_shows_count >= 0),
    CHECK (
        (customer_id IS NOT NULL
         AND provisional_phone_e164 IS NULL
         AND link_status IN ('verified', 'blocked'))
        OR
        (customer_id IS NULL
         AND provisional_phone_e164 IS NOT NULL
         AND link_status = 'provisional')
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_business_customers_customer
ON business_customers (business_id, customer_id)
WHERE customer_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_business_customers_provisional
ON business_customers (business_id, provisional_phone_e164)
WHERE customer_id IS NULL;

CREATE INDEX IF NOT EXISTS idx_business_customers_business_status
ON business_customers (business_id, link_status);

-- ============================================================
-- VERIFICACION DE CONTROL DE CANAL
-- ============================================================
CREATE TABLE IF NOT EXISTS contact_verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    channel TEXT NOT NULL CHECK (channel IN ('phone', 'email')),
    destination_normalized TEXT NOT NULL CHECK (destination_normalized <> ''),
    -- NULL = verificacion global. COALESCE en el indice unico parcial evita
    -- el sentinel 0 (que romperia la FK con businesses).
    business_id INTEGER REFERENCES businesses(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL
        CHECK (purpose IN ('booking', 'customer_login', 'manage', 'channel_link')),
    code_hash TEXT NOT NULL CHECK (length(code_hash) = 64),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 5 CHECK (max_attempts > 0),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'consumed', 'expired', 'locked', 'revoked')),
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    requested_ip TEXT NOT NULL DEFAULT '',
    requested_ua TEXT NOT NULL DEFAULT '',
    -- Evidencia de control (p.ej. message id/BSUID de WhatsApp); nunca secreto.
    evidence_ref TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (attempts <= max_attempts)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_contact_verifications_active
ON contact_verifications (
    channel,
    destination_normalized,
    purpose,
    COALESCE(business_id, 0)
)
WHERE status = 'pending';

CREATE INDEX IF NOT EXISTS idx_contact_verifications_customer
ON contact_verifications (customer_id, status);

CREATE INDEX IF NOT EXISTS idx_contact_verifications_expiry
ON contact_verifications (status, expires_at);

-- ============================================================
-- AUTENTICACION GLOBAL DEL CLIENTE (SIN business_id)
-- ============================================================
CREATE TABLE IF NOT EXISTS customer_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    csrf_hash TEXT NOT NULL CHECK (length(csrf_hash) = 64),
    absolute_expires_at TEXT NOT NULL,
    idle_expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    revoked_at TEXT,
    rotated_from_id INTEGER REFERENCES customer_sessions(id) ON DELETE SET NULL,
    ip TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    CHECK (idle_expires_at <= absolute_expires_at)
);

CREATE INDEX IF NOT EXISTS idx_customer_sessions_customer
ON customer_sessions (customer_id, revoked_at);

CREATE INDEX IF NOT EXISTS idx_customer_sessions_expiry
ON customer_sessions (idle_expires_at)
WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS trusted_devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    device_token_hash TEXT NOT NULL UNIQUE CHECK (length(device_token_hash) = 64),
    label TEXT NOT NULL DEFAULT '',
    is_shared_context INTEGER NOT NULL DEFAULT 0 CHECK (is_shared_context IN (0, 1)),
    expires_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    revoked_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_trusted_devices_customer
ON trusted_devices (customer_id, revoked_at);

-- ============================================================
-- CONSENTIMIENTO / MINIMIZACION
-- ============================================================
CREATE TABLE IF NOT EXISTS customer_consents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    -- NULL = consentimiento global; con business_id = consentimiento acotado.
    business_id INTEGER REFERENCES businesses(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose <> ''),
    policy_version TEXT NOT NULL CHECK (policy_version <> ''),
    granted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    revoked_at TEXT,
    source TEXT NOT NULL DEFAULT '',
    CHECK (revoked_at IS NULL OR revoked_at >= granted_at)
);

CREATE INDEX IF NOT EXISTS idx_customer_consents_customer
ON customer_consents (customer_id, purpose);

CREATE INDEX IF NOT EXISTS idx_customer_consents_business
ON customer_consents (business_id, purpose);

-- ============================================================
-- COLA DE INCIDENCIAS DE BACKFILL
-- ============================================================
CREATE TABLE IF NOT EXISTS identity_backfill_issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    appointment_id INTEGER REFERENCES appointments(id) ON DELETE SET NULL,
    raw_phone TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL
        CHECK (reason IN ('invalid', 'ambiguous', 'missing_region')),
    status TEXT NOT NULL DEFAULT 'pending_review'
        CHECK (status IN ('pending_review', 'resolved', 'ignored')),
    resolution_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved_at TEXT,
    CHECK ((status = 'pending_review' AND resolved_at IS NULL)
           OR (status IN ('resolved', 'ignored') AND resolved_at IS NOT NULL))
);

-- Idempotencia del backfill: una incidencia por negocio + turno + telefono
-- crudo + motivo. COALESCE evita duplicados cuando appointment_id es NULL.
CREATE UNIQUE INDEX IF NOT EXISTS uq_identity_backfill_issue
ON identity_backfill_issues (
    business_id,
    COALESCE(appointment_id, 0),
    raw_phone,
    reason
);

CREATE INDEX IF NOT EXISTS idx_identity_backfill_issues_status
ON identity_backfill_issues (status, business_id);

-- ============================================================
-- APPOINTMENTS: VINCULO + RETENCION DE FRANJA
-- ============================================================
ALTER TABLE appointments ADD COLUMN customer_id INTEGER
    REFERENCES customers(id) ON DELETE SET NULL;

ALTER TABLE appointments ADD COLUMN hold_expires_at TEXT;

CREATE INDEX IF NOT EXISTS idx_appointments_business_customer_date
ON appointments (business_id, customer_id, appointment_date)
WHERE customer_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_appointments_pending_hold
ON appointments (hold_expires_at)
WHERE status = 'pending_verification';

-- El indice unico de franja ahora cubre confirmed + pending_verification.
-- Se elimina tambien el indice redundante de 015 para recursos: para
-- resource_id NOT NULL la unicidad (business, resource, date, time) es
-- equivalente a la del indice COALESCE, que se conserva.
DROP INDEX IF EXISTS unique_confirmed_appointment_slot;
DROP INDEX IF EXISTS unique_confirmed_appointment_resource_slot;

CREATE UNIQUE INDEX unique_confirmed_appointment_slot
ON appointments (
    business_id,
    appointment_date,
    appointment_time,
    COALESCE(resource_id, -1)
)
WHERE status IN ('confirmed', 'pending_verification');

-- ============================================================
-- CONFIGURACION DE SEGURIDAD POR COMERCIO
-- ============================================================
-- default_region NULL-able: P2 (origen de la region) sigue pendiente.
ALTER TABLE business_settings ADD COLUMN default_region TEXT
    CHECK (default_region IS NULL OR length(default_region) = 2);

ALTER TABLE business_settings ADD COLUMN customer_security_level INTEGER
    NOT NULL DEFAULT 2
    CHECK (customer_security_level IN (1, 2, 3));

ALTER TABLE business_settings ADD COLUMN unverified_fallback TEXT
    NOT NULL DEFAULT 'block_until_verified'
    CHECK (unverified_fallback IN ('block_until_verified', 'allow_unverified_booking'));

ALTER TABLE business_settings ADD COLUMN pending_hold_minutes INTEGER
    NOT NULL DEFAULT 5
    CHECK (pending_hold_minutes BETWEEN 1 AND 60);

-- ============================================================
-- AUDITORIA: AMPLIACION ADITIVA (SIN SEGUNDO SISTEMA)
-- ============================================================
ALTER TABLE audit_log ADD COLUMN actor_type TEXT NOT NULL DEFAULT 'platform';

ALTER TABLE audit_log ADD COLUMN actor_id INTEGER;

CREATE INDEX IF NOT EXISTS idx_audit_log_actor
ON audit_log (actor_type, actor_id, created_at);

COMMIT;
PRAGMA foreign_keys = ON;
