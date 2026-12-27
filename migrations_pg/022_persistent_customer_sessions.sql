CREATE TABLE customer_identity_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    document TEXT NOT NULL
);
ALTER TABLE customer_sessions ADD COLUMN device_id BIGINT REFERENCES trusted_devices(id) ON DELETE CASCADE;
ALTER TABLE customer_sessions ADD COLUMN authenticated_at TIMESTAMPTZ;
ALTER TABLE contact_verifications ADD COLUMN session_issued_at TIMESTAMPTZ;
CREATE INDEX idx_customer_sessions_device ON customer_sessions(device_id);
CREATE INDEX idx_contact_verifications_throttle ON contact_verifications(channel,destination_normalized,created_at);
