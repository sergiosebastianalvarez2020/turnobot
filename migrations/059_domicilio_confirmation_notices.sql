-- DOM-07.2: opt-in confirmation reminders. No automatic cancellation.
CREATE TABLE domicilio_confirmation_settings (
 business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
 enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
 advance_minutes INTEGER NOT NULL DEFAULT 1440 CHECK(advance_minutes BETWEEN 15 AND 10080),
 channel TEXT NOT NULL DEFAULT 'none' CHECK(channel IN ('none','email','whatsapp_manual','both')),
 revision TEXT NOT NULL,
 updated_by INTEGER,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE domicilio_visit_confirmations ADD COLUMN notice_key TEXT NOT NULL DEFAULT '';
