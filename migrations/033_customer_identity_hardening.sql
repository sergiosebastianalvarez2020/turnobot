-- ============================================================
-- FASE 2A - ENDURECIMIENTO DE IDENTIDAD DE CLIENTES (SQLite)
-- ============================================================
--
-- Corrige hallazgos de la auditoria independiente de Fase 2A:
--   A-02  aislamiento de identity_backfill_issues por comercio.
--   A-03  coherencia de estado y prevencion de ciclos en fusiones.
--   A-04  coherencia temporal de verificaciones, sesiones y dispositivos.
--   A-05  purpose de contact_verifications exige customer_id salvo booking.
--   A-07  formato de public_id, hashes y actor_type.
--   A-08  coherencia de business_customers.verified_at.
--   A-09  precedencia documentada de canales personales (helper de aplicacion).
--
-- A-06 (retencion) y A-11 (indices PostgreSQL) se documentan en el informe de
-- auditoria; no se introducen borrados ni bloqueos nuevos en esta migracion.
--
-- Se usan triggers para poder endurecer tablas existentes sin reconstruirlas.
-- Los triggers se evalúan tambien en SQLite con foreign_keys=ON y abortan la
-- sentencia completa (RAISE(ABORT)), sin cambios parciales.
--
-- Fecha: 2026-12-09.

BEGIN IMMEDIATE;

-- ============================================================
-- A-02: identity_backfill_issues debe pertenecer al mismo comercio
-- ============================================================
--
-- Se evaluo una FK compuesta (appointment_id, business_id) -> appointments.
-- En SQLite una FK compuesta ON DELETE SET NULL tambien anularia business_id
-- (NOT NULL) y romperia el borrado de turnos. Se conserva ON DELETE SET NULL
-- sobre appointment_id y se valida la pertenencia con triggers equivalentes
-- en SQLite y PostgreSQL.
CREATE TRIGGER IF NOT EXISTS trg_identity_backfill_issue_tenant_insert
BEFORE INSERT ON identity_backfill_issues
FOR EACH ROW
WHEN NEW.appointment_id IS NOT NULL
 AND NOT EXISTS (
     SELECT 1 FROM appointments a
     WHERE a.id = NEW.appointment_id AND a.business_id = NEW.business_id
 )
BEGIN
    SELECT RAISE(ABORT, 'identity_backfill_issues: appointment_id no pertenece a business_id');
END;

CREATE TRIGGER IF NOT EXISTS trg_identity_backfill_issue_tenant_update
BEFORE UPDATE OF appointment_id, business_id ON identity_backfill_issues
FOR EACH ROW
WHEN NEW.appointment_id IS NOT NULL
 AND NOT EXISTS (
     SELECT 1 FROM appointments a
     WHERE a.id = NEW.appointment_id AND a.business_id = NEW.business_id
 )
BEGIN
    SELECT RAISE(ABORT, 'identity_backfill_issues: appointment_id no pertenece a business_id');
END;

CREATE TRIGGER IF NOT EXISTS trg_appointments_business_immutable_with_issue
BEFORE UPDATE OF business_id ON appointments
FOR EACH ROW
WHEN NEW.business_id <> OLD.business_id
 AND EXISTS (
     SELECT 1 FROM identity_backfill_issues i WHERE i.appointment_id = OLD.id
 )
BEGIN
    SELECT RAISE(ABORT, 'appointments: business_id no puede cambiar con incidencias asociadas');
END;

-- ============================================================
-- A-03: fusiones coherentes y sin ciclos
-- ============================================================
CREATE TRIGGER IF NOT EXISTS trg_customers_merge_state_insert
BEFORE INSERT ON customers
FOR EACH ROW
WHEN (NEW.merged_into_id IS NULL AND NEW.status = 'merged')
  OR (NEW.merged_into_id IS NOT NULL AND NEW.status <> 'merged')
BEGIN
    SELECT RAISE(ABORT, 'customers: status merged y merged_into_id deben ser coherentes');
END;

CREATE TRIGGER IF NOT EXISTS trg_customers_merge_state_update
BEFORE UPDATE OF status, merged_into_id ON customers
FOR EACH ROW
WHEN (NEW.merged_into_id IS NULL AND NEW.status = 'merged')
  OR (NEW.merged_into_id IS NOT NULL AND NEW.status <> 'merged')
BEGIN
    SELECT RAISE(ABORT, 'customers: status merged y merged_into_id deben ser coherentes');
END;

