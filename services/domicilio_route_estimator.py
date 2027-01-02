"""Estimaciones privadas de traslado con fallback conservador.

El proveedor simulado usa coordenadas validadas en memoria y no realiza red.
Los proveedores externos quedan deliberadamente fuera de la configuración
disponible hasta implementar consentimiento informado y autorización explícita.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import threading
import time
from collections import OrderedDict
from typing import Protocol

MAX_CACHE_ENTRIES = 512
MAX_ESTIMATE_MINUTES = 360
PROVIDER_TIMEOUT_SECONDS = 2.0
_cache_secret = secrets.token_bytes(32)


class RouteProvider(Protocol):
    def estimate(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        timeout_seconds: float,
    ) -> tuple[int, int]: ...


class SimulatedRouteProvider:
    """Approximate road distance and drive time for development and tests."""

    source = "simulated"

    def estimate(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        timeout_seconds: float = PROVIDER_TIMEOUT_SECONDS,
    ) -> tuple[int, int]:
        del timeout_seconds  # The in-process simulated provider performs no I/O.
        lat1, lon1 = map(math.radians, origin)
        lat2, lon2 = map(math.radians, destination)
        dlat, dlon = lat2 - lat1, lon2 - lon1
        haversine = (
            math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        )
        km = 6371.0088 * 2 * math.asin(min(1.0, math.sqrt(haversine)))
        distance_meters = int(math.ceil(km * 1.25 * 1000))
        minutes = min(
            MAX_ESTIMATE_MINUTES, max(1, int(math.ceil(distance_meters / 1000 / 30 * 60)))
        )
        return distance_meters, minutes


_cache: OrderedDict[str, tuple[float, int, int, str]] = OrderedDict()
_cache_lock = threading.Lock()


def settings(connection, business_id: int) -> dict[str, object]:
    row = connection.execute(
        "SELECT enabled,provider,cache_ttl_seconds FROM domicilio_route_estimation_settings "
        "WHERE business_id=?",
        (business_id,),
    ).fetchone()
    if row is None:
        return {"enabled": False, "provider": "simulated", "cache_ttl_seconds": 900}
    return {
        "enabled": bool(row["enabled"]),
        "provider": row["provider"],
        "cache_ttl_seconds": int(row["cache_ttl_seconds"]),
    }


def configure(business_id: int, enabled: bool, cache_ttl_seconds: int = 900) -> None:
    if (
        not isinstance(enabled, bool)
        or type(cache_ttl_seconds) is not int
        or not 60 <= cache_ttl_seconds <= 3600
    ):
        raise ValueError("Configuración de estimación inválida.")
    from database.database import acquire_business_write_lock, get_connection
    from services import domicilio

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        if enabled and not domicilio.feature_active(conn, business_id):
            raise ValueError("Se requiere Domicilio autorizado y activo.")
        conn.execute(
            "INSERT INTO domicilio_route_estimation_settings(business_id,enabled,provider,cache_ttl_seconds) "
            "VALUES(?,?,'simulated',?) ON CONFLICT(business_id) DO UPDATE SET enabled=excluded.enabled,"
            "provider='simulated',cache_ttl_seconds=excluded.cache_ttl_seconds,updated_at=CURRENT_TIMESTAMP",
            (business_id, int(enabled), cache_ttl_seconds),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _coordinates(location: dict | None) -> tuple[float, float] | None:
    if not isinstance(location, dict):
        return None
    try:
        lat, lon = float(location["latitude"]), float(location["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    if (
        not math.isfinite(lat)
        or not math.isfinite(lon)
        or not -90 <= lat <= 90
        or not -180 <= lon <= 180
    ):
        return None
    return lat, lon


def _cache_key(
    business_id: int, origin: tuple[float, float], destination: tuple[float, float]
) -> str:
    message = f"{business_id}|{origin[0]:.5f},{origin[1]:.5f}|{destination[0]:.5f},{destination[1]:.5f}".encode()
    return hmac.new(_cache_secret, message, hashlib.sha256).hexdigest()


def estimate_route(
    connection,
    business_id: int,
    origin: dict | None,
    destination: dict | None,
    provider: RouteProvider | None = None,
) -> dict[str, int | float | str] | None:
    from services import domicilio

    config = settings(connection, business_id)
    if (
        not config["enabled"]
        or config["provider"] != "simulated"
        or not domicilio.feature_active(connection, business_id)
    ):
        return None
    first, second = _coordinates(origin), _coordinates(destination)
    if first is None or second is None:
        return None
    key = _cache_key(business_id, first, second)
    now = time.monotonic()
    ttl_value = config["cache_ttl_seconds"]
    ttl = ttl_value if isinstance(ttl_value, int) else 900
    with _cache_lock:
        cached = _cache.get(key)
        if cached and cached[0] > now:
            _cache.move_to_end(key)
            return {
                "distance_meters": cached[1],
                "distance_km": cached[1] / 1000,
                "duration_minutes": cached[2],
                "source": cached[3],
            }
        _cache.pop(key, None)
    try:
        route_provider = provider or SimulatedRouteProvider()
        distance_meters, minutes = route_provider.estimate(
            first, second, timeout_seconds=PROVIDER_TIMEOUT_SECONDS
        )
        source = getattr(route_provider, "source", "unknown")
        if not isinstance(source, str) or not source or len(source) > 40:
            return None
        if (
            type(distance_meters) is not int
            or distance_meters < 0
            or type(minutes) is not int
            or not 1 <= minutes <= MAX_ESTIMATE_MINUTES
        ):
            return None
    except Exception:
        return None
    with _cache_lock:
        _cache[key] = (now + ttl, distance_meters, minutes, source)
        _cache.move_to_end(key)
        while len(_cache) > MAX_CACHE_ENTRIES:
            _cache.popitem(last=False)
    return {
        "distance_meters": distance_meters,
        "distance_km": distance_meters / 1000,
        "duration_minutes": minutes,
        "source": source,
    }


def estimate_minutes(
    connection,
    business_id: int,
    origin: dict | None,
    destination: dict | None,
    provider: RouteProvider | None = None,
) -> int | None:
    result = estimate_route(connection, business_id, origin, destination, provider)
    if result is None:
        return None
    minutes = result["duration_minutes"]
    return minutes if isinstance(minutes, int) else None


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
