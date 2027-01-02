CREATE TABLE domicilio_technical_visit_settings (
 business_id BIGINT NOT NULL,
 service_id BIGINT NOT NULL,
 enabled BOOLEAN NOT NULL DEFAULT FALSE,
 visit_fee_cents BIGINT NOT NULL DEFAULT 0 CHECK(visit_fee_cents>=0),
 duration_minutes INTEGER NOT NULL DEFAULT 60 CHECK(duration_minutes BETWEEN 15 AND 480),
 currency TEXT NOT NULL DEFAULT 'ARS' CHECK(length(currency)=3),
 updated_by BIGINT,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 PRIMARY KEY(business_id,service_id),
 FOREIGN KEY(service_id,business_id) REFERENCES services(id,business_id) ON DELETE CASCADE
);
CREATE TABLE domicilio_technical_visits (
 id BIGSERIAL PRIMARY KEY,
 business_id BIGINT NOT NULL,
 diagnostic_appointment_id BIGINT NOT NULL UNIQUE,
 customer_id BIGINT NOT NULL REFERENCES customers(id),
 service_id BIGINT NOT NULL,
 problem_description TEXT NOT NULL CHECK(length(problem_description) BETWEEN 10 AND 3000),
 visit_fee_cents BIGINT NOT NULL CHECK(visit_fee_cents>=0),
 currency TEXT NOT NULL CHECK(length(currency)=3),
 status TEXT NOT NULL DEFAULT 'diagnostic_scheduled' CHECK(status IN ('diagnostic_scheduled','estimate_pending','estimate_accepted','estimate_rejected','execution_scheduled','cancelled')),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 UNIQUE(id,business_id),
 FOREIGN KEY(diagnostic_appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE,
 FOREIGN KEY(service_id,business_id) REFERENCES services(id,business_id)
);
CREATE INDEX ix_domicilio_technical_customer ON domicilio_technical_visits(business_id,customer_id,created_at);
CREATE TABLE domicilio_technical_estimates (
 id BIGSERIAL PRIMARY KEY,
 business_id BIGINT NOT NULL,
 visit_id BIGINT NOT NULL,
 version INTEGER NOT NULL CHECK(version>0),
 work_description TEXT NOT NULL CHECK(length(work_description) BETWEEN 1 AND 3000),
 labor_cents BIGINT NOT NULL CHECK(labor_cents>=0),
 materials_cents BIGINT NOT NULL CHECK(materials_cents>=0),
 total_cents BIGINT NOT NULL CHECK(total_cents=labor_cents+materials_cents),
 execution_duration_minutes INTEGER NOT NULL CHECK(execution_duration_minutes BETWEEN 15 AND 480),
 currency TEXT NOT NULL CHECK(length(currency)=3),
 valid_until TIMESTAMPTZ NOT NULL,
 observations TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','accepted','rejected','clarification','expired','superseded')),
 clarification TEXT NOT NULL DEFAULT '',
 created_by BIGINT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 responded_at TIMESTAMPTZ,
 UNIQUE(visit_id,version),
 UNIQUE(id,business_id),
 FOREIGN KEY(visit_id,business_id) REFERENCES domicilio_technical_visits(id,business_id) ON DELETE CASCADE
);
CREATE INDEX ix_domicilio_technical_estimate_current ON domicilio_technical_estimates(business_id,visit_id,version);
CREATE TABLE domicilio_technical_estimate_items (
 id BIGSERIAL PRIMARY KEY,
 business_id BIGINT NOT NULL,
 estimate_id BIGINT NOT NULL,
 position INTEGER NOT NULL CHECK(position>=0),
 item_type TEXT NOT NULL CHECK(item_type IN ('labor','material')),
 description TEXT NOT NULL CHECK(length(description) BETWEEN 1 AND 240),
 quantity NUMERIC(10,2) NOT NULL CHECK(quantity>0),
 unit_cents BIGINT NOT NULL CHECK(unit_cents>=0),
 total_cents BIGINT NOT NULL CHECK(total_cents>=0),
 UNIQUE(estimate_id,position),
 FOREIGN KEY(estimate_id,business_id) REFERENCES domicilio_technical_estimates(id,business_id) ON DELETE CASCADE
);
CREATE TABLE domicilio_technical_executions (
 id BIGSERIAL PRIMARY KEY,
 business_id BIGINT NOT NULL,
 visit_id BIGINT NOT NULL,
 estimate_id BIGINT NOT NULL,
 appointment_id BIGINT NOT NULL UNIQUE,
 idempotency_key TEXT NOT NULL,
 accepted_total_cents BIGINT NOT NULL CHECK(accepted_total_cents>=0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 UNIQUE(business_id,idempotency_key),
 UNIQUE(estimate_id),
 FOREIGN KEY(visit_id,business_id) REFERENCES domicilio_technical_visits(id,business_id) ON DELETE CASCADE,
 FOREIGN KEY(estimate_id,business_id) REFERENCES domicilio_technical_estimates(id,business_id),
 FOREIGN KEY(appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE
);
