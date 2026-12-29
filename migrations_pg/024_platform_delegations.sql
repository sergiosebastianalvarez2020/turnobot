CREATE TABLE platform_delegations (
    id BIGSERIAL PRIMARY KEY,
    platform_user_id BIGINT NOT NULL REFERENCES platform_users(id),
    business_id BIGINT NOT NULL REFERENCES businesses(id),
    token_hash TEXT NOT NULL UNIQUE,
    platform_session_hash TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_platform_delegations_business ON platform_delegations(business_id);
