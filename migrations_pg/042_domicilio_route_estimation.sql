CREATE TABLE domicilio_route_estimation_settings (
    business_id BIGINT PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    provider TEXT NOT NULL DEFAULT 'simulated' CHECK (provider = 'simulated'),
    cache_ttl_seconds INTEGER NOT NULL DEFAULT 900 CHECK (cache_ttl_seconds BETWEEN 60 AND 3600),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
