CREATE TABLE commercial_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'archived')),
    available_for_new INTEGER NOT NULL DEFAULT 1 CHECK (available_for_new IN (0, 1)),
    display_order INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'ARS' CHECK (currency = 'ARS'),
    current_version_id INTEGER,
    created_by_platform_user_id INTEGER REFERENCES platform_users(id) ON DELETE SET NULL,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    archived_at TEXT
);

CREATE TABLE commercial_plan_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL REFERENCES commercial_plans(id) ON DELETE RESTRICT,
    version_number INTEGER NOT NULL CHECK (version_number >= 1),
    billing_period TEXT NOT NULL CHECK (billing_period IN ('monthly', 'quarterly', 'semiannual', 'annual')),
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    setup_fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (setup_fee_cents >= 0),
    trial_days INTEGER NOT NULL DEFAULT 0 CHECK (trial_days >= 0 AND trial_days <= 365),
    service_mode TEXT NOT NULL DEFAULT 'self_service' CHECK (service_mode IN ('self_service', 'assisted', 'hybrid')),
    features_json TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    effective_until TEXT,
    change_reason TEXT NOT NULL DEFAULT '',
    changed_by_platform_user_id INTEGER REFERENCES platform_users(id) ON DELETE SET NULL,
    changed_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (plan_id, version_number)
);

CREATE TABLE commercial_promotions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    plan_id INTEGER REFERENCES commercial_plans(id) ON DELETE RESTRICT,
    discount_type TEXT NOT NULL CHECK (discount_type IN ('percentage', 'fixed_amount', 'setup_fee_waiver', 'custom_trial')),
    discount_bps INTEGER CHECK (discount_bps IS NULL OR (discount_bps > 0 AND discount_bps <= 10000)),
    discount_cents INTEGER CHECK (discount_cents IS NULL OR discount_cents > 0),
    bonus_trial_days INTEGER CHECK (bonus_trial_days IS NULL OR (bonus_trial_days >= 0 AND bonus_trial_days <= 365)),
    waive_setup_fee INTEGER NOT NULL DEFAULT 0 CHECK (waive_setup_fee IN (0, 1)),
    stackable INTEGER NOT NULL DEFAULT 0 CHECK (stackable IN (0, 1)),
    priority INTEGER NOT NULL DEFAULT 100 CHECK (priority >= 1 AND priority <= 1000),
    starts_at TEXT NOT NULL,
    ends_at TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'archived')),
    created_by_platform_user_id INTEGER REFERENCES platform_users(id) ON DELETE SET NULL,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE commercial_business_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    plan_id INTEGER REFERENCES commercial_plans(id) ON DELETE RESTRICT,
    condition_type TEXT NOT NULL CHECK (condition_type IN ('special_price', 'percentage_discount', 'fixed_discount', 'setup_fee_waiver', 'custom_trial')),
    special_price_cents INTEGER CHECK (special_price_cents IS NULL OR special_price_cents >= 0),
    discount_bps INTEGER CHECK (discount_bps IS NULL OR (discount_bps > 0 AND discount_bps <= 10000)),
    discount_cents INTEGER CHECK (discount_cents IS NULL OR discount_cents > 0),
    waive_setup_fee INTEGER NOT NULL DEFAULT 0 CHECK (waive_setup_fee IN (0, 1)),
    custom_trial_days INTEGER CHECK (custom_trial_days IS NULL OR (custom_trial_days >= 0 AND custom_trial_days <= 365)),
    notes TEXT NOT NULL DEFAULT '',
    starts_at TEXT NOT NULL,
    ends_at TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'archived')),
    created_by_platform_user_id INTEGER REFERENCES platform_users(id) ON DELETE SET NULL,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_commercial_plans_status_order ON commercial_plans(status, display_order, id);
CREATE INDEX idx_commercial_plan_versions_plan ON commercial_plan_versions(plan_id, version_number DESC);
CREATE INDEX idx_commercial_promotions_status_dates ON commercial_promotions(status, starts_at, ends_at);
CREATE INDEX idx_commercial_business_conditions_biz ON commercial_business_conditions(business_id, status, starts_at, ends_at);
