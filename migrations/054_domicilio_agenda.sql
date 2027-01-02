-- DOM-02: horarios por modalidad y profesional, y márgenes de traslado.
-- Los recursos existentes son la capacidad reservable. Una asociación única
-- con una membresía identifica a la persona que ocupa ese recurso.

CREATE UNIQUE INDEX IF NOT EXISTS ux_resources_id_business
    ON resources(id, business_id);

ALTER TABLE appointments
    ADD COLUMN modality TEXT NOT NULL DEFAULT 'local'
    CHECK (modality IN ('local', 'domicilio'));

CREATE TABLE domicilio_professionals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    resource_id INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    UNIQUE (id, business_id),
    UNIQUE (business_id, user_id),
    UNIQUE (business_id, resource_id),
    FOREIGN KEY (user_id, business_id)
        REFERENCES business_users(user_id, business_id) ON DELETE CASCADE,
    FOREIGN KEY (resource_id, business_id)
        REFERENCES resources(id, business_id) ON DELETE CASCADE
);

CREATE INDEX ix_domicilio_professionals_business
    ON domicilio_professionals(business_id, active);

CREATE TABLE domicilio_weekly_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    professional_id INTEGER NOT NULL,
    modality TEXT NOT NULL CHECK (modality IN ('local', 'domicilio')),
    day_of_week INTEGER NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    is_open INTEGER NOT NULL CHECK (is_open IN (0, 1)),
    UNIQUE (business_id, professional_id, modality, day_of_week),
    UNIQUE (id, business_id),
    FOREIGN KEY (professional_id, business_id)
        REFERENCES domicilio_professionals(id, business_id) ON DELETE CASCADE
);

CREATE TABLE domicilio_schedule_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    schedule_id INTEGER NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    CHECK (start_time < end_time),
    UNIQUE (schedule_id, start_time, end_time),
    FOREIGN KEY (schedule_id, business_id)
        REFERENCES domicilio_weekly_schedules(id, business_id) ON DELETE CASCADE
);

CREATE INDEX ix_domicilio_schedule_blocks_lookup
    ON domicilio_schedule_blocks(business_id, schedule_id, start_time);

CREATE TABLE domicilio_travel_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL UNIQUE REFERENCES businesses(id) ON DELETE CASCADE,
    local_to_domicilio INTEGER NOT NULL DEFAULT 0
        CHECK (local_to_domicilio BETWEEN 0 AND 360),
    domicilio_to_local INTEGER NOT NULL DEFAULT 0
        CHECK (domicilio_to_local BETWEEN 0 AND 360),
    domicilio_to_domicilio INTEGER NOT NULL DEFAULT 0
        CHECK (domicilio_to_domicilio BETWEEN 0 AND 360)
);

CREATE INDEX ix_appointments_domicilio_resource_day
    ON appointments(business_id, resource_id, appointment_date, status);
