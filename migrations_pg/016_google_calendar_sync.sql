ALTER TABLE google_calendar_connections ADD COLUMN generation TEXT NOT NULL DEFAULT '';
ALTER TABLE google_calendar_connections ADD COLUMN sync_enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE google_calendar_connections ADD COLUMN last_sync_at TEXT;
ALTER TABLE google_calendar_connections ADD COLUMN sync_error TEXT;
UPDATE google_calendar_connections SET sync_enabled = 0, sync_error = 'reconnect_required'
WHERE generation = '';
CREATE TABLE google_calendar_outbox (
    business_id BIGINT NOT NULL REFERENCES businesses(id),
    appointment_id BIGINT NOT NULL,
    generation TEXT NOT NULL,
    calendar_id TEXT,
    event_id TEXT,
    revision BIGINT NOT NULL DEFAULT 1,
    attempts INTEGER NOT NULL DEFAULT 0,
    due_at BIGINT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sent','failed')),
    PRIMARY KEY (business_id, appointment_id, generation)
);
CREATE INDEX google_calendar_outbox_due ON google_calendar_outbox(status, due_at);

CREATE FUNCTION google_calendar_queue_appointment() RETURNS trigger
LANGUAGE plpgsql AS $calendar$
BEGIN
    IF TG_OP = 'DELETE' THEN

    INSERT INTO google_calendar_outbox (business_id, appointment_id, generation)
    SELECT OLD.business_id, OLD.id, generation
    FROM google_calendar_connections
    WHERE business_id = OLD.business_id AND generation <> ''
    ON CONFLICT (business_id, appointment_id, generation) DO UPDATE
    SET revision = google_calendar_outbox.revision + 1,
        status = 'queued', attempts = 0, due_at = 0;

        RETURN OLD;
    END IF;

    INSERT INTO google_calendar_outbox (business_id, appointment_id, generation)
    SELECT NEW.business_id, NEW.id, generation
    FROM google_calendar_connections
    WHERE business_id = NEW.business_id AND generation <> ''
    ON CONFLICT (business_id, appointment_id, generation) DO UPDATE
    SET revision = google_calendar_outbox.revision + 1,
        status = 'queued', attempts = 0, due_at = 0;

    RETURN NEW;
END;
$calendar$;
CREATE TRIGGER google_calendar_appointment_write
AFTER INSERT OR UPDATE OF status, appointment_date, appointment_time, appointment_end, duration, resource_id, service OR DELETE ON appointments
FOR EACH ROW EXECUTE FUNCTION google_calendar_queue_appointment();