CREATE TRIGGER IF NOT EXISTS trg_customers_merge_cycle_insert
BEFORE INSERT ON customers
FOR EACH ROW
WHEN NEW.merged_into_id IS NOT NULL
 AND EXISTS (
     WITH RECURSIVE chain(id, depth) AS (
         SELECT id, 1 FROM customers WHERE id = NEW.merged_into_id
         UNION ALL
         SELECT c.merged_into_id, chain.depth + 1
         FROM customers c
         JOIN chain ON c.id = chain.id
         WHERE c.merged_into_id IS NOT NULL AND chain.depth < 100
     )
     SELECT 1 FROM chain WHERE id = NEW.id
 )
BEGIN
    SELECT RAISE(ABORT, 'customers: ciclo de fusion detectado');
END;

CREATE TRIGGER IF NOT EXISTS trg_customers_merge_cycle_update
BEFORE UPDATE OF merged_into_id ON customers
FOR EACH ROW
WHEN NEW.merged_into_id IS NOT NULL
 AND EXISTS (
     WITH RECURSIVE chain(id, depth) AS (
         SELECT id, 1 FROM customers WHERE id = NEW.merged_into_id
         UNION ALL
         SELECT c.merged_into_id, chain.depth + 1
         FROM customers c
         JOIN chain ON c.id = chain.id
         WHERE c.merged_into_id IS NOT NULL AND chain.depth < 100
     )
     SELECT 1 FROM chain WHERE id = NEW.id
 )
BEGIN
    SELECT RAISE(ABORT, 'customers: ciclo de fusion detectado');
END;

-- ============================================================
-- A-04: coherencia temporal
-- ============================================================
CREATE TRIGGER IF NOT EXISTS trg_contact_verifications_time_insert
AFTER INSERT ON contact_verifications
FOR EACH ROW
WHEN julianday(NEW.expires_at) <= julianday(NEW.created_at)
  OR (NEW.status = 'consumed' AND NEW.consumed_at IS NULL)
  OR (NEW.status <> 'consumed' AND NEW.consumed_at IS NOT NULL)
  OR (NEW.consumed_at IS NOT NULL
      AND (julianday(NEW.consumed_at) < julianday(NEW.created_at)
           OR julianday(NEW.consumed_at) > julianday(NEW.expires_at)))
BEGIN
    SELECT RAISE(ABORT, 'contact_verifications: fechas o estado temporal incoherente');
END;

CREATE TRIGGER IF NOT EXISTS trg_contact_verifications_time_update
AFTER UPDATE ON contact_verifications
FOR EACH ROW
WHEN julianday(NEW.expires_at) <= julianday(NEW.created_at)
  OR (NEW.status = 'consumed' AND NEW.consumed_at IS NULL)
  OR (NEW.status <> 'consumed' AND NEW.consumed_at IS NOT NULL)
  OR (NEW.consumed_at IS NOT NULL
      AND (julianday(NEW.consumed_at) < julianday(NEW.created_at)
           OR julianday(NEW.consumed_at) > julianday(NEW.expires_at)))
BEGIN
    SELECT RAISE(ABORT, 'contact_verifications: fechas o estado temporal incoherente');
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_sessions_time_insert
AFTER INSERT ON customer_sessions
FOR EACH ROW
WHEN julianday(NEW.absolute_expires_at) <= julianday(NEW.created_at)
  OR julianday(NEW.idle_expires_at) <= julianday(NEW.created_at)
  OR julianday(NEW.idle_expires_at) > julianday(NEW.absolute_expires_at)
  OR julianday(NEW.last_seen_at) < julianday(NEW.created_at)
  OR (NEW.revoked_at IS NOT NULL AND julianday(NEW.revoked_at) < julianday(NEW.created_at))
  OR NEW.rotated_from_id = NEW.id
BEGIN
    SELECT RAISE(ABORT, 'customer_sessions: fechas o rotacion incoherente');
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_sessions_time_update
AFTER UPDATE ON customer_sessions
FOR EACH ROW
WHEN julianday(NEW.absolute_expires_at) <= julianday(NEW.created_at)
  OR julianday(NEW.idle_expires_at) <= julianday(NEW.created_at)
  OR julianday(NEW.idle_expires_at) > julianday(NEW.absolute_expires_at)
  OR julianday(NEW.last_seen_at) < julianday(NEW.created_at)
  OR (NEW.revoked_at IS NOT NULL AND julianday(NEW.revoked_at) < julianday(NEW.created_at))
  OR NEW.rotated_from_id = NEW.id
BEGIN
    SELECT RAISE(ABORT, 'customer_sessions: fechas o rotacion incoherente');
