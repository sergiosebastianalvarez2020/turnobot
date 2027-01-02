CREATE TABLE domicilio_group_settings (
 business_id BIGINT PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
 enabled BOOLEAN NOT NULL DEFAULT FALSE,
 max_participants INTEGER NOT NULL DEFAULT 5 CHECK(max_participants BETWEEN 2 AND 10),
 updated_by BIGINT,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE domicilio_group_bookings (
 id BIGSERIAL PRIMARY KEY,
 business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
 appointment_id BIGINT NOT NULL UNIQUE,
 participant_count INTEGER NOT NULL CHECK(participant_count BETWEEN 2 AND 10),
 service_total_cents BIGINT NOT NULL CHECK(service_total_cents>=0),
 travel_cents BIGINT NOT NULL CHECK(travel_cents>=0),
 currency TEXT NOT NULL CHECK(length(currency)=3),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 UNIQUE(id,business_id),
 FOREIGN KEY(appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE
);
CREATE TABLE domicilio_group_participants (
 id BIGSERIAL PRIMARY KEY,
 group_id BIGINT NOT NULL,
 business_id BIGINT NOT NULL,
 position INTEGER NOT NULL CHECK(position>=0),
 service_id BIGINT NOT NULL,
 service_name TEXT NOT NULL,
 duration INTEGER NOT NULL CHECK(duration>0),
 service_cents BIGINT NOT NULL CHECK(service_cents>=0),
 start_time TIME NOT NULL,
 end_time TIME NOT NULL,
 UNIQUE(group_id,position),
 FOREIGN KEY(group_id,business_id) REFERENCES domicilio_group_bookings(id,business_id) ON DELETE CASCADE,
 FOREIGN KEY(service_id,business_id) REFERENCES services(id,business_id)
);
CREATE INDEX ix_domicilio_group_business ON domicilio_group_bookings(business_id,appointment_id);
