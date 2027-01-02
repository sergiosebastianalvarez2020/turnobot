CREATE TABLE domicilio_route_estimation_settings (
    business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    provider TEXT NOT NULL DEFAULT 'simulated' CHECK (provider = 'simulated'),
    cache_ttl_seconds INTEGER NOT NULL DEFAULT 900 CHECK (cache_ttl_seconds BETWEEN 60 AND 3600),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
