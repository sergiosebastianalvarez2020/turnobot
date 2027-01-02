-- DOM-03: cobertura y copia historica de la reserva domiciliaria.
CREATE UNIQUE INDEX IF NOT EXISTS ux_appointments_id_business ON appointments(id,business_id);
CREATE TABLE domicilio_pricing (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id INTEGER NOT NULL UNIQUE REFERENCES businesses(id) ON DELETE CASCADE,
 tariff_mode TEXT NOT NULL DEFAULT 'zone' CHECK(tariff_mode IN ('free','fixed','zone')),
 fixed_fee_cents INTEGER NOT NULL DEFAULT 0 CHECK(fixed_fee_cents BETWEEN 0 AND 100000000),
 currency TEXT NOT NULL DEFAULT 'ARS' CHECK(length(currency)=3)
);
CREATE TABLE domicilio_zones (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
 locality TEXT NOT NULL,
 name TEXT NOT NULL,
 fee_cents INTEGER NOT NULL DEFAULT 0 CHECK(fee_cents BETWEEN 0 AND 100000000),
 currency TEXT NOT NULL DEFAULT 'ARS' CHECK(length(currency)=3),
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 UNIQUE(id,business_id), UNIQUE(business_id,locality,name)
);
CREATE INDEX ix_domicilio_zones_lookup ON domicilio_zones(business_id,active,locality,name);
CREATE TABLE domicilio_appointment_details (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 appointment_id INTEGER NOT NULL UNIQUE,
 business_id INTEGER NOT NULL,
 zone_id INTEGER,
 zone_name TEXT NOT NULL,
 locality TEXT NOT NULL,
 location_encrypted TEXT,
 service_cents INTEGER NOT NULL CHECK(service_cents>=0),
 travel_cents INTEGER NOT NULL CHECK(travel_cents>=0),
 total_cents INTEGER NOT NULL CHECK(total_cents=service_cents+travel_cents),
 currency TEXT NOT NULL CHECK(length(currency)=3),
 duration_minutes INTEGER NOT NULL CHECK(duration_minutes>0),
 local_to_domicilio INTEGER NOT NULL,
 domicilio_to_local INTEGER NOT NULL,
 domicilio_to_domicilio INTEGER NOT NULL,
 accepted_at TEXT NOT NULL,
 FOREIGN KEY(appointment_id,business_id) REFERENCES appointments(id,business_id) ON DELETE CASCADE,
 FOREIGN KEY(zone_id,business_id) REFERENCES domicilio_zones(id,business_id)
);
CREATE INDEX ix_domicilio_details_business ON domicilio_appointment_details(business_id,appointment_id);