END;

CREATE TRIGGER IF NOT EXISTS trg_trusted_devices_time_insert
AFTER INSERT ON trusted_devices
FOR EACH ROW
WHEN julianday(NEW.expires_at) <= julianday(NEW.created_at)
  OR julianday(NEW.last_seen_at) < julianday(NEW.created_at)
  OR (NEW.revoked_at IS NOT NULL AND julianday(NEW.revoked_at) < julianday(NEW.created_at))
BEGIN
    SELECT RAISE(ABORT, 'trusted_devices: fechas incoherentes');
END;

CREATE TRIGGER IF NOT EXISTS trg_trusted_devices_time_update
AFTER UPDATE ON trusted_devices
FOR EACH ROW
WHEN julianday(NEW.expires_at) <= julianday(NEW.created_at)
  OR julianday(NEW.last_seen_at) < julianday(NEW.created_at)
  OR (NEW.revoked_at IS NOT NULL AND julianday(NEW.revoked_at) < julianday(NEW.created_at))
BEGIN
    SELECT RAISE(ABORT, 'trusted_devices: fechas incoherentes');
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_channels_time_insert
AFTER INSERT ON customer_channels
FOR EACH ROW
WHEN (NEW.verified_at IS NOT NULL AND julianday(NEW.verified_at) < julianday(NEW.created_at))
  OR (NEW.revoked_at IS NOT NULL AND julianday(NEW.revoked_at) < julianday(NEW.created_at))
BEGIN
    SELECT RAISE(ABORT, 'customer_channels: fechas incoherentes');
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_channels_time_update
AFTER UPDATE ON customer_channels
FOR EACH ROW
WHEN (NEW.verified_at IS NOT NULL AND julianday(NEW.verified_at) < julianday(NEW.created_at))
  OR (NEW.revoked_at IS NOT NULL AND julianday(NEW.revoked_at) < julianday(NEW.created_at))
BEGIN
    SELECT RAISE(ABORT, 'customer_channels: fechas incoherentes');
END;

-- ============================================================
-- A-05: purpose y customer_id
-- ============================================================
-- booking puede verificar un contacto antes de crear/identificar al cliente.
-- customer_login, manage y channel_link siempre operan sobre un cliente.
CREATE TRIGGER IF NOT EXISTS trg_contact_verifications_purpose_insert
BEFORE INSERT ON contact_verifications
FOR EACH ROW
WHEN NEW.purpose <> 'booking' AND NEW.customer_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'contact_verifications: purpose requiere customer_id');
END;

CREATE TRIGGER IF NOT EXISTS trg_contact_verifications_purpose_update
BEFORE UPDATE OF purpose, customer_id ON contact_verifications
FOR EACH ROW
WHEN NEW.purpose <> 'booking' AND NEW.customer_id IS NULL
 AND NOT (OLD.customer_id IS NOT NULL AND NEW.purpose = OLD.purpose)
BEGIN
    SELECT RAISE(ABORT, 'contact_verifications: purpose requiere customer_id');
END;

-- ============================================================
-- A-07: formatos deterministas
-- ============================================================
CREATE TRIGGER IF NOT EXISTS trg_customers_public_id_insert
BEFORE INSERT ON customers
FOR EACH ROW
WHEN length(NEW.public_id) < 1
  OR length(NEW.public_id) > 128
  OR NEW.public_id GLOB '*[^A-Za-z0-9_-]*'
BEGIN
    SELECT RAISE(ABORT, 'customers: public_id con formato invalido');
END;

CREATE TRIGGER IF NOT EXISTS trg_customers_public_id_update
BEFORE UPDATE OF public_id ON customers
FOR EACH ROW
WHEN length(NEW.public_id) < 1
  OR length(NEW.public_id) > 128
  OR NEW.public_id GLOB '*[^A-Za-z0-9_-]*'
BEGIN
    SELECT RAISE(ABORT, 'customers: public_id con formato invalido');
END;

CREATE TRIGGER IF NOT EXISTS trg_contact_verifications_code_hash_insert
BEFORE INSERT ON contact_verifications
FOR EACH ROW
WHEN length(NEW.code_hash) <> 64 OR NEW.code_hash GLOB '*[^0-9a-fA-F]*'
BEGIN
    SELECT RAISE(ABORT, 'contact_verifications: code_hash debe ser hex de 64 caracteres');
END;

