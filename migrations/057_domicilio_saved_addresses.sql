CREATE TABLE domicilio_saved_address_settings (
 business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
 enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1))
);
CREATE TABLE domicilio_saved_addresses (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
 customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
 label TEXT NOT NULL CHECK(length(label) BETWEEN 1 AND 80),
 location_encrypted TEXT NOT NULL,
 is_default INTEGER NOT NULL DEFAULT 0 CHECK(is_default IN (0,1)),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(id,business_id,customer_id)
);
CREATE INDEX ix_domicilio_saved_addresses_owner ON domicilio_saved_addresses(business_id,customer_id,id);
CREATE UNIQUE INDEX ux_domicilio_saved_addresses_default ON domicilio_saved_addresses(business_id,customer_id) WHERE is_default=1;
