CREATE TABLE billing_payment_instructions (
    method TEXT PRIMARY KEY CHECK (method IN ('cash', 'bank_transfer', 'mercado_pago_manual', 'other')),
    instructions TEXT NOT NULL CHECK (length(trim(instructions)) BETWEEN 1 AND 2000)
);

CREATE TABLE subscription_commercial_requests (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id),
    requested_by BIGINT NOT NULL REFERENCES users(id),
    request_kind TEXT NOT NULL CHECK (request_kind IN ('renewal', 'plan_change', 'cancellation')),
    details TEXT NOT NULL CHECK (length(details) <= 1000),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX ux_subscription_commercial_requests_pending
    ON subscription_commercial_requests (business_id, request_kind) WHERE reviewed_at IS NULL;
