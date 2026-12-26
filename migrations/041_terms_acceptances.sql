-- Auditable versioned acceptance of Terms and Conditions (SQLite)
CREATE TABLE IF NOT EXISTS terms_acceptances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    business_id INTEGER NULL,
    appointment_id INTEGER NULL,
    terms_version TEXT NOT NULL,
    privacy_version TEXT NOT NULL,
    channel TEXT NOT NULL,
    accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ip_address TEXT NULL,
    user_agent TEXT NULL
);

CREATE INDEX IF NOT EXISTS idx_terms_acceptances_business_subject
    ON terms_acceptances (business_id, subject_type, accepted_at);

CREATE INDEX IF NOT EXISTS idx_terms_acceptances_appointment
    ON terms_acceptances (appointment_id);
