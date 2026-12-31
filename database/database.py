import datetime
import hashlib
import logging
import os
import re
import secrets
import sqlite3
from pathlib import Path

from werkzeug.security import generate_password_hash

from email_validation import is_valid_email

BASE_DIR = Path(__file__).resolve().parent.parent

DATABASE_PATH = BASE_DIR / "database" / "appointments.db"

MIGRATIONS_DIR = BASE_DIR / "migrations"

# Shared bigint lock key, separate from the app's two-int tenant locks.
_PG_SCHEMA_BOOTSTRAP_LOCK = 6076853768564197445

# Maximum number of automatic retries after the initial notification attempt.
MAX_NOTIFICATION_RETRIES = 5

logger = logging.getLogger("turnobot.db")

_BEGIN_IMMEDIATE = "BEGIN IMMEDIATE"
_SELECT_FIRST_BUSINESS_ID = "SELECT id FROM businesses LIMIT 1"
_BUSINESS_ID_REQUIRED = "business_id es obligatorio"
_SELECT_LOYALTY_SETTINGS = "SELECT * FROM loyalty_settings WHERE business_id = ?"
_ACTIVATE_USER_PASSWORD = "UPDATE users SET password_hash = ?, active = TRUE WHERE id = ?"
_RESET_USER_PASSWORD = "UPDATE users SET password_hash = ? WHERE id = ? AND active = TRUE"


def get_backend():
    """Devuelve la selección validada en Flask o resuelve el entorno fuera de Flask."""
    try:
        from flask import current_app, has_app_context

        if has_app_context() and current_app.config.get("DB_BACKEND"):
            return current_app.config["DB_BACKEND"]
    except ImportError:  # pragma: no cover - Flask is required at runtime
        pass
    from database.pg_pool import get_database_backend

    return get_database_backend()


def get_connection():
    """Devuelve una conexión al backend activo.

    SQLite (default): comportamiento actual intacto — sqlite3 con row_factory,
    busy_timeout, journal_mode WAL y foreign_keys ON.

    PostgreSQL (preparado, no activo por defecto): delega en el pool existente
    de `database/pg_pool.get_pg_pool(...).getconn()`. El pool se inicializa en
    `create_app()` únicamente cuando `DB_BACKEND == "postgresql"`.

    NOTA DE COMPATIBILIDAD: psycopg3 devuelve filas por posición por defecto
    y no expone `row_factory`. Las queries SQLite usan `?` como placeholder y
    `row["col"]`. Este seam NO reescribe queries, placeholders ni migraciones.
    PostgreSQL queda preparado pero no operativo hasta una migración futura de
    queries — por eso no se activa por defecto en producción.
    """
    if get_backend() == "postgresql":
        from database.pg_pool import get_pg_pool_connection

        # PgConnectionProxy traduce connection.close() -> pool.putconn()
        # (ciclo de vida: checkout -> uso -> close -> devolución). Idempotente.
        return get_pg_pool_connection()

    # --- SQLite (default) ---
    database_path = _sqlite_database_path()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path, timeout=10, check_same_thread=False)
    connection.execute("PRAGMA busy_timeout = 10000")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.row_factory = sqlite3.Row

    return connection


def get_metrics_business_connection():
    """Devuelve una conexión al pool de métricas comerciales de solo lectura.

    PostgreSQL (preparado, no activo por defecto): delega en el pool existente
    de `database/pg_pool.get_metrics_business_pg_pool().getconn()`. El pool se
    inicializa únicamente cuando `DB_BACKEND == "postgresql"` y la variable
    `TURNOBOT_METRICS_BUSINESS_PG_URL` está definida.

    SQLite (default): comportamiento actual intacto — devuelve una conexión
    sqlite3 igual que `get_connection()`. No hay concepto de pool separado en
    SQLite, por tanto se reutiliza la conexión directa.
    """
    if get_backend() == "postgresql":
        from database.pg_pool import PgConnectionProxy, get_metrics_business_pg_pool

        pool = get_metrics_business_pg_pool()
        if pool is None:
            from database.pg_pool import MetricsBusinessPoolConfigError

            raise MetricsBusinessPoolConfigError(
                "TURNOBOT_METRICS_BUSINESS_PG_URL no está configurada; "
                "el pool de métricas comerciales permanece deshabilitado"
            )
        # PgConnectionProxy adapta placeholders SQLite (?) a PostgreSQL (%s),
        # expone filas por nombre y traduce connection.close() -> pool.putconn()
        # (ciclo de vida: checkout -> uso -> close -> devolución). Idempotente.
        return PgConnectionProxy(pool.getconn(), pool)

    # --- SQLite (default) ---
    database_path = _sqlite_database_path()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path, timeout=10, check_same_thread=False)
    connection.execute("PRAGMA busy_timeout = 10000")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.row_factory = sqlite3.Row

    return connection


def _sqlite_database_path():
    """Return the app-scoped SQLite file, preserving the legacy default."""
    try:
        from flask import current_app, has_app_context

        if has_app_context():
            configured_path = current_app.config.get("SQLITE_DATABASE_PATH")
            if configured_path:
                return Path(configured_path).resolve()
    except ImportError:  # pragma: no cover - Flask is a runtime dependency
        pass
    return DATABASE_PATH


def appointment_day_ordinal(appointment_date):
    """Días desde la epoch gregoriana para un 'YYYY-MM-DD' o datetime.date.

    Clave determinística del advisory lock por negocio+día. Vive aquí (y no en
    `services.appointments`) para que las dos capas que serializan escrituras
    contra el calendario compartan UNA sola implementación: `services` ya importa
    este módulo, pero no al revés.

    Acepta las dos formas que devuelve cada backend: `str` en SQLite (TEXT) y
    `datetime.date` en PostgreSQL (DATE). Devuelve 0 si el valor es ilegible.
    """
    if isinstance(appointment_date, datetime.date):
        return appointment_date.toordinal()
    try:
        return datetime.datetime.strptime(appointment_date, "%Y-%m-%d").date().toordinal()
    except (ValueError, TypeError):
        return 0


# Espacio de claves para los advisory locks POR CONTACTO (teléfono/email).
#
# Debe respetar DOS límites:
#   1. Las funciones de advisory lock de 2 argumentos de PostgreSQL son
#      `pg_advisory_xact_lock(int4, int4)`: psycopg3 infiere int4 cuando el valor
#      entra en 31 bits con signo y bigint cuando no, y bigint no tiene promoción
#      implícita a int4. Pasarse de 2^31-1 rompe el lock ("function ... does not
#      exist").
#   2. No debe solaparse con los ordinales de día (`appointment_day_ordinal`),
#      que rondan los 10^6.
# Por eso las claves viven en [2^30, 2^31): separadas de los días y dentro del
# rango int4.
_CONTACT_LOCK_NAMESPACE = 1 << 30
_CONTACT_LOCK_MASK = (1 << 30) - 1


def contact_lock_ordinal(contact_value):
    """Clave determinística del advisory lock por (negocio, contacto).

    Debe ser ESTABLE entre procesos y workers: por eso se deriva con BLAKE2b del
    contacto ya normalizado y no con `hash()` de Python, que para `str` es
    aleatorio por proceso (PYTHONHASHSEED) y haría que cada worker serializara
    sobre claves distintas.

    Devuelve 0 si el contacto está vacío (el llamador no debe tomar el lock), y
    nunca registra ni guarda el valor recibido.

    El espacio efectivo son 30 bits: una colisión entre dos contactos solo
    agrega serialización de más (nunca permite pasarse del cupo), así que a la
    escala de contactos de un negocio es irrelevante.
    """
    if contact_value is None:
        return 0
    text = str(contact_value).strip()
    if not text:
        return 0
    digest = hashlib.blake2b(text.encode("utf-8"), digest_size=4).digest()
    return _CONTACT_LOCK_NAMESPACE | (int.from_bytes(digest, "big") & _CONTACT_LOCK_MASK)


# Espacio de claves del advisory lock de ESCRITURA por negocio (PostgreSQL).
#
# `pg_advisory_xact_lock` existe en DOS espacios de claves INDEPENDIENTES que no
# se solapan:
#   * `pg_advisory_xact_lock(bigint)`        -> un único entero de 64 bits.
#   * `pg_advisory_xact_lock(int4, int4)`    -> un par de enteros de 32 bits.
# La variante de dos argumentos exige que AMBOS valores entren en int4 con
# signo ([-2^31, 2^31-1]). Un `lock_key` como 3_000_000_001 no tiene promoción
# implícita a int4 y la resolución de la función falla con
# "function pg_advisory_xact_lock(integer, bigint) does not exist". Por eso se
# usa la variante de UN bigint con un empaquetado determinista y SIN hashing.
#
# Rango admitido:
#   business_id in [1, 2^30)     (ids IDENTITY; 2^30 ~ 1.07e9, inalcanzable)
#   lock_key    in [-2^31, 2^32) (cubre int4 con signo y claves > 2^31)
#
# Empaquetado biyectivo sobre ese dominio (por lo tanto SIN colisiones):
#   lk_code  = lock_key + 2^31                  -> [0, 3*2^31)   (33 bits)
#   combined = (business_id << 33) | lk_code     -> [0, 2^63)     (int8+)
# `business_id` ocupa los bits altos y `lk_code` los 33 bits bajos, así que dos
# pares (business_id, lock_key) distintos NUNCA producen la misma clave. El
# máximo (2^30-1)<<33 | (3*2^31-1) = 2^63 - 2^31 - 1 entra en bigint con signo.
#
# El único otro usuario del espacio de 1 argumento es el lock de bootstrap de
# schema (``_PG_SCHEMA_BOOTSTRAP_LOCK``, una constante fija de 64 bits). A lo
# sumo un par (business_id, lock_key) podría coincidir con ella y entonces una
# escritura esperaría a que termine el bootstrap/migración: agrega serialización
# durante el arranque, nunca rompe el aislamiento entre negocios.
_LOCK_KEY_OFFSET = 1 << 31
_LOCK_KEY_MIN = -(1 << 31)
_LOCK_KEY_MAX_EXCL = 1 << 32
_LOCK_KEY_BITS = 33
_BUSINESS_ID_MAX_EXCL = 1 << 30


def business_lock_key(business_id, lock_key):
    """Empaqueta ``(business_id, lock_key)`` en la clave bigint del advisory lock.

    Determinista, sin hashing y biyectiva sobre el dominio admitido (ver el
    comentario de ``acquire_business_write_lock``), de modo que no puede haber
    colisiones entre pares que deban estar aislados. Se expone para que las
    pruebas y los diagnósticos usen EXACTAMENTE la misma clave que producción.
    """
    try:
        business_id = int(business_id)
        lock_key = int(lock_key)
    except (TypeError, ValueError):
        raise ValueError("business_id y lock_key deben ser enteros") from None
    if not 1 <= business_id < _BUSINESS_ID_MAX_EXCL:
        raise ValueError("business_id fuera del rango admitido para el advisory lock")
    if not _LOCK_KEY_MIN <= lock_key < _LOCK_KEY_MAX_EXCL:
        raise ValueError("lock_key fuera del rango admitido para el advisory lock")
    lk_code = lock_key + _LOCK_KEY_OFFSET
    return (business_id << _LOCK_KEY_BITS) | lk_code


def acquire_business_write_lock(connection, business_id, lock_key=0):
    """Serializa escrituras por negocio+clave cuando el backend es PostgreSQL.

    SQLite ya serializa escritores con ``BEGIN IMMEDIATE`` + WAL. PostgreSQL,
    bajo READ COMMITTED, permite que dos transacciones pasen conjuntamente un
    check-then-act (solapamiento de turnos, saldo de puntos, idempotencia).
    Este hook toma un advisory xact lock de PostgreSQL por ``(business_id,
    lock_key)`` sobre la MISMA conexión: las transacciones del mismo negocio y
    clave se ejecutan en serie SIN bloquear a otros tenants. En SQLite es un
    no-op.

    Se usa la variante de UN bigint (``pg_advisory_xact_lock(bigint)``) con la
    clave combinada de :func:`business_lock_key`; así se admite cualquier
    ``lock_key`` del rango documentado (incluido 3_000_000_001) sin depender de
    la firma int4 de dos argumentos. El lock se libera en COMMIT/ROLLBACK.
    """
    if get_backend() != "postgresql":
        return
    combined = business_lock_key(business_id, lock_key)
    connection.execute("SELECT pg_advisory_xact_lock(?::bigint)", (combined,))


