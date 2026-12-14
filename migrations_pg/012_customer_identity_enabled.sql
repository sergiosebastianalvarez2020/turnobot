-- ============================================================
-- FASE 2A - IDENTIDAD CONFIGURABLE POR COMERCIO (PostgreSQL)
-- ============================================================
--
-- Espejo funcional de migrations/034_customer_identity_enabled.sql.
-- Se aplica con el runner versionado (scripts/migrate_pg.py /
-- database.pg_migrator), NO con el bootstrap de la aplicacion.
--
-- Agrega customer_identity_enabled BOOLEAN NOT NULL DEFAULT FALSE a
-- business_settings. Ver migración SQLite para detalles de comportamiento.
--
-- Fecha: 2026-12-09.

BEGIN;

ALTER TABLE business_settings ADD COLUMN IF NOT EXISTS customer_identity_enabled BOOLEAN
    NOT NULL DEFAULT FALSE;

CREATE INDEX IF NOT EXISTS idx_business_settings_identity_enabled
ON business_settings (customer_identity_enabled)
WHERE customer_identity_enabled = TRUE;

COMMIT;