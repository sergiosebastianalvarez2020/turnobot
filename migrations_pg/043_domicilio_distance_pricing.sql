CREATE TABLE domicilio_distance_pricing (
    business_id BIGINT PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    base_mode TEXT NOT NULL DEFAULT 'zone' CHECK (base_mode IN ('fixed', 'zone')),
    included_meters INTEGER NOT NULL DEFAULT 0 CHECK (included_meters BETWEEN 0 AND 1000000),
    rate_cents_per_km BIGINT NOT NULL DEFAULT 0 CHECK (rate_cents_per_km BETWEEN 0 AND 100000000),
    max_fee_cents BIGINT NOT NULL DEFAULT 0 CHECK (max_fee_cents BETWEEN 0 AND 100000000),
    fallback_policy TEXT NOT NULL DEFAULT 'manual' CHECK (fallback_policy IN ('fixed', 'zone', 'manual')),
    origin_location_encrypted TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE domicilio_distance_pricing_zones (
    business_id BIGINT NOT NULL,
    zone_id BIGINT NOT NULL,
    PRIMARY KEY (business_id, zone_id),
    FOREIGN KEY (business_id) REFERENCES businesses(id) ON DELETE CASCADE,
    FOREIGN KEY (zone_id, business_id) REFERENCES domicilio_zones(id, business_id) ON DELETE CASCADE
);

CREATE TABLE domicilio_distance_quote_snapshots (
    appointment_id BIGINT PRIMARY KEY,
    business_id BIGINT NOT NULL,
    distance_meters BIGINT NOT NULL CHECK (distance_meters >= 0),
    estimation_source TEXT NOT NULL CHECK (length(estimation_source) BETWEEN 1 AND 40),
    billed BOOLEAN NOT NULL,
    base_mode TEXT NOT NULL CHECK (base_mode IN ('fixed', 'zone')),
    base_fee_cents BIGINT NOT NULL CHECK (base_fee_cents >= 0),
    included_meters INTEGER NOT NULL CHECK (included_meters >= 0),
    rate_cents_per_km BIGINT NOT NULL CHECK (rate_cents_per_km >= 0),
    distance_fee_cents BIGINT NOT NULL CHECK (distance_fee_cents >= 0),
    max_fee_cents BIGINT NOT NULL CHECK (max_fee_cents >= 0),
    travel_fee_cents BIGINT NOT NULL CHECK (travel_fee_cents >= 0),
    fallback_policy TEXT NOT NULL CHECK (fallback_policy IN ('fixed', 'zone', 'manual')),
    fallback_applied BOOLEAN NOT NULL,
    origin_kind TEXT NOT NULL CHECK (origin_kind = 'business_location'),
    destination_kind TEXT NOT NULL CHECK (destination_kind = 'customer_location'),
    FOREIGN KEY (appointment_id, business_id) REFERENCES appointments(id, business_id) ON DELETE CASCADE
);

CREATE INDEX ix_domicilio_distance_quote_business
    ON domicilio_distance_quote_snapshots(business_id, appointment_id);
