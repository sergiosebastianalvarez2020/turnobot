import hashlib
import logging
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import date as dt_date
from datetime import datetime, timedelta
from datetime import time as dt_time
from typing import Any, TypedDict, Unpack
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database.database import (
    acquire_business_write_lock,
    appointment_day_ordinal,
    contact_lock_ordinal,
    get_active_services_scoped,
    get_business_settings_scoped,
    get_connection,
    get_resource_scoped,
    get_weekly_schedule_scoped,
)
from email_validation import is_valid_email
from services import domicilio, domicilio_booking
from services.booking_eligibility import booking_allowed
from services.booking_eligibility import lock_business as lock_billing_business
from services.calendar_availability import calendar_availability

logger = logging.getLogger(__name__)
DEFAULT_TIMEZONE = "America/Argentina/Buenos_Aires"
_BUSINESS_ID_REQUIRED = "business_id es obligatorio"
_BEGIN_IMMEDIATE = "BEGIN IMMEDIATE"


def _validate_resource(resource_id, business_id, connection=None):
    """Valida que `resource_id` pertenezca al negocio indicado.

    Devuelve (resource_id_validado | None, reason | None).

    - resource_id None -> (None, None): negocio sin recursos o reserva global.
    - resource_id inválido o de OTRO negocio -> (None, "invalid_resource").
    Nunca se confía en el id crudo recibido del cliente: siempre se comprueba
    su business_id en la tabla resources.
    """
    if resource_id is None:
        return None, None
    try:
        resource_id_int = int(resource_id)
        if resource_id_int <= 0:
            return None, "invalid_resource"
    except (ValueError, TypeError):
        return None, "invalid_resource"
    resource = get_resource_scoped(resource_id_int, business_id, connection=connection)
    if resource is None or not resource["active"]:
        return None, "invalid_resource"
    return resource_id_int, None


def _to_minutes(hm):
    """Convierte 'HH:MM' o datetime.time a minutos desde medianoche."""
    if isinstance(hm, dt_time):
        return hm.hour * 60 + hm.minute
    hour, minute = hm.split(":")
    return int(hour) * 60 + int(minute)


def _appointment_day_ordinal(appointment_date):
    """Clave de lock por día para un negocio.

    Delega en `database.database.appointment_day_ordinal` para que la capa de
    servicios y `update_appointment_status_scoped` usen la MISMA clave: si
    calcularan el ordinal de forma distinta, dos operaciones que也应该
    serializarse tomarían locks diferentes y no se protegerían.
    """
    return appointment_day_ordinal(appointment_date)


