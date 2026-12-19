-- ============================================================
-- FASE "Mi agenda y avisos" - Tablas del módulo integrado (PostgreSQL)
-- ============================================================
--
-- Tablas nuevas para soportar:
-- 1. notification_channels: configuración de canales por negocio
-- 2. notification_history: historial de todas las comunicaciones con estado
-- 3. scheduled_reports: configuración de reportes automáticos
-- 4. google_calendar_connections: conexión OAuth y tokens cifrados
-- 5. ai_assistant_config: configuración del asistente IA por negocio
--
-- Seguridad: todo scoped por business_id.
-- Fecha: 2026-12-17.

-- ============================================================
-- 1. notification_channels
-- ============================================================
CREATE TABLE IF NOT EXISTS notification_channels (
    id SERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    channel VARCHAR(32) NOT NULL CHECK (channel IN ('email','whatsapp','google_calendar','ai_assistant')),
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    config_encrypted TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(business_id, channel)
);

CREATE INDEX IF NOT EXISTS idx_notification_channels_business ON notification_channels(business_id);

-- ============================================================
-- 2. notification_history
-- ============================================================
CREATE TABLE IF NOT EXISTS notification_history (
    id SERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    channel VARCHAR(32) NOT NULL CHECK (channel IN ('email','whatsapp','google_calendar','ai_assistant')),
    notification_type VARCHAR(64) NOT NULL,
    destination VARCHAR(255) NOT NULL,
    subject VARCHAR(255),
    status VARCHAR(32) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','delivered','error')),
    error_message TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    sent_at TIMESTAMPTZ,
    delivered_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_notification_history_business ON notification_history(business_id);
CREATE INDEX IF NOT EXISTS idx_notification_history_status ON notification_history(status);
CREATE INDEX IF NOT EXISTS idx_notification_history_created ON notification_history(created_at);

-- ============================================================
-- 3. scheduled_reports
-- ============================================================
CREATE TABLE IF NOT EXISTS scheduled_reports (
    id SERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    report_type VARCHAR(32) NOT NULL CHECK (report_type IN ('pdf','excel','both')),
    frequency VARCHAR(32) NOT NULL CHECK (frequency IN ('daily','weekly')),
    delivery_time TIME NOT NULL DEFAULT '09:00:00',
    timezone VARCHAR(64) NOT NULL DEFAULT 'America/Argentina/Buenos_Aires',
    recipient_email VARCHAR(255),
    recipient_whatsapp VARCHAR(64),
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    last_sent_at TIMESTAMPTZ,
    next_send_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(business_id)
);

CREATE INDEX IF NOT EXISTS idx_scheduled_reports_business ON scheduled_reports(business_id);
CREATE INDEX IF NOT EXISTS idx_scheduled_reports_next_send ON scheduled_reports(next_send_at);

-- ============================================================
-- 4. google_calendar_connections
-- ============================================================
CREATE TABLE IF NOT EXISTS google_calendar_connections (
    id SERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    google_calendar_id VARCHAR(255),
    access_token_encrypted TEXT,
    refresh_token_encrypted TEXT,
    token_expires_at TIMESTAMPTZ,
    scope TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(business_id)
);

CREATE INDEX IF NOT EXISTS idx_google_calendar_connections_business ON google_calendar_connections(business_id);

-- ============================================================
-- 5. ai_assistant_config
-- ============================================================
CREATE TABLE IF NOT EXISTS ai_assistant_config (
    id SERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    system_prompt_override TEXT,
    read_only_mode BOOLEAN NOT NULL DEFAULT TRUE,
    allowed_tools TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(business_id)
);

CREATE INDEX IF NOT EXISTS idx_ai_assistant_config_business ON ai_assistant_config(business_id);

-- ============================================================
-- 6. notification_queue
-- ============================================================
CREATE TABLE IF NOT EXISTS notification_queue (
    id SERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    channel VARCHAR(32) NOT NULL CHECK (channel IN ('email','whatsapp','google_calendar','ai_assistant')),
    notification_type VARCHAR(64) NOT NULL,
    destination VARCHAR(255) NOT NULL,
    subject VARCHAR(255),
    payload_encrypted TEXT NOT NULL,
    idempotency_key VARCHAR(128),
    status VARCHAR(32) NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','processing','sent','delivered','error','failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    scheduled_at TIMESTAMPTZ,
    next_retry_at TIMESTAMPTZ,
    error_message TEXT,
    delivered_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(business_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_notification_queue_business ON notification_queue(business_id);
CREATE INDEX IF NOT EXISTS idx_notification_queue_status ON notification_queue(status);
CREATE INDEX IF NOT EXISTS idx_notification_queue_scheduled ON notification_queue(scheduled_at);
