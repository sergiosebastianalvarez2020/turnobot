-- Match the boolean adaptation used by PgConnectionProxy for enabled fields.
-- Preserve existing preference values without rewriting migration 037.
ALTER TABLE domicilio_confirmation_settings DROP CONSTRAINT domicilio_confirmation_settings_enabled_check;
ALTER TABLE domicilio_confirmation_settings ALTER COLUMN enabled DROP DEFAULT;
ALTER TABLE domicilio_confirmation_settings ALTER COLUMN enabled TYPE BOOLEAN USING (enabled <> 0);
ALTER TABLE domicilio_confirmation_settings ALTER COLUMN enabled SET DEFAULT FALSE;
