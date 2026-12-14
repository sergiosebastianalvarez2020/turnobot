-- ============================================================
-- FASE 2A - ENDURECIMIENTO DE IDENTIDAD DE CLIENTES (PostgreSQL)
-- ============================================================
--
-- Espejo funcional de migrations/033_customer_identity_hardening.sql.
-- Corrige A-02, A-03, A-04, A-05, A-07 y A-08 con triggers deterministas.
-- A-06 (retencion) y A-11 (indices/concurrently en produccion) se documentan
-- en el informe de auditoria; no se eliminan datos ni se cambian indices
-- existentes en esta migracion.
--
-- Se usa triggers (no CHECK) en las mismas tablas que SQLite para mantener
-- paridad funcional y evitar reconstrucciones de tablas con datos.
--
-- Fecha: 2026-12-09.

BEGIN;

-- ============================================================
-- Funciones auxiliares
-- ============================================================
CREATE OR REPLACE FUNCTION identity_is_hex64(value TEXT)
RETURNS BOOLEAN
LANGUAGE sql
IMMUTABLE
AS $$
    SELECT value ~ '^[0-9a-fA-F]{64}$';
$$;

-- ============================================================
-- A-02: identity_backfill_issues debe pertenecer al mismo comercio
-- ============================================================
CREATE OR REPLACE FUNCTION enforce_identity_backfill_issue_tenant()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.appointment_id IS NOT NULL AND NOT EXISTS (
        SELECT 1
        FROM appointments a
        WHERE a.id = NEW.appointment_id
          AND a.business_id = NEW.business_id
    ) THEN
        RAISE EXCEPTION
            'identity_backfill_issues: appointment_id no pertenece a business_id'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_identity_backfill_issue_tenant_insert
    ON identity_backfill_issues;
CREATE TRIGGER trg_identity_backfill_issue_tenant_insert
BEFORE INSERT ON identity_backfill_issues
FOR EACH ROW EXECUTE FUNCTION enforce_identity_backfill_issue_tenant();

DROP TRIGGER IF EXISTS trg_identity_backfill_issue_tenant_update
    ON identity_backfill_issues;
CREATE TRIGGER trg_identity_backfill_issue_tenant_update
BEFORE UPDATE OF appointment_id, business_id ON identity_backfill_issues
FOR EACH ROW EXECUTE FUNCTION enforce_identity_backfill_issue_tenant();

CREATE OR REPLACE FUNCTION enforce_appointment_business_immutable_with_issue()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.business_id <> OLD.business_id AND EXISTS (
        SELECT 1 FROM identity_backfill_issues i WHERE i.appointment_id = OLD.id
    ) THEN
        RAISE EXCEPTION
            'appointments: business_id no puede cambiar con incidencias asociadas'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_appointments_business_immutable_with_issue ON appointments;
CREATE TRIGGER trg_appointments_business_immutable_with_issue
BEFORE UPDATE OF business_id ON appointments
FOR EACH ROW EXECUTE FUNCTION enforce_appointment_business_immutable_with_issue();

-- ============================================================
-- A-03: fusiones coherentes y sin ciclos
-- ============================================================
CREATE OR REPLACE FUNCTION enforce_customer_merge_state()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF (NEW.merged_into_id IS NULL AND NEW.status = 'merged')
       OR (NEW.merged_into_id IS NOT NULL AND NEW.status <> 'merged') THEN
        RAISE EXCEPTION
            'customers: status merged y merged_into_id deben ser coherentes'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_customers_merge_state_insert ON customers;
CREATE TRIGGER trg_customers_merge_state_insert
BEFORE INSERT ON customers
FOR EACH ROW EXECUTE FUNCTION enforce_customer_merge_state();

DROP TRIGGER IF EXISTS trg_customers_merge_state_update ON customers;
CREATE TRIGGER trg_customers_merge_state_update
BEFORE UPDATE OF status, merged_into_id ON customers
FOR EACH ROW EXECUTE FUNCTION enforce_customer_merge_state();

