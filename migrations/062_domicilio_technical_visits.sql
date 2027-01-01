CREATE TABLE domicilio_technical_visit_settings (
 business_id INTEGER NOT NULL,
 service_id INTEGER NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
 visit_fee_cents INTEGER NOT NULL DEFAULT 0 CHECK(visit_fee_cents>=0),
 duration_minutes INTEGER NOT NULL DEFAULT 60 CHECK(duration_minutes BETWEEN 15 AND 480),
 currency TEXT NOT NULL DEFAULT 'ARS' CHECK(length(currency)=3),
 updated_by INTEGER,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(business_id,service_id),
 FOREIGN KEY(service_id,business_id) REFERENCES services(id,business_id) ON DELETE CASCADE
);
CREATE TABLE domicilio_technical_visits (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id INTEGER NOT NULL,
 diagnostic_appointment_id INTEGER NOT NULL UNIQUE,
 customer_id INTEGER NOT NULL REFERENCES customers(id),
 service_id INTEGER NOT NULL,
 problem_description TEXT NOT NULL CHECK(length(problem_description) BETWEEN 10 AND 3000),
 visit_fee_cents INTEGER NOT NULL CHECK(visit_fee_cents>=0),
 currency TEXT NOT NULL CHECK(length(currency)=3),
 status TEXT NOT NULL DEFAULT 'diagnostic_scheduled' CHECK(status IN ('diagnostic_scheduled','estimate_pending','estimate_accepted','estimate_rejected','execution_scheduled','cancelled')),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(id,business_id),
 FOREIGN KEY(diagnostic_appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE,
 FOREIGN KEY(service_id,business_id) REFERENCES services(id,business_id)
);
CREATE INDEX ix_domicilio_technical_customer ON domicilio_technical_visits(business_id,customer_id,created_at);
CREATE TABLE domicilio_technical_estimates (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id INTEGER NOT NULL,
 visit_id INTEGER NOT NULL,
 version INTEGER NOT NULL CHECK(version>0),
 work_description TEXT NOT NULL CHECK(length(work_description) BETWEEN 1 AND 3000),
 labor_cents INTEGER NOT NULL CHECK(labor_cents>=0),
 materials_cents INTEGER NOT NULL CHECK(materials_cents>=0),
 total_cents INTEGER NOT NULL CHECK(total_cents=labor_cents+materials_cents),
 execution_duration_minutes INTEGER NOT NULL CHECK(execution_duration_minutes BETWEEN 15 AND 480),
 currency TEXT NOT NULL CHECK(length(currency)=3),
 valid_until TEXT NOT NULL,
 observations TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','accepted','rejected','clarification','expired','superseded')),
 clarification TEXT NOT NULL DEFAULT '',
 created_by INTEGER NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 responded_at TEXT,
 UNIQUE(visit_id,version),
 UNIQUE(id,business_id),
 FOREIGN KEY(visit_id,business_id) REFERENCES domicilio_technical_visits(id,business_id) ON DELETE CASCADE
);
CREATE INDEX ix_domicilio_technical_estimate_current ON domicilio_technical_estimates(business_id,visit_id,version);
CREATE TABLE domicilio_technical_estimate_items (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id INTEGER NOT NULL,
 estimate_id INTEGER NOT NULL,
 position INTEGER NOT NULL CHECK(position>=0),
 item_type TEXT NOT NULL CHECK(item_type IN ('labor','material')),
 description TEXT NOT NULL CHECK(length(description) BETWEEN 1 AND 240),
 quantity NUMERIC NOT NULL CHECK(quantity>0),
 unit_cents INTEGER NOT NULL CHECK(unit_cents>=0),
 total_cents INTEGER NOT NULL CHECK(total_cents>=0),
 UNIQUE(estimate_id,position),
 FOREIGN KEY(estimate_id,business_id) REFERENCES domicilio_technical_estimates(id,business_id) ON DELETE CASCADE
);
CREATE TABLE domicilio_technical_executions (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id INTEGER NOT NULL,
 visit_id INTEGER NOT NULL,
 estimate_id INTEGER NOT NULL,
 appointment_id INTEGER NOT NULL UNIQUE,
 idempotency_key TEXT NOT NULL,
 accepted_total_cents INTEGER NOT NULL CHECK(accepted_total_cents>=0),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(business_id,idempotency_key),
 UNIQUE(estimate_id),
 FOREIGN KEY(visit_id,business_id) REFERENCES domicilio_technical_visits(id,business_id) ON DELETE CASCADE,
 FOREIGN KEY(estimate_id,business_id) REFERENCES domicilio_technical_estimates(id,business_id),
 FOREIGN KEY(appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE
);
