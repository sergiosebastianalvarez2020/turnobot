CREATE UNIQUE INDEX IF NOT EXISTS ux_services_id_business ON services(id, business_id);
CREATE TABLE domicilio_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL UNIQUE REFERENCES businesses(id),
    authorized INTEGER NOT NULL DEFAULT 0 CHECK (authorized IN (0,1)),
    module_active INTEGER NOT NULL DEFAULT 0 CHECK (module_active IN (0,1)),
    mode TEXT NOT NULL DEFAULT 'local' CHECK (mode IN ('local','domicilio','ambas')),
    CHECK (module_active = 0 OR authorized = 1)
);
CREATE TABLE domicilio_service_modes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    service_id INTEGER NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('local','domicilio','ambas')),
    UNIQUE (business_id, service_id),
    FOREIGN KEY (service_id,business_id) REFERENCES services(id,business_id)
);
CREATE TABLE domicilio_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    actor_type TEXT NOT NULL CHECK (actor_type IN ('platform','business')),
    actor_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX ix_domicilio_audit_business ON domicilio_audit(business_id,id);
