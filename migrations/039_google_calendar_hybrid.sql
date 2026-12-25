CREATE UNIQUE INDEX resources_business_identity ON resources(business_id, id);
CREATE TABLE google_calendar_hybrid (
    business_id BIGINT PRIMARY KEY REFERENCES businesses(id),
    resource_id BIGINT NOT NULL,
    revision BIGINT NOT NULL DEFAULT 1,
    connection_generation TEXT NOT NULL,
    due_at BIGINT NOT NULL DEFAULT 0,
    manual_after BIGINT NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    cached_generation TEXT,
    window_start BIGINT,
    window_end BIGINT,
    fresh_until BIGINT NOT NULL DEFAULT 0,
    last_success BIGINT,
    sync_error TEXT,
    FOREIGN KEY (business_id, resource_id) REFERENCES resources(business_id, id)
);
CREATE INDEX google_calendar_hybrid_due ON google_calendar_hybrid(due_at);
CREATE TABLE google_calendar_busy (
    business_id BIGINT NOT NULL REFERENCES google_calendar_hybrid(business_id) ON DELETE CASCADE,
    starts_at BIGINT NOT NULL,
    ends_at BIGINT NOT NULL CHECK (ends_at > starts_at),
    PRIMARY KEY (business_id, starts_at, ends_at)
);

CREATE TRIGGER google_calendar_hybrid_disconnect AFTER DELETE ON google_calendar_connections
BEGIN
    UPDATE google_calendar_hybrid SET revision = revision + 1, connection_generation = '', cached_generation = NULL,
        fresh_until = 0, last_success = NULL, sync_error = NULL, due_at = 0, attempts = 0
    WHERE business_id = OLD.business_id;
    DELETE FROM google_calendar_busy WHERE business_id = OLD.business_id;
END;

CREATE TRIGGER google_calendar_hybrid_account AFTER UPDATE OF generation ON google_calendar_connections
WHEN OLD.generation <> NEW.generation
BEGIN
    UPDATE google_calendar_hybrid SET revision = revision + 1, connection_generation = '', cached_generation = NULL,
        fresh_until = 0, last_success = NULL, sync_error = NULL, due_at = 0, attempts = 0
    WHERE business_id = NEW.business_id;
    DELETE FROM google_calendar_busy WHERE business_id = NEW.business_id;
END;

CREATE INDEX google_calendar_outbox_event_lookup ON google_calendar_outbox(business_id, calendar_id, event_id);
