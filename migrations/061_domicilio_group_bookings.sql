CREATE TABLE domicilio_group_settings (
 business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
 enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
 max_participants INTEGER NOT NULL DEFAULT 5 CHECK(max_participants BETWEEN 2 AND 10),
 updated_by INTEGER,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE domicilio_group_bookings (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
 appointment_id INTEGER NOT NULL UNIQUE,
 participant_count INTEGER NOT NULL CHECK(participant_count BETWEEN 2 AND 10),
 service_total_cents INTEGER NOT NULL CHECK(service_total_cents>=0),
 travel_cents INTEGER NOT NULL CHECK(travel_cents>=0),
 currency TEXT NOT NULL CHECK(length(currency)=3),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(id,business_id),
 FOREIGN KEY(appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE
);
CREATE TABLE domicilio_group_participants (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 group_id INTEGER NOT NULL,
 business_id INTEGER NOT NULL,
 position INTEGER NOT NULL CHECK(position>=0),
 service_id INTEGER NOT NULL,
 service_name TEXT NOT NULL,
 duration INTEGER NOT NULL CHECK(duration>0),
 service_cents INTEGER NOT NULL CHECK(service_cents>=0),
 start_time TEXT NOT NULL,
 end_time TEXT NOT NULL,
 UNIQUE(group_id,position),
 FOREIGN KEY(group_id,business_id) REFERENCES domicilio_group_bookings(id,business_id) ON DELETE CASCADE,
 FOREIGN KEY(service_id,business_id) REFERENCES services(id,business_id)
);
CREATE INDEX ix_domicilio_group_business ON domicilio_group_bookings(business_id,appointment_id);
