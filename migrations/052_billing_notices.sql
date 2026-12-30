-- A-15.9: avisos financieros y reglas de protección.
CREATE TABLE billing_notice_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version INTEGER NOT NULL UNIQUE,
    policy_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    actor_id BIGINT,
    created_at TEXT NOT NULL
);
CREATE TABLE billing_notice_rules (
    id TEXT PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id),
    charge_id BIGINT,
    starts_at TEXT NOT NULL,
    ends_at TEXT,
    extended_due_at TEXT,
    protect_suspension INTEGER NOT NULL CHECK (protect_suspension IN (0, 1)),
    suppress_notices INTEGER NOT NULL CHECK (suppress_notices IN (0, 1)),
    reason TEXT NOT NULL,
    actor_id BIGINT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (id, business_id),
    FOREIGN KEY (charge_id, business_id) REFERENCES billing_charges(id, business_id),
    CHECK (ends_at IS NULL OR ends_at > starts_at)
);
CREATE INDEX ix_billing_notice_rules_business ON billing_notice_rules(business_id, starts_at);
CREATE TABLE billing_notice_events (
    id TEXT PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id),
    operation_key TEXT NOT NULL,
    request_json TEXT NOT NULL,
    event_type TEXT NOT NULL,
    actor_id BIGINT,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (business_id, operation_key)
);
CREATE TABLE billing_notice_items (
    id TEXT PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id),
    charge_id BIGINT NOT NULL,
    due_at TEXT NOT NULL,
    scheduled_at TEXT NOT NULL,
    offset_days INTEGER NOT NULL,
    policy_version INTEGER NOT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('panel', 'email', 'whatsapp')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'visible', 'queued', 'sending', 'sent', 'failed', 'skipped')),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (business_id, charge_id, due_at, offset_days, channel),
    FOREIGN KEY (charge_id, business_id) REFERENCES billing_charges(id, business_id)
);
CREATE INDEX ix_billing_notice_items_due ON billing_notice_items(status, scheduled_at);

CREATE TABLE billing_financial_holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id BIGINT NOT NULL UNIQUE REFERENCES businesses(id),
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    origin TEXT NOT NULL CHECK (origin IN ('manual', 'automatic')),
    updated_at TEXT NOT NULL
);
CREATE TABLE billing_notice_contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id BIGINT NOT NULL UNIQUE REFERENCES businesses(id),
    email TEXT NOT NULL DEFAULT '',
    whatsapp_phone TEXT NOT NULL DEFAULT '',
    whatsapp_template TEXT NOT NULL DEFAULT '',
    whatsapp_language TEXT NOT NULL DEFAULT 'es_AR',
    updated_at TEXT NOT NULL
);
