CREATE TABLE business_subscriptions (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    plan_id BIGINT NOT NULL REFERENCES commercial_plans(id) ON DELETE RESTRICT,
    plan_version_id BIGINT NOT NULL REFERENCES commercial_plan_versions(id) ON DELETE RESTRICT,
    promotion_id BIGINT REFERENCES commercial_promotions(id) ON DELETE SET NULL,
    business_condition_id BIGINT REFERENCES commercial_business_conditions(id) ON DELETE SET NULL,
    commercial_status TEXT NOT NULL CHECK (
        commercial_status IN ('trialing', 'active', 'past_due', 'expired', 'canceled')
    ),
    operational_status TEXT NOT NULL DEFAULT 'enabled' CHECK (
        operational_status IN ('enabled', 'grace', 'restricted', 'suspended')
    ),
    plan_code_snapshot TEXT NOT NULL,
    plan_name_snapshot TEXT NOT NULL,
    version_number_snapshot INTEGER NOT NULL CHECK (version_number_snapshot >= 1),
    currency TEXT NOT NULL DEFAULT 'ARS' CHECK (currency = 'ARS'),
    billing_period TEXT NOT NULL CHECK (
        billing_period IN ('monthly', 'quarterly', 'semiannual', 'annual')
    ),
    service_mode TEXT NOT NULL CHECK (
        service_mode IN ('self_service', 'assisted', 'hybrid')
    ),
    base_price_cents BIGINT NOT NULL CHECK (base_price_cents >= 0),
    effective_price_cents BIGINT NOT NULL CHECK (effective_price_cents >= 0),
    base_setup_fee_cents BIGINT NOT NULL DEFAULT 0 CHECK (base_setup_fee_cents >= 0),
    effective_setup_fee_cents BIGINT NOT NULL DEFAULT 0 CHECK (effective_setup_fee_cents >= 0),
    trial_days_snapshot INTEGER NOT NULL DEFAULT 0 CHECK (
        trial_days_snapshot >= 0 AND trial_days_snapshot <= 365
    ),
    features_snapshot_json TEXT NOT NULL,
    applied_rules_json TEXT NOT NULL DEFAULT '[]',
    billing_anchor_day INTEGER NOT NULL CHECK (
        billing_anchor_day >= 1 AND billing_anchor_day <= 31
    ),
    started_at TIMESTAMPTZ NOT NULL,
    trial_starts_at TIMESTAMPTZ,
    trial_ends_at TIMESTAMPTZ,
    current_period_start TIMESTAMPTZ,
    current_period_end TIMESTAMPTZ,
    expired_at TIMESTAMPTZ,
    canceled_at TIMESTAMPTZ,
    cancel_reason TEXT NOT NULL DEFAULT '',
    renewal_count INTEGER NOT NULL DEFAULT 0 CHECK (renewal_count >= 0),
    idempotency_key TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_by_platform_user_id BIGINT REFERENCES platform_users(id) ON DELETE SET NULL,
    created_by_email TEXT NOT NULL DEFAULT '',
    updated_by_platform_user_id BIGINT REFERENCES platform_users(id) ON DELETE SET NULL,
    updated_by_email TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (business_id, idempotency_key)
);

CREATE UNIQUE INDEX idx_business_subscriptions_one_current
    ON business_subscriptions(business_id)
    WHERE commercial_status != 'canceled';

CREATE INDEX idx_business_subscriptions_status
    ON business_subscriptions(commercial_status, operational_status, current_period_end);

CREATE INDEX idx_business_subscriptions_biz_created
    ON business_subscriptions(business_id, id DESC);

CREATE TABLE subscription_events (
    id BIGSERIAL PRIMARY KEY,
    subscription_id BIGINT NOT NULL REFERENCES business_subscriptions(id) ON DELETE RESTRICT,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    event_type TEXT NOT NULL CHECK (
        event_type IN (
            'created',
            'plan_changed',
            'renewed',
            'expired',
            'reactivated',
            'canceled',
            'operational_status_changed'
        )
    ),
    idempotency_key TEXT NOT NULL,
    from_commercial_status TEXT NOT NULL DEFAULT '',
    to_commercial_status TEXT NOT NULL,
    from_operational_status TEXT NOT NULL DEFAULT '',
    to_operational_status TEXT NOT NULL,
    plan_version_id BIGINT NOT NULL REFERENCES commercial_plan_versions(id) ON DELETE RESTRICT,
    currency TEXT NOT NULL DEFAULT 'ARS' CHECK (currency = 'ARS'),
    effective_price_cents BIGINT NOT NULL CHECK (effective_price_cents >= 0),
    effective_setup_fee_cents BIGINT NOT NULL DEFAULT 0 CHECK (effective_setup_fee_cents >= 0),
    billing_period TEXT NOT NULL CHECK (
        billing_period IN ('monthly', 'quarterly', 'semiannual', 'annual')
    ),
    features_snapshot_json TEXT NOT NULL,
    applied_rules_json TEXT NOT NULL DEFAULT '[]',
    period_start TIMESTAMPTZ,
    period_end TIMESTAMPTZ,
    reason TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    actor_platform_user_id BIGINT REFERENCES platform_users(id) ON DELETE SET NULL,
    actor_email TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (subscription_id, event_type, idempotency_key)
);

CREATE INDEX idx_subscription_events_sub
    ON subscription_events(subscription_id, id DESC);

CREATE INDEX idx_subscription_events_biz
    ON subscription_events(business_id, id DESC);