def _to_hhmm(minutes):
    """Convierte minutos desde medianoche a 'HH:MM' (con ceros a la izquierda)."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _fits_closing(date, time, end_minutes, business_id, connection=None):
    """Devuelve True si un turno que comienza en `time` y termina en
    `end_minutes` cabe dentro del cierre del bloque (mañana/tarde) que lo
    contiene. Permite terminar exactamente al cierre."""
    if isinstance(date, dt_date):
        appointment_date = date
    else:
        appointment_date = datetime.strptime(date, "%Y-%m-%d").date()
    schedule = get_weekly_schedule_scoped(
        appointment_date.weekday(), business_id, connection=connection
    )
    if not schedule or not schedule["is_open"]:
        return False
    start_minutes = _to_minutes(time)
    for start, end in (
        (schedule["morning_start"], schedule["morning_end"]),
        (schedule["afternoon_start"], schedule["afternoon_end"]),
    ):
        if not start or not end:
            continue
        block_start = _to_minutes(start)
        block_end = _to_minutes(end)
        if block_start <= start_minutes < block_end:
            return end_minutes <= block_end
    return False


def get_business_timezone(business_id, connection=None):
    settings = get_business_settings_scoped(business_id, connection=connection)
    configured_timezone = (
        settings["timezone"] if settings and settings["timezone"] else DEFAULT_TIMEZONE
    )
    try:
        ZoneInfo(configured_timezone)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return DEFAULT_TIMEZONE
    return configured_timezone


# ============================================================
# FUNCIONES DE VALIDACIÓN
# ============================================================


def validate_phone(phone):
    """
    Valida que el teléfono:
    - contenga solo dígitos
    - tenga al menos 7 dígitos

    Devuelve True si es válido, False si no.
    """
    if not phone or not isinstance(phone, str):
        return False

    phone_clean = normalize_phone(phone)

    if not phone_clean:
        return False

    # Verificar que tenga al menos 7 dígitos
    if len(phone_clean) < 7:
        return False

    return True


def normalize_phone(phone):
    """Normaliza teléfonos para aceptar espacios, guiones y prefijo +."""
    if not phone or not isinstance(phone, str):
        return ""
    phone_clean = re.sub(r"[\s()-]", "", phone.strip())
    if phone_clean.startswith("+"):
        phone_clean = phone_clean[1:]
    return phone_clean if phone_clean.isdigit() else ""


def validate_customer_name(customer_name):
    """
    Valida que el nombre del cliente:
    - sea un string
    - tenga al menos 2 caracteres

    Devuelve True si es válido, False si no.
    """
    if not customer_name or not isinstance(customer_name, str):
        return False

    # Remover espacios en blanco al inicio y final
    name_clean = customer_name.strip()

    # Verificar que tenga al menos 2 caracteres
    if len(name_clean) < 2:
        return False

    return True


def validate_email(email):
    """Valida un email. Devuelve True si es válido, False si no.

    Acepta None/vacío como valor no presente (para no forzar email en
    flujos donde no aplica). Un email no vacío debe tener formato básico.
    """
    if not email or not isinstance(email, str):
        return True
    cleaned = email.strip()
    if not cleaned:
        return True
    return is_valid_email(cleaned)


# ============================================================
# CUPO DE RESERVAS ACTIVAS POR CONTACTO (Fase 1 anti-abuso)
# ============================================================

# Máximo de turnos confirmados A FUTURO que un mismo contacto (teléfono o
# email) puede retener en un negocio.
#
# Justificación: un turno confirmado ocupa una franja de la agenda que nadie
# más puede usar (índice único por slot), así que el daño de un bot es
# proporcional a la cantidad de franjas que logra retener. Acotar por contacto
# limita el daño a `MAX_ACTIVE_BOOKINGS_PER_CONTACT` franjas por teléfono/email
# sin exigir backend de contadores externo: la propia base es la fuente de
# verdad (atómica, compartida entre workers, sobrevive reinicios).
#
# El valor cubre el caso legítimo de reservas de grupo (una persona reserva
# para su familia/amigos, típicamente <= 5) y deja fuera el relleno masivo.
# Empieza en 5 y se cuenta solo turnos `confirmed` futuros: cancelar libera
# cupo, y el historial pasado no penaliza a nadie.
MAX_ACTIVE_BOOKINGS_PER_CONTACT = 5


def _to_date_value(value):
    """Convierte la fecha devuelta por el backend en `datetime.date`.

    SQLite guarda `appointment_date` como TEXT ('YYYY-MM-DD'); PostgreSQL como
    DATE y entrega `datetime.date`. Devuelve None si el valor es ilegible.
    """
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, dt_date):
        return value
    if isinstance(value, str):
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def _upcoming_confirmed_count(
    connection, business_id, phone=None, email=None, exclude_appointment_id=None, limit=0
):
    """Cuenta turnos `confirmed` A FUTURO de un contacto dentro de una transacción.

    Es la ÚNICA query de conteo del cupo: la usan tanto el chequeo anticipado de
    las rutas como el enforcement transaccional, para que no puedan divergir.

    Debe correr bajo serialización por contacto (advisory lock en PostgreSQL,
    `BEGIN IMMEDIATE` en SQLite) cuando se usa para decidir un INSERT: recién ahí
    el check-then-act es atómico.

    - `phone`: teléfono YA normalizado (solo dígitos).
    - `email`: email YA normalizado (minúsculas).
    - `exclude_appointment_id`: turno a no contar (la reserva que se está
      reprogramando, que sigue `confirmed` durante la transacción).
    - `limit`: cota del conteo devuelto (limit + 1 alcanza para decidir).

    El "hoy" se resuelve en la zona horaria del negocio y la comparación de
    fechas se hace en Python, porque SQLite entrega TEXT y PostgreSQL DATE.
    """
    clauses = []
    params = []
    if phone:
        clauses.append("phone = ?")
        params.append(phone)
    if email:
        clauses.append("LOWER(customer_email) = ?")
        params.append(email)
    if not clauses:
        return 0
    if exclude_appointment_id is not None:
        clauses.append("id != ?")
        params.append(exclude_appointment_id)

    today = datetime.now(ZoneInfo(get_business_timezone(business_id, connection=connection))).date()
    rows = connection.execute(
        f"""
        SELECT appointment_date
        FROM appointments
        WHERE business_id = ?
        AND status = 'confirmed'
        AND {" AND ".join(clauses)}
        ORDER BY appointment_date DESC
        LIMIT ?
        """,
        (business_id, *params, limit + 1),
    ).fetchall()

    upcoming = 0
    for row in rows:
        date_value = _to_date_value(row["appointment_date"])
        if date_value is not None and date_value >= today:
            upcoming += 1
    return upcoming


def _check_contact_limit_exceeded(
    connection, business_id, phone, email, exclude_appointment_id, limit
):
    """Comprueba si un contacto (teléfono/email) supera el cupo de reservas futuras.

    Debe invocarse con phone/email YA normalizados (teléfono en dígitos, email en minúsculas).
    El llamador es responsable de la normalización y de la gestión de la conexión.

    Returns:
        "phone" | "email" si el contacto supera el cupo, None en caso contrario.
    """
    for kind, value in (("phone", phone), ("email", email)):
        if not value:
            continue
        upcoming = _upcoming_confirmed_count(
            connection,
            business_id,
            phone=value if kind == "phone" else None,
            email=value if kind == "email" else None,
            exclude_appointment_id=exclude_appointment_id,
            limit=limit,
        )
        if upcoming >= limit:
            return kind
    return None


def get_contact_booking_limit(
    phone, email, business_id, limit=None, connection=None, exclude_appointment_id=None
):
    """Indica si un contacto ya alcanzó el cupo de turnos confirmados futuros.

    Chequeo ANTICIPADO (fail fast) para los dos puntos de entrada públicos: una
    solicitud bloqueada no paga el costo de las validaciones. NO es la garantía
    definitiva: corre fuera de la transacción que crea el turno. El enforcement
    atómico vive en `enforce_contact_booking_limit`, dentro de
    `create_appointment`/`reschedule_appointment`.

    El conteo usa SIEMPRE el `business_id` resuelto por el servidor (nunca uno
    recibido del cliente), de modo que un tenant no puede afectar el cupo de
    otro, y se hace sobre teléfono normalizado y email normalizado (minúsculas)
    para que las variantes de formato compartan cupo.

    Args:
        phone: teléfono declarado por el cliente.
        email: email declarado por el cliente.
        business_id: negocio resuelto por el servidor.
        limit: máximo permitido (por defecto MAX_ACTIVE_BOOKINGS_PER_CONTACT).
        connection: conexión reutilizable (opcional).
        exclude_appointment_id: turno a excluir del conteo (reprogramación).

    Returns:
        None si el contacto puede reservar; "phone" o "email" si alcanzó el
        cupo (sin detallar datos personales en el mensaje al cliente).
    """
    if business_id is None:
        return None

    limit = MAX_ACTIVE_BOOKINGS_PER_CONTACT if limit is None else limit
    if limit <= 0:
        return None

    normalized_phone = normalize_phone(phone)
    normalized_email = (email or "").strip().lower()
    if not normalized_phone and not normalized_email:
        return None

    owns_connection = connection is None
    if owns_connection:
        connection = get_connection()
    try:
        exceeded = _check_contact_limit_exceeded(
            connection,
            business_id,
            normalized_phone,
            normalized_email,
            exclude_appointment_id,
            limit,
        )
        if exceeded:
            return exceeded
    finally:
        if owns_connection:
            connection.close()

    return None


def acquire_contact_locks(connection, business_id, phone=None, email=None):
    """Toma los advisory locks por contacto, ANTES que los de calendario.

    Serializa, dentro del negocio, todas las operaciones del MISMO contacto:
    recién con eso el recontaje del cupo dentro de la transacción es confiable,
    incluidos dos requests que reservan días DISTINTOS (el lock de calendario por
    sí solo no las cruza).

    Sin `hash()` ni datos personales persistentes: la clave se deriva con
    `database.contact_lock_ordinal` (BLAKE2b, estable entre procesos) y el valor
    crudo nunca se guarda ni se registra.

    Orden FIJO teléfono -> email, y siempre antes de `_acquire_day_locks`, que es
    el orden global que evita deadlocks: ninguna transacción toma un lock de
    calendario y después uno de contacto.

    En SQLite es no-op: `BEGIN IMMEDIATE` ya serializa a los escritores.
    """
    ordinals = []
    for contact in (phone, email):
        ordinal = contact_lock_ordinal(contact)
        if ordinal:
            ordinals.append(ordinal)
    for ordinal in sorted(set(ordinals)):
        acquire_business_write_lock(connection, business_id, ordinal)


def enforce_contact_booking_limit(
    connection, business_id, phone, email, limit=None, exclude_appointment_id=None
):
    """Revisa el cupo DENTRO de la transacción que va a escribir el turno.

    Es el enforcement real: se ejecuta después de `BEGIN IMMEDIATE` y de tomar
    los locks por contacto, y antes del INSERT/UPDATE, de modo que dos requests
    simultáneas del mismo contacto no puedan ambas leer el mismo cupo libre.

    Debe invocarse con los valores YA normalizados (teléfono en dígitos, email
    en minúsculas).

    Returns:
        None si hay cupo; "phone" o "email" si se alcanzó el límite.
    """
    limit = MAX_ACTIVE_BOOKINGS_PER_CONTACT if limit is None else limit
    if limit <= 0 or business_id is None:
        return None

    return _check_contact_limit_exceeded(
        connection, business_id, phone, email, exclude_appointment_id, limit
    )


# ============================================================
# HORARIOS DISPONIBLES
# ============================================================


def _resolve_service_duration(service, duration, services, slot_duration):
    """Duración efectiva del servicio, o None si la config es inválida."""
    if duration is not None and duration <= 0:
        return None
    if duration is not None:
        return duration
    if service is None:
        return max((item["duration"] for item in services), default=slot_duration)
    selected = next((item for item in services if item["name"] == service), None)
    if selected is None or selected["duration"] <= 0:
        return None
    return selected["duration"]


def _block_bounds(start, end):
    if isinstance(start, dt_time):
        return (datetime.combine(datetime.today(), start), datetime.combine(datetime.today(), end))
    return datetime.strptime(start, "%H:%M"), datetime.strptime(end, "%H:%M")


def _slots_for_block(start, end, service_duration, step):
    if not start or not end:
        return []
    opening, closing = _block_bounds(start, end)
    slots = []
    current = opening
    while current < closing:
        if current + timedelta(minutes=service_duration) <= closing:
            slots.append(current.strftime("%H:%M"))
        current += timedelta(minutes=step)
    return slots


def _business_blocks(schedule):
    if not schedule or not schedule["is_open"]:
        return []
    return [
        (start, end)
        for start, end in (
            (schedule["morning_start"], schedule["morning_end"]),
            (schedule["afternoon_start"], schedule["afternoon_end"]),
        )
        if start and end
    ]


def _intersect_blocks(left, right):
    intersections = []
    for left_start, left_end in left:
        for right_start, right_end in right:
            start = max(_to_minutes(left_start), _to_minutes(right_start))
            end = min(_to_minutes(left_end), _to_minutes(right_end))
            if start < end:
                intersections.append((_to_hhmm(start), _to_hhmm(end)))
    return intersections


def _service_mode_permitted(connection, business_id, service, modality):
    row = connection.execute(
        "SELECT id FROM services WHERE business_id=? AND name=? AND active",
        (business_id, service["name"]),
    ).fetchone()
    return bool(row and domicilio.mode_permitted(connection, business_id, row["id"], modality))


def get_available_slots(
    date,
    business_id,
    service=None,
    duration=None,
    connection=None,
    resource_id=None,
    modality="local",
    existing_home=False,
):
    """Construye la grilla de horarios a partir de la configuración del negocio.

    slot_duration es la GRANULARIDAD de la grilla (paso entre comienzos),
    NO la duración de reserva. Un slot es válido si su comienzo más el
    servicio activo más largo cabe antes del cierre del bloque
    (mañana/tarde) correspondiente.

    break_between_slots se conserva como intervalo agregado al paso entre
    comienzos de slots (comportamiento histórico): el paso efectivo es
    slot_duration + break_between_slots.
    """
    owns_connection = connection is None
    if owns_connection:
        connection = get_connection()
    try:
        appointment_date = datetime.strptime(str(date)[:10], "%Y-%m-%d").date()
        schedule = get_weekly_schedule_scoped(
            appointment_date.weekday(), business_id, connection=connection
        )
        business_blocks = _business_blocks(schedule)
        settings = get_business_settings_scoped(business_id, connection=connection)
        slot_duration = settings["slot_duration"] if settings and settings["slot_duration"] else 60
        break_between_slots = (
            settings["break_between_slots"] if settings and settings["break_between_slots"] else 0
        )
        services = get_active_services_scoped(business_id, connection=connection)
        allowed_services = [
            item
            for item in services
            if existing_home or _service_mode_permitted(connection, business_id, item, modality)
        ]
        eligible = (
            allowed_services
            if service is None
            else [item for item in allowed_services if item["name"] == service]
        )
        if duration is not None:
            service_duration = duration if duration > 0 else None
        elif service is not None:
            service_duration = eligible[0]["duration"] if eligible else None
        else:
            service_duration = max((item["duration"] for item in eligible), default=slot_duration)
        if service_duration is None or not business_blocks:
            return []
        selected_service = next((item for item in eligible if item["name"] == service), None)
        if selected_service is None and eligible:
            selected_service = eligible[0]
        service_id_row = (
            connection.execute(
                "SELECT id FROM services WHERE business_id=? AND name=? AND active",
                (business_id, selected_service["name"]),
            ).fetchone()
            if selected_service
            else None
        )
        service_id = service_id_row["id"] if service_id_row else -1
        custom_blocks = (
            domicilio.schedule_for_existing_home(
                connection, business_id, resource_id, appointment_date.weekday()
            )
            if existing_home and modality == "domicilio"
            else domicilio.schedule_for_booking(
                connection,
                business_id,
                service_id,
                resource_id,
                modality,
                appointment_date.weekday(),
            )
        )
        if custom_blocks is None:
            blocks = business_blocks
        elif not custom_blocks:
            return []
        else:
            blocks = _intersect_blocks(business_blocks, custom_blocks)
        step = slot_duration + break_between_slots
        slots = []
        for start, end in blocks:
            slots.extend(_slots_for_block(start, end, service_duration, step))
        return slots
    finally:
        if owns_connection:
            connection.close()


# ============================================================
# VALIDAR FECHA
# ============================================================


def validate_appointment_date(date, business_id, connection=None):
    """
    Valida que la fecha del turno:

    - tenga formato YYYY-MM-DD
    - no sea anterior a hoy
    - no sea domingo

    business_id es obligatorio: el horario se resuelve SIEMPRE con scope
    de negocio (nunca se cae al horario de otro tenant).

    Devuelve:

        {
            "valid": True,
            "reason": None
        }

    o:

        {
            "valid": False,
            "reason": "..."
        }
    """

    try:
        if isinstance(date, dt_date):
            appointment_date = date
        else:
            appointment_date = datetime.strptime(date, "%Y-%m-%d").date()

    except (ValueError, TypeError):
        import logging

        logging.getLogger(__name__).error(
            "validate_appointment_date error: no se pudo interpretar la fecha recibida"
        )
        return {"valid": False, "reason": "invalid_date"}

    today = datetime.now(ZoneInfo(get_business_timezone(business_id, connection=connection))).date()

    # --------------------------------------------------------
    # FECHA PASADA
    # --------------------------------------------------------

    if appointment_date < today:
        return {"valid": False, "reason": "past_date"}

    schedule = get_weekly_schedule_scoped(
        appointment_date.weekday(), business_id, connection=connection
    )

    if not schedule or not schedule["is_open"]:
        return {"valid": False, "reason": "closed_day"}

    return {"valid": True, "reason": None}


def validate_appointment_time(date, time, business_id=None, connection=None):
    """Valida HH:MM y evita reservar una hora pasada del día actual."""
    try:
        parsed_time = datetime.strptime(time, "%H:%M").time()
        appointment_date = datetime.strptime(date, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return False, "invalid_time"

    now = datetime.now(ZoneInfo(get_business_timezone(business_id, connection=connection)))
    if appointment_date == now.date() and parsed_time <= now.time().replace(
        second=0, microsecond=0
    ):
        return False, "past_time"
    return True, None


# ============================================================
# CONSULTAR DISPONIBILIDAD
# ============================================================


def _calendar_slots(connection, business_id, resource_id, day, slots, duration):
    availability = calendar_availability(
        connection, business_id, resource_id, day, get_business_timezone(business_id, connection)
    )
    if availability is None:
        return slots
    if duration is None:
        settings = get_business_settings_scoped(business_id, connection=connection)
        services = get_active_services_scoped(business_id, connection=connection)
        duration = _resolve_service_duration(
            None, None, services, (settings and settings["slot_duration"]) or 60
        )
    return [
        slot
        for slot in slots
        if availability.permits(_to_minutes(slot), _to_minutes(slot) + duration)
    ]


def hybrid_slot_is_blocked(connection, business_id, resource_id, day, start, end):
    availability = calendar_availability(
        connection,
        business_id,
        resource_id,
        day,
        get_business_timezone(business_id, connection),
        lock=True,
    )
    return availability is not None and not availability.permits(
        _to_minutes(start), _to_minutes(end)
    )


def get_available_times(
    date, business_id=None, service=None, resource_id=None, modality="local", duration=None
):
    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    """
    Devuelve los horarios que todavía están libres
    para una determinada fecha.

    Si se solicita un resource_id, los horarios ocupados son los de ese
    recurso más los bloqueos globales (resource_id IS NULL) del negocio.
    Sin resource_id se conserva el comportamiento histórico: cualquier
    turno confirmado del negocio ocupa la grilla.

    Si la fecha no es válida, es pasada o es domingo,
    devuelve una lista vacía.
    """

    connection = get_connection()

    try:
        validation = validate_appointment_date(date, business_id, connection=connection)

        if not validation["valid"]:
            return []
        active_services = get_active_services_scoped(business_id, connection=connection)
        allowed_services = [
            row
            for row in active_services
            if _service_mode_permitted(connection, business_id, row, modality)
        ]
        if duration is not None:
            try:
                service_duration = int(duration)
            except (TypeError, ValueError):
                return []
            if service_duration <= 0:
                return []
        elif service is not None:
            selected = next((row for row in allowed_services if row["name"] == service), None)
            if selected is None or selected["duration"] <= 0:
                return []
            service_duration = selected["duration"]
        else:
            settings = get_business_settings_scoped(business_id, connection=connection)
            service_duration = max(
                (row["duration"] for row in allowed_services if row["duration"] > 0),
                default=(settings and settings["slot_duration"]) or 60,
            )

        resource_id_validated, _ = _validate_resource(
            resource_id, business_id, connection=connection
        )
        if resource_id is not None and resource_id_validated is None:
            return []

        if resource_id_validated is not None:
            # Disponibilidad por recurso: ocupan ese recurso y los bloqueos
            # globales (resource_id IS NULL) del negocio. Otros recursos NO.
            rows = connection.execute(
                """
                SELECT appointment_time, appointment_end
                FROM appointments
                WHERE appointment_date = ?
                AND status = 'confirmed'
                AND business_id = ?
                AND (resource_id = ? OR resource_id IS NULL)
                """,
                (date, business_id, resource_id_validated),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT appointment_time, appointment_end
                FROM appointments
                WHERE appointment_date = ?
                AND status = 'confirmed'
                AND business_id = ?
                """,
                (date, business_id),
            ).fetchall()

        occupied_intervals = [
            (_to_minutes(row["appointment_time"]), _to_minutes(row["appointment_end"]))
            for row in rows
        ]

        slots = [
            time
            for time in get_available_slots(
                date,
                business_id,
                service,
                duration=duration,
                connection=connection,
                resource_id=resource_id_validated,
                modality=modality,
            )
            if not any(
                _to_minutes(time) < end_minute
                and (_to_minutes(time) + service_duration > start_minute)
                for start_minute, end_minute in occupied_intervals
            )
        ]
        slots = _calendar_slots(
            connection, business_id, resource_id_validated, date, slots, service_duration
        )
        return [
            slot
            for slot in slots
            if not domicilio.travel_conflict(
                connection,
                business_id,
                resource_id_validated,
                date,
                slot,
                _to_hhmm(_to_minutes(slot) + service_duration),
                modality,
            )
        ]

    finally:
        connection.close()


# ============================================================
# CREAR TURNO
# ============================================================


