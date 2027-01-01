CREATE TABLE domicilio_preparation_settings (
 business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
 enabled BOOLEAN NOT NULL DEFAULT FALSE,
 include_in_notices BOOLEAN NOT NULL DEFAULT FALSE,
 updated_by INTEGER,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE domicilio_preparation_items (
 id BIGSERIAL PRIMARY KEY,
 business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
 service_id INTEGER NOT NULL,
 instruction TEXT NOT NULL CHECK(length(trim(instruction)) BETWEEN 1 AND 240),
 position INTEGER NOT NULL DEFAULT 0,
 active BOOLEAN NOT NULL DEFAULT TRUE,
 FOREIGN KEY(service_id,business_id) REFERENCES services(id,business_id) ON DELETE CASCADE,
 UNIQUE(business_id,service_id,position)
);
CREATE INDEX ix_domicilio_preparation_items_service ON domicilio_preparation_items(business_id,service_id,active,position);
