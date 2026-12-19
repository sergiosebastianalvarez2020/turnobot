-- ============================================================
-- FASE "Mi agenda y avisos" - Tablas del módulo integrado (SQLite)
-- ============================================================
--
-- Tablas nuevas para soportar:
-- 1. notification_channels: configuración de canales por negocio (Email, WhatsApp, Google Calendar, AI Assistant)
-- 2. notification_history: historial de todas las comunicaciones con estado (Pending, Sent, Delivered, Error)
-- 3. scheduled_reports: configuración de reportes automáticos (PDF/Excel, frecuencia, zona horaria)
-- 4. google_calendar_connections: conexión OAuth y tokens cifrados por negocio
-- 5. ai_assistant_config: configuración del asistente IA por negocio
--
-- Seguridad: todo scoped por business_id. No hay operaciones cross-tenant.
-- Fecha: 2026-12-17.

PRAGMA foreign_keys = OFF;
BEGIN IMMEDIATE;

-- ============================================================
-- 1. notification_channels
-- Configuración de canales de notificación por negocio.
-- ============================================================
CREATE TABLE IF NOT EXISTS notification_channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    channel VARCHAR(32) NOT NULL CHECK (channel IN ('email','whatsapp','google_calendar','ai_assistant')),
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0,1)),
    config_encrypted TEXT,          -- JSON cifrado con credenciales del canal (tokens, claves, etc.)
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id, channel),
    FOREIGN KEY (business_id) REFERENCES businesses(id)
);

CREATE INDEX IF NOT EXISTS idx_notification_channels_business ON notification_channels(business_id);

-- ============================================================
-- 2. notification_history
-- Historial de todas las comunicaciones enviadas por cualquier canal.
-- Estados: pending, sent, delivered, error
-- ============================================================
CREATE TABLE IF NOT EXISTS notification_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    channel VARCHAR(32) NOT NULL CHECK (channel IN ('email','whatsapp','google_calendar','ai_assistant')),
    notification_type VARCHAR(64) NOT NULL,        -- confirmation, reminder, daily_report, custom
    destination VARCHAR(255) NOT NULL,             -- email, phone, etc.
    subject VARCHAR(255),
    status VARCHAR(32) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','delivered','error')),
    error_message TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    sent_at DATETIME,
    delivered_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (business_id) REFERENCES businesses(id)
);

CREATE INDEX IF NOT EXISTS idx_notification_history_business ON notification_history(business_id);
CREATE INDEX IF NOT EXISTS idx_notification_history_status ON notification_history(status);
CREATE INDEX IF NOT EXISTS idx_notification_history_created ON notification_history(created_at);

-- ============================================================
-- 3. scheduled_reports
-- Configuración de reportes automáticos (PDF/Excel) por negocio.
-- ============================================================
CREATE TABLE IF NOT EXISTS scheduled_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    report_type VARCHAR(32) NOT NULL CHECK (report_type IN ('pdf','excel','both')),
    frequency VARCHAR(32) NOT NULL CHECK (frequency IN ('daily','weekly')),
    delivery_time TIME NOT NULL DEFAULT '09:00:00',
    timezone VARCHAR(64) NOT NULL DEFAULT 'America/Argentina/Buenos_Aires',
    recipient_email VARCHAR(255),
    recipient_whatsapp VARCHAR(64),
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0,1)),
    last_sent_at DATETIME,
    next_send_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id),
    FOREIGN KEY (business_id) REFERENCES businesses(id)
);

CREATE INDEX IF NOT EXISTS idx_scheduled_reports_business ON scheduled_reports(business_id);
CREATE INDEX IF NOT EXISTS idx_scheduled_reports_next_send ON scheduled_reports(next_send_at);

-- ============================================================
-- 4. google_calendar_connections
-- Conexión OAuth y tokens cifrados para Google Calendar sync.
-- ============================================================
CREATE TABLE IF NOT EXISTS google_calendar_connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    google_calendar_id VARCHAR(255),
    access_token_encrypted TEXT,      -- Cifrado
    refresh_token_encrypted TEXT,     -- Cifrado
    token_expires_at DATETIME,
    scope TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id),
    FOREIGN KEY (business_id) REFERENCES businesses(id)
);

CREATE INDEX IF NOT EXISTS idx_google_calendar_connections_business ON google_calendar_connections(business_id);

-- ============================================================
-- 5. ai_assistant_config
-- Configuración del asistente IA por negocio.
-- ============================================================
CREATE TABLE IF NOT EXISTS ai_assistant_config (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0,1)),
    system_prompt_override TEXT,      -- Prompt personalizado opcional
    read_only_mode INTEGER NOT NULL DEFAULT 1 CHECK (read_only_mode IN (0,1)),
    allowed_tools TEXT,               -- JSON array de herramientas permitidas
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id),
    FOREIGN KEY (business_id) REFERENCES businesses(id)
);

CREATE INDEX IF NOT EXISTS idx_ai_assistant_config_business ON ai_assistant_config(business_id);

-- ============================================================
-- 6. notification_queue
-- Cola centralizada y persistente de tareas de notificación.
-- Estados: queued, processing, sent, delivered, error, failed
-- ============================================================
CREATE TABLE IF NOT EXISTS notification_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    channel VARCHAR(32) NOT NULL CHECK (channel IN ('email','whatsapp','google_calendar','ai_assistant')),
    notification_type VARCHAR(64) NOT NULL,
    destination VARCHAR(255) NOT NULL,
    subject VARCHAR(255),
    payload_encrypted TEXT NOT NULL,      -- JSON cifrado con los datos de la tarea
    idempotency_key VARCHAR(128),         -- Para evitar duplicados
    status VARCHAR(32) NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','processing','sent','delivered','error','failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    scheduled_at DATETIME,
    next_retry_at DATETIME,
    error_message TEXT,
    delivered_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id, idempotency_key),
    FOREIGN KEY (business_id) REFERENCES businesses(id)
);

CREATE INDEX IF NOT EXISTS idx_notification_queue_business ON notification_queue(business_id);
CREATE INDEX IF NOT EXISTS idx_notification_queue_status ON notification_queue(status);
CREATE INDEX IF NOT EXISTS idx_notification_queue_scheduled ON notification_queue(scheduled_at);

COMMIT;
PRAGMA foreign_keys = ON;
