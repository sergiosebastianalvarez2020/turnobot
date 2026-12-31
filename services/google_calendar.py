"""Integración con Google Calendar para el módulo "Mi agenda y avisos".

Implementa sincronización unidireccional de TurnoBot → Google Calendar
(crear, actualizar, eliminar eventos) con OAuth 2.0 y cifrado de tokens.

Diseño:
- Conexión OAuth: flujo de autorización estándar de Google.
- Tokens cifrados: access_token y refresh_token se almacenan cifrados
  en google_calendar_connections.config_encrypted (o columnas dedicadas).
- Futuro-ready: la arquitectura está preparada para sincronización
  bidireccional sin romper la versión inicial.
- Multi-tenant estricto: todo scoped por business_id.
- Si no hay credenciales de Google configuradas, el servicio funciona en modo
  simulado (no envía a Google, pero registra la intención en la cola).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import urllib.parse
from datetime import UTC, datetime, timedelta
from time import time
from typing import Any
from uuid import uuid4

from application.session_crypto import _hash_session_token, _now_iso
from database.database import get_connection
from services.whatsapp.crypto import decrypt_secret, encrypt_secret

# Scopes necesarios para Google Calendar
GOOGLE_CALENDAR_SCOPES = (
    "https://www.googleapis.com/auth/calendar.events.owned "
    "https://www.googleapis.com/auth/calendar.calendars.readonly"
)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_CALENDAR_API = "https://www.googleapis.com/calendar/v3"


def google_oauth_configured() -> bool:
    """True si existen las credenciales de OAuth de Google en el entorno."""
    return bool(os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET"))


def _google_redirect_uri() -> str:
    configured = os.getenv("GOOGLE_REDIRECT_URI", "").rstrip("/")
    callback = "/admin/agenda/google-calendar/callback"
    if configured.endswith(callback):
        return configured
    if configured.endswith("/admin"):
        return configured + "/agenda/google-calendar/callback"
    return configured + callback


def generate_google_oauth_url(business_id: int, *, state: str | None = None) -> dict[str, str]:
    """Genera la URL de autorización de Google OAuth para un comercio.

    Devuelve { authorization_url, state }. El state incluye el business_id
    firmado. La ruta vincula el intento a la sesión administrativa.
    """
    business_id = _positive_business_id(business_id)
    if not google_oauth_configured():
        raise RuntimeError("Google OAuth no está configurado en este entorno")

    if state is None:
        state = _make_oauth_state(business_id)

    params = {
        "client_id": os.getenv("GOOGLE_CLIENT_ID", ""),
        "redirect_uri": _google_redirect_uri(),
        "scope": GOOGLE_CALENDAR_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "response_type": "code",
        "state": state,
    }
    auth_url = GOOGLE_AUTH_URL + "?" + urllib.parse.urlencode(params)
    return {"authorization_url": auth_url, "state": state}


def _make_oauth_state(business_id: int) -> str:
    """Crea un state opaco que contiene el business_id y un nonce."""
    nonce = base64.urlsafe_b64encode(os.urandom(16)).rstrip(b"=").decode()
    payload = f"{business_id}:{nonce}"
    signature = hmac.new(
        os.getenv("GOOGLE_CLIENT_SECRET", "").encode(), payload.encode(), hashlib.sha256
    ).hexdigest()[:16]
    return base64.urlsafe_b64encode(f"{payload}:{signature}".encode()).rstrip(b"=").decode()


def parse_google_oauth_state(state: str) -> int | None:
    """Valida y extrae el business_id de un state de OAuth.

    Devuelve el business_id si es válido, None en caso contrario.
    """
    try:
        decoded = base64.urlsafe_b64decode(state + "=" * (-len(state) % 4)).decode()
        parts = decoded.split(":")
        if len(parts) != 3:
            return None
        business_id_str, nonce, signature = parts
        expected = hmac.new(
            os.getenv("GOOGLE_CLIENT_SECRET", "").encode(),
            f"{business_id_str}:{nonce}".encode(),
            hashlib.sha256,
        ).hexdigest()[:16]
        if not hmac.compare_digest(signature, expected):
            return None
        return int(business_id_str)
    except Exception:
        return None


_OAUTH_TTL_SECONDS = 600


def save_google_oauth_state(user_id: int, session_token: str, state: str) -> bool:
    """Reemplaza el intento anterior sin guardar el estado en claro."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """UPDATE sessions SET google_oauth_state_hash = ?, google_oauth_expires_at = ?
               WHERE user_id = ? AND token_hash = ? AND revoked = 0 AND expires_at > ?""",
            (
                hashlib.sha256(state.encode("ascii")).hexdigest(),
                int(time()) + _OAUTH_TTL_SECONDS,
                user_id,
                _hash_session_token(session_token),
                _now_iso(),
            ),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def consume_google_oauth_state(
    business_id: int, user_id: int, session_token: str, state: str
) -> bool:
    """Un único UPDATE decide el ganador entre procesos antes de contactar a Google."""
    if not state.isascii() or parse_google_oauth_state(state) != business_id:
        return False
    connection = get_connection()
    try:
        cursor = connection.execute(
            """UPDATE sessions SET google_oauth_state_hash = NULL, google_oauth_expires_at = NULL
               WHERE user_id = ? AND token_hash = ? AND revoked = 0 AND expires_at > ?
                 AND google_oauth_state_hash = ? AND google_oauth_expires_at > ?""",
            (
                user_id,
                _hash_session_token(session_token),
                _now_iso(),
                hashlib.sha256(state.encode("ascii")).hexdigest(),
                int(time()),
            ),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def exchange_google_oauth_code(
    business_id: int, *, code: str, code_verifier: str | None = None
) -> dict[str, Any]:
    """Intercambia el código de autorización por tokens de acceso y refresh.

    Los tokens se almacenan cifrados en google_calendar_connections.
    Requiere que GOOGLE_CLIENT_ID y GOOGLE_CLIENT_SECRET estén configurados.
    """
    _ = code_verifier
    import urllib.request

    business_id = _positive_business_id(business_id)
    if not google_oauth_configured():
        raise RuntimeError("Google OAuth no está configurado en este entorno")

    data = urllib.parse.urlencode(
        {
            "client_id": os.getenv("GOOGLE_CLIENT_ID", ""),
            "client_secret": os.getenv("GOOGLE_CLIENT_SECRET", ""),
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": _google_redirect_uri(),
        }
    ).encode()

    req = urllib.request.Request(
        GOOGLE_TOKEN_URL,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            token_data = json.loads(resp.read().decode())
    except Exception as exc:
        raise RuntimeError(f"Error intercambiando código OAuth: {exc}") from exc

    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    expires_in = token_data.get("expires_in")
    scope = token_data.get("scope", GOOGLE_CALENDAR_SCOPES)

    if not access_token:
        raise RuntimeError("Google no devolvió access_token")

    calendar_id = _get_primary_calendar_id(access_token)
    generation = uuid4().hex

    token_expires_at = None
    if expires_in:
        token_expires_at = (datetime.now(UTC) + timedelta(seconds=int(expires_in))).isoformat()

    # Guardar cifrado
    connection = get_connection()
    try:
        # Cifrar tokens
        access_encrypted = encrypt_secret(access_token or "")
        refresh_encrypted = encrypt_secret(refresh_token or "") if refresh_token else None

        now = datetime.now(UTC).isoformat()
        if refresh_encrypted is None:
            cursor = connection.execute(
                """
                UPDATE google_calendar_connections
                SET access_token_encrypted = ?, token_expires_at = ?, scope = ?,
                    updated_at = ?, sync_error = NULL
                WHERE business_id = ? AND google_calendar_id = ?
                  AND generation <> '' AND refresh_token_encrypted IS NOT NULL
                """,
                (access_encrypted, token_expires_at, scope, now, business_id, calendar_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Google no devolvió autorización sin conexión")
        else:
            connection.execute(
                """
                INSERT INTO google_calendar_connections
                    (business_id, google_calendar_id, access_token_encrypted,
                     refresh_token_encrypted, token_expires_at, scope,
                     created_at, updated_at, generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (business_id) DO UPDATE SET
                    google_calendar_id = excluded.google_calendar_id,
                    access_token_encrypted = excluded.access_token_encrypted,
                    refresh_token_encrypted = excluded.refresh_token_encrypted,
                    token_expires_at = excluded.token_expires_at,
                    scope = excluded.scope, updated_at = excluded.updated_at, sync_error = NULL,
                    sync_enabled = CASE WHEN google_calendar_connections.generation = ''
                        THEN 1 ELSE google_calendar_connections.sync_enabled END,
                    last_sync_at = CASE WHEN google_calendar_connections.google_calendar_id =
                        excluded.google_calendar_id THEN google_calendar_connections.last_sync_at
                        ELSE NULL END,
                    generation = CASE WHEN google_calendar_connections.google_calendar_id =
                        excluded.google_calendar_id AND google_calendar_connections.generation <> ''
                        THEN google_calendar_connections.generation ELSE excluded.generation END
                """,
                (
                    business_id,
                    calendar_id,
                    access_encrypted,
                    refresh_encrypted,
                    token_expires_at,
                    scope,
                    now,
                    now,
                    generation,
                ),
            )
        connection.execute(
            """UPDATE google_calendar_outbox SET status = 'queued', due_at = 0, attempts = 0,
                      revision = revision + 1
               WHERE business_id = ? AND status = 'failed'
                 AND generation = (SELECT generation FROM google_calendar_connections
                                   WHERE business_id = ?)""",
            (business_id, business_id),
        )
        connection.commit()
        return {
            "business_id": business_id,
            "google_calendar_id": calendar_id,
            "connected": True,
            "scope": scope,
            "token_expires_at": token_expires_at,
        }
    finally:
        connection.close()


def _get_primary_calendar_id(access_token: str) -> str:
    """Obtiene el ID del calendario primario de Google Calendar."""
    import urllib.request

    req = urllib.request.Request(
        GOOGLE_CALENDAR_API + "/calendars/primary",
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            calendar_id = json.loads(resp.read().decode()).get("id")
    except Exception as exc:
        raise RuntimeError("No se pudo identificar el calendario primario") from exc
    if not isinstance(calendar_id, str) or not calendar_id or calendar_id == "primary":
        raise RuntimeError("Google no devolvió el identificador del calendario primario")
    return calendar_id


def _get_access_token(business_id: int) -> str | None:
    """Obtiene el access_token descifrado para un comercio."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT access_token_encrypted, refresh_token_encrypted,
                   token_expires_at
            FROM google_calendar_connections
            WHERE business_id = ?
            """,
            (business_id,),
        ).fetchone()
        if not row or not row["access_token_encrypted"]:
            return None
        return decrypt_secret(row["access_token_encrypted"])
    finally:
        connection.close()


def is_google_calendar_connected(business_id: int) -> bool:
    """Verifica si el comercio tiene una conexión Google Calendar activa."""
    return _get_access_token(business_id) is not None


def sync_appointment_to_google_calendar(
    business_id: int,
    *,
    appointment_id: int,
    customer_name: str,
    service: str,
    appointment_date: str,
    appointment_time: str,
    appointment_end: str | None,
    professional: str | None,
    google_calendar_event_id: str | None = None,
    action: str = "create",
) -> dict[str, Any]:
    """Sincroniza una cita con Google Calendar.

    action: 'create' | 'update' | 'delete'
    Devuelve { success, google_event_id, error }.
    Si no hay conexión OAuth configurada, registra la intención en la cola
    y devuelve success=False con reason='not_configured'.
    """
    _ = appointment_id
    from services.demo_mode import outbound_allowed

    if not outbound_allowed():
        return {
            "success": False,
            "google_event_id": None,
            "error": "external_delivery_disabled_in_demo",
        }
    business_id = _positive_business_id(business_id)
    access_token = _get_access_token(business_id)
    if not access_token:
        return {
            "success": False,
            "reason": "not_configured",
            "error": "Google Calendar no está conectado para este comercio",
        }

    import urllib.request

    calendar_id = _get_calendar_id(business_id)
    if not calendar_id:
        calendar_id = "primary"

    if action == "delete":
        return _delete_calendar_event(calendar_id, access_token, google_calendar_event_id)

    # Build event body
    start_dt = f"{appointment_date}T{appointment_time}:00"
    end_dt = f"{appointment_date}T{(appointment_end or appointment_time)}:00"

    event_body = {
        "summary": f"Turno: {service}",
        "description": f"Cliente: {customer_name}\nProfesional: {professional or 'N/A'}",
        "start": {"dateTime": start_dt, "timeZone": "America/Argentina/Buenos_Aires"},
        "end": {"dateTime": end_dt, "timeZone": "America/Argentina/Buenos_Aires"},
    }

    if action == "create":
        url = f"{GOOGLE_CALENDAR_API}/calendars/{calendar_id}/events"
        data = json.dumps(event_body).encode()
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read().decode())
                return {"success": True, "google_event_id": result.get("id")}
        except Exception as exc:
            return {"success": False, "reason": str(exc)[:200]}

    elif action == "update":
        if not google_calendar_event_id:
            return {"success": False, "reason": "missing_event_id"}
        url = f"{GOOGLE_CALENDAR_API}/calendars/{calendar_id}/events/{google_calendar_event_id}"
        data = json.dumps(event_body).encode()
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            method="PUT",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read().decode())
                return {"success": True, "google_event_id": result.get("id")}
        except Exception as exc:
            return {"success": False, "reason": str(exc)[:200]}

    return {"success": False, "reason": f"acción desconocida: {action}"}


def _delete_calendar_event(
    calendar_id: str, access_token: str, event_id: str | None
) -> dict[str, Any]:
    import urllib.request

    if not event_id:
        return {"success": False, "reason": "missing_event_id"}
    url = f"{GOOGLE_CALENDAR_API}/calendars/{calendar_id}/events/{event_id}"
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {access_token}"}, method="DELETE"
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status in (200, 204):
                return {"success": True, "google_event_id": event_id}
            return {"success": False, "reason": f"http_{resp.status}"}
    except Exception as exc:
        return {"success": False, "reason": str(exc)[:200]}


def _get_calendar_id(business_id: int) -> str | None:
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT google_calendar_id FROM google_calendar_connections
            WHERE business_id = ?
            """,
            (business_id,),
        ).fetchone()
        return row["google_calendar_id"] if row else None
    finally:
        connection.close()


def disconnect_google_calendar(business_id: int) -> bool:
    """Elimina la conexión Google Calendar de un comercio."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        cursor = connection.execute(
            "DELETE FROM google_calendar_connections WHERE business_id = ?", (business_id,)
        )
        connection.commit()
        return cursor.rowcount > 0
    finally:
        connection.close()


def _positive_business_id(business_id: int) -> int:
    try:
        bid = int(business_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("business_id debe ser entero positivo") from exc
    if bid <= 0:
        raise ValueError("business_id debe ser entero positivo")
    return bid
