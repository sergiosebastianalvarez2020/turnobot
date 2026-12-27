CREATE TABLE ai_router_daily (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    business_id INTEGER,
    day TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    successes INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost DOUBLE PRECISION NOT NULL DEFAULT 0,
    latency_sum DOUBLE PRECISION NOT NULL DEFAULT 0,
    tool_requests INTEGER NOT NULL DEFAULT 0,
    tool_successes INTEGER NOT NULL DEFAULT 0,
    switches INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ai_router_daily_period ON ai_router_daily(day, provider, business_id);