CREATE OR REPLACE FUNCTION enforce_customer_merge_cycle()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.merged_into_id IS NULL THEN
        RETURN NEW;
    END IF;

    IF EXISTS (
        WITH RECURSIVE chain(id, depth) AS (
            SELECT id, 1
            FROM customers
            WHERE id = NEW.merged_into_id
            UNION ALL
            SELECT c.merged_into_id, chain.depth + 1
            FROM customers c
            JOIN chain ON c.id = chain.id
            WHERE c.merged_into_id IS NOT NULL
              AND chain.depth < 100
        )
        SELECT 1 FROM chain WHERE id = NEW.id
    ) THEN
        RAISE EXCEPTION 'customers: ciclo de fusion detectado' USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_customers_merge_cycle_insert ON customers;
CREATE TRIGGER trg_customers_merge_cycle_insert
BEFORE INSERT ON customers
FOR EACH ROW EXECUTE FUNCTION enforce_customer_merge_cycle();

DROP TRIGGER IF EXISTS trg_customers_merge_cycle_update ON customers;
CREATE TRIGGER trg_customers_merge_cycle_update
BEFORE UPDATE OF merged_into_id ON customers
FOR EACH ROW EXECUTE FUNCTION enforce_customer_merge_cycle();

-- ============================================================
-- A-04: coherencia temporal
-- ============================================================
CREATE OR REPLACE FUNCTION enforce_contact_verification_time()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.expires_at <= NEW.created_at
       OR (NEW.status = 'consumed' AND NEW.consumed_at IS NULL)
       OR (NEW.status <> 'consumed' AND NEW.consumed_at IS NOT NULL)
       OR (NEW.consumed_at IS NOT NULL
           AND (NEW.consumed_at < NEW.created_at OR NEW.consumed_at > NEW.expires_at)) THEN
        RAISE EXCEPTION
            'contact_verifications: fechas o estado temporal incoherente'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_contact_verifications_time_insert
    ON contact_verifications;
CREATE TRIGGER trg_contact_verifications_time_insert
BEFORE INSERT ON contact_verifications
FOR EACH ROW EXECUTE FUNCTION enforce_contact_verification_time();

DROP TRIGGER IF EXISTS trg_contact_verifications_time_update
    ON contact_verifications;
CREATE TRIGGER trg_contact_verifications_time_update
BEFORE UPDATE ON contact_verifications
FOR EACH ROW EXECUTE FUNCTION enforce_contact_verification_time();

CREATE OR REPLACE FUNCTION enforce_customer_session_time()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.absolute_expires_at <= NEW.created_at
       OR NEW.idle_expires_at <= NEW.created_at
       OR NEW.idle_expires_at > NEW.absolute_expires_at
       OR NEW.last_seen_at < NEW.created_at
       OR (NEW.revoked_at IS NOT NULL AND NEW.revoked_at < NEW.created_at)
       OR NEW.rotated_from_id = NEW.id THEN
        RAISE EXCEPTION
            'customer_sessions: fechas o rotacion incoherente'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_customer_sessions_time_insert ON customer_sessions;
CREATE TRIGGER trg_customer_sessions_time_insert
BEFORE INSERT ON customer_sessions
FOR EACH ROW EXECUTE FUNCTION enforce_customer_session_time();

DROP TRIGGER IF EXISTS trg_customer_sessions_time_update ON customer_sessions;
CREATE TRIGGER trg_customer_sessions_time_update
BEFORE UPDATE ON customer_sessions
FOR EACH ROW EXECUTE FUNCTION enforce_customer_session_time();

CREATE OR REPLACE FUNCTION enforce_trusted_device_time()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.expires_at <= NEW.created_at
       OR NEW.last_seen_at < NEW.created_at
       OR (NEW.revoked_at IS NOT NULL AND NEW.revoked_at < NEW.created_at) THEN
        RAISE EXCEPTION 'trusted_devices: fechas incoherentes' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_trusted_devices_time_insert ON trusted_devices;
