-- Infraestructura inicial multi-tenant para el canal opcional WhatsApp.
-- No contiene webhooks, envío de mensajes ni integración con Meta.

BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS business_whatsapp_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL UNIQUE REFERENCES businesses(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS business_whatsapp_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL UNIQUE REFERENCES businesses(id) ON DELETE CASCADE,
    waba_id TEXT NOT NULL,
    phone_number_id TEXT NOT NULL UNIQUE,
    display_phone_number TEXT,
    status TEXT NOT NULL DEFAULT 'connected'
        CHECK (status IN ('connected', 'needs_reauth', 'disconnected')),
    access_token_encrypted TEXT,
    credential_key_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    disconnected_at TEXT,
    UNIQUE (id, business_id),
    CHECK ((status = 'connected' AND access_token_encrypted IS NOT NULL)
        OR status != 'connected')
);

CREATE INDEX IF NOT EXISTS idx_business_whatsapp_accounts_status
    ON business_whatsapp_accounts (status, business_id);

CREATE TABLE IF NOT EXISTS whatsapp_webhook_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER REFERENCES businesses(id) ON DELETE SET NULL,
    phone_number_id TEXT NOT NULL,
    external_event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL CHECK (length(payload_sha256) = 64),
    status TEXT NOT NULL DEFAULT 'received'
        CHECK (status IN ('received', 'processed', 'failed', 'ignored')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error_code TEXT,
    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    processed_at TEXT,
    UNIQUE (phone_number_id, external_event_id)
);

CREATE INDEX IF NOT EXISTS idx_whatsapp_events_business_status
    ON whatsapp_webhook_events (business_id, status, received_at);

CREATE TABLE IF NOT EXISTS whatsapp_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL,
    external_message_id TEXT,
    idempotency_key TEXT,
    direction TEXT NOT NULL CHECK (direction IN ('inbound', 'outbound')),
    recipient_wa_id TEXT,
    message_type TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('queued', 'accepted', 'sent', 'delivered', 'read',
                          'failed', 'received', 'ignored')),
    payload_encrypted TEXT,
    error_code TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (account_id, external_message_id),
    UNIQUE (business_id, idempotency_key),
    FOREIGN KEY (account_id, business_id)
        REFERENCES business_whatsapp_accounts(id, business_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_whatsapp_messages_business_created
    ON whatsapp_messages (business_id, created_at);
CREATE INDEX IF NOT EXISTS idx_whatsapp_messages_account_status
    ON whatsapp_messages (account_id, status, created_at);

COMMIT;
