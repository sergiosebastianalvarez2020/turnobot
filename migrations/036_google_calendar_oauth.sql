BEGIN;
-- Un intento de Google Calendar pendiente por sesión. Sin códigos ni tokens en claro.
ALTER TABLE sessions ADD COLUMN google_oauth_state_hash TEXT;
ALTER TABLE sessions ADD COLUMN google_oauth_expires_at BIGINT;
COMMIT;
