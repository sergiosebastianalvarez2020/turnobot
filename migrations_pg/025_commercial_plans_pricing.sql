CREATE TABLE commercial_plans (
    id BIGSERIAL PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'archived')),
    available_for_new BOOLEAN NOT NULL DEFAULT TRUE,
    display_order INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'ARS' CHECK (currency = 'ARS'),
    current_version_id BIGINT,
    created_by_platform_user_id BIGINT REFERENCES platform_users(id) ON DELETE SET NULL,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    archived_at TIMESTAMPTZ
);

CREATE TABLE commercial_plan_versions (
    id BIGSERIAL PRIMARY KEY,
    plan_id BIGINT NOT NULL REFERENCES commercial_plans(id) ON DELETE RESTRICT,
    version_number INTEGER NOT NULL CHECK (version_number >= 1),
    billing_period TEXT NOT NULL CHECK (billing_period IN ('monthly', 'quarterly', 'semiannual', 'annual')),
    price_cents BIGINT NOT NULL CHECK (price_cents >= 0),
    setup_fee_cents BIGINT NOT NULL DEFAULT 0 CHECK (setup_fee_cents >= 0),
    trial_days INTEGER NOT NULL DEFAULT 0 CHECK (trial_days >= 0 AND trial_days <= 365),
    service_mode TEXT NOT NULL DEFAULT 'self_service' CHECK (service_mode IN ('self_service', 'assisted', 'hybrid')),
    features_json TEXT NOT NULL,
    effective_from TIMESTAMPTZ NOT NULL,
    effective_until TIMESTAMPTZ,
    change_reason TEXT NOT NULL DEFAULT '',
    changed_by_platform_user_id BIGINT REFERENCES platform_users(id) ON DELETE SET NULL,
    changed_by_email TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (plan_id, version_number)
);

CREATE TABLE commercial_promotions (
    id BIGSERIAL PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    plan_id BIGINT REFERENCES commercial_plans(id) ON DELETE RESTRICT,
    discount_type TEXT NOT NULL CHECK (discount_type IN ('percentage', 'fixed_amount', 'setup_fee_waiver', 'custom_trial')),
    discount_bps INTEGER CHECK (discount_bps IS NULL OR (discount_bps > 0 AND discount_bps <= 10000)),
    discount_cents BIGINT CHECK (discount_cents IS NULL OR discount_cents > 0),
    bonus_trial_days INTEGER CHECK (bonus_trial_days IS NULL OR (bonus_trial_days >= 0 AND bonus_trial_days <= 365)),
    waive_setup_fee BOOLEAN NOT NULL DEFAULT FALSE,
    stackable BOOLEAN NOT NULL DEFAULT FALSE,
    priority INTEGER NOT NULL DEFAULT 100 CHECK (priority >= 1 AND priority <= 1000),
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'archived')),
    created_by_platform_user_id BIGINT REFERENCES platform_users(id) ON DELETE SET NULL,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE commercial_business_conditions (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    plan_id BIGINT REFERENCES commercial_plans(id) ON DELETE RESTRICT,
    condition_type TEXT NOT NULL CHECK (condition_type IN ('special_price', 'percentage_discount', 'fixed_discount', 'setup_fee_waiver', 'custom_trial')),
    special_price_cents BIGINT CHECK (special_price_cents IS NULL OR special_price_cents >= 0),
    discount_bps INTEGER CHECK (discount_bps IS NULL OR (discount_bps > 0 AND discount_bps <= 10000)),
    discount_cents BIGINT CHECK (discount_cents IS NULL OR discount_cents > 0),
    waive_setup_fee BOOLEAN NOT NULL DEFAULT FALSE,
    custom_trial_days INTEGER CHECK (custom_trial_days IS NULL OR (custom_trial_days >= 0 AND custom_trial_days <= 365)),
    notes TEXT NOT NULL DEFAULT '',
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'archived')),
    created_by_platform_user_id BIGINT REFERENCES platform_users(id) ON DELETE SET NULL,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_commercial_plans_status_order ON commercial_plans(status, display_order, id);
CREATE INDEX idx_commercial_plan_versions_plan ON commercial_plan_versions(plan_id, version_number DESC);
CREATE INDEX idx_commercial_promotions_status_dates ON commercial_promotions(status, starts_at, ends_at);
CREATE INDEX idx_commercial_business_conditions_biz ON commercial_business_conditions(business_id, status, starts_at, ends_at);
