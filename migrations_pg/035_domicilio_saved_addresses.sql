CREATE TABLE domicilio_saved_address_settings (
 business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
 enabled BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE TABLE domicilio_saved_addresses (
 id BIGSERIAL PRIMARY KEY,
 business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
 customer_id BIGINT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
 label TEXT NOT NULL CHECK(length(label) BETWEEN 1 AND 80),
 location_encrypted TEXT NOT NULL,
 is_default BOOLEAN NOT NULL DEFAULT FALSE,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 UNIQUE(id,business_id,customer_id)
);
CREATE INDEX ix_domicilio_saved_addresses_owner ON domicilio_saved_addresses(business_id,customer_id,id);
CREATE UNIQUE INDEX ux_domicilio_saved_addresses_default ON domicilio_saved_addresses(business_id,customer_id) WHERE is_default=TRUE;
