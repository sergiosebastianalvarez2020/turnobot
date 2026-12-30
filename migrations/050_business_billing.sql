-- A-15.7: cobros manuales, pagos, constancias y auditoria financiera.
-- Integridad multi-tenant reforzada en base con FKs compuestas (id, business_id).

CREATE UNIQUE INDEX IF NOT EXISTS ux_business_subscriptions_id_business
    ON business_subscriptions(id, business_id);

CREATE UNIQUE INDEX IF NOT EXISTS ux_subscription_events_id_business
    ON subscription_events(id, business_id);

CREATE TABLE billing_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    initial_setup_policy TEXT NOT NULL DEFAULT 'direct_only' CHECK (
        initial_setup_policy IN ('direct_only', 'direct_and_trial', 'waived')
    ),
    duplicate_window_days INTEGER NOT NULL DEFAULT 3 CHECK (
        duplicate_window_days BETWEEN 0 AND 30
    ),
    updated_by_platform_user_id INTEGER,
    updated_by_email TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT OR IGNORE INTO billing_settings (id) VALUES (1);

CREATE TABLE billing_charges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    subscription_id INTEGER,
    source_subscription_event_id INTEGER,
    charge_type TEXT NOT NULL CHECK (
        charge_type IN ('period', 'initial_setup', 'manual_exception')
    ),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'partial', 'paid', 'written_off', 'settled', 'void')
    ),
    currency TEXT NOT NULL DEFAULT 'ARS' CHECK (currency = 'ARS'),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 1 AND 99999999999),
    plan_version_id INTEGER REFERENCES commercial_plan_versions(id) ON DELETE RESTRICT,
    plan_code_snapshot TEXT NOT NULL DEFAULT '',
    plan_name_snapshot TEXT NOT NULL DEFAULT '',
    version_number_snapshot INTEGER,
    billing_period TEXT,
    source_snapshot_json TEXT NOT NULL DEFAULT '{}',
    period_start TEXT,
    period_end TEXT,
    service_started_at TEXT,
    due_at TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) >= 1),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by_platform_user_id INTEGER,
    created_by_email TEXT NOT NULL DEFAULT '',
    voided_at TEXT,
    voided_by_platform_user_id INTEGER,
    voided_by_email TEXT,
    void_reason TEXT,
    UNIQUE (business_id, idempotency_key),
    UNIQUE (id, business_id),
    CONSTRAINT fk_billing_charges_subscription
        FOREIGN KEY (subscription_id, business_id)
        REFERENCES business_subscriptions(id, business_id) ON DELETE RESTRICT,
    CONSTRAINT fk_billing_charges_source_event
        FOREIGN KEY (source_subscription_event_id, business_id)
        REFERENCES subscription_events(id, business_id) ON DELETE RESTRICT,
    CONSTRAINT ck_billing_charges_type_coherence CHECK (
        (charge_type = 'period'
            AND subscription_id IS NOT NULL
            AND source_subscription_event_id IS NOT NULL
            AND plan_version_id IS NOT NULL
            AND period_start IS NOT NULL
            AND period_end IS NOT NULL
            AND period_end > period_start
            AND service_started_at IS NULL
            AND due_at IS NOT NULL)
        OR (charge_type = 'initial_setup'
            AND subscription_id IS NOT NULL
            AND source_subscription_event_id IS NOT NULL
            AND plan_version_id IS NOT NULL
            AND period_start IS NULL
            AND period_end IS NULL
            AND service_started_at IS NOT NULL
            AND due_at IS NOT NULL)
        OR (charge_type = 'manual_exception'
            AND period_start IS NULL
            AND period_end IS NULL
            AND service_started_at IS NULL
            AND plan_version_id IS NULL
            AND due_at IS NOT NULL
            AND length(trim(reason)) >= 3)
    ),
    CONSTRAINT ck_billing_charges_void CHECK (
        (status = 'void' AND voided_at IS NOT NULL
            AND length(trim(coalesce(void_reason, ''))) >= 3)
        OR (status != 'void' AND voided_at IS NULL AND void_reason IS NULL)
    )
);

CREATE UNIQUE INDEX ux_billing_charges_period_event
    ON billing_charges(subscription_id, source_subscription_event_id)
    WHERE charge_type = 'period' AND source_subscription_event_id IS NOT NULL;

CREATE UNIQUE INDEX ux_billing_charges_period_range
    ON billing_charges(subscription_id, period_start, period_end)
    WHERE charge_type = 'period';

CREATE UNIQUE INDEX ux_billing_charges_initial_setup
    ON billing_charges(subscription_id)
    WHERE charge_type = 'initial_setup';

CREATE INDEX idx_billing_charges_business_status_due
    ON billing_charges(business_id, status, due_at);

CREATE INDEX idx_billing_charges_business_type_status
    ON billing_charges(business_id, charge_type, status);

CREATE INDEX idx_billing_charges_subscription_created
    ON billing_charges(subscription_id, created_at DESC);