# ============================================================
# SISTEMA DE MIGRACIONES
# ============================================================


def _get_current_version(connection):
    try:
        row = connection.execute("SELECT version FROM schema_version WHERE id = 1").fetchone()
        return row["version"] if row else 0
    except sqlite3.OperationalError:
        return 0


def _set_version(connection, version):
    connection.execute(
        "INSERT OR REPLACE INTO schema_version (id, version) VALUES (1, ?)", (version,)
    )


def _migration_version(name):
    return int(name.split("_")[0])


def _sqlite_migration_statements(sql):
    """Split a script without splitting semicolons inside trigger bodies."""
    pending = ""
    for character in sql:
        pending += character
        if sqlite3.complete_statement(pending):
            if pending.strip():
                yield pending
            pending = ""
    if pending.strip() and not pending.lstrip().startswith("--"):
        raise ValueError("Migración SQLite incompleta")


def _migration_control(statement):
    leading = statement.lstrip()
    while leading.startswith("--"):
        leading = leading.partition("\n")[2].lstrip()
    leading = re.sub(r"^/\*.*?\*/\s*", "", leading, flags=re.S)
    normalized = leading.strip().rstrip(";").strip().upper()
    if re.fullmatch(r"(?:BEGIN(?:\s+(?:IMMEDIATE|EXCLUSIVE|DEFERRED))?|COMMIT|END)", normalized):
        return "transaction"
    if re.fullmatch(r"PRAGMA\s+FOREIGN_KEYS\s*=\s*(?:ON|OFF|0|1)", normalized):
        return "foreign_keys_off" if normalized.endswith(("OFF", "0")) else "foreign_keys_on"
    if re.match(r"^(?:ROLLBACK|SAVEPOINT|RELEASE|ATTACH|DETACH)\b", normalized):
        raise ValueError("Control transaccional no permitido en una migración SQLite")
    return None


def _apply_sqlite_migration(connection, sql, version, name):
    statements = [
        (statement, _migration_control(statement))
        for statement in _sqlite_migration_statements(sql)
    ]
    foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
    if any(kind == "foreign_keys_off" for _, kind in statements):
        connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        # Another process may have committed this version while we waited for the write lock.
        if version <= _get_current_version(connection):
            connection.rollback()
            return False
        for statement, kind in statements:
            if kind is None:
                connection.execute(statement)
        _set_version(connection, version)
        connection.execute(
            "INSERT INTO migration_log (version, name) VALUES (?, ?)", (version, name)
        )
        connection.commit()
        return True
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute(f"PRAGMA foreign_keys = {'ON' if foreign_keys else 'OFF'}")


def _ensure_migration_tables(connection):
    """Crea las tablas de control de versiones y auditoría si no existen."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            version INTEGER NOT NULL DEFAULT 0
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS migration_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            version INTEGER NOT NULL UNIQUE,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    connection.commit()


def get_applied_migrations():
    """Devuelve el historial auditado de migraciones aplicadas, ordenado por versión."""
    connection = get_connection()
    try:
        rows = connection.execute(
            "SELECT version, name, applied_at FROM migration_log ORDER BY version"
        ).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.OperationalError:
        return []
    finally:
        connection.close()


def apply_migrations():
    """
    Aplica migraciones pendientes en orden.

    Lee archivos .sql de migrations/ ordenados por nombre.
    Cada archivo, incluidos los que contienen BEGIN/COMMIT propios, se aplica
    en una única transacción junto con su versión y auditoría.

    La versión registrada (schema_version) y la fila de auditoría (migration_log)
    se actualizan juntas y quedan en el mismo commit, de modo que un fallo no
    deja un estado intermedio entre versión y registro. La columna UNIQUE(version)
    de migration_log convierte el proceso en idempotente ante reintentos.
    """
    MIGRATIONS_DIR.mkdir(parents=True, exist_ok=True)

    connection = get_connection()

    try:
        _ensure_migration_tables(connection)

        all_entries = os.listdir(str(MIGRATIONS_DIR))
        migration_files = sorted(
            MIGRATIONS_DIR / name
            for name in all_entries
            if name.endswith(".sql") and name.split("_")[0].isdigit()
        )

        # Reconciliación: las migraciones ya aplicadas (versión <= actual) que
        # no tengan fila en el registro se registran retroactivamente. Así una
        # base preexistente queda completamente auditable desde el primer inicio.
        connection.execute("BEGIN IMMEDIATE")
        try:
            current_version = _get_current_version(connection)
            for migration_file in migration_files:
                version = _migration_version(migration_file.stem)
                if version <= current_version:
                    connection.execute(
                        "INSERT INTO migration_log (version, name) VALUES (?, ?) "
                        "ON CONFLICT(version) DO NOTHING",
                        (version, migration_file.name),
                    )
            connection.commit()
        except Exception:
            connection.rollback()
            raise

        for migration_file in migration_files:
            version = _migration_version(migration_file.stem)
            if version <= current_version:
                continue

            sql = migration_file.read_text(encoding="utf-8")

            logger.info("Aplicando migración %s...", migration_file.name)

            try:
                if _apply_sqlite_migration(connection, sql, version, migration_file.name):
                    logger.info("Migración %s aplicada.", migration_file.name)
            except Exception as e:
                connection.rollback()
                logger.exception("ERROR en migración %s: %s", migration_file.name, e)
                raise

    finally:
        connection.close()


def init_database(backend=None):
    backend = backend or get_backend()
    if backend == "postgresql":
        _init_postgresql()
    else:
        apply_migrations()


def _pg_schema_is_complete(connection, expected_tables, expected_indexes):
    existing_tables = {
        row[0]
        for row in connection.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
        ).fetchall()
    }
    existing_indexes = {
        row[0]
        for row in connection.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
        ).fetchall()
    }

    present_tables = expected_tables & existing_tables
    present_indexes = expected_indexes & existing_indexes
    if not (present_tables or present_indexes):
        return False

    missing_tables = sorted(expected_tables - existing_tables)
    missing_indexes = sorted(expected_indexes - existing_indexes)
    if missing_tables or missing_indexes:
        details = []
        if missing_tables:
            details.append(f"tablas faltantes: {', '.join(missing_tables)}")
        if missing_indexes:
            details.append(f"índices faltantes: {', '.join(missing_indexes)}")
        raise RuntimeError(
            "Schema PostgreSQL parcial/incompleto; no se ejecuta el bootstrap "
            "automáticamente (" + "; ".join(details) + ")"
        )
    return True


def _init_postgresql():
    """Aplica el schema inicial de PostgreSQL desde migrations_pg/001_initial_schema.sql.

    Serializa el bootstrap con un advisory lock y omite solo una instalación
    completa. Un estado parcial se rechaza sin intentar reparar DDL de forma
    implícita.
    """
    from database.pg_pool import split_sql_statements

    connection = get_connection()
    try:
        schema_path = BASE_DIR / "migrations_pg" / "001_initial_schema.sql"
        sql = schema_path.read_text(encoding="utf-8")
        expected_tables = set(
            re.findall(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_]\w*)", sql, re.I)
        )
        expected_indexes = set(re.findall(r"CREATE\s+(?:UNIQUE\s+)?INDEX\s+([a-z_]\w*)", sql, re.I))
        statements = split_sql_statements(sql)

        # This query starts the transaction that owns the lock. It stays held
        # through catalog inspection and the entire bootstrap.
        connection.execute("SELECT pg_advisory_xact_lock(?)", (_PG_SCHEMA_BOOTSTRAP_LOCK,))
        if _pg_schema_is_complete(connection, expected_tables, expected_indexes):
            logger.info("Schema PostgreSQL completo; se omite bootstrap.")
            connection.rollback()
            return

        logger.info("Aplicando schema inicial PostgreSQL (%d statements)...", len(statements))

        for stmt in statements:
            stmt = stmt.strip()
            if not stmt:
                continue
            if stmt.upper() in ("BEGIN", "COMMIT", "ROLLBACK"):
                continue
            connection.execute(stmt)

        connection.commit()
        logger.info("Schema inicial PostgreSQL aplicado.")
    except Exception:
        connection.rollback()
        logger.exception("ERROR aplicando schema inicial PostgreSQL.")
        raise
    finally:
        connection.close()


class BusinessProvisioningRejected(ValueError):
    """Expected invalid input or duplicate, distinct from persistence failures."""


def _provision_business_slug(connection, slug, base_slug):
    if slug is not None:
        if connection.execute("SELECT 1 FROM businesses WHERE slug = ?", (slug,)).fetchone():
            connection.rollback()
            raise BusinessProvisioningRejected("slug ya existe")
        return slug
    final_slug = base_slug
    suffix = 2
    while connection.execute("SELECT 1 FROM businesses WHERE slug = ?", (final_slug,)).fetchone():
        final_slug = f"{base_slug}-{suffix}"
        suffix += 1
    return final_slug


def _provision_business_owner(connection, name, email, password, pending, business_id) -> int:
    """Inserta el owner (con su rol), settings y agenda semanal de un negocio.

    Devuelve el id del usuario creado. Debe invocarse dentro de la transacción
    de `create_business_with_owner`.
    """
    if pending:
        # Hash provisorio inutilizable: el owner aún no eligió contraseña.
        password_hash = generate_password_hash(secrets.token_urlsafe(32))
        active = False
    else:
        password_hash = generate_password_hash(password)
        active = True
    user_cursor = connection.execute(
        """INSERT INTO users (email, password_hash, active) VALUES (?, ?, ?)
           ON CONFLICT(email) DO NOTHING""",
        (email, password_hash, active),
    )
    # Only an email conflict is an expected duplicate. Other constraints and
    # persistence failures must propagate and roll back the whole provisioning.
    if user_cursor.rowcount == 0:
        raise BusinessProvisioningRejected("email ya existe")
    user_id = user_cursor.lastrowid
    owner_role = connection.execute("SELECT id FROM roles WHERE name = 'owner'").fetchone()
    connection.execute(
        "INSERT INTO business_users (user_id, business_id, role_id) VALUES (?, ?, ?)",
        (user_id, business_id, owner_role["id"]),
    )
    connection.execute(
        """INSERT INTO business_settings
           (business_name, slot_duration, break_between_slots, business_type,
            business_initials, business_description, timezone, business_id)
           VALUES (?, 60, 0, 'Negocio', ?, '', 'America/Argentina/Buenos_Aires', ?)""",
        (name, "".join(word[0] for word in name.split())[:3].upper(), business_id),
    )
    connection.execute(
        """INSERT INTO loyalty_settings
           (business_id, enabled, points_per_completed_appointment)
           VALUES (?, FALSE, 1)""",
        (business_id,),
    )
    for day in range(6):
        connection.execute(
            """INSERT INTO weekly_schedules
               (day_of_week, is_open, morning_start, morning_end,
                afternoon_start, afternoon_end, business_id)
               VALUES (?, TRUE, '09:00', '13:00', '15:00', '20:00', ?)""",
            (day, business_id),
        )
    connection.execute(
        "INSERT INTO weekly_schedules (day_of_week, is_open, business_id) VALUES (6, FALSE, ?)",
        (business_id,),
    )
    return user_id


def _record_legal_acceptance(
    connection, terms_acceptance, *, business_id=None, appointment_id=None
):
    if terms_acceptance is None:
        return None
    from services.legal_acceptance import PRIVACY_VERSION, record_terms_acceptance

    return record_terms_acceptance(
        terms_acceptance["subject_type"],
        terms_acceptance["subject_id"],
        business_id=business_id,
        appointment_id=appointment_id,
        channel=terms_acceptance["channel"],
        terms_version=terms_acceptance["terms_version"],
        privacy_version=terms_acceptance.get("privacy_version", PRIVACY_VERSION),
        ip_address=terms_acceptance.get("ip_address"),
        user_agent=terms_acceptance.get("user_agent"),
        connection=connection,
    )


def _provision_onboarding_draft(connection, business_id, onboarding, actor):
    # A draft must not inherit the legacy six open days.
    connection.execute(
        """UPDATE weekly_schedules SET is_open=FALSE, morning_start=NULL,
           morning_end=NULL, afternoon_start=NULL, afternoon_end=NULL
           WHERE business_id=?""",
        (business_id,),
    )
    connection.execute(
        """UPDATE business_settings SET business_type=?, business_description=?
           WHERE business_id=?""",
        (onboarding["business_type"], onboarding["description"], business_id),
    )
    connection.execute(
        """INSERT INTO business_onboarding
           (business_id, creation_key, mode, responsible_name, locality,
            address, contact_email, contact_phone, commercial_reviewed)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, TRUE) RETURNING business_id""",
        (
            business_id,
            onboarding["creation_key"],
            onboarding["mode"],
            onboarding["responsible_name"],
            onboarding["locality"],
            onboarding["address"],
            onboarding["contact_email"],
            onboarding["contact_phone"],
        ),
    )
    if actor is not None:
        _insert_platform_action(
            connection,
            actor["id"],
            actor["email"],
            business_id,
            "onboarding_draft_created",
            "Borrador de comercio creado",
            actor.get("ip", ""),
        )


def _validate_business_provisioning(name, email, password, slug):
    clean_name = name.strip() if isinstance(name, str) else ""
    clean_email = email.strip().lower() if isinstance(email, str) else ""
    clean_password = password if isinstance(password, str) else None
    if not 2 <= len(clean_name) <= 120:
        raise BusinessProvisioningRejected("nombre de negocio inválido")
    if not is_valid_email(clean_email):
        raise BusinessProvisioningRejected("email inválido")
    pending = clean_password is None
    if clean_password is not None and len(clean_password) < 12:
        raise BusinessProvisioningRejected("la contraseña debe tener al menos 12 caracteres")
    if slug is not None:
        clean_slug = (slug or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", clean_slug):
            raise BusinessProvisioningRejected("slug inválido")
        return clean_name, clean_email, clean_password, pending, clean_slug, None
    base_slug = re.sub(r"[^a-z0-9]+", "-", clean_name.lower().strip()).strip("-") or "negocio"
    return clean_name, clean_email, clean_password, pending, None, base_slug


def create_business_with_owner(
    name, email, password=None, slug=None, terms_acceptance=None, onboarding=None, actor=None
):
    """Provisiona un negocio completo en una única transacción.

    Dos modos:
      - `password` presente (>=12 chars): owner inmediatamente activo
        (modo clásico, usado por scripts/provision_business.py). El negocio
        nace active=1, pending=0.
      - `password=None`: owner QUEDA PENDIENTE (active=0) con hash provisorio;
        el negocio nace PENDIENTE DE APROBACIÓN (active=0, pending=1) y su
        invitación se genera recién al aprobarlo. NO acepta IDs ni roles del
        cliente, y es una operación exclusiva de la plataforma/CLI.

    Devuelve {"business_id", "slug", "user_id", "pending": bool}.
    """
    name, email, password, pending, slug, base_slug = _validate_business_provisioning(
        name, email, password, slug
    )

    connection = get_connection()
    try:
        connection.execute(_BEGIN_IMMEDIATE)
        final_slug = _provision_business_slug(connection, slug, base_slug if slug is None else None)

        business_cursor = connection.execute(
            """INSERT INTO businesses (name, slug, active, pending, created_at)
               VALUES (?, ?, ?, ?, datetime('now'))""",
            (name, final_slug, not pending, pending),
        )
        business_id = business_cursor.lastrowid
        user_id = _provision_business_owner(connection, name, email, password, pending, business_id)
        if onboarding is not None:
            _provision_onboarding_draft(connection, business_id, onboarding, actor)
        _record_legal_acceptance(connection, terms_acceptance, business_id=business_id)
        connection.commit()
        return {
            "business_id": business_id,
            "slug": final_slug,
            "user_id": user_id,
            "pending": pending,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


# ============================================================
# CONSULTAS — LEGACY SINGLE-TENANT
#
# Functions below (get_active_services, get_all_services,
# create_service, update_service, get_business_settings,
# update_business_settings, get_weekly_schedule,
# update_appointment_status) are pre-multitenant leftovers that
# operate WITHOUT business_id. They are intentionally NOT removed
# (El Corte/demo and tests still depend on them), but they must
# NOT gain new callers from tenant-scoped routes. Use the
# *_scoped variants instead, which always scope by business_id.
# ============================================================


def get_active_services(business_id=None, connection=None):
    """Devuelve los servicios activos de un negocio específico."""
    if business_id is None:
        # Fallback para compatibilidad con tests existentes
        # En producción siempre se debe proveer business_id explícitamente
        fallback_connection = get_connection()
        try:
            row = fallback_connection.execute(_SELECT_FIRST_BUSINESS_ID).fetchone()
            if row:
                business_id = row[0]
            else:
                raise ValueError(_BUSINESS_ID_REQUIRED)
        finally:
            fallback_connection.close()

    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)

    owns_connection = connection is None
    if owns_connection:
        connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT name, price, duration
            FROM services
            WHERE active AND business_id = ?
            ORDER BY id
            """,
            (business_id,),
        ).fetchall()
    finally:
        if owns_connection:
            connection.close()