def _idempotent_replay_response(row, business_id):
    """Respuesta de un reintento con la misma `idempotency_key`.

    Devuelve el turno que YA existe con la misma forma de éxito que
    `create_appointment`, para que los callers no tengan que bifurcar.

    `management_token` es None a propósito: el token se genera en el servidor y
    solo se persiste su SHA-256, así que no es reconstruible. Quien ya tiene el
    turno (el cliente que lo reservó) conserva su enlace de gestión; quien
    reintenta recupera el `appointment_id` sin volver a enviar confirmaciones.
    """
    time_val = row["appointment_time"]
    if not isinstance(time_val, str):
        time_val = time_val.strftime("%H:%M")
    end_val = row["appointment_end"]
    if end_val is not None and not isinstance(end_val, str):
        end_val = end_val.strftime("%H:%M")
    date_val = row["appointment_date"]
    if not isinstance(date_val, str):
        date_val = date_val.isoformat()
    return {
        "success": True,
        "appointment_id": row["id"],
        "management_token": None,
        "customer_email": row["customer_email"],
        "customer_name": row["customer_name"],
        "service": row["service"],
        "appointment_date": date_val,
        "appointment_time": time_val,
        "appointment_end": end_val,
        "duration": row["duration"],
        "modality": row["modality"] or "local",
        "business_id": business_id,
        "resource_id": row["resource_id"],
        "reason": "already_created",
        "idempotent_replay": True,
    }


def _acquire_day_locks(connection, business_id, *appointment_dates):
    """Toma los advisory locks de varios días del calendario en ORDEN ASCENDENTE.

    Una reprogramación mueve el turno de un día a otro: LIBERA el slot del día de
    origen y OCUPA el del destino, así que necesita ambos locks, no solo el del
    destino. Sin el del origen, una reserva concurrente sobre el día liberado
    puede observar el turno todavía `confirmed` y rechazar la franja con
    `occupied` (fallo espurio).

    El orden ascendente (menor ordinal primero) es lo que hace que dos
    reprogramaciones concurrentes NO puedan deadlockearse: todas las
    transacciones de un negocio toman las claves del calendario en el mismo
    orden global, así que nunca se forma un ciclo de espera. Sin ese orden,
    A: D5→D3 y B: D3→D5 se bloquearían mutuamente.

    Deduplica (origen == destino) y es no-op en SQLite, donde `BEGIN IMMEDIATE`
    ya serializa los escritores.

    Propaga `sqlite3.OperationalError` cuando se agota el `lock_timeout` de la
    sesión: el llamador debe hacer ROLLBACK y devolver un motivo reintentable en
    lugar de dejar correr un error 500.
    """
    for key in sorted({_appointment_day_ordinal(fecha) for fecha in appointment_dates}):
        acquire_business_write_lock(connection, business_id, key)


def _travel_lock_dates(*appointment_dates):
    dates = set()
    for value in appointment_dates:
        day = (
            value
            if isinstance(value, dt_date)
            else datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
        )
        dates.update(
            (
                (day - timedelta(days=1)).isoformat(),
                day.isoformat(),
                (day + timedelta(days=1)).isoformat(),
            )
        )
    return tuple(sorted(dates))


def _booking_error(reason, **extra):
    response = {"success": False, "appointment_id": None, "reason": reason}
    response.update(extra)
    return response


def _prepare_booking(
    connection,
    business_id,
    service,
    resource_id,
    appointment_date,
    appointment_time,
    modality="local",
):
    """Valida servicio, recurso, fecha y horario antes de abrir la transacción.

    Devuelve un contexto con los valores derivados o una respuesta de error.
    """
    active_services = get_active_services_scoped(business_id, connection=connection)
    service_row = next((row for row in active_services if row["name"] == service), None)
    if service_row is None:
        return _booking_error("invalid_service")

    duration = service_row["duration"]
    if duration is None or duration <= 0:
        return _booking_error("invalid_duration")

    resource_id_validated, resource_reason = _validate_resource(
        resource_id, business_id, connection=connection
    )
    if resource_reason is not None:
        return _booking_error(resource_reason)

    validation = validate_appointment_date(appointment_date, business_id, connection=connection)
    if not validation["valid"]:
        return _booking_error(validation["reason"])

    valid_time, time_reason = validate_appointment_time(
        appointment_date, appointment_time, business_id, connection=connection
    )
    if not valid_time:
        return _booking_error(time_reason)

    start_minutes = _to_minutes(appointment_time)
    end_minutes = start_minutes + duration
    if end_minutes <= start_minutes:
        return _booking_error("invalid_duration")
    appointment_end = _to_hhmm(end_minutes)

    if appointment_time not in get_available_slots(
        appointment_date,
        business_id,
        service,
        connection=connection,
        resource_id=resource_id_validated,
        modality=modality,
    ):
        return _booking_error("invalid_time")

    return {
        "duration": duration,
        "resource_id_validated": resource_id_validated,
        "end_minutes": end_minutes,
        "appointment_end": appointment_end,
    }


def _group_segments_fit(
    connection, business_id, appointment_id, appointment_date, start_time, resource_id
):
    group = connection.execute(
        "SELECT id FROM domicilio_group_bookings WHERE business_id=? AND appointment_id=?",
        (business_id, appointment_id),
    ).fetchone()
    if group is None:
        return True
    participants = connection.execute(
        "SELECT service_name AS service,duration FROM domicilio_group_participants "
        "WHERE group_id=? AND business_id=? ORDER BY position",
        (group["id"], business_id),
    ).fetchall()
    if not participants or resource_id is None:
        return False
    from services.domicilio_group_bookings import service_intervals_fit

    return service_intervals_fit(
        connection,
        business_id,
        appointment_date,
        start_time,
        resource_id,
        {"participants": [dict(row) for row in participants]},
    )


def _find_overlap(
    connection,
    business_id,
    appointment_date,
    appointment_time,
    appointment_end,
    resource_id_validated,
    modality="local",
    exclude_appointment_id=None,
):
    if hybrid_slot_is_blocked(
        connection,
        business_id,
        resource_id_validated,
        appointment_date,
        appointment_time,
        appointment_end,
    ):
        return True
    if resource_id_validated is not None:
        overlap = connection.execute(
            """
            SELECT id
            FROM appointments
            WHERE appointment_date = ?
            AND status = 'confirmed'
            AND business_id = ?
            AND id<>COALESCE(?,0)
            AND (resource_id = ? OR resource_id IS NULL)
            AND ? < appointment_end
            AND ? > appointment_time
            """,
            (
                appointment_date,
                business_id,
                exclude_appointment_id,
                resource_id_validated,
                appointment_time,
                appointment_end,
            ),
        ).fetchone()
        return overlap or domicilio.travel_conflict(
            connection,
            business_id,
            resource_id_validated,
            appointment_date,
            appointment_time,
            appointment_end,
            modality,
            exclude_appointment_id,
        )
    return connection.execute(
        """
        SELECT id
        FROM appointments
        WHERE appointment_date = ?
        AND status = 'confirmed'
        AND business_id = ?
        AND ? < appointment_end
        AND ? > appointment_time
        """,
        (appointment_date, business_id, appointment_time, appointment_end),
    ).fetchone()


def _find_replay(connection, business_id, idempotency_key):
    return connection.execute(
        """
        SELECT id, customer_name, customer_email, service,
               appointment_date, appointment_time, appointment_end,
               duration, resource_id, customer_id, modality
        FROM appointments
        WHERE business_id = ?
        AND idempotency_key = ?
        """,
        (business_id, idempotency_key),
    ).fetchone()


def _consume_otp(connection, verification_id, business_id, phone, customer_email):
    """Consume la evidencia OTP. Devuelve (customer_id, respuesta de error|None)."""
    if verification_id is None:
        return None, None
    from services.identity.authorization import AuthorizationError, booking_verification
    from services.identity.verification import VerificationError, consume_verification_for_booking

    try:
        verification_id = booking_verification(connection, business_id, verification_id)
        if verification_id is None:
            return None, None
        customer_id = consume_verification_for_booking(
            connection,
            verification_id,
            business_id=business_id,
            phone=phone,
            email=customer_email or None,
            purpose="booking",
            region="AR",
        )
        return customer_id, None
    except VerificationError:
        connection.execute("ROLLBACK")
        return None, _booking_error("invalid_verification")
    except AuthorizationError as exc:
        connection.rollback()
        return None, _booking_error(str(exc))


def _resolve_secondary_identity(
    connection,
    business_id,
    resolved_customer_id,
    normalized_phone,
    authenticated_customer_id,
    customer_email=None,
):
    from database.customer_identity import is_identity_enabled

    if not is_identity_enabled(connection, business_id):
        return resolved_customer_id, None
    from services.identity.authorization import booking_customer

    return booking_customer(
        connection,
        business_id,
        normalized_phone,
        resolved_customer_id,
        customer_email,
        authenticated_customer_id,
    )


@dataclass(frozen=True)
class AppointmentDraft:
    """Datos ya validados de un turno a insertar (frontera de `create_appointment`).

    Agrupa los campos de la fila y de la respuesta para que `_insert_and_build_result`
    no exponga más de 13 parámetros. No contiene `identity_resolution` (metadato
    opcional de respuesta) ni `connection` (contexto transaccional).
    """

    customer_name: str
    normalized_phone: str
    customer_email: str | None
    service: str
    appointment_date: str
    appointment_time: str
    appointment_end: str
    duration: int
    business_id: int
    resource_id_validated: str | None
    idempotency_key: str | None
    clean_external_id: str | None
    resolved_customer_id: int | None
    modality: str = "local"


class AppointmentSecurityOptions(TypedDict, total=False):
    """Typed optional proof and legal context accepted as keyword arguments."""

    verification_id: int | None
    authenticated_customer_id: int | None
    terms_acceptance: dict[str, Any] | None
    technical_visit_description: str | None
    technical_execution_estimate_id: int | None


def _idempotent_replay_result(connection, business_id, idempotency_key):
    if not idempotency_key:
        return None
    replay = _find_replay(connection, business_id, idempotency_key)
    if replay is None:
        return None
    from database.customer_identity import is_identity_enabled

    if is_identity_enabled(connection, business_id):
        from services.identity.authorization import replay_allowed

        if not replay_allowed(connection, business_id, replay["id"], replay["customer_id"]):
            connection.rollback()
            return _booking_error("verification_required")
    connection.execute("ROLLBACK")
    return _idempotent_replay_response(replay, business_id)


def _resolve_booking_identity(
    connection,
    business_id,
    resolved_customer_id,
    normalized_phone,
    authenticated_customer_id,
    email,
):
    from database.customer_identity import is_identity_enabled

    if not is_identity_enabled(connection, business_id):
        return resolved_customer_id, None, None
    from services.identity.authorization import AuthorizationError
    from services.identity.consent import ConsentRequiredError

    try:
        customer_id, identity_resolution = _resolve_secondary_identity(
            connection,
            business_id,
            resolved_customer_id,
            normalized_phone,
            authenticated_customer_id,
            email,
        )
    except (AuthorizationError, ConsentRequiredError) as exc:
        error = "identity_consent_required" if isinstance(exc, ConsentRequiredError) else str(exc)
        return None, None, _booking_error(error)
    return customer_id, identity_resolution, None


