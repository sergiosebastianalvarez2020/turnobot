-- DOM-04: progreso operativo y preferencias de aviso por evento.
CREATE TABLE domicilio_visit_settings (
 business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
 en_route_channel TEXT NOT NULL DEFAULT 'none' CHECK(en_route_channel IN ('none','whatsapp_manual','email','both')),
 arrived_channel TEXT NOT NULL DEFAULT 'none' CHECK(arrived_channel IN ('none','whatsapp_manual','email','both')),
 updated_by INTEGER,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE domicilio_visit_state (
 appointment_id INTEGER PRIMARY KEY,
 business_id INTEGER NOT NULL,
 visit_version INTEGER NOT NULL DEFAULT 1 CHECK(visit_version>0),
 appointment_date TEXT NOT NULL,
 appointment_time TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('en_route','arrived')),
 changed_by INTEGER NOT NULL,
 changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE
);
CREATE TABLE domicilio_visit_history (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 appointment_id INTEGER NOT NULL,
 business_id INTEGER NOT NULL,
 visit_version INTEGER NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('en_route','arrived')),
 changed_by INTEGER NOT NULL,
 changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(appointment_id,visit_version,state),
 FOREIGN KEY(appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE
);
CREATE INDEX ix_domicilio_visit_history_business ON domicilio_visit_history(business_id,appointment_id,changed_at);
