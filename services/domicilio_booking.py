"""Cobertura, precio exacto y ubicación privada de reservas domiciliarias."""

from __future__ import annotations

import base64
import json
import os
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class DomicilioBookingError(ValueError):
    pass


def _text(value, limit=160):
    if not isinstance(value, str):
        raise DomicilioBookingError("Dirección inválida.")
    value = " ".join(value.split())
    if len(value) > limit:
        raise DomicilioBookingError("Dirección demasiado larga.")
    return value


def normalize_location(data):
    if not isinstance(data, dict):
        raise DomicilioBookingError("Indicá el domicilio.")
    fields = {
        key: _text(data.get(key, ""), limit)
        for key, limit in (
            ("locality", 100),
            ("zone", 100),
            ("street", 160),
            ("reference", 240),
            ("floor", 80),
            ("instructions", 500),
        )
    }
    if (
        not fields["locality"]
        or not fields["zone"]
        or not (fields["street"] or fields["reference"])
    ):
        raise DomicilioBookingError("Indicá localidad, zona y calle o referencia suficiente.")
    latitude, longitude = data.get("latitude"), data.get("longitude")
    if latitude in (None, "") and longitude in (None, ""):
        fields["latitude"] = fields["longitude"] = None
    else:
        try:
            lat, lon = Decimal(str(latitude)), Decimal(str(longitude))
        except (InvalidOperation, TypeError):
            raise DomicilioBookingError("Coordenadas inválidas.") from None
        if (
            not lat.is_finite()
            or not lon.is_finite()
            or not -90 <= lat <= 90
            or not -180 <= lon <= 180
        ):
            raise DomicilioBookingError("Coordenadas inválidas.")
        fields["latitude"], fields["longitude"] = str(lat), str(lon)
    return fields


def _cents(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise DomicilioBookingError("Precio del servicio inválido.") from None
    if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
        raise DomicilioBookingError("Precio del servicio inválido.")
    return int(amount * 100)


def quote(connection, business_id, service_name, location):
    address = normalize_location(location)
    return {
        **quote_zone(
            connection,
            business_id,
            service_name,
            address["locality"],
            address["zone"],
            location=address,
        )
    }


def quote_zone(connection, business_id, service_name, locality, zone_name, location=None):
    zone = connection.execute(
        "SELECT id,name,locality,fee_cents,currency FROM domicilio_zones "
        "WHERE business_id=? AND lower(locality)=lower(?) AND lower(name)=lower(?) AND active=TRUE",
        (business_id, locality, zone_name),
    ).fetchone()
    if zone is None:
        raise DomicilioBookingError(
            "No hay reserva automática para esa zona. Corregí la dirección."
        )
    service = connection.execute(
        "SELECT id,price,duration FROM services WHERE business_id=? AND name=? AND active=TRUE",
        (business_id, service_name),
    ).fetchone()
    if service is None:
        raise DomicilioBookingError("Servicio no disponible.")
    pricing = connection.execute(
        "SELECT tariff_mode,fixed_fee_cents,currency FROM domicilio_pricing WHERE business_id=?",
        (business_id,),
    ).fetchone()
    mode = pricing["tariff_mode"] if pricing else "zone"
    fee = (
        0
        if mode == "free"
        else int(pricing["fixed_fee_cents"])
        if mode == "fixed"
        else int(zone["fee_cents"])
    )
    currency = pricing["currency"] if pricing and mode != "zone" else zone["currency"]
    service_cents = _cents(service["price"])
    margins = connection.execute(
        "SELECT local_to_domicilio,domicilio_to_local,domicilio_to_domicilio "
        "FROM domicilio_travel_settings WHERE business_id=?",
        (business_id,),
    ).fetchone()
    snapshot = {
        "zone_id": zone["id"],
        "zone_name": zone["name"],
        "locality": zone["locality"],
        "service_cents": service_cents,
        "travel_cents": fee,
        "total_cents": service_cents + fee,
        "currency": currency,
        "duration_minutes": service["duration"],
        "local_to_domicilio": int(margins["local_to_domicilio"]) if margins else 0,
        "domicilio_to_local": int(margins["domicilio_to_local"]) if margins else 0,
        "domicilio_to_domicilio": int(margins["domicilio_to_domicilio"]) if margins else 0,
    }
    if location is not None:
        snapshot["location"] = location
    from services import domicilio_distance_pricing, domicilio_route_estimator

    return domicilio_distance_pricing.apply_quote(
        connection, business_id, zone, pricing, snapshot, domicilio_route_estimator
    )


def public_config(connection, business_id):
    from services import domicilio

    if not domicilio.feature_active(connection, business_id):
        return {"enabled": False, "services": [], "zones": [], "resources": []}
    services = connection.execute(
        "SELECT s.id,s.name,s.duration,s.price,m.mode FROM services s JOIN domicilio_service_modes m "
        "ON m.service_id=s.id AND m.business_id=s.business_id "
        "WHERE s.business_id=? AND s.active=TRUE",
        (business_id,),
    ).fetchall()
    zones = connection.execute(
        "SELECT id,locality,name FROM domicilio_zones WHERE business_id=? AND active=TRUE "
        "ORDER BY locality,name",
        (business_id,),
    ).fetchall()
    resources = connection.execute(
        "SELECT p.resource_id,r.name FROM domicilio_professionals p "
        "JOIN resources r ON r.id=p.resource_id AND r.business_id=p.business_id "
        "WHERE p.business_id=? AND p.active=TRUE AND r.active=TRUE ORDER BY r.name",
        (business_id,),
    ).fetchall()
    from services.domicilio_group_bookings import settings as group_settings
    from services.domicilio_preparation import public_for_service_name
    from services.domicilio_technical_visits import public_config as technical_visit_config

    service_rows = [dict(row) for row in services]
    technical_settings = technical_visit_config(connection, business_id)
    for row in service_rows:
        row["preparation_instructions"] = public_for_service_name(
            connection, business_id, row["name"]
        )
        row["technical_visit"] = technical_settings.get(int(row["id"]))
    group = group_settings(connection, business_id)
    return {
        "enabled": True,
        "services": service_rows,
        "zones": [dict(row) for row in zones],
        "resources": [dict(row) for row in resources],
        "group_booking": group,
    }


def admin_config(connection, business_id):
    pricing = connection.execute(
        "SELECT tariff_mode,fixed_fee_cents,currency FROM domicilio_pricing WHERE business_id=?",
        (business_id,),
    ).fetchone()
    zones = connection.execute(
        "SELECT id,locality,name,fee_cents,currency,active FROM domicilio_zones "
        "WHERE business_id=? ORDER BY locality,name",
        (business_id,),
    ).fetchall()
    return {
        "pricing": dict(pricing)
        if pricing
        else {"tariff_mode": "zone", "fixed_fee_cents": 0, "currency": "ARS"},
        "zones": [dict(row) for row in zones],
    }


def _cipher():
    secret = os.getenv("DOMICILIO_LOCATION_KEY", "")
    if len(secret) < 32:
        raise DomicilioBookingError("La protección de domicilios no está configurada.")
    key = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=b"turnobot-domicilio-location-v1"
    ).derive(secret.encode())
    return AESGCM(key)


