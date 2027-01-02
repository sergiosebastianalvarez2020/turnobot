-- DOM-07.2: respuesta previa del cliente, separada del avance operativo DOM-04.
CREATE TABLE domicilio_visit_confirmations (
 appointment_id INTEGER PRIMARY KEY,
 business_id INTEGER NOT NULL,
 customer_id INTEGER NOT NULL,
 appointment_date TEXT NOT NULL,
 appointment_time TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','confirmed')),
 requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 responded_at TEXT,
 FOREIGN KEY(appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE,
 FOREIGN KEY(customer_id) REFERENCES customers(id) ON DELETE CASCADE
);
CREATE INDEX ix_domicilio_visit_confirmations_business_status
 ON domicilio_visit_confirmations(business_id,status,appointment_date,appointment_time);
