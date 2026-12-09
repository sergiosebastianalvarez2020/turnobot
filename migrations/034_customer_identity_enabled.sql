-- ============================================================
-- FASE 2A - IDENTIDAD CONFIGURABLE POR COMERCIO (SQLite)
-- ============================================================
--
-- Agrega la columna customer_identity_enabled a business_settings para que
-- cada administrador decida independientemente si habilita Identidad TurnoBot.
--
-- - Default FALSE: todos los comercios existentes y nuevos empiezan con la
--   función DESACTIVADA.
-- - Solo un administrador autorizado (business_user con rol adecuado) puede
--   modificarla vía panel admin futuro; la modificación se audita en audit_log.
-- - El nivel de seguridad (customer_security_level) es INDEPENDIENTE:
--   cambiar el nivel NO activa la identidad; la identidad solo tiene efecto
--   cuando customer_identity_enabled = TRUE.
-- - Cuando FALSE: se mantiene el sistema actual de reservas sin cambios
--   (nivel 1 comportamiento: token por turno, sin verificación global).
-- - Cuando TRUE: permite reconocer clientes globales, flujo de consentimiento,
--   aplicar nivel configurado, dispositivos confiables, etc.
-- - Al desactivar: NO se borran perfiles globales, clientes, turnos, historiales,
--   consentimientos ni auditorías. Solo se impiden NUEVAS operaciones de identidad
--   para ese comercio.
--
-- Fecha: 2026-12-09.

PRAGMA foreign_keys = OFF;
BEGIN IMMEDIATE;

-- Columna de activación por comercio
ALTER TABLE business_settings ADD COLUMN customer_identity_enabled INTEGER
    NOT NULL DEFAULT 0
    CHECK (customer_identity_enabled IN (0, 1));

-- Índice para consultas frecuentes de comercios con identidad habilitada
CREATE INDEX IF NOT EXISTS idx_business_settings_identity_enabled
ON business_settings (customer_identity_enabled)
WHERE customer_identity_enabled = 1;

COMMIT;
PRAGMA foreign_keys = ON;