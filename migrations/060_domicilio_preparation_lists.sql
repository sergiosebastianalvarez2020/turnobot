CREATE TABLE domicilio_preparation_settings (
 business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
 enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
 include_in_notices INTEGER NOT NULL DEFAULT 0 CHECK(include_in_notices IN (0,1)),
 updated_by INTEGER,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE domicilio_preparation_items (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
 service_id INTEGER NOT NULL,
 instruction TEXT NOT NULL CHECK(length(trim(instruction)) BETWEEN 1 AND 240),
 position INTEGER NOT NULL DEFAULT 0,
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 FOREIGN KEY(service_id,business_id) REFERENCES services(id,business_id) ON DELETE CASCADE,
 UNIQUE(business_id,service_id,position)
);
CREATE INDEX ix_domicilio_preparation_items_service ON domicilio_preparation_items(business_id,service_id,active,position);
