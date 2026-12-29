CREATE TABLE platform_delegations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform_user_id INTEGER NOT NULL REFERENCES platform_users(id),
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    token_hash TEXT NOT NULL UNIQUE,
    platform_session_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_platform_delegations_business ON platform_delegations(business_id);
