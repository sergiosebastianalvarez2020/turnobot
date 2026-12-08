BEGIN IMMEDIATE;

ALTER TABLE business_whatsapp_accounts ADD COLUMN messaging_account_id TEXT;
ALTER TABLE business_whatsapp_accounts ADD COLUMN primary_waac_id TEXT;
ALTER TABLE business_whatsapp_accounts ADD COLUMN is_on_biz_app INTEGER NOT NULL DEFAULT 0
    CHECK (is_on_biz_app IN (0, 1));
CREATE UNIQUE INDEX IF NOT EXISTS uq_whatsapp_messaging_account
    ON business_whatsapp_accounts (messaging_account_id) WHERE messaging_account_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_whatsapp_primary_waac
    ON business_whatsapp_accounts (primary_waac_id) WHERE primary_waac_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS whatsapp_onboarding_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    state_hash TEXT NOT NULL UNIQUE,
    session_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'initiated'
        CHECK (status IN ('initiated', 'completed', 'cancelled', 'failed', 'expired')),
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT,
    last_error_code TEXT
);
CREATE INDEX IF NOT EXISTS idx_whatsapp_onboarding_tenant_status
    ON whatsapp_onboarding_attempts (business_id, user_id, status, expires_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_whatsapp_onboarding_active_business
    ON whatsapp_onboarding_attempts (business_id) WHERE status = 'initiated';

CREATE TABLE IF NOT EXISTS whatsapp_account_update_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER REFERENCES businesses(id) ON DELETE SET NULL,
    messaging_account_id TEXT NOT NULL,
    external_event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL CHECK (length(payload_sha256) = 64),
    status TEXT NOT NULL DEFAULT 'received'
        CHECK (status IN ('received', 'processed', 'failed', 'ignored')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error_code TEXT,
    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    processed_at TEXT,
    UNIQUE (messaging_account_id, external_event_id)
);
CREATE INDEX IF NOT EXISTS idx_whatsapp_account_events_business_status
    ON whatsapp_account_update_events (business_id, status, received_at);
COMMIT;