def get_all_services():
    connection = get_connection()
    try:
        return connection.execute(
            "SELECT id, name, price, duration, active FROM services ORDER BY id"
        ).fetchall()
    finally:
        connection.close()


def create_service(name, price, duration, active=True):
    connection = get_connection()
    try:
        cursor = connection.execute(
            "INSERT INTO services (name, price, duration, active) VALUES (?, ?, ?, ?)",
            (name, price, duration, active),
        )
        connection.commit()
        return cursor.lastrowid
    finally:
        connection.close()


def update_service(service_id, name, price, duration, active):
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            UPDATE services
            SET name = ?, price = ?, duration = ?, active = ?
            WHERE id = ?
            """,
            (name, price, duration, active, service_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def get_business_settings(business_id=None, connection=None):
    """Devuelve la configuración de un negocio específico."""
    if business_id is None:
        # Fallback para compatibilidad con tests existentes
        fallback_connection = get_connection()
        try:
            row = fallback_connection.execute(_SELECT_FIRST_BUSINESS_ID).fetchone()
            if row:
                business_id = row[0]
            else:
                raise ValueError(_BUSINESS_ID_REQUIRED)
        finally:
            fallback_connection.close()

    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)

    owns_connection = connection is None
    if owns_connection:
        connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT business_name, business_type, business_initials,
                   business_description, timezone,
                   slot_duration, break_between_slots,
                   notifications_enabled, notification_email,
                   logo_url, primary_color, secondary_color
            FROM business_settings
            WHERE business_id = ?
            """,
            (business_id,),
        ).fetchone()
    finally:
        if owns_connection:
            connection.close()


def update_business_settings(
    business_name, business_type, business_initials, business_description, timezone
):
    connection = get_connection()
    try:
        connection.execute(
            """
            UPDATE business_settings
            SET business_name = ?,
                business_type = ?,
                business_initials = ?,
                business_description = ?,
                timezone = ?
            WHERE id = 1
            """,
            (business_name, business_type, business_initials, business_description, timezone),
        )
        connection.commit()
    finally:
        connection.close()


def get_weekly_schedule(day_of_week, business_id=None, connection=None):
    if business_id is None:
        # Fallback para compatibilidad con tests existentes
        fallback_connection = get_connection()
        try:
            row = fallback_connection.execute(_SELECT_FIRST_BUSINESS_ID).fetchone()
            if row:
                business_id = row[0]
            else:
                raise ValueError(_BUSINESS_ID_REQUIRED)
        finally:
            fallback_connection.close()

    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)

    owns_connection = connection is None
    if owns_connection:
        connection = get_connection()
    try:
        return connection.execute(
            "SELECT * FROM weekly_schedules WHERE day_of_week = ? AND business_id = ?",
            (day_of_week, business_id),
        ).fetchone()
    finally:
        if owns_connection:
            connection.close()


def update_appointment_status(appointment_id, status):
    if status not in {"confirmed", "cancelled", "completed", "no_show"}:
        return False
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT business_id FROM appointments WHERE id = ?", (appointment_id,)
        ).fetchone()
    finally:
        connection.close()
    return bool(
        row and update_appointment_status_scoped(appointment_id, status, row["business_id"])
    )


# ============================================================
# SERVICIOS — CAPA MULTI-NEGOCIO (SCOPED)
# ============================================================


def get_active_services_scoped(business_id, connection=None):
    """Devuelve los servicios activos de un negocio específico."""
    return get_active_services(business_id, connection=connection)


def get_all_services_scoped(business_id):
    """Devuelve todos los servicios de un negocio específico."""
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT id, name, price, duration, active, description
            FROM services
            WHERE business_id = ?
            ORDER BY id
            """,
            (business_id,),
        ).fetchall()
    finally:
        connection.close()


def create_service_scoped(business_id, name, price, duration, active=True, description=""):
    """Crea un servicio asociado explícitamente a un negocio."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            INSERT INTO services (business_id, name, price, duration, active, description)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (business_id, name, price, duration, 1 if active else 0, description),
        )
        connection.commit()
        return cursor.lastrowid
    finally:
        connection.close()


def update_service_scoped(service_id, business_id, name, price, duration, active, description=None):
    """Modifica un servicio solo si pertenece al negocio indicado."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            UPDATE services
            SET name = ?, price = ?, duration = ?, active = ?, description = COALESCE(?, description)
            WHERE id = ? AND business_id = ?
            """,
            (name, price, duration, 1 if active else 0, description, service_id, business_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


# ============================================================
# RECURSOS RESERVABLES — CAPA MULTI-NEGOCIO (SCOPED)
# ============================================================


def get_resources_scoped(business_id, only_active=False):
    """Devuelve los recursos de un negocio específico.

    Si `only_active` es True, solo devuelve los activos.
    Siempre scoped por business_id: un negocio jamás lista recursos de otro.
    """
    connection = get_connection()
    try:
        query = "SELECT id, name, active FROM resources WHERE business_id = ?"
        if only_active:
            query += " AND active"
        query += " ORDER BY id"
        return connection.execute(query, (business_id,)).fetchall()
    finally:
        connection.close()


def get_resource_scoped(resource_id, business_id, connection=None):
    """Obtiene un recurso por id SOLO si pertenece al negocio indicado.

    Devuelve None si no existe o si pertenece a otro negocio.
    """
    owns_connection = connection is None
    if owns_connection:
        connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT id, name, active
            FROM resources
            WHERE id = ? AND business_id = ?
            """,
            (resource_id, business_id),
        ).fetchone()
    finally:
        if owns_connection:
            connection.close()


def create_resource_scoped(business_id, name, active=True):
    """Crea un recurso asociado explícitamente a un negocio.

    Devuelve el id del recurso creado.
    """
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            INSERT INTO resources (business_id, name, active)
            VALUES (?, ?, ?)
            """,
            (business_id, name, active),
        )
        connection.commit()
        return cursor.lastrowid
    finally:
        connection.close()


def set_resource_active_scoped(resource_id, business_id, active):
    """Activa o desactiva un recurso solo si pertenece al negocio indicado.

    Devuelve True si la operación modificó una fila (recurso propio),
    False si el recurso no existe o pertenece a otro negocio.
    """
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            UPDATE resources
            SET active = ?
            WHERE id = ? AND business_id = ?
            """,
            (active, resource_id, business_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


# ============================================================
# CONFIGURACIÓN / HORARIOS / TURNOS — CAPA MULTI-NEGOCIO (SCOPED)
# ============================================================


def list_all_businesses_scoped():
    """Lista negocios con su zona horaria y flag de notificaciones.

    Usado por el runner de recordatorios para resolver "mañana" en la zona
    horaria de cada negocio sin mezclar tenants.
    """
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT b.id, b.slug, b.name,
                   bs.timezone, bs.notifications_enabled
            FROM businesses b
            LEFT JOIN business_settings bs ON bs.business_id = b.id
            ORDER BY b.id
            """
        ).fetchall()
    finally:
        connection.close()