CREATE TRIGGER IF NOT EXISTS trg_contact_verifications_code_hash_update
BEFORE UPDATE OF code_hash ON contact_verifications
FOR EACH ROW
WHEN length(NEW.code_hash) <> 64 OR NEW.code_hash GLOB '*[^0-9a-fA-F]*'
BEGIN
    SELECT RAISE(ABORT, 'contact_verifications: code_hash debe ser hex de 64 caracteres');
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_sessions_token_hash_insert
BEFORE INSERT ON customer_sessions
FOR EACH ROW
WHEN length(NEW.token_hash) <> 64
  OR NEW.token_hash GLOB '*[^0-9a-fA-F]*'
  OR length(NEW.csrf_hash) <> 64
  OR NEW.csrf_hash GLOB '*[^0-9a-fA-F]*'
BEGIN
    SELECT RAISE(ABORT, 'customer_sessions: hashes deben ser hex de 64 caracteres');
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_sessions_token_hash_update
BEFORE UPDATE OF token_hash, csrf_hash ON customer_sessions
FOR EACH ROW
WHEN length(NEW.token_hash) <> 64
  OR NEW.token_hash GLOB '*[^0-9a-fA-F]*'
  OR length(NEW.csrf_hash) <> 64
  OR NEW.csrf_hash GLOB '*[^0-9a-fA-F]*'
BEGIN
    SELECT RAISE(ABORT, 'customer_sessions: hashes deben ser hex de 64 caracteres');
END;

CREATE TRIGGER IF NOT EXISTS trg_trusted_devices_token_hash_insert
BEFORE INSERT ON trusted_devices
FOR EACH ROW
WHEN length(NEW.device_token_hash) <> 64
  OR NEW.device_token_hash GLOB '*[^0-9a-fA-F]*'
BEGIN
    SELECT RAISE(ABORT, 'trusted_devices: device_token_hash debe ser hex de 64 caracteres');
END;

CREATE TRIGGER IF NOT EXISTS trg_trusted_devices_token_hash_update
BEFORE UPDATE OF device_token_hash ON trusted_devices
FOR EACH ROW
WHEN length(NEW.device_token_hash) <> 64
  OR NEW.device_token_hash GLOB '*[^0-9a-fA-F]*'
BEGIN
    SELECT RAISE(ABORT, 'trusted_devices: device_token_hash debe ser hex de 64 caracteres');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_log_actor_type_insert
BEFORE INSERT ON audit_log
FOR EACH ROW
WHEN NEW.actor_type NOT IN ('platform', 'business_user', 'customer', 'system')
BEGIN
    SELECT RAISE(ABORT, 'audit_log: actor_type invalido');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_log_actor_type_update
BEFORE UPDATE OF actor_type ON audit_log
FOR EACH ROW
WHEN NEW.actor_type NOT IN ('platform', 'business_user', 'customer', 'system')
BEGIN
    SELECT RAISE(ABORT, 'audit_log: actor_type invalido');
END;

-- ============================================================
-- A-08: coherencia de business_customers
-- ============================================================
CREATE TRIGGER IF NOT EXISTS trg_business_customers_state_insert
AFTER INSERT ON business_customers
FOR EACH ROW
WHEN (NEW.link_status = 'verified' AND NEW.verified_at IS NULL)
  OR (NEW.link_status = 'provisional' AND NEW.verified_at IS NOT NULL)
  OR julianday(NEW.last_seen_at) < julianday(NEW.first_seen_at)
  OR (NEW.verified_at IS NOT NULL AND julianday(NEW.verified_at) < julianday(NEW.first_seen_at))
BEGIN
    SELECT RAISE(ABORT, 'business_customers: estado o fechas incoherentes');
END;

CREATE TRIGGER IF NOT EXISTS trg_business_customers_state_update
AFTER UPDATE ON business_customers
FOR EACH ROW
WHEN (NEW.link_status = 'verified' AND NEW.verified_at IS NULL)
  OR (NEW.link_status = 'provisional' AND NEW.verified_at IS NOT NULL)
  OR julianday(NEW.last_seen_at) < julianday(NEW.first_seen_at)
  OR (NEW.verified_at IS NOT NULL AND julianday(NEW.verified_at) < julianday(NEW.first_seen_at))
BEGIN
    SELECT RAISE(ABORT, 'business_customers: estado o fechas incoherentes');
END;

-- ============================================================
-- A-09: precedencia de canales
-- ============================================================
-- Un canal activo no compartido identifica a un unico cliente global. Los
-- canales compartidos NUNCA se usan para resolver identidad automaticamente;
-- la aplicacion debe consultarlos con is_shared = 0 (ver
-- database/customer_identity.py:get_active_personal_customer_id).

COMMIT;
