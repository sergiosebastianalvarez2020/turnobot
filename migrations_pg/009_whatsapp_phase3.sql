-- Fase 3 WhatsApp (PostgreSQL): inbox durable, outbox, claves de Flow, sesiones de Flow y soporte BSUID.

BEGIN;

ALTER TABLE appointments ADD COLUMN IF NOT EXISTS external_customer_id TEXT;
CREATE INDEX IF NOT EXISTS idx_appointments_business_external_customer
    ON appointments (business_id, external_customer_id)
    WHERE external_customer_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS whatsapp_inbox_events (
    id SERIAL PRIMARY KEY,
    business_id INTEGER REFERENCES businesses(id) ON DELETE SET NULL,
    account_id INTEGER REFERENCES business_whatsapp_accounts(id) ON DELETE SET NULL,
    messaging_account_id TEXT NOT NULL,
    phone_number_id TEXT NOT NULL,
    external_event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    message_type TEXT,
    sender_bsuid TEXT,
    sender_phone TEXT,
    payload_encrypted TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL CHECK (length(payload_sha256) = 64),
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('received', 'queued', 'processing', 'processed', 'retry', 'failed', 'ignored')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_retry_at TIMESTAMPTZ,
    last_error TEXT,
    received_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    processed_at TIMESTAMPTZ,
    UNIQUE (phone_number_id, external_event_id)
);

CREATE INDEX IF NOT EXISTS idx_whatsapp_inbox_status_retry
    ON whatsapp_inbox_events (status, next_retry_at, received_at);
CREATE INDEX IF NOT EXISTS idx_whatsapp_inbox_business
    ON whatsapp_inbox_events (business_id, status, received_at);

CREATE TABLE IF NOT EXISTS whatsapp_outbox_messages (
    id SERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL,
    recipient_bsuid TEXT,
    recipient_phone TEXT,
    message_type TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    payload_encrypted TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'sending', 'sent', 'delivered', 'read', 'failed', 'ambiguous')),
    meta_message_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_retry_at TIMESTAMPTZ,
    sent_at TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (business_id, idempotency_key),
    FOREIGN KEY (account_id, business_id)
        REFERENCES business_whatsapp_accounts(id, business_id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_whatsapp_outbox_meta_msg
    ON whatsapp_outbox_messages (account_id, meta_message_id)
    WHERE meta_message_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_whatsapp_outbox_status_retry
    ON whatsapp_outbox_messages (status, next_retry_at, created_at);

CREATE TABLE IF NOT EXISTS whatsapp_flow_keys (
    id SERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL,
    messaging_account_id TEXT NOT NULL UNIQUE,
    endpoint_token TEXT NOT NULL UNIQUE,
    public_key_pem TEXT NOT NULL,
    private_key_encrypted TEXT NOT NULL,
    key_version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (account_id, business_id)
        REFERENCES business_whatsapp_accounts(id, business_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS whatsapp_flow_sessions (
    id SERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL,
    flow_token_hash TEXT NOT NULL UNIQUE,
    flow_id TEXT,
    sender_bsuid TEXT,
    sender_phone TEXT,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'completed', 'expired', 'failed')),
    appointment_id INTEGER REFERENCES appointments(id) ON DELETE SET NULL,
    idempotency_key TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMPTZ,
    FOREIGN KEY (account_id, business_id)
        REFERENCES business_whatsapp_accounts(id, business_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_whatsapp_flow_sessions_business
    ON whatsapp_flow_sessions (business_id, status, expires_at);

COMMIT;