CREATE TRIGGER trg_trusted_devices_time_insert
BEFORE INSERT ON trusted_devices
FOR EACH ROW EXECUTE FUNCTION enforce_trusted_device_time();

DROP TRIGGER IF EXISTS trg_trusted_devices_time_update ON trusted_devices;
CREATE TRIGGER trg_trusted_devices_time_update
BEFORE UPDATE ON trusted_devices
FOR EACH ROW EXECUTE FUNCTION enforce_trusted_device_time();

CREATE OR REPLACE FUNCTION enforce_customer_channel_time()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF (NEW.verified_at IS NOT NULL AND NEW.verified_at < NEW.created_at)
       OR (NEW.revoked_at IS NOT NULL AND NEW.revoked_at < NEW.created_at) THEN
        RAISE EXCEPTION 'customer_channels: fechas incoherentes' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_customer_channels_time_insert ON customer_channels;
CREATE TRIGGER trg_customer_channels_time_insert
BEFORE INSERT ON customer_channels
FOR EACH ROW EXECUTE FUNCTION enforce_customer_channel_time();

DROP TRIGGER IF EXISTS trg_customer_channels_time_update ON customer_channels;
CREATE TRIGGER trg_customer_channels_time_update
BEFORE UPDATE ON customer_channels
FOR EACH ROW EXECUTE FUNCTION enforce_customer_channel_time();

-- ============================================================
-- A-05: purpose y customer_id
-- ============================================================
CREATE OR REPLACE FUNCTION enforce_contact_verification_purpose()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'UPDATE'
       AND OLD.customer_id IS NOT NULL
       AND NEW.customer_id IS NULL
       AND NEW.purpose = OLD.purpose THEN
        RETURN NEW;
    END IF;
    IF NEW.purpose <> 'booking' AND NEW.customer_id IS NULL THEN
        RAISE EXCEPTION
            'contact_verifications: purpose requiere customer_id'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_contact_verifications_purpose_insert
    ON contact_verifications;
CREATE TRIGGER trg_contact_verifications_purpose_insert
BEFORE INSERT ON contact_verifications
FOR EACH ROW EXECUTE FUNCTION enforce_contact_verification_purpose();

DROP TRIGGER IF EXISTS trg_contact_verifications_purpose_update
    ON contact_verifications;
CREATE TRIGGER trg_contact_verifications_purpose_update
BEFORE UPDATE OF purpose, customer_id ON contact_verifications
FOR EACH ROW EXECUTE FUNCTION enforce_contact_verification_purpose();

-- ============================================================
-- A-07: formatos deterministas
-- ============================================================
CREATE OR REPLACE FUNCTION enforce_customer_public_id()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.public_id !~ '^[A-Za-z0-9_-]{1,128}$' THEN
        RAISE EXCEPTION 'customers: public_id con formato invalido' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_customers_public_id_insert ON customers;
CREATE TRIGGER trg_customers_public_id_insert
BEFORE INSERT ON customers
FOR EACH ROW EXECUTE FUNCTION enforce_customer_public_id();

DROP TRIGGER IF EXISTS trg_customers_public_id_update ON customers;
CREATE TRIGGER trg_customers_public_id_update
BEFORE UPDATE OF public_id ON customers
FOR EACH ROW EXECUTE FUNCTION enforce_customer_public_id();

CREATE OR REPLACE FUNCTION enforce_contact_verification_code_hash()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NOT identity_is_hex64(NEW.code_hash) THEN
        RAISE EXCEPTION
            'contact_verifications: code_hash debe ser hex de 64 caracteres'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_contact_verifications_code_hash_insert
    ON contact_verifications;
CREATE TRIGGER trg_contact_verifications_code_hash_insert
BEFORE INSERT ON contact_verifications
FOR EACH ROW EXECUTE FUNCTION enforce_contact_verification_code_hash();