CREATE TABLE billing_setup_fee_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    subscription_id INTEGER NOT NULL,
    trigger_event_id INTEGER,
    outcome TEXT NOT NULL CHECK (outcome IN ('charged', 'waived')),
    waived_reason TEXT CHECK (
        waived_reason IS NULL OR waived_reason IN (
            'contract_zero', 'policy_direct_only', 'policy_waived',
            'trial_not_included', 'manual_waiver'
        )
    ),
    policy_value TEXT NOT NULL CHECK (
        policy_value IN ('direct_only', 'direct_and_trial', 'waived')
    ),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 0 AND 99999999999),
    charge_id INTEGER,
    reason TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) >= 1),
    decided_by_platform_user_id INTEGER,
    decided_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (subscription_id),
    UNIQUE (subscription_id, business_id),
    UNIQUE (business_id, idempotency_key),
    UNIQUE (id, business_id),
    CONSTRAINT fk_billing_setup_subscription
        FOREIGN KEY (subscription_id, business_id)
        REFERENCES business_subscriptions(id, business_id) ON DELETE RESTRICT,
    CONSTRAINT fk_billing_setup_event
        FOREIGN KEY (trigger_event_id, business_id)
        REFERENCES subscription_events(id, business_id) ON DELETE RESTRICT,
    CONSTRAINT fk_billing_setup_charge
        FOREIGN KEY (charge_id, business_id)
        REFERENCES billing_charges(id, business_id) ON DELETE RESTRICT,
    CONSTRAINT ck_billing_setup_outcome CHECK (
        (outcome = 'charged' AND charge_id IS NOT NULL AND waived_reason IS NULL)
        OR (outcome = 'waived' AND charge_id IS NULL AND waived_reason IS NOT NULL)
    ),
    CONSTRAINT ck_billing_setup_manual_reason CHECK (
        waived_reason != 'manual_waiver' OR length(trim(reason)) >= 3
    )
);

CREATE UNIQUE INDEX ux_billing_setup_charge_id
    ON billing_setup_fee_decisions(charge_id)
    WHERE charge_id IS NOT NULL;

CREATE TABLE billing_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    status TEXT NOT NULL CHECK (
        status IN ('pending', 'confirmed', 'rejected', 'voided')
    ),
    confirmation_mode TEXT NOT NULL CHECK (
        confirmation_mode IN ('two_step', 'one_step')
    ),
    currency TEXT NOT NULL DEFAULT 'ARS' CHECK (currency = 'ARS'),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 1 AND 99999999999),
    paid_at TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN ('cash', 'bank_transfer', 'mercado_pago_manual', 'other')),
    external_reference TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) >= 1),
    duplicate_check_json TEXT NOT NULL DEFAULT '{}',
    duplicate_acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_acknowledged IN (0, 1)),
    duplicate_ack_reason TEXT NOT NULL DEFAULT '',
    registered_by_platform_user_id INTEGER NOT NULL,
    registered_by_email TEXT NOT NULL DEFAULT '',
    registered_at TEXT NOT NULL,
    confirmed_by_platform_user_id INTEGER,
    confirmed_by_email TEXT,
    confirmed_at TEXT,
    rejected_by_platform_user_id INTEGER,
    rejected_by_email TEXT,
    rejected_at TEXT,
    reject_reason TEXT,
    voided_by_platform_user_id INTEGER,
    voided_by_email TEXT,
    voided_at TEXT,
    void_reason TEXT,
    UNIQUE (business_id, idempotency_key),
    UNIQUE (id, business_id),
    CONSTRAINT ck_billing_payments_state CHECK (
        (status = 'confirmed' AND confirmed_at IS NOT NULL
            AND confirmed_by_platform_user_id IS NOT NULL
            AND rejected_at IS NULL AND voided_at IS NULL)
        OR (status = 'pending' AND confirmed_at IS NULL
            AND rejected_at IS NULL AND voided_at IS NULL)
        OR (status = 'rejected' AND rejected_at IS NOT NULL
            AND length(trim(coalesce(reject_reason, ''))) >= 3
            AND confirmed_at IS NULL AND voided_at IS NULL)
        OR (status = 'voided' AND voided_at IS NOT NULL
            AND length(trim(coalesce(void_reason, ''))) >= 3
            AND confirmed_at IS NOT NULL)
    )
);

CREATE INDEX idx_billing_payments_business_status_registered
    ON billing_payments(business_id, status, registered_at DESC);

CREATE INDEX idx_billing_payments_business_amount_paid
    ON billing_payments(business_id, amount_cents, paid_at);

CREATE INDEX idx_billing_payments_business_paid
    ON billing_payments(business_id, paid_at);

CREATE TABLE billing_payment_allocations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    payment_id INTEGER NOT NULL,
    charge_id INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 1 AND 99999999999),
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) >= 1),
    created_by_platform_user_id INTEGER,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (id, business_id),
    UNIQUE (business_id, idempotency_key),
    CONSTRAINT fk_billing_alloc_payment
        FOREIGN KEY (payment_id, business_id)
        REFERENCES billing_payments(id, business_id) ON DELETE RESTRICT,
    CONSTRAINT fk_billing_alloc_charge
        FOREIGN KEY (charge_id, business_id)
        REFERENCES billing_charges(id, business_id) ON DELETE RESTRICT
);