def get_business_settings_scoped(business_id, connection=None):
    """Devuelve la configuración de un negocio específico."""
    return get_business_settings(business_id, connection=connection)


def get_visual_identity_scoped(business_id, connection=None):
    """Devuelve la fila de identidad visual de un negocio (o None).

    No lanza si la tabla no existe aún (base pre-migración 026): devuelve None
    para que los consumidores caigan a business_settings/defaults.
    """
    owns_connection = connection is None
    if owns_connection:
        connection = get_connection()
    try:
        try:
            return connection.execute(
                """
                SELECT business_id, config, locked_options, updated_at
                FROM business_visual_identity
                WHERE business_id = ?
                """,
                (business_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            return None
    finally:
        if owns_connection:
            connection.close()


def upsert_visual_identity_scoped(business_id, config_json, locked_options_json=None):
    """Inserta o actualiza la identidad visual de un negocio (scoped por tenant).

    `config_json` y `locked_options_json` deben ser strings JSON ya serializados.
    """
    connection = get_connection()
    try:
        connection.execute(
            """
            INSERT INTO business_visual_identity (business_id, config, locked_options)
            VALUES (?, ?, ?)
            ON CONFLICT (business_id) DO UPDATE SET
                config = excluded.config,
                locked_options = COALESCE(excluded.locked_options,
                                          business_visual_identity.locked_options),
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                business_id,
                config_json,
                locked_options_json if locked_options_json is not None else None,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def set_visual_identity_locks_scoped(business_id, locked_options_json):
    """Actualiza solo las opciones bloqueadas (Super Admin)."""
    connection = get_connection()
    try:
        connection.execute(
            """
            INSERT INTO business_visual_identity (business_id, config, locked_options)
            VALUES (?, '{}', ?)
            ON CONFLICT (business_id) DO UPDATE SET
                locked_options = excluded.locked_options,
                updated_at = CURRENT_TIMESTAMP
            """,
            (business_id, locked_options_json),
        )
        connection.commit()
    finally:
        connection.close()


def update_business_settings_scoped(
    business_id,
    business_name,
    business_type,
    business_initials,
    business_description,
    timezone,
    notifications_enabled=None,
    notification_email=None,
    slot_duration=None,
    break_between_slots=None,
    logo_url=None,
    primary_color=None,
    secondary_color=None,
):
    """Actualiza la configuración de un negocio específico.

    `notifications_enabled`, `notification_email`, `slot_duration`,
    `break_between_slots`, `logo_url`, `primary_color` y `secondary_color` son
    opcionales: si se pasan como None, la columna correspondiente NO cambia
    (COALESCE). La operación está scoped por business_id: un tenant jamás
    modifica la configuración de otro tenant.

    Devuelve True si el UPDATE afectó exactamente una fila (configuración
    existente del negocio). Devuelve False si no existe fila para ese
    business_id, para que el llamador no reporte un falso éxito.
    """
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            UPDATE business_settings
            SET business_name = ?,
                business_type = ?,
                business_initials = ?,
                business_description = ?,
                timezone = ?,
                notifications_enabled = COALESCE(?, notifications_enabled),
                notification_email = COALESCE(?, notification_email),
                slot_duration = COALESCE(?, slot_duration),
                break_between_slots = COALESCE(?, break_between_slots),
                logo_url = COALESCE(?, logo_url),
                primary_color = COALESCE(?, primary_color),
                secondary_color = COALESCE(?, secondary_color)
            WHERE business_id = ?
            """,
            (
                business_name,
                business_type,
                business_initials,
                business_description,
                timezone,
                (bool(notifications_enabled) if notifications_enabled is not None else None),
                (notification_email or "").strip() if notification_email is not None else None,
                slot_duration if slot_duration is not None else None,
                break_between_slots if break_between_slots is not None else None,
                (logo_url or "").strip() if logo_url is not None else None,
                (primary_color or "").strip() if primary_color is not None else None,
                (secondary_color or "").strip() if secondary_color is not None else None,
                business_id,
            ),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def get_all_weekly_schedules_scoped(business_id):
    """Devuelve los horarios semanales de un negocio específico, ordenados por día."""
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT day_of_week, is_open, morning_start, morning_end,
                   afternoon_start, afternoon_end
            FROM weekly_schedules
            WHERE business_id = ?
            ORDER BY day_of_week
            """,
            (business_id,),
        ).fetchall()
    finally:
        connection.close()


def update_weekly_schedule_scoped(
    business_id, day_of_week, is_open, morning_start, morning_end, afternoon_start, afternoon_end
):
    """Actualiza el horario semanal de un día específico para un negocio.

    Si is_open es False, los horarios se establecen en NULL.
    """
    connection = get_connection()
    try:
        if not is_open:
            morning_start = None
            morning_end = None
            afternoon_start = None
            afternoon_end = None
        connection.execute(
            """
            UPDATE weekly_schedules
            SET is_open = ?,
                morning_start = ?,
                morning_end = ?,
                afternoon_start = ?,
                afternoon_end = ?
            WHERE business_id = ? AND day_of_week = ?
            """,
            (
                is_open,
                morning_start,
                morning_end,
                afternoon_start,
                afternoon_end,
                business_id,
                day_of_week,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _parse_schedule_time(value):
    if not value:
        return None
    value = str(value).strip()
    parts = value.split(":")
    if len(parts) != 2:
        raise ValueError(f"hora inválida: {value!r}")
    hh, mm = int(parts[0]), int(parts[1])
    if not (0 <= hh <= 23) or not (0 <= mm <= 59):
        raise ValueError(f"hora inválida: {value!r}")
    return hh * 60 + mm


def _validate_schedule_range(start_val, end_val):
    if not start_val and not end_val:
        return False
    if not start_val or not end_val:
        raise ValueError("rango incompleto: falta start o end")
    start = _parse_schedule_time(start_val)
    end = _parse_schedule_time(end_val)
    if start >= end:
        raise ValueError(f"start debe ser < end: {start_val!r} >= {end_val!r}")
    return True


def _validate_weekly_schedule_entry(entry):
    """Valida una entrada de horario semanal antes de persistir.

    Cada entrada debe tener `day_of_week` en 0-6. Si `is_open` es True, al menos
    uno de los rangos horarios debe estar presente y ser consistente (start < end
    y ambos en formato HH:MM). Si `is_open` es False, los horarios deben ser None.
    """
    day = entry.get("day_of_week")
    if day is None or not (0 <= int(day) <= 6):
        raise ValueError("day_of_week fuera de rango (0-6)")

    is_open = bool(entry.get("is_open"))

    morning_start = entry.get("morning_start")
    morning_end = entry.get("morning_end")
    afternoon_start = entry.get("afternoon_start")
    afternoon_end = entry.get("afternoon_end")

    if not is_open:
        if any(
            v is not None and str(v).strip()
            for v in (morning_start, morning_end, afternoon_start, afternoon_end)
        ):
            raise ValueError("is_open=False requiere horarios nulos")
        return

    ranges = [(morning_start, morning_end), (afternoon_start, afternoon_end)]
    has_any = any(_validate_schedule_range(start, end) for start, end in ranges)
    if not has_any:
        raise ValueError("is_open=True requiere al menos un rango horario")


def _collect_validated_weekly_schedules(schedules, business_id):
    validated = []
    seen_days = set()
    for entry in schedules:
        if not isinstance(entry, dict):
            raise ValueError("cada entrada debe ser un dict")
        _validate_weekly_schedule_entry(entry)
        day = int(entry["day_of_week"])
        if day in seen_days:
            raise ValueError(f"duplicado day_of_week={day}")
        seen_days.add(day)
        validated.append(
            (
                bool(entry["is_open"]),
                entry.get("morning_start") if entry.get("morning_start") else None,
                entry.get("morning_end") if entry.get("morning_end") else None,
                entry.get("afternoon_start") if entry.get("afternoon_start") else None,
                entry.get("afternoon_end") if entry.get("afternoon_end") else None,
                business_id,
                day,
            )
        )
    return validated


def save_weekly_schedules_scoped(business_id, schedules):
    """Guarda los 7 días de horarios semanales de un negocio de forma atómica.

    `schedules` es una lista de dicts con claves: day_of_week (0-6), is_open,
    morning_start, morning_end, afternoon_start, afternoon_end.

    ANTES de persistir, se validan todos los días (completo). Si algún día falla
    la validación, se rechaza TODO el lote (no se persiste parcialmente). Si la
    validación pasa, se aplica todo en una única transacción: un error de BD en
    cualquier día revierte todo los demás. Así evita el estado parcial donde
    algunos días se guardaron y otros no.

    Devuelve True si se guardaron todos los días. Si algún día falla la
    validación, lanza ValueError y no persiste ningún día.
    """
    if schedules is None:
        raise ValueError("schedules no puede ser None")
    validated = _collect_validated_weekly_schedules(schedules, business_id)

    connection = get_connection()
    try:
        connection.execute(_BEGIN_IMMEDIATE)
        try:
            for is_open, ms, me, as_, ae, bid, day in validated:
                if not is_open:
                    ms, me, as_, ae = None, None, None, None
                connection.execute(
                    """
                    UPDATE weekly_schedules
                    SET is_open = ?,
                        morning_start = ?,
                        morning_end = ?,
                        afternoon_start = ?,
                        afternoon_end = ?
                    WHERE business_id = ? AND day_of_week = ?
                    """,
                    (is_open, ms, me, as_, ae, bid, day),
                )
            connection.commit()
            return True
        except Exception:
            connection.execute("ROLLBACK")
            raise
    finally:
        connection.close()


def set_notifications_enabled_scoped(business_id, enabled):
    """Habilita/deshabilita las notificaciones de un negocio."""
    connection = get_connection()
    try:
        connection.execute(
            "UPDATE business_settings SET notifications_enabled = ? WHERE business_id = ?",
            (enabled, business_id),
        )
        connection.commit()
    finally:
        connection.close()


def add_notification_log_scoped(appointment_id, business_id, type_, channel, destination):
    """Registra una notificación enviada (idempotente por appointment/type/channel).

    Devuelve True si se insertó por primera vez, False si ya existía o si
    falló la integridad.
    """
    connection = get_connection()
    try:
        try:
            connection.execute(
                """
                INSERT INTO notification_log
                (appointment_id, business_id, type, channel, destination)
                VALUES (?, ?, ?, ?, ?)
                """,
                (appointment_id, business_id, type_, channel, destination),
            )
            connection.commit()
            return True
        except sqlite3.IntegrityError:
            connection.rollback()
            return False
    finally:
        connection.close()


def notification_sent_scoped(business_id, appointment_id, type_, channel):
    """Devuelve True si ya se envió una notificación del tipo/canal indicado
    para ese turno dentro del negocio (aislamiento estricto por tenant)."""
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT 1 FROM notification_log
            WHERE business_id = ? AND appointment_id = ? AND type = ? AND channel = ?
            """,
            (business_id, appointment_id, type_, channel),
        ).fetchone()
        return row is not None
    finally:
        connection.close()


def get_notification_state_scoped(business_id, appointment_id, type_, channel):
    """Devuelve el estado actual de una notificación (o None).

    Estado: {"destination", "status", "error", "last_attempt_at",
    "retry_count", "next_retry_at"}.
    `status` puede ser 'pending' | 'sent' | 'failed'. Scoped por negocio.
    """
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT destination, status, error, last_attempt_at,
                   retry_count, next_retry_at
            FROM notification_log
            WHERE business_id = ? AND appointment_id = ? AND type = ? AND channel = ?
            """,
            (business_id, appointment_id, type_, channel),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def upsert_notification_log_scoped(
    appointment_id,
    business_id,
    type_,
    channel,
    destination,
    status="sent",
    error="",
    last_attempt_at="",
    next_retry_at=None,
):
    """Registra/actualiza una notificación de forma idempotente.

    Si ya existe el par (business_id, appointment_id, type, channel), actualiza
    destino/estado/error/último intento en lugar de fallar: así un envío fallido
    (status='failed') puede reintentarse sin duplicar filas.
    """
    connection = get_connection()
    try:
        connection.execute(
            """
            INSERT INTO notification_log
                (appointment_id, business_id, type, channel, destination,
                 status, error, last_attempt_at, next_retry_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (business_id, appointment_id, type, channel) DO UPDATE SET
                destination = excluded.destination,
                status = excluded.status,
                error = excluded.error,
                last_attempt_at = excluded.last_attempt_at,
                next_retry_at = excluded.next_retry_at
            """,
            (
                appointment_id,
                business_id,
                type_,
                channel,
                destination,
                status,
                error[:1000],
                last_attempt_at,
                next_retry_at,
            ),
        )
        connection.commit()
        return True
    except sqlite3.IntegrityError:
        connection.rollback()
        return False
    finally:
        connection.close()


def claim_notification_scoped(
    appointment_id, business_id, type_, channel, destination, stale_after_seconds=900
):
    """Claim DB atómico antes de SMTP; recupera claims abandonados."""
    connection = get_connection()
    try:
        now = datetime.datetime.now(datetime.UTC).isoformat(sep=" ", timespec="seconds")
        connection.execute(_BEGIN_IMMEDIATE)
        connection.execute(
            """INSERT INTO notification_log
               (appointment_id, business_id, type, channel, destination,
                status, error, last_attempt_at)
               VALUES (?, ?, ?, ?, ?, 'pending', '', ?)
               ON CONFLICT (business_id, appointment_id, type, channel) DO NOTHING""",
            (appointment_id, business_id, type_, channel, destination, now),
        )
        connection.execute(
            """UPDATE notification_log
               SET status='failed', error='Automatic retry limit reached after stale attempt',
                   next_retry_at=NULL
               WHERE business_id=? AND appointment_id=? AND type=? AND channel=?
                 AND status='processing' AND retry_count >= ?
                 AND last_attempt_at < datetime('now', ?)""",
            (
                business_id,
                appointment_id,
                type_,
                channel,
                MAX_NOTIFICATION_RETRIES,
                f"-{int(stale_after_seconds)} seconds",
            ),
        )
        cursor = connection.execute(
            """UPDATE notification_log SET status='processing', destination=?,
                      error='', last_attempt_at=?, next_retry_at=NULL,
                      retry_count = retry_count + CASE
                          WHEN status IN ('failed','processing') THEN 1 ELSE 0 END
               WHERE business_id=? AND appointment_id=? AND type=? AND channel=?
                 AND (
                      status = 'pending'
                      OR (status = 'failed' AND retry_count < ?
                          AND (next_retry_at IS NULL OR next_retry_at <= ?))
                      OR (status = 'processing' AND retry_count < ?
                          AND last_attempt_at < datetime('now', ?))
                 )""",
            (
                destination,
                now,
                business_id,
                appointment_id,
                type_,
                channel,
                MAX_NOTIFICATION_RETRIES,
                now,
                MAX_NOTIFICATION_RETRIES,
                f"-{int(stale_after_seconds)} seconds",
            ),
        )
        connection.commit()
        return cursor.rowcount == 1
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def list_failed_notifications_scoped(
    business_id=None, limit=100, now=None, max_retries=MAX_NOTIFICATION_RETRIES
):
    """Lista notificaciones fallidas vencidas, en orden de vencimiento.

    Scoped por business_id (o todas si no se indica) para que un reintento
    jamás cruce el límite del tenant. El filtro por vencimiento y máximo de
    reintentos evita que fallos recientes o agotados ocupen el lote limitado.
    """
    if now is None:
        now = datetime.datetime.now(datetime.UTC)
    if isinstance(now, datetime.datetime):
        if now.tzinfo is None:
            now = now.replace(tzinfo=datetime.UTC)
        now = now.astimezone(datetime.UTC).isoformat(sep=" ", timespec="seconds")

    connection = get_connection()
    try:
        filters = """
            status = 'failed'
            AND retry_count < ?
            AND (next_retry_at IS NULL OR next_retry_at <= ?)
            AND NOT EXISTS (
                SELECT 1 FROM business_settings
                WHERE business_settings.business_id = notification_log.business_id
                  AND business_settings.notifications_enabled IS FALSE
            )
        """
        params = [max_retries, now]
        if business_id is not None:
            filters += " AND business_id = ?"
            params.append(business_id)
        params.append(limit)
        rows = connection.execute(
            f"""
                SELECT id, appointment_id, business_id, type, channel, destination, error
                FROM notification_log
                WHERE {filters}
                ORDER BY next_retry_at NULLS FIRST, last_attempt_at NULLS FIRST, id
                LIMIT ?
            """,
            params,
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def list_stuck_notifications_scoped(stale_after_seconds=900, business_id=None, limit=100):
    """Lista notificaciones con estado 'processing' que superan el umbral de stalez.

    Un claim 'processing' queda atascado cuando el proceso que lo tomó (worker,
    cron, request) termina inesperadamente (crash, timeout, terminación, reinicio)
    antes de marcar 'sent' o 'failed'. El claim se considera recuperable cuando
    ``last_attempt_at`` es anterior a ahora menos ``stale_after_seconds``.

    El recovery real lo realiza ``claim_notification_scoped`` (recupera el claim
    venciado) y el despacho (``send_appointment_notification`` /
    ``send_business_confirmation_email``); esta función solo expone la lista para
    que el job de recuperación las itere.

    Scoped por business_id (o todas si no se indica).
    """
    connection = get_connection()
    try:
        if business_id is not None:
            rows = connection.execute(
                """
                SELECT id, appointment_id, business_id, type, channel, destination, error
                FROM notification_log
                WHERE business_id = ? AND status = 'processing'
                  AND last_attempt_at < datetime('now', ?)
                ORDER BY id
                LIMIT ?
                """,
                (business_id, f"-{int(stale_after_seconds)} seconds", limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT id, appointment_id, business_id, type, channel, destination, error
                FROM notification_log
                WHERE status = 'processing'
                  AND last_attempt_at < datetime('now', ?)
                ORDER BY id
                LIMIT ?
                """,
                (f"-{int(stale_after_seconds)} seconds", limit),
            ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def list_completed_appointments_without_loyalty_scoped(business_id=None, limit=100):
    """Lista turnos 'completed' cuyo earn de fidelización NO está acreditado.

    Un turno completado puede quedar sin puntos si:
      - el proceso que marcó 'completed' terminó antes de acreditar (crash/restart);
      - la fidelización estaba desactivada al momento y luego se activó;
      - `award_points_for_completed` falló por un error transitorio.

    La recovery es idempotente: `award_points_for_completed` protege contra
    duplicados con el UNIQUE parcial ``idx_points_ledger_earn_per_appointment``.
    Solo se devuelven turnos donde NO existe un movimiento 'earn' para ese
    appointment_id (LEFT JOIN ... IS NULL), de modo que el recovery no relee
    filas ya procesadas.

    Scoped por business_id (o todas si no se indica).
    """
    connection = get_connection()
    try:
        if business_id is not None:
            rows = connection.execute(
                """
                SELECT a.id, a.business_id, a.customer_name, a.customer_email,
                       a.phone, a.service, a.appointment_date, a.appointment_time
                FROM appointments a
                LEFT JOIN points_ledger pl
                  ON pl.business_id = a.business_id
                 AND pl.appointment_id = a.id
                 AND pl.type = 'earn'
                WHERE a.business_id = ? AND a.status = 'completed'
                  AND pl.id IS NULL
                ORDER BY a.id
                LIMIT ?
                """,
                (business_id, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT a.id, a.business_id, a.customer_name, a.customer_email,
                       a.phone, a.service, a.appointment_date, a.appointment_time
                FROM appointments a
                LEFT JOIN points_ledger pl
                  ON pl.business_id = a.business_id
                 AND pl.appointment_id = a.id
                 AND pl.type = 'earn'
                WHERE a.status = 'completed'
                  AND pl.id IS NULL
                ORDER BY a.id
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def list_approved_businesses_without_invitations(limit=100):
    """Lista negocios aprobados (active=1, pending=0) SIN invitación de owner.

    Esto indica un estado inconsistente: el negocio fue aprobado (active=1) pero
    la invitación del owner no se generó (falló `create_invitation` después de
    `set_business_pending`/`set_business_active` en `approve_business`). El owner
    no puede configurar su contraseña.

    Devuelve dicts con id, name, slug, owner_email, user_id.
    """
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT b.id, b.name, b.slug, u.email AS owner_email, bu.user_id
            FROM businesses b
            LEFT JOIN invitations i ON i.business_id = b.id AND i.role_name = 'owner'
            JOIN business_users bu
              ON bu.business_id = b.id
             AND bu.role_id = (SELECT id FROM roles WHERE name = 'owner')
            JOIN users u ON u.id = bu.user_id
            WHERE b.active = 1 AND b.pending = 0
              AND i.id IS NULL
            ORDER BY b.id
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


# ============================================================
# FIDELIZACIÓN POR PUNTOS (MVP Etapa 10.1)
#
# Esquema: loyalty_settings / loyalty_accounts / points_ledger.
# - Identidad del cliente: business_id + customer_phone normalizado (ANCLA ÚNICA).
# - El saldo es la SUM(delta) del ledger; points_balance es un cache reconstructible.
# - Todo acceso está scoped por business_id (tenant derivado del slug en la capa HTTP).
# ============================================================


def ensure_loyalty_settings_scoped(business_id):
    """Asegura que exista una fila de configuración de fidelización para el negocio.

    La fidelización arranca DESACTIVADA (enabled=0) con 1 punto por turno
    completado. Devuelve la fila como dict, o None si business_id no es válido.
    """
    connection = get_connection()
    try:
        row = connection.execute(_SELECT_LOYALTY_SETTINGS, (business_id,)).fetchone()
        if row is None:
            connection.execute(
                """INSERT INTO loyalty_settings
                   (business_id, enabled, points_per_completed_appointment)
                   VALUES (?, 0, 1)""",
                (business_id,),
            )
            connection.commit()
            row = connection.execute(_SELECT_LOYALTY_SETTINGS, (business_id,)).fetchone()
        return dict(row) if row is not None else None
    finally:
        connection.close()


def get_loyalty_settings_scoped(business_id):
    """Devuelve la configuración de fidelización de un negocio (o None)."""
    connection = get_connection()
    try:
        row = connection.execute(_SELECT_LOYALTY_SETTINGS, (business_id,)).fetchone()
        return dict(row) if row is not None else None
    finally:
        connection.close()


def update_loyalty_settings_scoped(business_id, enabled, points_per_completed_appointment):
    """Actualiza la configuración de fidelización de un negocio (scoped).

    Valida puntos >= 0. Devuelve True si se actualizó, False si no.
    """
    try:
        points = int(points_per_completed_appointment)
    except (TypeError, ValueError):
        return False
    if points < 0:
        return False

    connection = get_connection()
    try:
        if not connection.execute(
            "SELECT 1 FROM loyalty_settings WHERE business_id = ?", (business_id,)
        ).fetchone():
            ensure_loyalty_settings_scoped(business_id)
        cursor = connection.execute(
            """UPDATE loyalty_settings
               SET enabled = ?, points_per_completed_appointment = ?, updated_at = CURRENT_TIMESTAMP
               WHERE business_id = ?""",
            (1 if enabled else 0, points, business_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def _refresh_loyalty_account_aux(connection, row, email, name):
    # Actualizar auxiliares (email/name) sin tocar la identidad.
    new_email = (
        email if (email and (row["customer_email"] or None) != email) else row["customer_email"]
    )
    new_name = name if (name and (row["customer_name"] or None) != name) else row["customer_name"]
    if new_email != row["customer_email"] or new_name != row["customer_name"]:
        connection.execute(
            """UPDATE loyalty_accounts
               SET customer_email = ?, customer_name = ?, updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (new_email, new_name, row["id"]),
        )
        connection.commit()
        row = connection.execute(
            "SELECT * FROM loyalty_accounts WHERE id = ?", (row["id"],)
        ).fetchone()
    return row


def get_or_create_loyalty_account_scoped(
    business_id, customer_phone, customer_name=None, customer_email=None
):
    """Devuelve (account, created) para un cliente, creándola si no existe.

    La identidad es business_id + phone normalizado (ANCLA ÚNICA). El email y el
    nombre son auxiliares: se actualizan si se proveen y difieren, pero nunca
    determinan la clave de la cuenta. El saldo inicial siempre es 0.
    """
    phone = (customer_phone or "").strip()
    if not phone.isdigit() or len(phone) < 7:
        return None, False
    email = (customer_email or "").strip().lower() or None
    name = (customer_name or "").strip() or None

    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT * FROM loyalty_accounts WHERE business_id = ? AND customer_phone = ?",
            (business_id, phone),
        ).fetchone()
        if row is not None:
            row = _refresh_loyalty_account_aux(connection, row, email, name)
            return dict(row), False

        inserted = connection.execute(
            """INSERT INTO loyalty_accounts
               (business_id, customer_phone, customer_email, customer_name, points_balance)
               VALUES (?, ?, ?, ?, 0)""",
            (business_id, phone, email, name),
        )
        connection.commit()
        row = connection.execute(
            "SELECT * FROM loyalty_accounts WHERE id = ?", (inserted.lastrowid,)
        ).fetchone()
        return (dict(row), True) if row is not None else (None, False)
    finally:
        connection.close()


def get_loyalty_account_scoped(business_id, customer_phone):
    """Devuelve la cuenta de un cliente por phone normalizado (scoped)."""
    phone = (customer_phone or "").strip()
    if not phone:
        return None
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT * FROM loyalty_accounts WHERE business_id = ? AND customer_phone = ?",
            (business_id, phone),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        connection.close()


def get_loyalty_account_by_id_scoped(account_id, business_id):
    """Devuelve una cuenta de fidelización solo si pertenece al negocio indicado."""
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT * FROM loyalty_accounts WHERE id = ? AND business_id = ?",
            (account_id, business_id),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        connection.close()


def list_loyalty_accounts_scoped(business_id):
    """Lista las cuentas de fidelización de un negocio ordenadas por saldo desc."""
    connection = get_connection()
    try:
        rows = connection.execute(
            """SELECT id, business_id, customer_phone, customer_email, customer_name,
                      points_balance, created_at, updated_at
               FROM loyalty_accounts
               WHERE business_id = ?
               ORDER BY points_balance DESC, id ASC""",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        connection.close()


def list_points_ledger_scoped(business_id, account_id):
    """Movimientos del ledger de una cuenta del negocio (auditoría)."""
    connection = get_connection()
    try:
        rows = connection.execute(
            """SELECT id, business_id, account_id, delta, type, reason,
                      appointment_id, points_per_completed, actor_user_id, created_at
               FROM points_ledger
               WHERE business_id = ? AND account_id = ?
               ORDER BY id ASC""",
            (business_id, account_id),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        connection.close()


def insert_earn_scoped(business_id, account_id, appointment_id, points, snapshot):
    """Inserta un movimiento EARN de forma idempotente por appointment y tenant.

    Devuelve True si se insertó; False si el turno ya acreditó (IntegrityError)
    o la cantidad de puntos es <= 0. NO actualiza el saldo: lo hace el llamador
    dentro de la misma transacción.
    """
    if points <= 0:
        return False
    connection = get_connection()
    try:
        try:
            connection.execute(
                """INSERT INTO points_ledger
                   (business_id, account_id, delta, type, reason,
                    appointment_id, points_per_completed)
                   VALUES (?, ?, ?, 'earn', 'turno completado', ?, ?)""",
                (business_id, account_id, points, appointment_id, snapshot),
            )
            connection.commit()
            return True
        except sqlite3.IntegrityError:
            connection.rollback()
            return False
    finally:
        connection.close()


def insert_adjust_scoped(business_id, account_id, delta, reason, actor_user_id):
    """Inserta un movimiento de AJUSTE ADMINISTRATIVO (+/- puntos).

    Requiere motivo y actor (admin). No permite ajustar por debajo del saldo
    disponible que ya tenga la cuenta (saldo nunca negativo). No actualiza el
    saldo: el llamador lo hace dentro de la misma transacción.
    """
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("motivo obligatorio para un ajuste de puntos")
    try:
        delta_int = int(delta)
    except (TypeError, ValueError):
        raise ValueError("cantidad de puntos inválida") from None
    if delta_int == 0:
        raise ValueError("la cantidad de puntos no puede ser cero")

    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT points_balance FROM loyalty_accounts WHERE id = ? AND business_id = ?",
            (account_id, business_id),
        ).fetchone()
        if row is None:
            raise ValueError("cuenta de fidelización no encontrada")
        if row["points_balance"] + delta_int < 0:
            raise ValueError("el saldo no puede quedar negativo")

        connection.execute(
            """INSERT INTO points_ledger
               (business_id, account_id, delta, type, reason, actor_user_id)
               VALUES (?, ?, ?, 'adjust', ?, ?)""",
            (business_id, account_id, delta_int, reason, actor_user_id),
        )
        connection.commit()
        return True
    finally:
        connection.close()


def update_loyalty_balance_scoped(account_id, business_id):
    """Reconstruye el saldo de una cuenta (SUM del ledger) y lo actualiza.

    Usado para materializar el saldo tras un earn/adjust y en la reconciliación.
    Scoped por business_id.
    """
    connection = get_connection()
    try:
        row = connection.execute(
            """SELECT COALESCE(SUM(delta), 0) AS total
               FROM points_ledger
               WHERE business_id = ? AND account_id = ?""",
            (business_id, account_id),
        ).fetchone()
        balance = row["total"] if row else 0
        connection.execute(
            """UPDATE loyalty_accounts
               SET points_balance = ?, updated_at = CURRENT_TIMESTAMP
               WHERE id = ? AND business_id = ?""",
            (balance, account_id, business_id),
        )
        connection.commit()
        return balance
    finally:
        connection.close()


def recalculate_all_balances_scoped(business_id):
    """Reconstruye el saldo de TODAS las cuentas de un negocio desde el ledger."""
    connection = get_connection()
    try:
        accounts = connection.execute(
            "SELECT id FROM loyalty_accounts WHERE business_id = ?", (business_id,)
        ).fetchall()
        for acc in accounts:
            row = connection.execute(
                """SELECT COALESCE(SUM(delta), 0) AS total
                   FROM points_ledger
                   WHERE business_id = ? AND account_id = ?""",
                (business_id, acc["id"]),
            ).fetchone()
            connection.execute(
                """UPDATE loyalty_accounts
                   SET points_balance = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE id = ? AND business_id = ?""",
                (row["total"], acc["id"], business_id),
            )
        connection.commit()
        return len(accounts)
    finally:
        connection.close()


def list_reminder_candidates_scoped(remind_date):
    """Turnos confirmados para recordar (misma fecha de turno en todas las
    zonas horarias se aproxima por fecha). Independiente de tenant para que el
    runner resuelva por negocio; el despacho usa get_business_settings_scoped.

    `remind_date` es la fecha del turno (YYYY-MM-DD).
    """
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT id, business_id, customer_name, customer_email, service,
                   appointment_date, appointment_time, appointment_end,
                   management_token_hash
            FROM appointments
            WHERE status = 'confirmed'
            AND appointment_date = ?
            AND customer_email IS NOT NULL
            AND customer_email != ''
            ORDER BY business_id, appointment_time
            """,
            (remind_date,),
        ).fetchall()
    finally:
        connection.close()


def get_appointment_by_token_scoped(business_id, appointment_id, management_token):
    """Devuelve un turno del negocio si el token de gestión coincide.

    Compara el SHA-256 del token provisto con el hash almacenado (nunca se
    guarda el token en claro). Devuelve fila o None.
    """
    if not management_token:
        return None
    token_hash = hashlib.sha256(management_token.encode("utf-8")).hexdigest()
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT id, customer_name, phone, customer_email, service,
                   appointment_date, appointment_time, appointment_end,
                   duration, status, business_id
            FROM appointments
            WHERE id = ? AND business_id = ? AND management_token_hash = ?
            """,
            (appointment_id, business_id, token_hash),
        ).fetchone()
    finally:
        connection.close()


def get_appointment_scoped(business_id, appointment_id):
    """Devuelve un turno (con estado) si pertenece al negocio indicado, o None.

    Sirve para validar efectos secundarios (p.ej. reenvíos de notificaciones)
    contra el estado real del turno sin cruzar el límite del tenant.
    """
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, customer_name, phone, customer_email, service,
                   appointment_date, appointment_time, appointment_end,
                   duration, status, business_id
            FROM appointments
            WHERE id = ? AND business_id = ?
            """,
            (appointment_id, business_id),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def get_weekly_schedule_scoped(day_of_week, business_id, connection=None):
    """Devuelve el horario semanal de un negocio específico para un día."""
    return get_weekly_schedule(day_of_week, business_id, connection=connection)


def _confirmation_blocked(connection, business_id, appointment_id, locked_day):
    from services.appointments import hybrid_slot_is_blocked

    row = connection.execute(
        """SELECT appointment_date, appointment_time, appointment_end, resource_id, status
           FROM appointments WHERE business_id = ? AND id = ?""",
        (business_id, appointment_id),
    ).fetchone()
    if not row or row["appointment_date"] != locked_day or row["status"] == "cancelled":
        return True
    return hybrid_slot_is_blocked(
        connection,
        business_id,
        row["resource_id"],
        row["appointment_date"],
        row["appointment_time"],
        row["appointment_end"],
    )


def update_appointment_status_scoped(appointment_id, status, business_id):
    """Actualiza el estado de un turno del negocio indicado, serializado.

    Es la vía que usa el panel admin (`admin_cancel_appointment` y
    `admin_update_appointment_status`). Antes hacía un UPDATE suelto: sin
    transacción, sin advisory lock y sin predicado de estado. Eso la dejaba
    fuera de la serialización del resto de operaciones del calendario, así que
    una cancelación o una reprogramación concurrentes se entrelazaban con ella y
    el panel podía confirmar un cambio que nunca ocurrió.

    Ahora replica el esquema de `cancel_appointment`: transacción, advisory lock
    del DÍA del turno (mismo par `(business_id, día)` que el resto) y
    revalidación de la fila dentro de la transacción.

    Un turno `cancelled` no puede volver a `confirmed`: el cliente que canceló
    desde su enlace no debe ver reaparecer el turno porque un operador cambiara
    el estado en el panel. Se devuelve False y el llamador debe informarlo en
    lugar de reportar éxito.

    Devuelve True solo si la fila se actualizó de verdad.
    """
    if status not in {"confirmed", "cancelled", "completed", "no_show"}:
        return False
    connection = get_connection()
    try:
        connection.execute(_BEGIN_IMMEDIATE)
        try:
            if status == "confirmed":
                from services.booking_eligibility import booking_allowed, lock_business

                lock_business(connection, business_id)
                if not booking_allowed(connection, business_id):
                    connection.execute("ROLLBACK")
                    return False
            fila = connection.execute(
                "SELECT appointment_date, status FROM appointments WHERE id = ? AND business_id = ?",
                (appointment_id, business_id),
            ).fetchone()

            if fila is None:
                connection.execute("ROLLBACK")
                return False

            if fila["status"] == "cancelled" and status == "confirmed":
                connection.execute("ROLLBACK")
                return False

            try:
                acquire_business_write_lock(
                    connection, business_id, appointment_day_ordinal(fila["appointment_date"])
                )
            except sqlite3.OperationalError:
                connection.execute("ROLLBACK")
                return False

            if status == "confirmed" and _confirmation_blocked(
                connection, business_id, appointment_id, fila["appointment_date"]
            ):
                connection.execute("ROLLBACK")
                return False

            cursor = connection.execute(
                "UPDATE appointments SET status = ? "
                "WHERE id = ? AND business_id = ? AND status <> ?",
                (status, appointment_id, business_id, status),
            )

            if cursor.rowcount != 1:
                connection.execute("ROLLBACK")
                return False

            if status == "cancelled":
                from services.appointment_changes import enqueue_change

                enqueue_change(connection, business_id, appointment_id, "appointment_cancelled")
            connection.commit()
            return True
        except Exception:
            connection.execute("ROLLBACK")
            raise
    finally:
        connection.close()


# ============================================================
# AUTENTICACIÓN / AUTORIZACIÓN MULTINEGOCIO
#
# El tenant SIEMPRE se deriva del slug de la URL (resolve_business) y la
# autorización se comprueba contra business_users. Nunca se confía en
# business_id/role provenientes del cliente.
# ============================================================


def get_user_by_email_scoped(email):
    """Devuelve un usuario por email (con su id y estado)."""
    if not email:
        return None
    connection = get_connection()
    try:
        return connection.execute(
            "SELECT id, email, password_hash, active FROM users WHERE email = ?", (email,)
        ).fetchone()
    finally:
        connection.close()


def get_user_by_id_scoped(user_id):
    """Devuelve un usuario por id."""
    connection = get_connection()
    try:
        return connection.execute(
            "SELECT id, email, password_hash, active FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    finally:
        connection.close()


def set_user_password_scoped(user_id, password_hash):
    """Actualiza el hash de contraseña de un usuario."""
    connection = get_connection()
    try:
        connection.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id)
        )
        connection.commit()
    finally:
        connection.close()


def create_user_scoped(email, password_hash, active=True):
    """Crea un usuario. Devuelve el id creado o None si el email existe."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            "INSERT INTO users (email, password_hash, active) VALUES (?, ?, ?)",
            (email, password_hash, 1 if active else 0),
        )
        connection.commit()
        return cursor.lastrowid
    except sqlite3.IntegrityError:
        connection.rollback()
        return None
    finally:
        connection.close()


def get_role_id_scoped(role_name):
    """Devuelve el id del rol por nombre."""
    connection = get_connection()
    try:
        row = connection.execute("SELECT id FROM roles WHERE name = ?", (role_name,)).fetchone()
        return row["id"] if row else None
    finally:
        connection.close()


def get_membership_scoped(user_id, business_id):
    """Devuelve la membresía (user+business+rol) de un usuario en un negocio."""
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT bu.user_id, bu.business_id, r.name AS role_name
            FROM business_users bu
            JOIN roles r ON r.id = bu.role_id
            WHERE bu.user_id = ? AND bu.business_id = ?
            """,
            (user_id, business_id),
        ).fetchone()
    finally:
        connection.close()


def create_membership_scoped(user_id, business_id, role_name):
    """Asocia un usuario a un negocio con un rol. Devuelve True/False."""
    role_id = get_role_id_scoped(role_name)
    if role_id is None:
        return False
    connection = get_connection()
    try:
        try:
            connection.execute(
                """
                INSERT INTO business_users (user_id, business_id, role_id)
                VALUES (?, ?, ?)
                """,
                (user_id, business_id, role_id),
            )
            connection.commit()
            return True
        except sqlite3.IntegrityError:
            connection.rollback()
            return False
    finally:
        connection.close()


def list_members_scoped(business_id):
    """Devuelve los miembros (usuario+rol) de un negocio específico."""
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT bu.user_id, bu.business_id, bu.role_id, r.name AS role_name,
                   u.email, u.active
            FROM business_users bu
            JOIN roles r ON r.id = bu.role_id
            JOIN users u ON u.id = bu.user_id
            WHERE bu.business_id = ?
            ORDER BY u.email
            """,
            (business_id,),
        ).fetchall()
    finally:
        connection.close()


def change_membership_role_scoped(user_id, business_id, role_id):
    """Cambia el rol de una membresía solo si pertenece al negocio indicado."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            UPDATE business_users
            SET role_id = ?
            WHERE user_id = ? AND business_id = ?
            """,
            (role_id, user_id, business_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    except sqlite3.IntegrityError:
        connection.rollback()
        return False
    finally:
        connection.close()


def revoke_membership_scoped(user_id, business_id):
    """Elimina una membresía solo si pertenece al negocio indicado."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            DELETE FROM business_users
            WHERE user_id = ? AND business_id = ?
            """,
            (user_id, business_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def count_owners_scoped(business_id):
    """Cuenta los owners (rol 'owner') de un negocio específico."""
    owner_role_id = get_role_id_scoped("owner")
    if owner_role_id is None:
        return 0
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT COUNT(*) AS n
            FROM business_users
            WHERE business_id = ? AND role_id = ?
            """,
            (business_id, owner_role_id),
        ).fetchone()
        return row["n"] if row else 0
    finally:
        connection.close()


def create_session_scoped(user_id, token_hash, expires_at, *, checked_hash=None):
    """Devuelve None si cambió la credencial comprobada antes de crear la sesión."""
    connection = get_connection()
    try:
        if checked_hash is not None:
            connection.execute(_BEGIN_IMMEDIATE)
            sql = "SELECT password_hash, active FROM users WHERE id = ?"
            if get_backend() == "postgresql":
                sql += " FOR SHARE"
            user = connection.execute(sql, (user_id,)).fetchone()
            if not user or not user["active"] or user["password_hash"] != checked_hash:
                connection.rollback()
                return None
        cursor = connection.execute(
            """
            INSERT INTO sessions (user_id, token_hash, expires_at, revoked)
            VALUES (?, ?, ?, 0)
            """,
            (user_id, token_hash, expires_at),
        )
        connection.commit()
        return cursor.lastrowid
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def revoke_all_sessions_scoped(user_id):
    """Revoca todas las sesiones activas de un usuario (logout completo)."""
    connection = get_connection()
    try:
        connection.execute(
            "UPDATE sessions SET revoked = 1 WHERE user_id = ? AND revoked = 0", (user_id,)
        )
        connection.commit()
    finally:
        connection.close()


def is_session_valid_scoped(user_id, token_hash, now_iso):
    """Devuelve True si existe una sesión activa, no revocada y no expirada."""
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id FROM sessions
            WHERE user_id = ?
            AND token_hash = ?
            AND revoked = 0
            AND expires_at > ?
            """,
            (user_id, token_hash, now_iso),
        ).fetchone()
        return row is not None
    finally:
        connection.close()


# ============================================================
# PLATAFORMA / SUPERADMIN
#
# Identidad de plataforma SEPARADA de la identidad de negocio
# (users/business_users). Las funciones usan prefijo `platform_`
# para dejar explícito que NO son tenant-scoped: operan sobre la
# plataforma completa y solo las invoca el SUPERADMIN.
# ============================================================


def get_platform_user_by_email(email):
    """Devuelve un SUPERADMIN por email (sin exponer el hash puro)."""
    if not email:
        return None
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT id, email, display_name, password_hash, active
            FROM platform_users
            WHERE email = ?
            """,
            (email,),
        ).fetchone()
    finally:
        connection.close()


def get_platform_user_by_id(platform_user_id):
    """Devuelve un SUPERADMIN por id."""
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT id, email, display_name, password_hash, active
            FROM platform_users
            WHERE id = ?
            """,
            (platform_user_id,),
        ).fetchone()
    finally:
        connection.close()


def create_platform_user(email, password_hash, display_name="", active=True):
    """Crea un SUPERADMIN. Devuelve el id o None si el email existe."""
    if not email:
        return None
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            INSERT INTO platform_users (email, password_hash, display_name, active)
            VALUES (?, ?, ?, ?)
            """,
            (email.strip().lower(), password_hash, display_name, 1 if active else 0),
        )
        connection.commit()
        return cursor.lastrowid
    except sqlite3.IntegrityError:
        connection.rollback()
        return None
    finally:
        connection.close()


def list_platform_users():
    """Lista todos los SUPERADMIN (sin hash)."""
    connection = get_connection()
    try:
        rows = connection.execute(
            "SELECT id, email, display_name, active, created_at FROM platform_users ORDER BY id"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def set_platform_user_active(platform_user_id, active):
    """Activa/desactiva un SUPERADMIN."""
    connection = get_connection()
    try:
        connection.execute(
            "UPDATE platform_users SET active = ? WHERE id = ?",
            (1 if active else 0, platform_user_id),
        )
        connection.commit()
    finally:
        connection.close()


def set_platform_user_password(platform_user_id, password_hash):
    """Actualiza el hash de contraseña de un SUPERADMIN."""
    connection = get_connection()
    try:
        connection.execute(
            "UPDATE platform_users SET password_hash = ? WHERE id = ?",
            (password_hash, platform_user_id),
        )
        connection.commit()
    finally:
        connection.close()


def create_platform_session(platform_user_id, token_hash, expires_at):
    """Crea una sesión de SUPERADMIN. Devuelve el id de sesión."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            INSERT INTO platform_sessions (platform_user_id, token_hash, expires_at, revoked)
            VALUES (?, ?, ?, 0)
            """,
            (platform_user_id, token_hash, expires_at),
        )
        connection.commit()
        return cursor.lastrowid
    finally:
        connection.close()


def revoke_all_platform_sessions(platform_user_id):
    """Revoca todas las sesiones activas de un SUPERADMIN (logout)."""
    connection = get_connection()
    try:
        connection.execute(
            """
            UPDATE platform_sessions
            SET revoked = 1
            WHERE platform_user_id = ? AND revoked = 0
            """,
            (platform_user_id,),
        )
        connection.commit()
    finally:
        connection.close()


def is_platform_session_valid(platform_user_id, token_hash, now_iso):
    """True si la sesión de SUPERADMIN está activa, no revocada y sin expirar."""
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id FROM platform_sessions
            WHERE platform_user_id = ?
            AND token_hash = ?
            AND revoked = 0
            AND expires_at > ?
            """,
            (platform_user_id, token_hash, now_iso),
        ).fetchone()
        return row is not None
    finally:
        connection.close()


def _insert_platform_action(
    connection, platform_user_id, actor_email, business_id, action, detail, ip_address
):
    return connection.execute(
        """
        INSERT INTO audit_log
        (platform_user_id, actor_email, business_id, action, detail, ip_address)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (platform_user_id, (actor_email or ""), business_id, action, detail, ip_address),
    )


def log_platform_action(
    platform_user_id, actor_email, business_id, action, detail="", ip_address=""
):
    """Registra una acción de plataforma en audit_log (nunca secretos)."""
    connection = get_connection()
    try:
        cursor = _insert_platform_action(
            connection, platform_user_id, actor_email, business_id, action, detail, ip_address
        )
        connection.commit()
        return cursor.lastrowid
    finally:
        connection.close()


def list_audit_log(limit=100):
    """Devuelve las últimas acciones de plataforma (auditoría)."""
    try:
        limit_int = max(1, min(int(limit), 1000))
    except (TypeError, ValueError):
        limit_int = 100
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT id, actor_email, business_id, action, detail, ip_address, created_at
            FROM audit_log
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit_int,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def get_business_by_id_platform(business_id):
    """Devuelve un negocio (con estado active/pending) por id, uso plataforma."""
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, name, slug, active, pending, created_at
            FROM businesses
            WHERE id = ?
            """,
            (business_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def list_businesses_for_platform():
    """Lista negocios con datos de negocio (owner, estado) para el SUPERADMIN.

    Devuelve: id, name, slug, active, pending, created_at, owner_email, member_count.
    No expone datos de clientes ni tablas de negocio.
    """
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT b.id, b.name, b.slug, b.active, b.pending, b.created_at,
                   (SELECT u.email
                    FROM business_users bu
                    JOIN roles r ON r.id = bu.role_id
                    JOIN users u ON u.id = bu.user_id
                    WHERE bu.business_id = b.id AND r.name = 'owner'
                    ORDER BY bu.id LIMIT 1) AS owner_email,
                   (SELECT COUNT(*) FROM business_users bu2
                    WHERE bu2.business_id = b.id) AS member_count
            FROM businesses b
            ORDER BY b.id
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def set_business_active(business_id, active):
    """Activa/desactiva un negocio (plataforma). Devuelve True si cambió."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            "UPDATE businesses SET active = ? WHERE id = ?", (1 if active else 0, business_id)
        )
        connection.commit()
        return cursor.rowcount > 0
    finally:
        connection.close()