DROP TRIGGER IF EXISTS trg_contact_verifications_code_hash_update
    ON contact_verifications;
CREATE TRIGGER trg_contact_verifications_code_hash_update
BEFORE UPDATE OF code_hash ON contact_verifications
FOR EACH ROW EXECUTE FUNCTION enforce_contact_verification_code_hash();

CREATE OR REPLACE FUNCTION enforce_customer_session_hashes()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NOT identity_is_hex64(NEW.token_hash)
       OR NOT identity_is_hex64(NEW.csrf_hash) THEN
        RAISE EXCEPTION
            'customer_sessions: hashes deben ser hex de 64 caracteres'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_customer_sessions_token_hash_insert ON customer_sessions;
CREATE TRIGGER trg_customer_sessions_token_hash_insert
BEFORE INSERT ON customer_sessions
FOR EACH ROW EXECUTE FUNCTION enforce_customer_session_hashes();

DROP TRIGGER IF EXISTS trg_customer_sessions_token_hash_update ON customer_sessions;
CREATE TRIGGER trg_customer_sessions_token_hash_update
BEFORE UPDATE OF token_hash, csrf_hash ON customer_sessions
FOR EACH ROW EXECUTE FUNCTION enforce_customer_session_hashes();

CREATE OR REPLACE FUNCTION enforce_trusted_device_hash()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NOT identity_is_hex64(NEW.device_token_hash) THEN
        RAISE EXCEPTION
            'trusted_devices: device_token_hash debe ser hex de 64 caracteres'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_trusted_devices_token_hash_insert ON trusted_devices;
CREATE TRIGGER trg_trusted_devices_token_hash_insert
BEFORE INSERT ON trusted_devices
FOR EACH ROW EXECUTE FUNCTION enforce_trusted_device_hash();

DROP TRIGGER IF EXISTS trg_trusted_devices_token_hash_update ON trusted_devices;
CREATE TRIGGER trg_trusted_devices_token_hash_update
BEFORE UPDATE OF device_token_hash ON trusted_devices
FOR EACH ROW EXECUTE FUNCTION enforce_trusted_device_hash();

CREATE OR REPLACE FUNCTION enforce_audit_log_actor_type()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.actor_type NOT IN ('platform', 'business_user', 'customer', 'system') THEN
        RAISE EXCEPTION 'audit_log: actor_type invalido' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_log_actor_type_insert ON audit_log;
CREATE TRIGGER trg_audit_log_actor_type_insert
BEFORE INSERT ON audit_log
FOR EACH ROW EXECUTE FUNCTION enforce_audit_log_actor_type();

DROP TRIGGER IF EXISTS trg_audit_log_actor_type_update ON audit_log;
CREATE TRIGGER trg_audit_log_actor_type_update
BEFORE UPDATE OF actor_type ON audit_log
FOR EACH ROW EXECUTE FUNCTION enforce_audit_log_actor_type();

-- ============================================================
-- A-08: coherencia de business_customers
-- ============================================================
CREATE OR REPLACE FUNCTION enforce_business_customer_state()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF (NEW.link_status = 'verified' AND NEW.verified_at IS NULL)
       OR (NEW.link_status = 'provisional' AND NEW.verified_at IS NOT NULL)
       OR NEW.last_seen_at < NEW.first_seen_at
       OR (NEW.verified_at IS NOT NULL AND NEW.verified_at < NEW.first_seen_at) THEN
        RAISE EXCEPTION
            'business_customers: estado o fechas incoherentes'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_business_customers_state_insert ON business_customers;
CREATE TRIGGER trg_business_customers_state_insert
BEFORE INSERT ON business_customers
FOR EACH ROW EXECUTE FUNCTION enforce_business_customer_state();

DROP TRIGGER IF EXISTS trg_business_customers_state_update ON business_customers;
CREATE TRIGGER trg_business_customers_state_update
BEFORE UPDATE ON business_customers
FOR EACH ROW EXECUTE FUNCTION enforce_business_customer_state();

COMMIT;