def encryption_ready():
    return len(os.getenv("DOMICILIO_LOCATION_KEY", "")) >= 32


def encrypt_private_coordinates(business_id, purpose, coordinates):
    if coordinates is None:
        return None
    nonce = os.urandom(12)
    associated = f"{business_id}:{purpose}".encode()
    payload = json.dumps(coordinates, separators=(",", ":")).encode()
    return base64.b64encode(nonce + _cipher().encrypt(nonce, payload, associated)).decode()


def decrypt_private_coordinates(business_id, purpose, encrypted):
    if not encrypted:
        return None
    try:
        data = base64.b64decode(encrypted)
        associated = f"{business_id}:{purpose}".encode()
        return json.loads(_cipher().decrypt(data[:12], data[12:], associated))
    except (InvalidTag, ValueError, TypeError):
        raise DomicilioBookingError("No se pudo leer la ubicación configurada.") from None


def save_snapshot(connection, business_id, appointment_id, snapshot):
    nonce = os.urandom(12)
    associated = f"{business_id}:{appointment_id}".encode()
    payload = json.dumps(snapshot["location"], ensure_ascii=False).encode()
    encrypted = base64.b64encode(nonce + _cipher().encrypt(nonce, payload, associated)).decode()
    connection.execute(
        "INSERT INTO domicilio_appointment_details "
        "(appointment_id,business_id,zone_id,zone_name,locality,location_encrypted,"
        "service_cents,travel_cents,total_cents,currency,duration_minutes,"
        "local_to_domicilio,domicilio_to_local,domicilio_to_domicilio,accepted_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            appointment_id,
            business_id,
            snapshot["zone_id"],
            snapshot["zone_name"],
            snapshot["locality"],
            encrypted,
            snapshot["service_cents"],
            snapshot["travel_cents"],
            snapshot["total_cents"],
            snapshot["currency"],
            snapshot["duration_minutes"],
            snapshot["local_to_domicilio"],
            snapshot["domicilio_to_local"],
            snapshot["domicilio_to_domicilio"],
            datetime.now(UTC).isoformat(),
        ),
    )
    distance = snapshot.get("distance_quote")
    if distance is not None:
        connection.execute(
            "INSERT INTO domicilio_distance_quote_snapshots(appointment_id,business_id,distance_meters,"
            "estimation_source,billed,base_mode,base_fee_cents,included_meters,rate_cents_per_km,"
            "distance_fee_cents,max_fee_cents,travel_fee_cents,fallback_policy,fallback_applied,"
            "origin_kind,destination_kind) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                appointment_id,
                business_id,
                distance["distance_meters"],
                distance["estimation_source"],
                int(distance["billed"]),
                distance["base_mode"],
                distance["base_fee_cents"],
                distance["included_meters"],
                distance["rate_cents_per_km"],
                distance["distance_fee_cents"],
                distance["max_fee_cents"],
                distance["travel_fee_cents"],
                distance["fallback_policy"],
                int(distance["fallback_applied"]),
                distance["origin_kind"],
                distance["destination_kind"],
            ),
        )


