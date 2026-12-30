CREATE TABLE business_visual_drafts (
    business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
    visual_config TEXT NOT NULL,
    presentation TEXT NOT NULL,
    updated_by INTEGER NOT NULL REFERENCES platform_users(id),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE business_public_presentation (
    business_id INTEGER PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
    presentation TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE business_visual_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    visual_config TEXT NOT NULL,
    presentation TEXT NOT NULL,
    published_by INTEGER NOT NULL REFERENCES platform_users(id),
    published_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id, version)
);
CREATE INDEX idx_visual_versions_business ON business_visual_versions(business_id, version);

CREATE TABLE business_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    payload TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER NOT NULL REFERENCES platform_users(id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(category, name)
);

CREATE TABLE business_template_applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    template_id INTEGER NOT NULL REFERENCES business_templates(id),
    request_key TEXT NOT NULL,
    applied_by INTEGER NOT NULL REFERENCES platform_users(id),
    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id, request_key)
);