def set_business_pending(business_id, pending):
    """Marca un negocio como pendiente de aprobación (o lo aprueba: pending=0).

    Devuelve True si cambió. `pending=0` significa "aprobado por superadmin".
    NOTA: no cambia `active`; el flujo de aprobación completa el estado con
    set_business_active(business_id, 1).
    """
    connection = get_connection()
    try:
        cursor = connection.execute(
            "UPDATE businesses SET pending = ? WHERE id = ?", (1 if pending else 0, business_id)
        )
        connection.commit()
        return cursor.rowcount > 0
    finally:
        connection.close()


# ============================================================
# INVITACIONES (establecimiento de contraseña del owner)
#
# El token SIEMPRE se guarda con hash SHA-256; el plaintext solo existe en
# el email/enlace que se le muestra al SUPERADMIN en la respuesta de alta.
# ============================================================


def create_invitation(business_id, user_id, email, role_name, token_hash, expires_at):
    """Crea una invitación pendiente. Devuelve el id creado."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            INSERT INTO invitations
            (business_id, user_id, role_name, email, token_hash, expires_at, used_at)
            VALUES (?, ?, ?, ?, ?, ?, NULL)
            """,
            (business_id, user_id, role_name, email, token_hash, expires_at),
        )
        connection.commit()
        return cursor.lastrowid
    finally:
        connection.close()


