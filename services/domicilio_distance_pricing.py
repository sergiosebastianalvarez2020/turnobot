"""Tarifa avanzada por distancia con respaldo explícito y sin cobrar simulaciones."""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any

from database.database import acquire_business_write_lock, get_connection
from services import domicilio
from services.domicilio_booking import DomicilioBookingError

MAX_INCLUDED_METERS = 1_000_000
MAX_RATE_CENTS_PER_KM = 100_000_000
MAX_FEE_CENTS = 100_000_000
# Explicit opt-in name reserved for a future provider configured with consent.
# DOM-08.1 currently exposes only `simulated`, which is never billable.
BILLABLE_ESTIMATION_SOURCES = frozenset({"authorized_external"})


def settings(connection: Any, business_id: int) -> dict[str, Any]:
    row = connection.execute(
        "SELECT enabled,base_mode,included_meters,rate_cents_per_km,max_fee_cents,fallback_policy,"
        "origin_location_encrypted "
        "FROM domicilio_distance_pricing WHERE business_id=?",
        (business_id,),
    ).fetchone()
    if row is None:
        return {
            "enabled": False,
            "base_mode": "zone",
            "included_meters": 0,
            "rate_cents_per_km": 0,
            "max_fee_cents": 0,
            "fallback_policy": "manual",
            "zone_ids": [],
        }
    zones = connection.execute(
        "SELECT zone_id FROM domicilio_distance_pricing_zones WHERE business_id=? ORDER BY zone_id",
        (business_id,),
    ).fetchall()
    result = dict(row)
    result["enabled"] = bool(result["enabled"])
    result["zone_ids"] = [int(zone["zone_id"]) for zone in zones]
    return result


def _integer(value: Any, name: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} inválido.")
    return value


def _coordinates(value: dict[str, Any] | None) -> dict[str, str] | None:
    if value is None or value.get("latitude") in (None, "") or value.get("longitude") in (None, ""):
        return None
    try:
        lat, lon = Decimal(str(value["latitude"])), Decimal(str(value["longitude"]))
    except (InvalidOperation, TypeError, KeyError):
        raise ValueError("Coordenadas de origen inválidas.") from None
    if not lat.is_finite() or not lon.is_finite() or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("Coordenadas de origen inválidas.")
    return {"latitude": str(lat), "longitude": str(lon)}