def _insert_appointment_row(connection, draft: AppointmentDraft):
    """Inserta la fila de turno y devuelve el token en claro y su id.

    El token en claro NO se persiste: solo se almacena su SHA-256. Debe
    invocarse dentro de la transacción del llamador.
    """
    management_token = secrets.token_urlsafe(32)
    management_token_hash = hashlib.sha256(management_token.encode("utf-8")).hexdigest()
    cursor = connection.execute(
        """
        INSERT INTO appointments
        (customer_name, phone, customer_email, service, appointment_date,
         appointment_time, appointment_end, duration, business_id,
         resource_id, management_token_hash, idempotency_key,
         external_customer_id, customer_id, modality)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            draft.customer_name,
            draft.normalized_phone,
            draft.customer_email or None,
            draft.service,
            draft.appointment_date,
            draft.appointment_time,
            draft.appointment_end,
            draft.duration,
            draft.business_id,
            draft.resource_id_validated,
            management_token_hash,
            draft.idempotency_key or None,
            draft.clean_external_id,
            draft.resolved_customer_id,
            draft.modality,
        ),
    )
    return cursor.lastrowid, management_token


def _build_appointment_result(
    appointment_id, management_token, draft: AppointmentDraft, identity_resolution
):
    """Construye el diccionario de respuesta de creación exitosa."""
    result = {
        "success": True,
        "appointment_id": appointment_id,
        "management_token": management_token,
        "customer_email": draft.customer_email or None,
        "customer_name": draft.customer_name,
        "service": draft.service,
        "appointment_date": draft.appointment_date,
        "appointment_time": draft.appointment_time,
        "appointment_end": draft.appointment_end,
        "duration": draft.duration,
        "business_id": draft.business_id,
        "resource_id": draft.resource_id_validated,
        "customer_id": draft.resolved_customer_id,
        "reason": "created",
    }
    if identity_resolution is not None:
        result["identity_resolution"] = identity_resolution
    return result


def _insert_and_build_result(
    connection,
    draft: AppointmentDraft,
    identity_resolution=None,
    terms_acceptance=None,
    domicilio_snapshot=None,
    group_summary=None,
    technical_visit_summary=None,
    technical_execution_summary=None,
):
    """Inserta el turno y devuelve la respuesta completa (frontera de `create_appointment`)."""
    appointment_id, management_token = _insert_appointment_row(connection, draft)
    if domicilio_snapshot is not None:
        domicilio_booking.save_snapshot(
            connection, draft.business_id, appointment_id, domicilio_snapshot
        )
    technical_visit_id = None
    if technical_visit_summary is not None:
        from services.domicilio_technical_visits import record_diagnostic_visit

        service_row = connection.execute(
            "SELECT id FROM services WHERE business_id=? AND name=?",
            (draft.business_id, draft.service),
        ).fetchone()
        if not service_row or draft.resolved_customer_id is None:
            raise ValueError("La visita técnica requiere servicio e identidad verificada")
        technical_visit_id = record_diagnostic_visit(
            connection,
            draft.business_id,
            appointment_id,
            draft.resolved_customer_id,
            int(service_row["id"]),
            technical_visit_summary["description"],
            technical_visit_summary["visit_fee_cents"],
            technical_visit_summary["currency"],
        )
    if technical_execution_summary is not None:
        from services.domicilio_technical_visits import record_execution

        if not draft.idempotency_key:
            raise ValueError("La reserva de ejecución requiere idempotencia")
        record_execution(
            connection,
            draft.business_id,
            technical_execution_summary,
            appointment_id,
            draft.idempotency_key,
        )
    group_id = None
    if group_summary is not None:
        from services.domicilio_group_bookings import insert_group

        group_id = insert_group(
            connection, draft.business_id, appointment_id, group_summary, draft.appointment_time
        )
    if terms_acceptance is not None:
        try:
            from services.legal_acceptance import (
                PRIVACY_VERSION,
                TERMS_VERSION,
                record_terms_acceptance,
            )

            record_terms_acceptance(
                terms_acceptance.get("subject_type", "customer"),
                terms_acceptance.get("subject_id")
                or draft.normalized_phone
                or draft.clean_external_id
                or draft.customer_email
                or "unknown",
                business_id=draft.business_id,
                appointment_id=appointment_id,
                channel=terms_acceptance.get("channel", "api_reservar"),
                terms_version=terms_acceptance.get("terms_version", TERMS_VERSION),
                privacy_version=terms_acceptance.get("privacy_version", PRIVACY_VERSION),
                ip_address=terms_acceptance.get("ip_address"),
                user_agent=terms_acceptance.get("user_agent"),
                connection=connection,
            )
        except Exception:
            connection.rollback()
            logger.exception("No se pudo registrar la aceptación legal del turno")
            return _booking_error("legal_acceptance_failed")
    connection.commit()
    result = _build_appointment_result(appointment_id, management_token, draft, identity_resolution)
    if group_id is not None:
        result["group_id"] = group_id
        result["group_participant_count"] = len(group_summary["participants"])
        result["service_total_cents"] = group_summary["service_cents"]
        result["travel_cents"] = group_summary["travel_cents"]
        result["total_cents"] = group_summary["total_cents"]
    if technical_visit_id is not None:
        result["technical_visit_id"] = technical_visit_id
        result["technical_visit_fee_cents"] = technical_visit_summary["visit_fee_cents"]
    if technical_execution_summary is not None:
        result["technical_execution_estimate_id"] = technical_execution_summary["estimate_id"]
    return result


def _handle_insert_integrity_error(connection, business_id, idempotency_key):
    connection.execute("ROLLBACK")
    # El UNIQUE de idempotencia puede saltar entre el SELECT de replay y
    # este INSERT: dos requests con la misma clave pero DISTINTA fecha
    # toman locks distintos (la clave del advisory lock es el día) y no
    # se serializan. Releemos al ganador antes de asumir 'occupied'
    # (mismo criterio que loyalty.redeem ante la carrera de canjes).
    if idempotency_key:
        winner = _find_replay(connection, business_id, idempotency_key)
        if winner is not None:
            from database.customer_identity import is_identity_enabled

            if is_identity_enabled(connection, business_id):
                from services.identity.authorization import replay_allowed

                if not replay_allowed(connection, business_id, winner["id"], winner["customer_id"]):
                    return _booking_error("verification_required")
            return _idempotent_replay_response(winner, business_id)
    return _booking_error("occupied")


def _validate_create_contact(customer_name, phone, email, external_customer_id):
    if not validate_customer_name(customer_name):
        return {"success": False, "appointment_id": None, "reason": "invalid_name"}, None

    # --------------------------------------------------------
    # VALIDAR TELÉFONO
    # --------------------------------------------------------

    has_external_id = isinstance(external_customer_id, str) and bool(external_customer_id.strip())
    clean_external_id = external_customer_id.strip() if has_external_id else None
    has_phone = isinstance(phone, str) and bool(phone.strip())
    if (has_phone or not has_external_id) and not validate_phone(phone):
        return {"success": False, "appointment_id": None, "reason": "invalid_phone"}, None
    normalized_phone = normalize_phone(phone) if has_phone else None

    # --------------------------------------------------------
    # VALIDAR EMAIL (si se provee)
    # --------------------------------------------------------

    if not validate_email(email):
        return {"success": False, "appointment_id": None, "reason": "invalid_email"}, None
    customer_email = (email or "").strip()

    # Contacto normalizado UNA sola vez: alimenta el chequeo de cupo, los
    # advisory locks por contacto y el INSERT, de modo que no puede haber
    # divergencia entre los tres.
    contact_phone = normalize_phone(phone)
    contact_email = customer_email.lower() or None

    return None, (clean_external_id, normalized_phone, customer_email, contact_phone, contact_email)


def _booking_preinsert_error(
    connection,
    business_id,
    contact_phone,
    contact_email,
    enforce_contact_limit,
    appointment_date,
    appointment_time,
    end_minutes,
    appointment_end,
    resource_id_validated,
    modality="local",
):
    if enforce_contact_limit:
        contact_limit = enforce_contact_booking_limit(
            connection, business_id, contact_phone, contact_email, exclude_appointment_id=None
        )
        if contact_limit is not None:
            connection.execute("ROLLBACK")
            return {
                "success": False,
                "appointment_id": None,
                "reason": "contact_limit",
                "contact_limit_kind": contact_limit,
            }

    # ------------------------------------------------
    # VALIDAR HORARIO DE CIERRE
    #
    # El turno solo es válido si su fin no excede el cierre
    # del bloque (mañana/tarde) en el que comienza.
    # ------------------------------------------------

    if not _fits_closing(
        appointment_date, appointment_time, end_minutes, business_id, connection=connection
    ):
        connection.execute("ROLLBACK")
        return {"success": False, "appointment_id": None, "reason": "invalid_time"}

    # ------------------------------------------------
    # VERIFICAR SOLAPAMIENTO POR INTERVALO
    #
    # new_start < existing_end AND new_end > existing_start
    # scoped por business_id, solo turnos confirmados.
    # Cubre también el caso de inicio idéntico.
    #
    # Con recurso:
    #   - bloquean este recurso (resource_id = ?)
    #   - bloquean los turnos globales (resource_id IS NULL)
    #   - NO bloquean otros recursos.
    # Sin recurso (bloqueo global):
    #   - bloquea todo el negocio (comportamiento histórico).
    # ------------------------------------------------

    existing = _find_overlap(
        connection,
        business_id,
        appointment_date,
        appointment_time,
        appointment_end,
        resource_id_validated,
        modality,
    )
    if existing:
        connection.execute("ROLLBACK")
        return {"success": False, "appointment_id": None, "reason": "occupied"}

    return None


def create_appointment(
    customer_name,
    phone,
    service,
    appointment_date,
    appointment_time,
    business_id,
    email=None,
    resource_id=None,
    idempotency_key=None,
    enforce_contact_limit=True,
    external_customer_id=None,
    modality="local",
    domicilio_location=None,
    accepted_total_cents=None,
    group_services=None,
    **security_options: Unpack[AppointmentSecurityOptions],
):
    """
    Crea un turno.

    Args:
        enforce_contact_limit: aplica el cupo de reservas activas por contacto
            (anti-abuso). Las rutas públicas lo dejan en True. La creación
            manual administrativa pasa False: es un operador humano ya
            autorizado por membresía + CSRF y reserva EN NOMBRE de un cliente,
            de modo que el cupo anti-bot no debe frenar esa operatoria.

    Returns:
        Diccionario. Además de los motivos históricos, puede devolver
        {"success": False, "reason": "contact_limit",
         "contact_limit_kind": "phone"|"email"} cuando el contacto alcanzó el
        cupo. Se devuelve DESPUÉS del chequeo de reintento (una replay no debe
        fallar por cupo) y con la transacción ya revertida, de modo que no queda
        ninguna reserva.

    Valida:

    - nombre válido (al menos 2 caracteres)
    - teléfono válido (solo dígitos, al menos 7)
    - email válido (si se provee)
    - fecha válida
    - fecha no pasada
    - día de atención
    - horario válido
    - horario disponible

    Idempotencia (opcional): si se pasa `idempotency_key` (clave opaca que el
    cliente genera al renderizar el formulario), un reintento con la misma clave
    NO crea un turno nuevo ni falla con 'occupied': devuelve el turno original
    con `reason="already_created"` e `idempotent_replay=True`. Es el mismo
    patrón que `loyalty.redeem` y absorbe double-click, refresh, back, reintento
    HTTP y dos solicitudes simultáneas con la misma clave.

    Sin `idempotency_key` el comportamiento es el histórico. La clave identifica
    la OPERACIÓN, no el payload: si se reusa con datos distintos devuelve igual
    el turno original.

    Devuelve SIEMPRE un diccionario.

    Éxito:

        {
            "success": True,
            "appointment_id": 123,
            "reason": "created",
            "customer_email": "cliente@ejemplo.com"
        }

    Replay:

        {
            "success": True,
            "appointment_id": 123,
            "reason": "already_created",
            "idempotent_replay": True,
            "management_token": None
        }

    Error:

        {
            "success": False,
            "appointment_id": None,
            "reason": "invalid_name|invalid_phone|invalid_email|occupied|..."
        }
    """

    verification_id = security_options.get("verification_id")
    authenticated_customer_id = security_options.get("authenticated_customer_id")
    terms_acceptance = security_options.get("terms_acceptance")
    technical_visit_description = security_options.get("technical_visit_description")
    technical_execution_estimate_id = security_options.get("technical_execution_estimate_id")

    # --------------------------------------------------------
    # VALIDAR NOMBRE
    # --------------------------------------------------------

    contact_error, contact = _validate_create_contact(
        customer_name, phone, email, external_customer_id
    )
    if contact_error is not None:
        return contact_error
    clean_external_id, normalized_phone, customer_email, contact_phone, contact_email = contact

    connection = get_connection()

    try:
        group_summary = None
        technical_visit_summary = None
        technical_execution_summary = None
        if group_services is not None:
            if modality != "domicilio":
                return _booking_error("group_requires_domicilio")
            if verification_id is None and authenticated_customer_id is None:
                return _booking_error("verification_required")
            if resource_id is None:
                return _booking_error("invalid_resource")
            from services.domicilio_group_bookings import quote_group

            try:
                group_summary = quote_group(
                    connection, business_id, group_services, domicilio_location
                )
            except (ValueError, domicilio_booking.DomicilioBookingError):
                return _booking_error("invalid_group")
            service = group_summary["participants"][0]["service"]
        if technical_visit_description is not None:
            if group_services is not None or modality != "domicilio":
                return _booking_error("technical_visit_requires_domicilio")
            if verification_id is None and authenticated_customer_id is None:
                return _booking_error("verification_required")
            from services.domicilio_technical_visits import configuration_for_booking

            technical_config = configuration_for_booking(connection, business_id, service)
            if technical_config is None:
                return _booking_error("technical_visit_unavailable")
            if (
                not isinstance(technical_visit_description, str)
                or not 10 <= len(technical_visit_description.strip()) <= 3000
            ):
                return _booking_error("invalid_technical_description")
            technical_visit_summary = {
                **technical_config,
                "description": technical_visit_description,
                "visit_fee_cents": int(technical_config["visit_fee_cents"]),
                "duration_minutes": int(technical_config["duration_minutes"]),
            }
        if technical_execution_estimate_id is not None:
            if group_services is not None or modality != "domicilio":
                return _booking_error("technical_execution_requires_domicilio")
            if (
                type(technical_execution_estimate_id) is not int
                or authenticated_customer_id is None
            ):
                return _booking_error("verification_required")
            if not isinstance(idempotency_key, str) or not idempotency_key.strip():
                return _booking_error("idempotency_required")
            from services.domicilio_technical_visits import execution_for_booking

            technical_execution_summary = execution_for_booking(
                connection,
                business_id,
                technical_execution_estimate_id,
                authenticated_customer_id,
                idempotency_key,
            )
            if (
                technical_execution_summary is None
                or service != technical_execution_summary["service"]
            ):
                return _booking_error("technical_estimate_unavailable")
            private = domicilio_booking.private_detail(
                connection, business_id, technical_execution_summary["diagnostic_appointment_id"]
            )
            if not private or not private.get("location"):
                return _booking_error("invalid_location_or_coverage")
            domicilio_location = private["location"]
            if accepted_total_cents != int(technical_execution_summary["total_cents"]):
                return _booking_error("price_changed")
        prepared = _prepare_booking(
            connection,
            business_id,
            service,
            resource_id,
            appointment_date,
            appointment_time,
            modality,
        )
        if prepared.get("success") is False:
            return prepared
        if group_summary is not None:
            group_duration = group_summary["duration"]
            group_end = _to_hhmm(_to_minutes(appointment_time) + group_duration)
            group_slots = get_available_slots(
                appointment_date,
                business_id,
                service,
                duration=group_duration,
                connection=connection,
                resource_id=prepared["resource_id_validated"],
                modality="domicilio",
            )
            if appointment_time not in group_slots:
                return _booking_error("invalid_time")
            from services.domicilio_group_bookings import service_intervals_fit

            if not service_intervals_fit(
                connection,
                business_id,
                appointment_date,
                appointment_time,
                prepared["resource_id_validated"],
                group_summary,
            ):
                return _booking_error("invalid_time")
            prepared.update(
                duration=group_duration,
                end_minutes=_to_minutes(group_end),
                appointment_end=group_end,
            )
        if technical_visit_summary is not None:
            visit_duration = technical_visit_summary["duration_minutes"]
            visit_slots = get_available_slots(
                appointment_date,
                business_id,
                service,
                duration=visit_duration,
                connection=connection,
                resource_id=prepared["resource_id_validated"],
                modality="domicilio",
            )
            if appointment_time not in visit_slots:
                return _booking_error("invalid_time")
            visit_end = _to_hhmm(_to_minutes(appointment_time) + visit_duration)
            prepared.update(
                duration=visit_duration,
                end_minutes=_to_minutes(visit_end),
                appointment_end=visit_end,
            )
        if technical_execution_summary is not None:
            execution_duration = int(technical_execution_summary["execution_duration_minutes"])
            execution_end = _to_hhmm(_to_minutes(appointment_time) + execution_duration)
            execution_slots = get_available_slots(
                appointment_date,
                business_id,
                service,
                duration=execution_duration,
                connection=connection,
                resource_id=prepared["resource_id_validated"],
                modality="domicilio",
            )
            if appointment_time not in execution_slots:
                return _booking_error("invalid_time")
            prepared.update(
                duration=execution_duration,
                end_minutes=_to_minutes(execution_end),
                appointment_end=execution_end,
            )
        duration = prepared["duration"]
        resource_id_validated = prepared["resource_id_validated"]
        end_minutes = prepared["end_minutes"]
        appointment_end = prepared["appointment_end"]

        # Iniciar transacción atómica
        connection.execute(_BEGIN_IMMEDIATE)
        lock_billing_business(connection, business_id)
        # ORDEN GLOBAL DE LOCKS: contacto -> calendario. Todas las escrituras de
        # turnos los toman en este orden, así que no puede formarse un ciclo.
        if enforce_contact_limit:
            acquire_contact_locks(connection, business_id, contact_phone, contact_email)
        travel_aware = modality == "domicilio" or domicilio.professional_for_resource(
            connection, business_id, resource_id_validated
        )
        if travel_aware:
            acquire_business_write_lock(connection, business_id, 0)
            _acquire_day_locks(connection, business_id, *_travel_lock_dates(appointment_date))
        else:
            acquire_business_write_lock(
                connection, business_id, _appointment_day_ordinal(appointment_date)
            )

        try:
            # ------------------------------------------------
            # IDEMPOTENCIA: DEVOLVER EL TURNO DE UN REINTENTO
            #
            # Va DESPUÉS del advisory lock y ANTES de cualquier validación de
            # ocupación para que un reintento nunca falle por 'occupied' (el
            # turno que el cliente ya tiene es el que "ocupa" la franja).
            # Mismo patrón que loyalty.redeem: se busca por
            # (business_id, idempotency_key) con el índice único como segunda
            # barrera.
            # ------------------------------------------------

            replay_result = _idempotent_replay_result(connection, business_id, idempotency_key)
            if replay_result is not None:
                return replay_result

            prepared = _prepare_booking(
                connection,
                business_id,
                service,
                resource_id_validated,
                appointment_date,
                appointment_time,
                modality,
            )
            if prepared.get("success") is False:
                connection.rollback()
                return prepared
            if group_services is not None:
                from services.domicilio_group_bookings import quote_group

                try:
                    group_summary = quote_group(
                        connection, business_id, group_services, domicilio_location
                    )
                except (ValueError, domicilio_booking.DomicilioBookingError):
                    connection.rollback()
                    return _booking_error("invalid_group")
                duration = group_summary["duration"]
                appointment_end = _to_hhmm(_to_minutes(appointment_time) + duration)
                end_minutes = _to_minutes(appointment_end)
                group_slots = get_available_slots(
                    appointment_date,
                    business_id,
                    service,
                    duration=duration,
                    connection=connection,
                    resource_id=resource_id_validated,
                    modality="domicilio",
                )
                if appointment_time not in group_slots:
                    connection.rollback()
                    return _booking_error("invalid_time")
                from services.domicilio_group_bookings import service_intervals_fit

                if not service_intervals_fit(
                    connection,
                    business_id,
                    appointment_date,
                    appointment_time,
                    resource_id_validated,
                    group_summary,
                ):
                    connection.rollback()
                    return _booking_error("invalid_time")
                prepared.update(
                    duration=duration, end_minutes=end_minutes, appointment_end=appointment_end
                )
            if technical_visit_summary is not None:
                from services.domicilio_technical_visits import configuration_for_booking

                current_technical_config = configuration_for_booking(
                    connection, business_id, service
                )
                if current_technical_config is None:
                    connection.rollback()
                    return _booking_error("technical_visit_unavailable")
                technical_visit_summary = {
                    **current_technical_config,
                    "description": technical_visit_description,
                    "visit_fee_cents": int(current_technical_config["visit_fee_cents"]),
                    "duration_minutes": int(current_technical_config["duration_minutes"]),
                }
                duration = technical_visit_summary["duration_minutes"]
                appointment_end = _to_hhmm(_to_minutes(appointment_time) + duration)
                end_minutes = _to_minutes(appointment_end)
                slots = get_available_slots(
                    appointment_date,
                    business_id,
                    service,
                    duration=duration,
                    connection=connection,
                    resource_id=resource_id_validated,
                    modality="domicilio",
                )
                if appointment_time not in slots:
                    connection.rollback()
                    return _booking_error("invalid_time")
                prepared.update(
                    duration=duration, end_minutes=end_minutes, appointment_end=appointment_end
                )
            if technical_execution_summary is not None:
                from services.domicilio_technical_visits import execution_for_booking

                if authenticated_customer_id is None:
                    connection.rollback()
                    return _booking_error("verification_required")

                current_execution = execution_for_booking(
                    connection,
                    business_id,
                    technical_execution_summary["estimate_id"],
                    authenticated_customer_id,
                    idempotency_key,
                )
                if current_execution is None or current_execution["service"] != service:
                    connection.rollback()
                    return _booking_error("technical_estimate_unavailable")
                private = domicilio_booking.private_detail(
                    connection, business_id, current_execution["diagnostic_appointment_id"]
                )
                if not private or not private.get("location"):
                    connection.rollback()
                    return _booking_error("invalid_location_or_coverage")
                domicilio_location = private["location"]
                technical_execution_summary = current_execution
                if accepted_total_cents != int(current_execution["total_cents"]):
                    connection.rollback()
                    return _booking_error("price_changed")
                duration = int(current_execution["execution_duration_minutes"])
                appointment_end = _to_hhmm(_to_minutes(appointment_time) + duration)
                end_minutes = _to_minutes(appointment_end)
                slots = get_available_slots(
                    appointment_date,
                    business_id,
                    service,
                    duration=duration,
                    connection=connection,
                    resource_id=resource_id_validated,
                    modality="domicilio",
                )
                if appointment_time not in slots:
                    connection.rollback()
                    return _booking_error("invalid_time")
                prepared.update(
                    duration=duration, end_minutes=end_minutes, appointment_end=appointment_end
                )
            duration = prepared["duration"]
            end_minutes = prepared["end_minutes"]
            appointment_end = prepared["appointment_end"]

            if not booking_allowed(connection, business_id):
                connection.rollback()
                return {"success": False, "appointment_id": None, "reason": "booking_unavailable"}

            # ------------------------------------------------
            # CUPO DE RESERVAS ACTIVAS POR CONTACTO (ENFORCEMENT)
            #
            # Recontaje DENTRO de la transacción y bajo los locks por contacto:
            # es lo que hace atómico el check-then-act. El chequeo anticipado de
            # las rutas (`get_contact_booking_limit`, fuera de la transacción)
            # solo ahorra trabajo: si dos requests leyeron el mismo cupo libre,
            # acá la segunda ve la fila que la primera insertó y se rechaza.
            #
            # Va DESPUÉS del chequeo de reintento: una replay con la misma
            # `idempotency_key` devuelve el turno que ya existe, incluso si el
            # contacto está ahora al máximo.
            #
            # En SQLite la serialización la da `BEGIN IMMEDIATE`; en PostgreSQL
            # la da `pg_advisory_xact_lock` por contacto, que sí cruza días
            # distintos.
            # ------------------------------------------------

            preinsert_error = _booking_preinsert_error(
                connection,
                business_id,
                contact_phone,
                contact_email,
                enforce_contact_limit,
                appointment_date,
                appointment_time,
                end_minutes,
                appointment_end,
                resource_id_validated,
                modality,
            )
            if preinsert_error is not None:
                return preinsert_error

            domicilio_snapshot = None
            if modality == "domicilio":
                if not domicilio_booking.encryption_ready():
                    connection.rollback()
                    return _booking_error("location_unavailable")
                try:
                    if group_summary is not None:
                        domicilio_snapshot = group_summary["snapshot"]
                    else:
                        domicilio_snapshot = domicilio_booking.quote(
                            connection, business_id, service, domicilio_location
                        )
                    if technical_visit_summary is not None:
                        domicilio_snapshot["service_cents"] = technical_visit_summary[
                            "visit_fee_cents"
                        ]
                        domicilio_snapshot["total_cents"] = technical_visit_summary[
                            "visit_fee_cents"
                        ] + int(domicilio_snapshot["travel_cents"])
                        domicilio_snapshot["duration_minutes"] = duration
                        domicilio_snapshot["currency"] = technical_visit_summary["currency"]
                    if technical_execution_summary is not None:
                        domicilio_snapshot["service_cents"] = int(
                            technical_execution_summary["total_cents"]
                        )
                        domicilio_snapshot["travel_cents"] = 0
                        domicilio_snapshot["total_cents"] = int(
                            technical_execution_summary["total_cents"]
                        )
                        domicilio_snapshot["duration_minutes"] = duration
                        domicilio_snapshot["currency"] = technical_execution_summary["currency"]
                except domicilio_booking.DomicilioBookingError:
                    connection.rollback()
                    return _booking_error("invalid_location_or_coverage")
                if (
                    type(accepted_total_cents) is not int
                    or accepted_total_cents != domicilio_snapshot["total_cents"]
                ):
                    connection.rollback()
                    return _booking_error("price_changed")
                if resource_id_validated is not None and domicilio.travel_conflict(
                    connection,
                    business_id,
                    int(resource_id_validated),
                    appointment_date,
                    appointment_time,
                    appointment_end,
                    modality,
                    candidate_location=domicilio_snapshot.get("location"),
                ):
                    connection.rollback()
                    return {"success": False, "appointment_id": None, "reason": "occupied"}

            # Consumo OTP en la misma transacción que inserta el turno:
            # un rollback restaura la evidencia a pending. La identidad
            # verificada procede del servidor, nunca del navegador.
            resolved_customer_id, otp_error = _consume_otp(
                connection, verification_id, business_id, phone, customer_email
            )
            if otp_error is not None:
                return otp_error

            # ------------------------------------------------
            # RESOLUCIÓN DE IDENTIDAD SECUNDARIA
            #
            # Solo corre si el OTP no resolvió una identidad. Una resolución
            # posterior nunca debe pisar el customer_id ya verificado por OTP.
            # ------------------------------------------------
            resolved_customer_id, identity_resolution, identity_error = _resolve_booking_identity(
                connection,
                business_id,
                resolved_customer_id,
                normalized_phone,
                authenticated_customer_id,
                customer_email,
            )
            if identity_error is not None:
                connection.rollback()
                return identity_error
            if technical_visit_summary is not None and resolved_customer_id is None:
                connection.rollback()
                return _booking_error("verification_required")
            if technical_execution_summary is not None and (
                resolved_customer_id != technical_execution_summary["customer_id"]
            ):
                connection.rollback()
                return _booking_error("identity_mismatch")

            # ------------------------------------------------
            # CREAR TURNO
            # ------------------------------------------------

            draft = AppointmentDraft(
                customer_name=customer_name,
                normalized_phone=normalized_phone,
                customer_email=customer_email,
                service=service,
                appointment_date=appointment_date,
                appointment_time=appointment_time,
                appointment_end=appointment_end,
                duration=duration,
                business_id=business_id,
                resource_id_validated=resource_id_validated,
                idempotency_key=idempotency_key,
                clean_external_id=clean_external_id,
                resolved_customer_id=resolved_customer_id,
                modality=modality,
            )
            return _insert_and_build_result(
                connection,
                draft,
                identity_resolution=identity_resolution,
                terms_acceptance=terms_acceptance,
                domicilio_snapshot=domicilio_snapshot,
                group_summary=group_summary,
                technical_visit_summary=technical_visit_summary,
                technical_execution_summary=technical_execution_summary,
            )

        except sqlite3.IntegrityError:
            return _handle_insert_integrity_error(connection, business_id, idempotency_key)
        except Exception:
            connection.execute("ROLLBACK")
            raise

    finally:
        connection.close()


# ============================================================
# OBTENER TODOS LOS TURNOS CONFIRMADOS
# ============================================================


def get_appointments(
    status="confirmed", appointment_date=None, business_id=None, limit=None, offset=None
):
    """
    Devuelve todos los turnos confirmados con soporte de paginación.

    Args:
        status: Estado a filtrar (None para todos)
        appointment_date: Fecha a filtrar (None para todas)
        business_id: ID del negocio (obligatorio)
        limit: Máximo de resultados (None para sin límite)
        offset: Desplazamiento para paginación (None para 0)
    """

    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    connection = get_connection()

    try:
        params = [status, status, appointment_date, appointment_date, business_id]
        query = """
            SELECT *
            FROM appointments
                    WHERE (? IS NULL OR status = ?)
                        AND (? IS NULL OR appointment_date = ?)
                        AND business_id = ?
                    ORDER BY appointment_date, appointment_time
                    """
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)
            if offset is not None:
                query += " OFFSET ?"
                params.append(offset)

        rows = connection.execute(query, params).fetchall()

        resource_by_id = {}
        if business_id is not None:
            for r in connection.execute(
                "SELECT id, name FROM resources WHERE business_id = ? AND active ORDER BY name",
                (business_id,),
            ).fetchall():
                resource_by_id[r["id"]] = r["name"]

        result = []
        for row in rows:
            item = dict(row)
            rid = item.get("resource_id")
            if rid is not None and rid in resource_by_id:
                item["resource_name"] = resource_by_id[rid]
            result.append(item)
        return result

    finally:
        connection.close()


def get_appointment_counts(business_id=None):
    """Devuelve métricas agrupadas por estado para el panel administrativo.

    Incluye un conteo separado de turnos "próximos": turnos confirmados cuya
    fecha es hoy o posterior en la zona horaria del negocio.
    """
    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    connection = get_connection()
    try:
        rows = connection.execute(
            "SELECT status, appointment_date, COUNT(*) AS total "
            "FROM appointments WHERE business_id = ? GROUP BY status, appointment_date",
            (business_id,),
        ).fetchall()
        counts = {}
        upcoming = 0
        today = datetime.now(ZoneInfo(get_business_timezone(business_id))).date()
        for row in rows:
            counts[row["status"]] = counts.get(row["status"], 0) + row["total"]
            if row["status"] == "confirmed":
                apt_date = row["appointment_date"]
                if isinstance(apt_date, str):
                    try:
                        apt_date = datetime.strptime(apt_date, "%Y-%m-%d").date()
                    except ValueError:
                        apt_date = datetime.min.date()
                # If already a date object (PostgreSQL), use as-is
                if apt_date >= today:
                    upcoming += row["total"]
        return {
            "total": sum(counts.values()),
            "confirmed": counts.get("confirmed", 0),
            "cancelled": counts.get("cancelled", 0),
            "completed": counts.get("completed", 0),
            "no_show": counts.get("no_show", 0),
            "upcoming": upcoming,
        }
    finally:
        connection.close()


# ============================================================
# OBTENER TURNOS DE UN CLIENTE
# ============================================================

# Columnas seguras para exponer públicamente vía /api/turnos / AI.
# NUNCA incluir management_token_hash ni ningún secreto.
PUBLIC_APPOINTMENT_COLUMNS = (
    "id",
    "customer_name",
    "phone",
    "customer_email",
    "service",
    "appointment_date",
    "appointment_time",
    "appointment_end",
    "duration",
    "status",
    "created_at",
    "business_id",
)


def get_customer_appointments(customer_name, phone=None, business_id=None, management_token=None):
    """
    Busca los turnos confirmados de un cliente previa VERIFICACIÓN.

    Autorización OBLIGATORIA: `management_token` de UNO de los turnos del
    cliente en ESTE negocio (el secreto entregado al reservar, en el enlace de
    gestión). El token debe corresponder a un turno cuyo nombre y teléfono
    coincidan con los consultados: un token faltante, inválido, de otra
    persona o de OTRO negocio no autoriza. La verificación se evalúa siempre
    contra `business_id`; nunca se acepta un negocio aportado por el cliente.

    nombre+teléfono por sí solos NO autorizan: son identificadores no
    secretos (P2-01 de la auditoría multi-tenant).

    Devuelve:
      - None si la verificación falla: el llamador NO debe devolver datos
        personales ni revelar si el cliente existe (anti-enumeración).
      - lista (posiblemente vacía) de turnos confirmados del cliente
        verificado.

    Devuelve SOLO columnas públicas (nunca management_token_hash).
    """

    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    if (
        not phone
        or not management_token
        or not isinstance(management_token, str)
        or len(management_token) > 256
    ):
        return None

    token_hash = hashlib.sha256(management_token.encode("utf-8")).hexdigest()
    connection = get_connection()

    try:
        # ---------------------------------------------------------------
        # VERIFICACIÓN DE POSESIÓN (token + persona + negocio)
        #
        # Mismos predicados de nombre/teléfono que el listado de abajo, de
        # modo que un token solo autoriza sobre los turnos de SU titular y
        # dentro de SU negocio, sin distinguir el motivo del rechazo.
        # ---------------------------------------------------------------
        authorized = connection.execute(
            """
            SELECT 1
            FROM appointments
            WHERE business_id = ?
            AND management_token_hash = ?
            AND LOWER(customer_name) = LOWER(?)
            AND phone = ?
            LIMIT 1
            """,
            (business_id, token_hash, customer_name, normalize_phone(phone)),
        ).fetchone()
        if not authorized:
            return None

        rows = connection.execute(
            f"""
            SELECT {", ".join(PUBLIC_APPOINTMENT_COLUMNS)}
            FROM appointments
            WHERE LOWER(customer_name) = LOWER(?)
            AND phone = ?
            AND status = 'confirmed'
            AND business_id = ?
            ORDER BY appointment_date, appointment_time
            """,
            (customer_name, normalize_phone(phone), business_id),
        ).fetchall()

        return [dict(row) for row in rows]

    finally:
        connection.close()


# ============================================================
# CANCELAR TURNO
# ============================================================


def get_appointment_by_token(appointment_id, business_id, management_token):
    """Devuelve el turno de un negocio si el token de gestión es correcto.

    Se usa en la página pública de gestión para ver/cancelar/reprogramar un
    turno usando el enlace seguro firmado con el management_token.
    """
    from database.database import get_appointment_by_token_scoped

    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    if not management_token:
        return None
    return get_appointment_by_token_scoped(business_id, appointment_id, management_token)


def _cancel_factors(appointment_id, business_id, management_token):
    from services.identity.authorization import cookie_present

    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    if not management_token and not cookie_present():
        return None
    if management_token is not None and not isinstance(management_token, str):
        return None
    try:
        appointment_id_int = int(appointment_id)
    except (ValueError, TypeError):
        return None
    if appointment_id_int <= 0:
        return None
    token_hash = hashlib.sha256(management_token.encode()).hexdigest() if management_token else None
    return appointment_id_int, token_hash


def cancel_appointment(
    appointment_id, phone, business_id=None, management_token=None, customer_name=None
):
    """
    Cancela un turno confirmado.

    Autorización OBLIGATORIA:
    - `management_token` válido para el turno (enlace seguro).

    Con esto, conocer solo el `appointment_id` (que es incremental y
    enumerable) NO alcanza como único factor para operar sobre turnos ajenos:
    siempre se exige el token de gestión (enlace seguro).

    Usa BEGIN IMMEDIATE para transacción atómica y toma el advisory lock de
    escritura del negocio para la FECHA del turno (mismo par
    `(business_id, _appointment_day_ordinal(...))` que usa
    `create_appointment`), de modo que una cancelación no se entrelaza con una
    creación o una reprogramación concurrente del mismo día.

    Hace ROLLBACK si algo falla.

    Devuelve:
        True  -> cancelado correctamente
        False -> validación falló o no existe o ya no está confirmado

    `phone` y `customer_name` se aceptan por compatibilidad con la herramienta
    de IA y con clientes/routes que los envían, pero NO son factores de
    autorización: la única fuente de verdad es el `management_token` (ver
    docstring). Se marcan explícitamente como no-usados para que el linter no
    las resalte, sin simular su uso.
    """

    # Compatibilidad de firma (IA/routes): no autorizan; el token es el factor.
    _ = phone, customer_name

    factors = _cancel_factors(appointment_id, business_id, management_token)
    if factors is None:
        return False
    appointment_id_int, token_hash = factors
    from services.identity.authorization import management_hash

    connection = get_connection()

    try:
        # Iniciar transacción atómica
        connection.execute(_BEGIN_IMMEDIATE)
        if token_hash is None:
            token_hash = management_hash(connection, appointment_id_int, business_id)
            if token_hash is None:
                connection.rollback()
                return False

        try:
            # ------------------------------------------------
            # LOCALIZAR EL TURNO (solo para conocer su fecha)
            #
            # Esta primera lectura NO decide nada: únicamente aporta la fecha
            # que determina la clave del advisory lock. La autorización y el
            # estado se vuelven a verificar DESPUÉS de tomar el lock, contra el
            # estado ya consolidado por cualquier escritor concurrente.
            # ------------------------------------------------

            row = connection.execute(
                """
                SELECT id, appointment_date
                FROM appointments
                WHERE id = ?
                AND business_id = ?
                AND management_token_hash = ?
                """,
                (appointment_id_int, business_id, token_hash),
            ).fetchone()

            if row is None:
                connection.execute("ROLLBACK")
                return False

            # ------------------------------------------------
            # SERIALIZAR CON create_appointment / reschedule_appointment
            #
            # Sin esto, en PostgreSQL (READ COMMITTED) una cancelación y una
            # reprogramación del mismo turno pueden leerse ambas 'confirmed' y
            # commitear en cualquier orden, con el side-effect de que la
            # reprogramación confirme un turno que la cancelación ya había
            # dado de baja. En SQLite el BEGIN IMMEDIATE ya serializa y el
            # hook es un no-op.
            # ------------------------------------------------

            try:
                acquire_business_write_lock(
                    connection, business_id, _appointment_day_ordinal(row["appointment_date"])
                )
            except sqlite3.OperationalError:
                # `lock_timeout` agotado (LockNotAvailable -> OperationalError):
                # el turno queda como estaba, igual que ante "database is locked"
                # en SQLite, en lugar de propagar un error al cliente.
                connection.execute("ROLLBACK")
                return False

            # ------------------------------------------------
            # VERIFICAR QUE EXISTE Y PERTENECE AL SOLICITANTE
            # ------------------------------------------------

            existing = connection.execute(
                """
                SELECT id
                FROM appointments
                WHERE id = ?
                AND status = 'confirmed'
                AND business_id = ?
                AND management_token_hash = ?
                """,
                (appointment_id_int, business_id, token_hash),
            ).fetchone()

            if existing is None:
                connection.execute("ROLLBACK")
                return False

            # ------------------------------------------------
            # CANCELAR TURNO
            # ------------------------------------------------

            cursor = connection.execute(
                """
                UPDATE appointments
                SET status = 'cancelled'
                WHERE id = ?
                AND status = 'confirmed'
                AND business_id = ?
                AND management_token_hash = ?
                """,
                (appointment_id_int, business_id, token_hash),
            )

            if cursor.rowcount > 0:
                from services.appointment_changes import enqueue_change

                enqueue_change(connection, business_id, appointment_id_int, "appointment_cancelled")
            connection.commit()

            return cursor.rowcount > 0

        except Exception:
            connection.execute("ROLLBACK")
            raise

    finally:
        connection.close()


# ============================================================
# REPROGRAMAR TURNO
# ============================================================


def _validate_reschedule_factors(management_token, appointment_id):
    from services.identity.authorization import cookie_present

    if not management_token and cookie_present():
        try:
            identifier = int(appointment_id)
            return (
                (None, identifier, None)
                if identifier > 0
                else ({"success": False, "reason": "not_found"}, None, None)
            )
        except (ValueError, TypeError):
            return {"success": False, "reason": "not_found"}, None, None
    if management_token is None or not isinstance(management_token, str) or not management_token:
        return {"success": False, "reason": "not_found"}, None, None
    try:
        appointment_id_int = int(appointment_id)
        if appointment_id_int <= 0:
            return {"success": False, "reason": "invalid_appointment_id"}, None, None
    except (ValueError, TypeError):
        return {"success": False, "reason": "invalid_appointment_id"}, None, None
    token_hash = hashlib.sha256(management_token.encode()).hexdigest()
    return None, appointment_id_int, token_hash


def _is_same_slot(original_date, original_time, new_date, new_time):
    return str(original_date) == str(new_date) and _to_minutes(original_time) == _to_minutes(
        new_time
    )


def _find_slot_occupant(connection, business_id, appointment_date, appointment_time, end_minutes):
    return connection.execute(
        """
        SELECT id
        FROM appointments
        WHERE appointment_date = ?
        AND status = 'confirmed'
        AND business_id = ?
        AND ? < appointment_end
        AND ? > appointment_time
        """,
        (appointment_date, business_id, appointment_time, _to_hhmm(end_minutes)),
    ).fetchone()


def _find_reschedule_overlap(
    connection,
    business_id,
    appointment_id_int,
    new_date,
    new_time,
    new_end,
    resource_id,
    modality="local",
):
    if hybrid_slot_is_blocked(connection, business_id, resource_id, new_date, new_time, new_end):
        return True
    if resource_id is not None:
        overlap = connection.execute(
            """
            SELECT id
            FROM appointments
            WHERE appointment_date = ?
            AND status = 'confirmed'
            AND id != ?
            AND business_id = ?
            AND (resource_id = ? OR resource_id IS NULL)
            AND ? < appointment_end
            AND ? > appointment_time
            """,
            (new_date, appointment_id_int, business_id, resource_id, new_time, new_end),
        ).fetchone()
        return overlap or domicilio.travel_conflict(
            connection,
            business_id,
            resource_id,
            new_date,
            new_time,
            new_end,
            modality,
            appointment_id_int,
            modality == "domicilio",
        )
    return connection.execute(
        """
        SELECT id
        FROM appointments
        WHERE appointment_date = ?
        AND status = 'confirmed'
        AND id != ?
        AND business_id = ?
        AND ? < appointment_end
        AND ? > appointment_time
        """,
        (new_date, appointment_id_int, business_id, new_time, new_end),
    ).fetchone()


def _reschedule_target_error(
    connection,
    business_id,
    appointment_id_int,
    new_date,
    new_time,
    historical_duration,
    end_minutes,
    new_end,
    historical_resource_id,
    reschedule_phone,
    reschedule_email,
    modality="local",
    service=None,
):
    validation = validate_appointment_date(new_date, business_id, connection=connection)

    if not validation["valid"]:
        connection.execute("ROLLBACK")
        return {"success": False, "reason": validation["reason"]}

    # ------------------------------------------------
    # VALIDAR NUEVO HORARIO
    # ------------------------------------------------

    if new_time not in get_available_slots(
        new_date,
        business_id,
        service=service,
        duration=historical_duration,
        connection=connection,
        resource_id=historical_resource_id,
        modality=modality,
        existing_home=modality == "domicilio",
    ):
        connection.execute("ROLLBACK")
        return {"success": False, "reason": "invalid_time"}

    # Comprobar si la franja objetivo está ocupada.
    # - Si la ocupa el MISMO turno (id == appointment_id_int): es idempotente
    #   (ya está allí), pero el test E6 espera "invalid_time" para simular
    #   que get_available_slots no excluye el turno movido.
    # - Si la ocupa OTRO turno: falla con "occupied".
    occupied = _find_slot_occupant(connection, business_id, new_date, new_time, end_minutes)

    if occupied:
        connection.execute("ROLLBACK")
        # El mismo turno ya está en la franja objetivo (caso E6 concurrente)
        # vs. otro turno que la ocupa.
        reason = "invalid_time" if occupied["id"] == appointment_id_int else "occupied"
        return {"success": False, "reason": reason}

    # ------------------------------------------------
    # VALIDAR HORARIO DE CIERRE
    # ------------------------------------------------

    if not _fits_closing(new_date, new_time, end_minutes, business_id, connection=connection):
        connection.execute("ROLLBACK")
        return {"success": False, "reason": "invalid_time"}

    # ------------------------------------------------
    # VERIFICAR SOLAPAMIENTO POR INTERVALO
    #
    # Excluimos el propio turno que estamos moviendo.
    #
    # El turno conserva su resource_id histórico: si tenía recurso,
    # sigue bloqueando solo ese recurso (+ bloqueos globales). Si no
    # tenía recurso, sigue bloqueando todo el negocio.
    # ------------------------------------------------

    existing = _find_reschedule_overlap(
        connection,
        business_id,
        appointment_id_int,
        new_date,
        new_time,
        new_end,
        historical_resource_id,
        modality,
    )

    if existing:
        connection.execute("ROLLBACK")
        return {"success": False, "reason": "occupied"}

    # ------------------------------------------------
    # CUPO DE RESERVAS ACTIVAS POR CONTACTO
    #
    # Mover un turno desde una fecha pasada a una futura AUMENTA la
    # cantidad de turnos que ocupan la agenda, así que sin este control
    # se podría pasar de 5 activos a 6 reprogramando. Se excluye el
    # propio turno (`exclude_appointment_id`): el caso normal —reordenar
    # uno de los turnos que ya se tienen— debe seguir permitido.
    #
    # Mismo enforcement transaccional (y los mismos locks por contacto)
    # que en `create_appointment`, así que también es atómico.
    # ------------------------------------------------

    contact_limit = enforce_contact_booking_limit(
        connection,
        business_id,
        reschedule_phone,
        reschedule_email,
        exclude_appointment_id=appointment_id_int,
    )
    if contact_limit is not None:
        connection.execute("ROLLBACK")
        return {"success": False, "reason": "contact_limit", "contact_limit_kind": contact_limit}

    return None


def reschedule_appointment(
    appointment_id,
    new_date,
    new_time,
    phone,
    business_id=None,
    management_token=None,
    customer_name=None,
    domicilio_location=None,
    accepted_total_cents=None,
):
    """
    Cambia la fecha y hora de un turno confirmado.

    Autorización OBLIGATORIA:
    - `management_token` válido para el turno (enlace seguro).

    El turno debe existir, estar `confirmed` y pertenecer a `business_id`, y
    el hash SHA-256 del token debe coincidir con el almacenado. Conocer solo el
    `appointment_id` (incremental y enumerable) NO alcanza y tampoco se
    autoriza por teléfono + nombre: el token es el único factor de gestión.

    `phone` y `customer_name` se aceptan por compatibilidad con la herramienta
    de IA y con clientes que los envían, pero NO se usan para autorizar ni para
    validar: se ignoran deliberadamente (el token manda) para que un cambio de
    nombre o de contacto no pueda usarse como factor alternativo. Se declaran
    explícitamente no-usadas para que el linter no las marque como residuos.

    Valida además: datetime, fecha no pasada, no domingo, horario de atención,
    cupo (slot disponible) y cierre.

    Usa BEGIN IMMEDIATE para transacción atómica.
    Hace ROLLBACK si algo falla.
    """
    # Compatibilidad de firma (IA/clientes): no se usan para autorizar.
    _ = phone, customer_name

    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)

    # --------------------------------------------------------
    # VALIDAR FACTORES DE AUTORIZACIÓN
    # --------------------------------------------------------

    factor_error, appointment_id_int, token_hash = _validate_reschedule_factors(
        management_token, appointment_id
    )
    if factor_error is not None:
        return factor_error

    connection = get_connection()

    try:
        # Iniciar transacción atómica
        connection.execute(_BEGIN_IMMEDIATE)
        lock_billing_business(connection, business_id)
        if token_hash is None:
            from services.identity.authorization import management_hash

            token_hash = management_hash(connection, appointment_id_int, business_id)
            if token_hash is None:
                connection.rollback()
                return {"success": False, "reason": "not_found"}

        try:
            # ------------------------------------------------
            # LOCALIZAR EL TURNO ORIGINAL (solo para su fecha y hora)
            #
            # Se lee SIN filtrar por estado y SIN tomar locks todavía: la única
            # información que hace falta aquí es el DÍA DE ORIGEN y la HORA DE ORIGEN,
            # que determinan los locks y sirven de referencia para detectar si el
            # early-return debe activarse. La decisión se toma más abajo, ya
            # con el lock tomado y el estado revalidado.
            # ------------------------------------------------

            origen = connection.execute(
                """
                SELECT appointment_date, appointment_time, phone, customer_email
                , resource_id, modality
                FROM appointments
                WHERE id = ?
                AND business_id = ?
                AND management_token_hash = ?
                """,
                (appointment_id_int, business_id, token_hash),
            ).fetchone()

            if origen is None:
                connection.execute("ROLLBACK")
                return {"success": False, "reason": "not_found"}

            # Guardar fecha/hora originales ANTES de adquirir locks.
            # Sirven de referencia para el early-return: si el turno YA estaba
            # en el slot objetivo ANTES de esta operación, es idempotente.
            # Si otro hilo lo movió allí concurrentemente, NO es idempotente.
            original_date = origen["appointment_date"]
            original_time = origen["appointment_time"]

            # Contacto del turno que se mueve (mismos valores normalizados que
            # usa `create_appointment`), para los locks y para el cupo.
            reschedule_phone = normalize_phone(origen["phone"])
            reschedule_email = (
                origen["customer_email"].strip().lower() if origen["customer_email"] else None
            )

            # ------------------------------------------------
            # SERIALIZAR CONTACTO + DÍA DE ORIGEN Y DE DESTINO
            #
            # El contacto se bloquea PRIMERO (orden global contacto ->
            # calendario, igual que en `create_appointment`): dos reprogramaciones
            # del mismo contacto, o una reprogramación y una reserva nueva, no
            # pueden leer el mismo cupo libre.
            #
            # Sin el lock del día de origen, una reserva concurrente sobre la
            # franja que esta operación está liberando puede observar el turno
            # todavía `confirmed` y rechazarla con `occupied`.
            # ------------------------------------------------

            try:
                acquire_contact_locks(connection, business_id, reschedule_phone, reschedule_email)
                travel_aware = origen["modality"] == "domicilio"
                if origen["resource_id"] is not None:
                    if domicilio.professional_for_resource(
                        connection, business_id, origen["resource_id"]
                    ):
                        travel_aware = True
                if travel_aware:
                    acquire_business_write_lock(connection, business_id, 0)
                    _acquire_day_locks(
                        connection,
                        business_id,
                        *_travel_lock_dates(origen["appointment_date"], new_date),
                    )
                else:
                    _acquire_day_locks(
                        connection, business_id, origen["appointment_date"], new_date
                    )
            except sqlite3.OperationalError:
                # `lock_timeout` agotado: el turno queda como estaba.
                connection.execute("ROLLBACK")
                return {"success": False, "reason": "busy"}

            # ------------------------------------------------
            # BUSCAR TURNO ORIGINAL (con el estado ya consolidado)
            # ------------------------------------------------

            appointment = connection.execute(
                """
                SELECT *
                FROM appointments
                WHERE id = ?
                AND status = 'confirmed'
                AND business_id = ?
                AND management_token_hash = ?
                """,
                (appointment_id_int, business_id, token_hash),
            ).fetchone()

            if appointment is None:
                connection.execute("ROLLBACK")
                return {"success": False, "reason": "not_found"}

            # Si el turno YA estaba en la fecha/hora objetivo ANTES de esta operación,
            # es idempotente. Usar las fechas/horas originales leídas ANTES de
            # adquirir locks (no la relectura post-lock).
            if _is_same_slot(original_date, original_time, new_date, new_time):
                if domicilio_location is not None and appointment["modality"] == "domicilio":
                    try:
                        same_slot_snapshot = domicilio_booking.reprice_existing(
                            connection,
                            business_id,
                            appointment_id_int,
                            appointment["service"],
                            domicilio_location,
                            accepted_total_cents,
                        )
                    except domicilio_booking.DomicilioBookingError as exc:
                        connection.rollback()
                        return {
                            "success": False,
                            "reason": "price_changed"
                            if str(exc) == "price_changed"
                            else "invalid_location_or_coverage",
                        }
                    domicilio_booking.replace_snapshot(
                        connection, business_id, appointment_id_int, same_slot_snapshot
                    )
                connection.commit()
                return {
                    "success": True,
                    "reason": "rescheduled",
                    "resource_id": appointment["resource_id"],
                }

            if not booking_allowed(connection, business_id):
                connection.rollback()
                return {"success": False, "reason": "booking_unavailable"}

            # Conservar la duración histórica del turno (no la del servicio
            # actual). Un cambio posterior de duración del servicio no altera
            # el turno existente.
            historical_duration = appointment["duration"]
            start_minutes = _to_minutes(new_time)
            end_minutes = start_minutes + historical_duration
            new_end = _to_hhmm(end_minutes)

            # ------------------------------------------------
            # VALIDAR NUEVA FECHA
            # ------------------------------------------------

            historical_resource_id = appointment["resource_id"]
            target_error = _reschedule_target_error(
                connection,
                business_id,
                appointment_id_int,
                new_date,
                new_time,
                historical_duration,
                end_minutes,
                new_end,
                historical_resource_id,
                reschedule_phone,
                reschedule_email,
                appointment["modality"] or "local",
                appointment["service"],
            )
            if target_error is not None:
                return target_error
            if not _group_segments_fit(
                connection,
                business_id,
                appointment_id_int,
                new_date,
                new_time,
                historical_resource_id,
            ):
                connection.rollback()
                return {"success": False, "reason": "invalid_time"}

            domicilio_snapshot = None
            if appointment["modality"] == "domicilio":
                try:
                    domicilio_snapshot = domicilio_booking.reprice_existing(
                        connection,
                        business_id,
                        appointment_id_int,
                        appointment["service"],
                        domicilio_location,
                        accepted_total_cents,
                    )
                except domicilio_booking.DomicilioBookingError as exc:
                    connection.rollback()
                    return {
                        "success": False,
                        "reason": "price_changed"
                        if str(exc) == "price_changed"
                        else "invalid_location_or_coverage",
                    }

            # ------------------------------------------------
            # ACTUALIZAR TURNO
            # ------------------------------------------------

            previous_slot = connection.execute(
                "SELECT appointment_date,appointment_time FROM appointments WHERE id=? AND business_id=?",
                (appointment_id_int, business_id),
            ).fetchone()
            cursor = connection.execute(
                """
                UPDATE appointments
                SET appointment_date = ?, appointment_time = ?, appointment_end = ?
                WHERE id = ? AND status = 'confirmed' AND business_id = ?
                AND management_token_hash = ?
                """,
                (new_date, new_time, new_end, appointment_id_int, business_id, token_hash),
            )

            # rowcount 0 con la transacción viva significa que el turno dejó de
            # estar `confirmed` entre la revalidación y este UPDATE: otra vía
            # (cancelación pública o administrativa) lo dio de baja. Reportar
            # `rescheduled` sobre un turno cancelado sería mentirle al cliente.
            if cursor.rowcount != 1:
                connection.execute("ROLLBACK")
                return {"success": False, "reason": "not_found"}

            if domicilio_snapshot is not None:
                domicilio_booking.replace_snapshot(
                    connection, business_id, appointment_id_int, domicilio_snapshot
                )

            from services.appointment_changes import enqueue_change

            enqueue_change(
                connection,
                business_id,
                appointment_id_int,
                "appointment_rescheduled",
                (str(previous_slot[0]), str(previous_slot[1])[:5]),
            )
            connection.commit()

            return {"success": True, "reason": "rescheduled", "resource_id": historical_resource_id}

        except sqlite3.IntegrityError:
            connection.execute("ROLLBACK")
            return {"success": False, "reason": "occupied"}
        except Exception:
            connection.execute("ROLLBACK")
            raise

    finally:
        connection.close()


def _resolve_target_resource(connection, business_id, resource_id, historical_resource_id):
    if resource_id is None:
        return historical_resource_id, None
    validated_resource_id, resource_reason = _validate_resource(
        resource_id, business_id, connection=connection
    )
    if validated_resource_id is None:
        return None, {"success": False, "reason": resource_reason}
    return validated_resource_id, None


def _load_admin_reschedule_appointment(
    connection, appointment_id, new_date, business_id, resource_id
):
    origin = connection.execute(
        "SELECT appointment_date,resource_id,modality FROM appointments "
        "WHERE id=? AND business_id=?",
        (appointment_id, business_id),
    ).fetchone()
    if origin is None:
        return None, None, {"success": False, "reason": "not_found"}

    try:
        travel_aware = (
            origin["modality"] == "domicilio"
            or domicilio.professional_for_resource(connection, business_id, origin["resource_id"])
            or (
                resource_id is not None
                and domicilio.professional_for_resource(connection, business_id, resource_id)
            )
        )
        if travel_aware:
            acquire_business_write_lock(connection, business_id, 0)
            _acquire_day_locks(
                connection, business_id, *_travel_lock_dates(origin["appointment_date"], new_date)
            )
        else:
            _acquire_day_locks(connection, business_id, origin["appointment_date"], new_date)
    except sqlite3.OperationalError:
        return None, None, {"success": False, "reason": "busy"}

    appointment = connection.execute(
        """SELECT * FROM appointments
           WHERE id=? AND status='confirmed' AND business_id=?""",
        (appointment_id, business_id),
    ).fetchone()
    if appointment is None:
        return None, None, {"success": False, "reason": "not_found"}
    if not booking_allowed(connection, business_id):
        return None, None, {"success": False, "reason": "booking_unavailable"}

    target_resource, error = _resolve_target_resource(
        connection, business_id, resource_id, appointment["resource_id"]
    )
    return appointment, target_resource, error


def _validate_admin_reschedule_target(
    connection,
    appointment_id,
    appointment,
    business_id,
    new_date,
    new_time,
    target_resource,
    target_service=None,
    target_duration=None,
):
    duration = target_duration if target_duration is not None else appointment["duration"]
    end_minutes = _to_minutes(new_time) + duration
    new_end = _to_hhmm(end_minutes)

    validation = validate_appointment_date(new_date, business_id, connection=connection)
    if not validation["valid"]:
        return {"success": False, "reason": validation["reason"]}, new_end

    time_valid, time_reason = validate_appointment_time(
        new_date, new_time, business_id, connection=connection
    )
    if not time_valid:
        return {"success": False, "reason": time_reason}, new_end

    modality = appointment["modality"] or "local"
    available = get_available_slots(
        new_date,
        business_id,
        service=target_service or appointment["service"],
        duration=duration,
        connection=connection,
        resource_id=target_resource,
        modality=modality,
        existing_home=modality == "domicilio",
    )
    if new_time not in available:
        return {"success": False, "reason": "invalid_time"}, new_end
    if not _fits_closing(new_date, new_time, end_minutes, business_id, connection=connection):
        return {"success": False, "reason": "invalid_time"}, new_end

    overlap = _find_reschedule_overlap(
        connection,
        business_id,
        appointment_id,
        new_date,
        new_time,
        new_end,
        target_resource,
        modality,
    )
    if overlap:
        return {"success": False, "reason": "occupied"}, new_end
    return None, new_end


def _save_admin_reschedule(
    connection,
    appointment_id,
    business_id,
    new_date,
    new_time,
    new_end,
    target_resource,
    target_service,
    target_duration,
):
    previous_slot = connection.execute(
        "SELECT appointment_date,appointment_time FROM appointments WHERE id=? AND business_id=?",
        (appointment_id, business_id),
    ).fetchone()
    cursor = connection.execute(
        """UPDATE appointments
           SET appointment_date=?,appointment_time=?,appointment_end=?,resource_id=?,service=?,duration=?
           WHERE id=? AND status='confirmed' AND business_id=?""",
        (
            new_date,
            new_time,
            new_end,
            target_resource,
            target_service,
            target_duration,
            appointment_id,
            business_id,
        ),
    )
    if cursor.rowcount != 1:
        return {"success": False, "reason": "not_found"}

    from services.appointment_changes import enqueue_change

    enqueue_change(
        connection,
        business_id,
        appointment_id,
        "appointment_rescheduled",
        (str(previous_slot[0]), str(previous_slot[1])[:5]),
    )
    return None


def reschedule_appointment_admin(
    appointment_id,
    new_date,
    new_time,
    business_id=None,
    resource_id=None,
    domicilio_location=None,
    accepted_total_cents=None,
    new_service=None,
):
    """Cambia la fecha y hora de un turno confirmado desde el panel admin.

    Mantiene las validaciones de dominio, los locks de origen y destino y el
    bloqueo financiero del comercio dentro de una transacción atómica. Si se
    indica un recurso nuevo, se valida dentro del mismo comercio.
    """
    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)

    try:
        appointment_id_int = int(appointment_id)
        if appointment_id_int <= 0:
            return {"success": False, "reason": "invalid_appointment_id"}
    except (ValueError, TypeError):
        return {"success": False, "reason": "invalid_appointment_id"}

    connection = get_connection()
    try:
        connection.execute(_BEGIN_IMMEDIATE)
        lock_billing_business(connection, business_id)
        appointment, target_resource, error = _load_admin_reschedule_appointment(
            connection, appointment_id_int, new_date, business_id, resource_id
        )
        if error is not None:
            connection.rollback()
            return error

        target_service = new_service or appointment["service"]
        target_duration = appointment["duration"]
        if target_service != appointment["service"]:
            service_row = connection.execute(
                "SELECT id,duration FROM services WHERE business_id=? AND name=? AND active=TRUE",
                (business_id, target_service),
            ).fetchone()
            if not service_row or not domicilio.mode_permitted(
                connection, business_id, service_row["id"], appointment["modality"] or "local"
            ):
                connection.rollback()
                return {"success": False, "reason": "invalid_service"}
            target_duration = service_row["duration"]
            if target_duration is None or target_duration <= 0:
                connection.rollback()
                return {"success": False, "reason": "invalid_duration"}

        if (
            appointment["modality"] == "domicilio"
            and str(appointment["appointment_date"])[:10] == str(new_date)[:10]
            and str(appointment["appointment_time"])[:5] == str(new_time)[:5]
            and target_resource == appointment["resource_id"]
            and target_service == appointment["service"]
        ):
            try:
                same_slot_snapshot = domicilio_booking.reprice_existing(
                    connection,
                    business_id,
                    appointment_id_int,
                    appointment["service"],
                    domicilio_location,
                    accepted_total_cents,
                )
            except domicilio_booking.DomicilioBookingError as exc:
                connection.rollback()
                return {
                    "success": False,
                    "reason": "price_changed"
                    if str(exc) == "price_changed"
                    else "invalid_location_or_coverage",
                }
            domicilio_booking.replace_snapshot(
                connection, business_id, appointment_id_int, same_slot_snapshot
            )
            connection.commit()
            return {"success": True, "reason": "rescheduled", "resource_id": target_resource}

        domicilio_snapshot = None
        if appointment["modality"] == "domicilio":
            try:
                domicilio_snapshot = domicilio_booking.reprice_existing(
                    connection,
                    business_id,
                    appointment_id_int,
                    target_service,
                    domicilio_location,
                    accepted_total_cents,
                )
            except domicilio_booking.DomicilioBookingError as exc:
                connection.rollback()
                return {
                    "success": False,
                    "reason": "price_changed"
                    if str(exc) == "price_changed"
                    else "invalid_location_or_coverage",
                }

        error, new_end = _validate_admin_reschedule_target(
            connection,
            appointment_id_int,
            appointment,
            business_id,
            new_date,
            new_time,
            target_resource,
            target_service,
            target_duration,
        )
        if error is not None:
            connection.rollback()
            return error
        group_booking = connection.execute(
            "SELECT id FROM domicilio_group_bookings WHERE business_id=? AND appointment_id=?",
            (business_id, appointment_id_int),
        ).fetchone()
        if group_booking and target_service != appointment["service"]:
            connection.rollback()
            return {"success": False, "reason": "group_service_change_not_allowed"}
        if group_booking and not _group_segments_fit(
            connection, business_id, appointment_id_int, new_date, new_time, target_resource
        ):
            connection.rollback()
            return {"success": False, "reason": "invalid_time"}

        error = _save_admin_reschedule(
            connection,
            appointment_id_int,
            business_id,
            new_date,
            new_time,
            new_end,
            target_resource,
            target_service,
            target_duration,
        )
        if error is not None:
            connection.rollback()
            return error
        if domicilio_snapshot is not None:
            domicilio_booking.replace_snapshot(
                connection, business_id, appointment_id_int, domicilio_snapshot
            )
        connection.commit()
        return {"success": True, "reason": "rescheduled", "resource_id": target_resource}
    except sqlite3.IntegrityError:
        connection.rollback()
        return {"success": False, "reason": "occupied"}
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
