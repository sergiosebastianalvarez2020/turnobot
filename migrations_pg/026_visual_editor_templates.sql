CREATE TABLE business_visual_drafts (
    business_id BIGINT PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
    visual_config TEXT NOT NULL,
    presentation TEXT NOT NULL,
    updated_by BIGINT NOT NULL REFERENCES platform_users(id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE business_public_presentation (
    business_id BIGINT PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
    presentation TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE business_visual_versions (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    visual_config TEXT NOT NULL,
    presentation TEXT NOT NULL,
    published_by BIGINT NOT NULL REFERENCES platform_users(id),
    published_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id, version)
);
CREATE INDEX idx_visual_versions_business ON business_visual_versions(business_id, version);

CREATE TABLE business_templates (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    payload TEXT NOT NULL,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    created_by BIGINT NOT NULL REFERENCES platform_users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(category, name)
);

CREATE TABLE business_template_applications (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id),
    template_id BIGINT NOT NULL REFERENCES business_templates(id),
    request_key TEXT NOT NULL,
    applied_by BIGINT NOT NULL REFERENCES platform_users(id),
    applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id, request_key)
);