def configure(
    business_id: int,
    actor_id: int,
    enabled: bool,
    base_mode: str,
    included_meters: int,
    rate_cents_per_km: int,
    max_fee_cents: int,
    fallback_policy: str,
    zone_ids: list[int],
    origin_coordinates: dict[str, Any] | None = None,
) -> None:
    if type(enabled) is not bool:
        raise ValueError("Activación inválida.")
    if base_mode not in {"fixed", "zone"}:
        raise ValueError("Tarifa base inválida.")
    if fallback_policy not in {"fixed", "zone", "manual"}:
        raise ValueError("Política de respaldo inválida.")
    _integer(included_meters, "Distancia incluida", 0, MAX_INCLUDED_METERS)
    _integer(rate_cents_per_km, "Importe por kilómetro", 0, MAX_RATE_CENTS_PER_KM)
    _integer(max_fee_cents, "Importe máximo", 0, MAX_FEE_CENTS)
    if not isinstance(zone_ids, list) or any(
        type(value) is not int or value <= 0 for value in zone_ids
    ):
        raise ValueError("Zonas habilitadas inválidas.")
    zone_ids = sorted(set(zone_ids))
    coordinates = _coordinates(origin_coordinates)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        if enabled and not domicilio.feature_active(conn, business_id):
            raise ValueError("Se requiere Domicilio autorizado y activo.")
        if enabled and not zone_ids:
            raise ValueError("Habilitá al menos una zona para usar la tarifa por distancia.")
        from services import domicilio_booking

        if enabled and not domicilio_booking.encryption_ready():
            raise ValueError("La protección de ubicaciones debe estar configurada.")
        if zone_ids:
            placeholders = ",".join("?" for _ in zone_ids)
            valid = conn.execute(
                f"SELECT count(*) AS count FROM domicilio_zones WHERE business_id=? AND active=TRUE "
                f"AND id IN ({placeholders})",
                (business_id, *zone_ids),
            ).fetchone()
            if int(valid["count"]) != len(zone_ids):
                raise ValueError("Una zona no existe o pertenece a otro comercio.")
        existing = conn.execute(
            "SELECT origin_location_encrypted FROM domicilio_distance_pricing WHERE business_id=?",
            (business_id,),
        ).fetchone()
        origin_encrypted = (
            domicilio_booking.encrypt_private_coordinates(
                business_id, "distance-pricing-origin", coordinates
            )
            if coordinates is not None
            else existing["origin_location_encrypted"]
            if existing
            else None
        )
        if enabled and origin_encrypted is None:
            raise ValueError("Configurá las coordenadas privadas del origen del comercio.")
        conn.execute(
            "INSERT INTO domicilio_distance_pricing(business_id,enabled,base_mode,included_meters,"
            "rate_cents_per_km,max_fee_cents,fallback_policy,origin_location_encrypted) "
            "VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(business_id) DO UPDATE SET enabled=excluded.enabled,base_mode=excluded.base_mode,"
            "included_meters=excluded.included_meters,rate_cents_per_km=excluded.rate_cents_per_km,"
            "max_fee_cents=excluded.max_fee_cents,fallback_policy=excluded.fallback_policy,"
            "origin_location_encrypted=excluded.origin_location_encrypted,"
            "updated_at=CURRENT_TIMESTAMP",
            (
                business_id,
                int(enabled),
                base_mode,
                included_meters,
                rate_cents_per_km,
                max_fee_cents,
                fallback_policy,
                origin_encrypted,
            ),
        )
        conn.execute(
            "DELETE FROM domicilio_distance_pricing_zones WHERE business_id=?", (business_id,)
        )
        for zone_id in zone_ids:
            conn.execute(
                "INSERT INTO domicilio_distance_pricing_zones(business_id,zone_id) VALUES(?,?)",
                (business_id, zone_id),
            )
        conn.execute(
            "INSERT INTO domicilio_audit(business_id,actor_type,actor_id,action,detail,created_at) "
            "VALUES(?,'business',?,'distance_pricing_configured',?,CURRENT_TIMESTAMP)",
            (business_id, actor_id, f"enabled={int(enabled)};zones={len(zone_ids)}"),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _base_fee(pricing: Any, zone: Any, mode: str) -> int:
    if mode == "fixed":
        return int(pricing["fixed_fee_cents"]) if pricing else 0
    return int(zone["fee_cents"])


def distance_fee_cents(distance_meters: int, included_meters: int, rate_cents_per_km: int) -> int:
    excess = max(0, distance_meters - included_meters)
    amount = Decimal(excess) * Decimal(rate_cents_per_km) / Decimal(1000)
    return int(amount.quantize(Decimal("1"), rounding=ROUND_CEILING))


def _legacy_fee(pricing: Any, zone: Any, policy: str) -> tuple[int, str]:
    if policy == "fixed":
        return _base_fee(pricing, zone, "fixed"), str(
            pricing["currency"] if pricing else zone["currency"]
        )
    if policy == "zone":
        return int(zone["fee_cents"]), str(zone["currency"])
    raise DomicilioBookingError("Se necesita una cotización manual para el traslado.")


def admin_settings(connection: Any, business_id: int) -> dict[str, Any]:
    result = settings(connection, business_id)
    encrypted = result.pop("origin_location_encrypted", None)
    from services import domicilio_booking

    origin = domicilio_booking.decrypt_private_coordinates(
        business_id, "distance-pricing-origin", encrypted
    )
    result["origin_latitude"] = origin.get("latitude", "") if origin else ""
    result["origin_longitude"] = origin.get("longitude", "") if origin else ""
    return result


def apply_quote(
    connection: Any, business_id: int, zone: Any, pricing: Any, snapshot: dict, estimator
) -> dict:
    config = settings(connection, business_id)
    if not config["enabled"]:
        return snapshot
    allowed = int(zone["id"]) in config["zone_ids"]
    from services import domicilio_booking

    origin = domicilio_booking.decrypt_private_coordinates(
        business_id, "distance-pricing-origin", config.get("origin_location_encrypted")
    )
    route = estimator.estimate_route(connection, business_id, origin, snapshot.get("location"))
    source = str(route.get("source", "unknown")) if route else "unavailable"
    billable_source = source in BILLABLE_ESTIMATION_SOURCES
    if not allowed or not route or not billable_source:
        if not allowed and config["fallback_policy"] == "manual":
            raise DomicilioBookingError("Esta zona requiere una cotización manual de traslado.")
        fee, currency = _legacy_fee(pricing, zone, config["fallback_policy"])
        snapshot.update(
            {
                "travel_cents": fee,
                "total_cents": int(snapshot["service_cents"]) + fee,
                "currency": currency,
                "distance_quote": {
                    "distance_meters": int(route["distance_meters"]) if route else 0,
                    "estimation_source": source,
                    "billed": False,
                    "base_mode": config["base_mode"],
                    "base_fee_cents": fee,
                    "included_meters": int(config["included_meters"]),
                    "rate_cents_per_km": int(config["rate_cents_per_km"]),
                    "distance_fee_cents": 0,
                    "max_fee_cents": int(config["max_fee_cents"]),
                    "travel_fee_cents": fee,
                    "fallback_policy": config["fallback_policy"],
                    "fallback_applied": True,
                    "origin_kind": "business_location",
                    "destination_kind": "customer_location",
                },
            }
        )
        return snapshot
    distance_meters = route.get("distance_meters")
    if type(distance_meters) is not int or distance_meters < 0:
        fee, currency = _legacy_fee(pricing, zone, config["fallback_policy"])
        snapshot.update(
            {
                "travel_cents": fee,
                "total_cents": int(snapshot["service_cents"]) + fee,
                "currency": currency,
                "distance_quote": {
                    "distance_meters": 0,
                    "estimation_source": "invalid",
                    "billed": False,
                    "base_mode": config["base_mode"],
                    "base_fee_cents": fee,
                    "included_meters": int(config["included_meters"]),
                    "rate_cents_per_km": int(config["rate_cents_per_km"]),
                    "distance_fee_cents": 0,
                    "max_fee_cents": int(config["max_fee_cents"]),
                    "travel_fee_cents": fee,
                    "fallback_policy": config["fallback_policy"],
                    "fallback_applied": True,
                    "origin_kind": "business_location",
                    "destination_kind": "customer_location",
                },
            }
        )
        return snapshot
    base_fee = _base_fee(pricing, zone, str(config["base_mode"]))
    incremental = distance_fee_cents(
        distance_meters, int(config["included_meters"]), int(config["rate_cents_per_km"])
    )
    fee = base_fee + incremental
    maximum = int(config["max_fee_cents"])
    if maximum > 0:
        fee = min(fee, maximum)
    currency = str(
        pricing["currency"] if config["base_mode"] == "fixed" and pricing else zone["currency"]
    )
    snapshot.update(
        {
            "travel_cents": fee,
            "total_cents": int(snapshot["service_cents"]) + fee,
            "currency": currency,
            "distance_quote": {
                "distance_meters": distance_meters,
                "estimation_source": source,
                "billed": True,
                "base_mode": config["base_mode"],
                "base_fee_cents": base_fee,
                "included_meters": int(config["included_meters"]),
                "rate_cents_per_km": int(config["rate_cents_per_km"]),
                "distance_fee_cents": incremental,
                "max_fee_cents": maximum,
                "travel_fee_cents": fee,
                "fallback_policy": config["fallback_policy"],
                "fallback_applied": False,
                "origin_kind": "business_location",
                "destination_kind": "customer_location",
            },
        }
    )
    return snapshot


def preview(connection: Any, business_id: int, zone_id: int, distance_km: Decimal) -> dict:
    if not distance_km.is_finite() or distance_km < 0 or distance_km > Decimal("10000"):
        raise ValueError("Distancia de vista previa inválida.")
    zone = connection.execute(
        "SELECT id,fee_cents,currency FROM domicilio_zones WHERE business_id=? AND id=? AND active=TRUE",
        (business_id, zone_id),
    ).fetchone()
    config = settings(connection, business_id)
    if zone is None or not config["enabled"]:
        raise ValueError("La tarifa por distancia no está activa para esa zona.")
    if zone_id not in config["zone_ids"]:
        raise ValueError("La zona no está habilitada para tarifa por distancia.")
    pricing = connection.execute(
        "SELECT fixed_fee_cents,currency FROM domicilio_pricing WHERE business_id=?", (business_id,)
    ).fetchone()
    base_fee = _base_fee(pricing, zone, str(config["base_mode"]))
    distance_meters = int(
        (distance_km * Decimal(1000)).quantize(Decimal("1"), rounding=ROUND_CEILING)
    )
    extra = distance_fee_cents(
        distance_meters, int(config["included_meters"]), int(config["rate_cents_per_km"])
    )
    travel = base_fee + extra
    if config["max_fee_cents"]:
        travel = min(travel, int(config["max_fee_cents"]))
    return {
        "distance_km": distance_meters / 1000,
        "base_fee_cents": base_fee,
        "distance_fee_cents": extra,
        "travel_cents": travel,
        "currency": pricing["currency"]
        if config["base_mode"] == "fixed" and pricing
        else zone["currency"],
        "preview_only": True,
    }