def private_detail(connection, business_id, appointment_id):
    row = connection.execute(
        "SELECT d.* FROM domicilio_appointment_details d JOIN appointments a "
        "ON a.id=d.appointment_id AND a.business_id=d.business_id "
        "WHERE d.business_id=? AND d.appointment_id=?",
        (business_id, appointment_id),
    ).fetchone()
    if row is None:
        return None
    result = dict(row)
    encrypted = result.pop("location_encrypted")
    result["location"] = None
    if encrypted:
        data = base64.b64decode(encrypted)
        associated = f"{business_id}:{appointment_id}".encode()
        try:
            result["location"] = json.loads(_cipher().decrypt(data[:12], data[12:], associated))
        except (InvalidTag, ValueError):
            raise DomicilioBookingError("No se pudo leer el domicilio.") from None
    return result


def reprice_existing(
    connection,
    business_id,
    appointment_id,
    service_name,
    new_location=None,
    accepted_total_cents=None,
):
    previous = private_detail(connection, business_id, appointment_id)
    if previous is None or previous["location"] is None:
        raise DomicilioBookingError("El domicilio de la reserva no está disponible.")
    location = new_location if new_location is not None else previous["location"]
    current = quote(connection, business_id, service_name, location)
    group = connection.execute(
        "SELECT id FROM domicilio_group_bookings WHERE business_id=? AND appointment_id=?",
        (business_id, appointment_id),
    ).fetchone()
    if group:
        participants = connection.execute(
            "SELECT p.service_id,s.price FROM domicilio_group_participants p JOIN services s "
            "ON s.id=p.service_id AND s.business_id=p.business_id "
            "WHERE p.group_id=? AND p.business_id=? ORDER BY p.position",
            (group["id"], business_id),
        ).fetchall()
        if not participants:
            raise DomicilioBookingError("La lista de participantes no estÃ¡ disponible.")
        current["service_cents"] = sum(_cents(row["price"]) for row in participants)
        current["total_cents"] = current["service_cents"] + current["travel_cents"]
        current["duration_minutes"] = sum(
            int(row[0])
            for row in connection.execute(
                "SELECT duration FROM domicilio_group_participants WHERE group_id=? AND business_id=?",
                (group["id"], business_id),
            ).fetchall()
        )
    if current["total_cents"] != previous["total_cents"] and (
        type(accepted_total_cents) is not int or accepted_total_cents != current["total_cents"]
    ):
        raise DomicilioBookingError("price_changed")
    return current


def replace_snapshot(connection, business_id, appointment_id, snapshot):
    connection.execute(
        "DELETE FROM domicilio_distance_quote_snapshots WHERE business_id=? AND appointment_id=?",
        (business_id, appointment_id),
    )
    connection.execute(
        "DELETE FROM domicilio_appointment_details WHERE business_id=? AND appointment_id=?",
        (business_id, appointment_id),
    )
    save_snapshot(connection, business_id, appointment_id, snapshot)


def purge_old_locations(connection, business_id, before_date):
    """Borra solo la ubicación cifrada de turnos cerrados anteriores al corte."""
    return connection.execute(
        "UPDATE domicilio_appointment_details SET location_encrypted=NULL "
        "WHERE business_id=? AND location_encrypted IS NOT NULL AND appointment_id IN "
        "(SELECT id FROM appointments WHERE business_id=? AND appointment_date<? "
        "AND status IN ('cancelled','completed','no_show'))",
        (business_id, business_id, before_date),
    ).rowcount
