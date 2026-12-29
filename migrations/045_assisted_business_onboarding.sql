ALTER TABLE services ADD COLUMN description TEXT NOT NULL DEFAULT '';

CREATE TABLE business_onboarding (
    business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
    creation_key TEXT UNIQUE,
    mode TEXT NOT NULL DEFAULT 'assisted' CHECK (mode IN ('assisted', 'self')),
    current_step INTEGER NOT NULL DEFAULT 1 CHECK (current_step BETWEEN 1 AND 7),
    invite_on_publish INTEGER NOT NULL DEFAULT 1,
    responsible_name TEXT NOT NULL DEFAULT '',
    locality TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    contact_email TEXT NOT NULL DEFAULT '',
    contact_phone TEXT NOT NULL DEFAULT '',
    commercial_reviewed INTEGER NOT NULL DEFAULT 0,
    hours_reviewed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
