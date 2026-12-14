-- A-11.50 / D2: Revocación idempotente de TEMPORARY sobre PUBLIC.
--
-- PostgreSQL 16 concede TEMPORARY a PUBLIC por defecto en cada base de datos.
-- Este script lo revoca de PUBLIC y lo concede únicamente a los roles que lo
-- requieren de forma explícita, manteniendo CONNECT separado de TEMP.
--
-- No altera SELECT/INSERT/UPDATE/DELETE ni los límites de conexión.
-- No se ejecuta automáticamente al arrancar la aplicación; es una operación
-- deliberada de provisioning de base de datos (DBA/operaciones).
--
-- Modo de uso (operación deliberada, jamás en arranque de Flask):
--   psql -U <admin> -d turnobot -f scripts/revoke_temp_public.sql
--   -- modo previsualización: revisar los has_database_privilege antes/apúes
--   -- sin aplicar nada: comentar las sentencias de GRANT/REVOKE y ejecutar
--   -- solo las consultas de verificación.
--
-- Base destino: se debe pasar con -d o modificar TARGET_DB. No hay fallback
-- implícito: si no se especifica base, falla.

\set ON_ERROR_STOP on

-- Verificación del estado inicial (previsualización): TEMP de PUBLIC antes
SELECT
    current_database() AS base_destino,
    has_database_privilege('PUBLIC', current_database(), 'TEMPORARY') AS public_tiene_temp_antes,
    has_database_privilege('PUBLIC', current_database(), 'CONNECT') AS public_tiene_connect;

-- 1. Revocar TEMPORARY de PUBLIC (idempotente: no falla si ya no lo tiene).
REVOKE TEMPORARY ON DATABASE :TARGET_DB FROM PUBLIC;

-- 2. Asegurar que PUBLIC conserva CONNECT (separado de TEMP).
--    Conceder solo si no lo tiene; en PG16 CONNECT suele estar ya a PUBLIC.
GRANT CONNECT ON DATABASE :TARGET_DB TO PUBLIC;

-- 3. Conceder TEMPORARY únicamente a roles que lo requieren.
--    Ejemplo: rol de carga masiva/ETL. Ajustar la lista según necesidad real.
--    GRANT TEMPORARY ON DATABASE :TARGET_DB TO rol_que_necesita_temp;

-- 4. Verificación del estado posterior (postvalidación).
SELECT
    current_database() AS base_destino,
    has_database_privilege('PUBLIC', current_database(), 'TEMPORARY') AS public_tiene_temp_despues,
    has_database_privilege('PUBLIC', current_database(), 'CONNECT') AS public_tiene_connect_despues;

-- Nota: sustituya :TARGET_DB por el nombre real de la base antes de ejecutar,
-- o pase -v TARGET_DB=turnobot a psql. Este script no elige una base por sí
-- mismo ni modifica bases que no se le indiquen explícitamente.