CREATE INDEX idx_billing_alloc_payment ON billing_payment_allocations(payment_id);
CREATE INDEX idx_billing_alloc_charge ON billing_payment_allocations(charge_id);

CREATE TABLE billing_charge_adjustments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    charge_id INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('write_off')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 1 AND 99999999999),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 300),
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) >= 1),
    actor_platform_user_id INTEGER,
    actor_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (business_id, idempotency_key),
    UNIQUE (id, business_id),
    CONSTRAINT fk_billing_adj_charge
        FOREIGN KEY (charge_id, business_id)
        REFERENCES billing_charges(id, business_id) ON DELETE RESTRICT
);

CREATE INDEX idx_billing_adj_charge ON billing_charge_adjustments(charge_id);

CREATE TABLE billing_payment_receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    payment_id INTEGER NOT NULL,
    receipt_code TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    snapshot_sha256 TEXT NOT NULL CHECK (length(snapshot_sha256) = 64),
    issued_at TEXT NOT NULL,
    issued_by_platform_user_id INTEGER,
    issued_by_email TEXT NOT NULL DEFAULT '',
    UNIQUE (payment_id),
    UNIQUE (receipt_code),
    UNIQUE (id, business_id),
    CONSTRAINT fk_billing_receipt_payment
        FOREIGN KEY (payment_id, business_id)
        REFERENCES billing_payments(id, business_id) ON DELETE RESTRICT
);

CREATE TABLE billing_operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER REFERENCES businesses(id) ON DELETE RESTRICT,
    operation_type TEXT NOT NULL CHECK (
        operation_type IN (
            'issue_charges', 'register_payment', 'register_and_confirm_payment',
            'confirm_payment', 'reject_payment', 'void_payment',
            'apply_payment_credit', 'extend_due_date', 'void_charge',
            'write_off_charge', 'create_manual_charge', 'waive_setup_fee',
            'update_settings'
        )
    ),
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) >= 1),
    request_fingerprint TEXT NOT NULL CHECK (length(request_fingerprint) = 64),
    result_json TEXT NOT NULL,
    resource_type TEXT NOT NULL DEFAULT '',
    resource_id INTEGER,
    actor_platform_user_id INTEGER,
    actor_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (business_id, operation_type, idempotency_key),
    UNIQUE (id, business_id),
    CONSTRAINT ck_billing_operations_scope CHECK (
        business_id IS NOT NULL OR operation_type = 'update_settings'
    )
);

CREATE UNIQUE INDEX ux_billing_operations_platform
    ON billing_operations(operation_type, idempotency_key)
    WHERE business_id IS NULL;

CREATE INDEX idx_billing_operations_business_created
    ON billing_operations(business_id, created_at DESC);

CREATE TABLE billing_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE RESTRICT,
    subscription_id INTEGER,
    charge_id INTEGER,
    payment_id INTEGER,
    event_type TEXT NOT NULL CHECK (
        event_type IN (
            'charge_issued', 'charge_voided', 'charge_due_date_changed',
            'charge_written_off', 'charge_status_changed',
            'payment_registered', 'payment_confirmed', 'payment_rejected',
            'payment_voided', 'credit_applied', 'payment_duplicate_flagged',
            'setup_fee_decided'
        )
    ),
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) >= 1),
    currency TEXT CHECK (currency IS NULL OR currency = 'ARS'),
    amount_cents INTEGER CHECK (
        amount_cents IS NULL OR amount_cents BETWEEN 0 AND 99999999999
    ),
    reason TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    occurred_at TEXT NOT NULL,
    actor_platform_user_id INTEGER,
    actor_email TEXT NOT NULL DEFAULT '',
    actor_ip TEXT NOT NULL DEFAULT '',
    UNIQUE (business_id, event_type, idempotency_key),
    UNIQUE (id, business_id),
    CONSTRAINT fk_billing_events_subscription
        FOREIGN KEY (subscription_id, business_id)
        REFERENCES business_subscriptions(id, business_id) ON DELETE RESTRICT,
    CONSTRAINT fk_billing_events_charge
        FOREIGN KEY (charge_id, business_id)
        REFERENCES billing_charges(id, business_id) ON DELETE RESTRICT,
    CONSTRAINT fk_billing_events_payment
        FOREIGN KEY (payment_id, business_id)
        REFERENCES billing_payments(id, business_id) ON DELETE RESTRICT
);

CREATE INDEX idx_billing_events_business_occurred
    ON billing_events(business_id, occurred_at);

CREATE INDEX idx_billing_events_business_id
    ON billing_events(business_id, id DESC);

CREATE INDEX idx_billing_events_charge_id
    ON billing_events(charge_id, id DESC);

CREATE INDEX idx_billing_events_payment_id
    ON billing_events(payment_id, id DESC);

CREATE INDEX idx_billing_events_subscription_id
    ON billing_events(subscription_id, id DESC);
