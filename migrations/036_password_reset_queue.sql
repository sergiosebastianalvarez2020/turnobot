BEGIN IMMEDIATE;

CREATE TABLE password_reset_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email_digest TEXT NOT NULL,
    payload_encrypted TEXT,
    token_hash TEXT,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'processing', 'sent', 'discarded', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL,
    next_retry_at TEXT,
    claimed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX idx_password_reset_queue_due
    ON password_reset_queue (status, next_retry_at, id);
CREATE INDEX idx_password_reset_queue_email
    ON password_reset_queue (email_digest, id);

COMMIT;
