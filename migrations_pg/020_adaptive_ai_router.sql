CREATE TABLE ai_router_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    document TEXT NOT NULL
);
CREATE TABLE ai_router_models (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL CHECK (provider IN ('gemini','groq','openrouter','cerebras')),
    credential_id INTEGER,
    model TEXT NOT NULL,
    document TEXT NOT NULL,
    UNIQUE(provider, model)
);
CREATE TABLE ai_router_state (
    scope TEXT PRIMARY KEY,
    document TEXT NOT NULL
);
CREATE TABLE ai_router_samples (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    business_id INTEGER,
    started DOUBLE PRECISION NOT NULL,
    finished DOUBLE PRECISION,
    success INTEGER,
    tools INTEGER NOT NULL,
    latency DOUBLE PRECISION,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    cost DOUBLE PRECISION,
    error TEXT,
    reason TEXT NOT NULL
);
CREATE INDEX ai_router_samples_scope_time ON ai_router_samples(scope, started);
CREATE INDEX ai_router_samples_business_time ON ai_router_samples(business_id, started);
CREATE TABLE ai_router_incidents (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    started DOUBLE PRECISION NOT NULL,
    resolved DOUBLE PRECISION,
    severity TEXT NOT NULL CHECK(severity IN ('IMPORTANTE','CRITICO')),
    reason TEXT NOT NULL
);
CREATE INDEX ai_router_incidents_active ON ai_router_incidents(scope, resolved);
CREATE TABLE ai_router_alerts (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES ai_router_incidents(id),
    severity TEXT NOT NULL CHECK(severity IN ('IMPORTANTE','CRITICO','RECUPERACION')),
    status TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    available DOUBLE PRECISION NOT NULL,
    lease_until DOUBLE PRECISION NOT NULL DEFAULT 0,
    UNIQUE(incident_id, severity)
);