def get_invitation_by_token_hash(business_id, token_hash):
    """Devuelve la invitación activa de un negocio para un token dado.

    Activa = no usada, sin expirar y del negocio indicado.
    """
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT i.*, b.name AS business_name, b.slug AS business_slug,
                   u.email AS user_email
            FROM invitations i
            JOIN businesses b ON b.id = i.business_id
            JOIN users u ON u.id = i.user_id
            WHERE i.business_id = ?
            AND i.token_hash = ?
            AND i.used_at IS NULL AND i.revoked_at IS NULL
            AND i.expires_at > datetime('now')
            """,
            (business_id, token_hash),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def get_any_invitation_by_token_hash(token_hash):
    """Devuelve la invitación activa por token (sin filtrar negocio).

    Útil para resolver el slug desde la URL de invitación; igualmente se
    revalida contra el business_id de la ruta.
    """
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT i.*, b.name AS business_name, b.slug AS business_slug,
                   u.email AS user_email
            FROM invitations i
            JOIN businesses b ON b.id = i.business_id
            JOIN users u ON u.id = i.user_id
            WHERE i.token_hash = ?
            AND i.used_at IS NULL
            AND i.expires_at > datetime('now')
            """,
            (token_hash,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def mark_invitation_used(invitation_id):
    """Marca la invitación como usada (timestamp actual)."""
    connection = get_connection()
    try:
        connection.execute(
            "UPDATE invitations SET used_at = datetime('now') WHERE id = ?", (invitation_id,)
        )
        connection.commit()
    finally:
        connection.close()


def consume_invitation_atomically(business_id, token_hash, password_hash, terms_acceptance=None):
    """Consume una invitación y activa su usuario en una única transacción.

    El UPDATE condicional es el lock lógico: exactamente una conexión puede
    obtener rowcount=1 para un token vigente.
    """
    connection = get_connection()
    try:
        connection.execute(_BEGIN_IMMEDIATE)
        row = connection.execute(
            """SELECT user_id FROM invitations
               WHERE business_id = ? AND token_hash = ?
                 AND used_at IS NULL AND revoked_at IS NULL
                 AND expires_at > datetime('now')""",
            (business_id, token_hash),
        ).fetchone()
        if row is None:
            connection.rollback()
            return None
        cursor = connection.execute(
            """UPDATE invitations SET used_at = datetime('now')
               WHERE business_id = ? AND token_hash = ?
                 AND used_at IS NULL AND revoked_at IS NULL
                 AND expires_at > datetime('now')""",
            (business_id, token_hash),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            return None
        cursor = connection.execute(_ACTIVATE_USER_PASSWORD, (password_hash, row["user_id"]))
        if cursor.rowcount != 1:
            connection.rollback()
            return None
        _record_legal_acceptance(connection, terms_acceptance, business_id=business_id)
        connection.commit()
        return row["user_id"]
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def list_invitations(business_id):
    """Lista invitaciones de un negocio (plataforma), sin tokens."""
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT id, user_id, role_name, email, expires_at, used_at, revoked_at, created_at
            FROM invitations
            WHERE business_id = ?
            ORDER BY id DESC
            """,
            (business_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def revoke_active_invitations(business_id, user_id):
    connection = get_connection()
    try:
        cursor = connection.execute(
            """UPDATE invitations SET revoked_at = datetime('now')
               WHERE business_id = ? AND user_id = ?
                 AND used_at IS NULL AND revoked_at IS NULL
                 AND expires_at > datetime('now')""",
            (business_id, user_id),
        )
        connection.commit()
        return cursor.rowcount
    finally:
        connection.close()


def set_user_active(user_id, active):
    """Activa/desactiva un usuario de negocio (usado al aceptar invitación)."""
    connection = get_connection()
    try:
        connection.execute(
            "UPDATE users SET active = ? WHERE id = ?", (1 if active else 0, user_id)
        )
        connection.commit()
    finally:
        connection.close()


# ============================================================
# PASSWORD RESET TOKENS
#
# Separados de `invitations`: los tokens de reset no tienen semántica de
# negocio/rol, aplican a cualquier usuario activo y son de un solo uso.
# El token siempre se guarda con hash SHA-256; el plaintext viaja solo en
# el email al destinatario correcto.
# ============================================================


def _reset_timestamp(value):
    # SQLite compara texto UTC sin zona. TIMESTAMPTZ necesita el offset explícito.
    if get_backend() == "postgresql":
        return value.isoformat(sep=" ", timespec="seconds")
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _reset_now():
    return _reset_timestamp(datetime.datetime.now(datetime.UTC))


def create_password_reset_token(user_id, token_hash, expires_at, *, requested_at=None):
    """Serializa la emisión por usuario y revoca el anterior en la misma transacción."""
    requested_at = requested_at or datetime.datetime.now(datetime.UTC)
    if get_backend() == "sqlite":
        requested_at = requested_at.replace(tzinfo=None)
    created_at = requested_at.isoformat(sep=" ", timespec="microseconds")
    connection = get_connection()
    try:
        connection.execute(_BEGIN_IMMEDIATE)
        sql = "SELECT id FROM users WHERE id = ? AND active = TRUE"
        if get_backend() == "postgresql":
            sql += " FOR UPDATE"
        if connection.execute(sql, (user_id,)).fetchone() is None:
            connection.rollback()
            return None
        # Una tarea demorada no debe invalidar un enlace solicitado más tarde,
        # aunque ese enlace ya se haya consumido. La fila de usuario sigue bloqueada.
        if connection.execute(
            "SELECT 1 FROM password_reset_tokens WHERE user_id = ? AND created_at >= ? LIMIT 1",
            (user_id, created_at),
        ).fetchone():
            connection.rollback()
            return None
        connection.execute(
            """UPDATE password_reset_tokens SET used_at = ?
               WHERE user_id = ? AND used_at IS NULL""",
            (_reset_now(), user_id),
        )
        cursor = connection.execute(
            """INSERT INTO password_reset_tokens
               (user_id, token_hash, expires_at, used_at, created_at)
               VALUES (?, ?, ?, NULL, ?)""",
            (user_id, token_hash, expires_at, created_at),
        )
        connection.commit()
        return cursor.lastrowid
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def get_password_reset_token(token_hash):
    """Devuelve el token de reset activo por hash (no usado, sin expirar)."""
    connection = get_connection()
    try:
        now_iso = _reset_now()
        row = connection.execute(
            """
            SELECT prt.*, u.email AS user_email
            FROM password_reset_tokens prt
            JOIN users u ON u.id = prt.user_id
            WHERE prt.token_hash = ? AND u.active = TRUE
              AND prt.used_at IS NULL
              AND prt.expires_at > ?
            """,
            (token_hash, now_iso),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def consume_password_reset_token(token_hash, password_hash, ip_address=""):
    """Consume un token de reset, establece la contraseña y marca el token como usado.

    El UPDATE condicional es el lock lógico: exactamente una conexión puede
    obtener rowcount=1 para un token vigente. Devuelve (user_id, email) o None.

    Bloquea primero el usuario, igual que la emisión, para serializar bajas y resets.
    """
    connection = get_connection()
    try:
        connection.execute(_BEGIN_IMMEDIATE)
        sql = """SELECT prt.user_id, u.email FROM password_reset_tokens prt
                 JOIN users u ON u.id = prt.user_id
                 WHERE prt.token_hash = ? AND prt.used_at IS NULL AND u.active = TRUE"""
        if get_backend() == "postgresql":
            sql += " FOR UPDATE OF u"
        row = connection.execute(sql, (token_hash,)).fetchone()
        if row is None:
            connection.rollback()
            return None
        now_iso = _reset_now()
        cursor = connection.execute(
            """UPDATE password_reset_tokens
               SET used_at = ?
               WHERE token_hash = ?
                 AND used_at IS NULL
                 AND expires_at > ?""",
            (now_iso, token_hash, now_iso),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            return None
        cursor = connection.execute(_RESET_USER_PASSWORD, (password_hash, row["user_id"]))
        if cursor.rowcount != 1:
            connection.rollback()
            return None
        connection.execute(
            "UPDATE sessions SET revoked = TRUE WHERE user_id = ? AND revoked = FALSE",
            (row["user_id"],),
        )
        _insert_platform_action(
            connection,
            None,
            row["email"],
            None,
            "password_changed",
            "Contraseña restablecida",
            ip_address,
        )
        connection.commit()
        return row["user_id"], row["email"]
    except Exception:
        connection.rollback()
        logger.error("No se pudo confirmar el cambio de contraseña y su auditoría")
        raise
    finally:
        connection.close()


# ============================================================
# STAFF INVITATIONS (reutiliza la tabla invitations)
#
# La tabla `invitations` ya soporta role_name, por lo que se reutiliza para
# invitaciones de staff/admin. La diferencia con el owner:
# - El usuario puede no existir todavía → se crea inactivo (active=0)
# - Al aceptar la invitación, se crea la membership con el rol indicado
# ============================================================


def consume_staff_invitation_atomically(business_id, token_hash, password_hash):
    """Consume una invitación de staff/admin y crea la membership.

    A diferencia de `consume_invitation_atomically` (owner), aquí:
    - Se activa el usuario (active=1)
    - Se establece la contraseña
    - Se crea la membership (business_users) con el role_name de la invitación

    Devuelve {"user_id": int, "role_name": str} o None si el token no es válido.
    """
    connection = get_connection()
    try:
        connection.execute(_BEGIN_IMMEDIATE)
        row = connection.execute(
            """SELECT user_id, role_name FROM invitations
               WHERE business_id = ? AND token_hash = ?
                 AND used_at IS NULL AND revoked_at IS NULL
                 AND expires_at > datetime('now')""",
            (business_id, token_hash),
        ).fetchone()
        if row is None:
            connection.rollback()
            return None
        cursor = connection.execute(
            """UPDATE invitations SET used_at = datetime('now')
               WHERE business_id = ? AND token_hash = ?
                 AND used_at IS NULL AND revoked_at IS NULL
                 AND expires_at > datetime('now')""",
            (business_id, token_hash),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            return None
        connection.execute(_ACTIVATE_USER_PASSWORD, (password_hash, row["user_id"]))
        role_id = connection.execute(
            "SELECT id FROM roles WHERE name = ?", (row["role_name"],)
        ).fetchone()
        if role_id is None:
            connection.rollback()
            return None
        connection.execute(
            """INSERT OR IGNORE INTO business_users (user_id, business_id, role_id)
               VALUES (?, ?, ?)""",
            (row["user_id"], business_id, role_id["id"]),
        )
        connection.commit()
        return {"user_id": row["user_id"], "role_name": row["role_name"]}
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
