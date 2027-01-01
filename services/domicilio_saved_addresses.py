"""Encrypted, tenant scoped customer addresses. Never pass a location to an AI model."""

import base64
import json
import os

from cryptography.exceptions import InvalidTag

from services import domicilio_booking


def enabled(conn, business_id: int) -> bool:
    from database.customer_identity import is_identity_enabled
    from services.domicilio import feature_active
    from services.identity import config

    if (
        not feature_active(conn, business_id)
        or not domicilio_booking.encryption_ready()
        or not is_identity_enabled(conn, business_id)
        or not config.load(conn)["enabled"]
    ):
        return False
    row = conn.execute(
        "SELECT enabled FROM domicilio_saved_address_settings WHERE business_id=?", (business_id,)
    ).fetchone()
    return bool(row and row[0])


def _encode(business_id: int, customer_id: int, location: dict) -> str:
    nonce = os.urandom(12)
    associated = f"saved-address:{business_id}:{customer_id}".encode()
    plain = json.dumps(location, ensure_ascii=False).encode()
    return base64.b64encode(
        nonce + domicilio_booking._cipher().encrypt(nonce, plain, associated)
    ).decode()


def _decode(business_id: int, customer_id: int, encrypted: str) -> dict:
    try:
        data = base64.b64decode(encrypted, validate=True)
        associated = f"saved-address:{business_id}:{customer_id}".encode()
        return json.loads(domicilio_booking._cipher().decrypt(data[:12], data[12:], associated))
    except (InvalidTag, ValueError, KeyError, TypeError):
        raise domicilio_booking.DomicilioBookingError(
            "No se pudo leer el domicilio guardado."
        ) from None


def list_addresses(conn, business_id: int, customer_id: int) -> list[dict]:
    if not enabled(conn, business_id):
        return []
    rows = conn.execute(
        "SELECT id,label,location_encrypted,is_default FROM domicilio_saved_addresses "
        "WHERE business_id=? AND customer_id=? ORDER BY is_default DESC,id",
        (business_id, customer_id),
    ).fetchall()
    return [
        {
            "id": row[0],
            "label": row[1],
            "location": _decode(business_id, customer_id, row[2]),
            "is_default": bool(row[3]),
        }
        for row in rows
    ]


def get_address(conn, business_id: int, customer_id: int, address_id: int) -> dict | None:
    row = conn.execute(
        "SELECT location_encrypted FROM domicilio_saved_addresses "
        "WHERE id=? AND business_id=? AND customer_id=?",
        (address_id, business_id, customer_id),
    ).fetchone()
    return _decode(business_id, customer_id, row[0]) if row else None


def save_address(
    conn,
    business_id: int,
    customer_id: int,
    label: str,
    location: dict,
    *,
    address_id: int | None = None,
    make_default: bool = False,
) -> None:
    if not enabled(conn, business_id):
        raise domicilio_booking.DomicilioBookingError("Domicilios frecuentes no disponibles.")
    label = " ".join(label.split()) if isinstance(label, str) else ""
    if not 1 <= len(label) <= 80:
        raise domicilio_booking.DomicilioBookingError("Nombre de domicilio inválido.")
    normalized = domicilio_booking.normalize_location(location)
    encrypted = _encode(business_id, customer_id, normalized)
    if address_id is not None and get_address(conn, business_id, customer_id, address_id) is None:
        raise domicilio_booking.DomicilioBookingError("Domicilio no encontrado.")
    if make_default:
        conn.execute(
            "UPDATE domicilio_saved_addresses SET is_default=FALSE "
            "WHERE business_id=? AND customer_id=?",
            (business_id, customer_id),
        )
    if address_id is None:
        conn.execute(
            "INSERT INTO domicilio_saved_addresses "
            "(business_id,customer_id,label,location_encrypted,is_default) VALUES(?,?,?,?,?)",
            (business_id, customer_id, label, encrypted, make_default),
        )
    else:
        result = conn.execute(
            "UPDATE domicilio_saved_addresses SET label=?,location_encrypted=?,"
            "updated_at=CURRENT_TIMESTAMP WHERE id=? AND business_id=? AND customer_id=?",
            (label, encrypted, address_id, business_id, customer_id),
        )
        if make_default:
            conn.execute(
                "UPDATE domicilio_saved_addresses SET is_default=TRUE "
                "WHERE id=? AND business_id=? AND customer_id=?",
                (address_id, business_id, customer_id),
            )
        if result.rowcount != 1:
            raise domicilio_booking.DomicilioBookingError("Domicilio no encontrado.")


def delete_address(conn, business_id: int, customer_id: int, address_id: int) -> bool:
    result = conn.execute(
        "DELETE FROM domicilio_saved_addresses WHERE id=? AND business_id=? AND customer_id=?",
        (address_id, business_id, customer_id),
    )
    return result.rowcount == 1


def set_default(conn, business_id: int, customer_id: int, address_id: int) -> bool:
    if get_address(conn, business_id, customer_id, address_id) is None:
        return False
    conn.execute(
        "UPDATE domicilio_saved_addresses SET is_default=FALSE WHERE business_id=? AND customer_id=?",
        (business_id, customer_id),
    )
    conn.execute(
        "UPDATE domicilio_saved_addresses SET is_default=TRUE WHERE id=? AND business_id=? AND customer_id=?",
        (address_id, business_id, customer_id),
    )
    return True
