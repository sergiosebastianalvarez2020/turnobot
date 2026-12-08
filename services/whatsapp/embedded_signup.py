"""Server side support for Meta Embedded Signup v5.

This module intentionally keeps OAuth codes and access tokens out of logs and
persists only a hash of the short lived browser correlation state.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from database.database import get_connection
from services.whatsapp.accounts import (
    disconnect_business_whatsapp_account,
    get_business_whatsapp_access_token,
    get_business_whatsapp_settings,
    save_business_whatsapp_account,
)
from services.whatsapp.crypto import is_configured as is_whatsapp_encryption_configured

_META_ID = re.compile(r"^[0-9]{1,40}$")
_GRAPH_VERSION = re.compile(r"^v[0-9]+\.[0-9]+$")
_GRAPH_HOST = "graph.facebook.com"


class EmbeddedSignupError(ValueError):
    """Safe, user-displayable onboarding error without upstream secret data."""


def meta_configuration() -> dict[str, Any]:
    version = os.getenv("META_GRAPH_API_VERSION", os.getenv("WHATSAPP_GRAPH_API_VERSION", "v27.0"))
    return {
        "app_id": os.getenv("META_APP_ID", "").strip(),
        "app_secret": os.getenv("META_APP_SECRET", "").strip(),
        "config_id": os.getenv("META_EMBEDDED_SIGNUP_CONFIG_ID", "").strip(),
        "verify_token": os.getenv("META_WEBHOOK_VERIFY_TOKEN", "").strip(),
        "graph_version": version if _GRAPH_VERSION.fullmatch(version) else "",
    }


def is_meta_configured() -> bool:
    config = meta_configuration()
    return (
        all(config[key] for key in ("app_id", "app_secret", "config_id", "graph_version"))
        and bool(_META_ID.fullmatch(config["app_id"]))
        and bool(_META_ID.fullmatch(config["config_id"]))
        and bool(config["verify_token"])
        and is_whatsapp_encryption_configured()
    )


def _validate_meta_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _META_ID.fullmatch(value):
        raise EmbeddedSignupError(f"Identificador {name} inválido")
    return value


def create_onboarding_attempt(business_id: int, user_id: int, session_binding: str) -> str:
    """Store tenant/user-bound state and return the opaque state once."""
    state = secrets.token_urlsafe(32)
    state_hash = hashlib.sha256(state.encode("ascii")).hexdigest()
    if not isinstance(session_binding, str) or len(session_binding) < 20:
        raise EmbeddedSignupError("La sesión administrativa no es válida")
    session_hash = hashlib.sha256(session_binding.encode("utf-8")).hexdigest()
    expires_at = (datetime.now(UTC) + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    connection = get_connection()
    try:
        connection.execute(
            """UPDATE whatsapp_onboarding_attempts SET status = 'expired'
               WHERE business_id = ? AND status = 'initiated' AND expires_at <= CURRENT_TIMESTAMP""",
            (business_id,),
        )
        active_attempt = connection.execute(
            "SELECT 1 FROM whatsapp_onboarding_attempts WHERE business_id = ? AND status = 'initiated'",
            (business_id,),
        ).fetchone()
        if active_attempt:
            connection.rollback()
            raise EmbeddedSignupError("Ya hay una conexión WhatsApp en curso para este comercio")
        try:
            connection.execute(
                """INSERT INTO whatsapp_onboarding_attempts
                   (business_id, user_id, state_hash, session_hash, expires_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (business_id, user_id, state_hash, session_hash, expires_at),
            )
        except (psycopg.IntegrityError, sqlite3.IntegrityError):
            connection.rollback()
            raise EmbeddedSignupError(
                "Ya hay una conexión WhatsApp en curso para este comercio"
            ) from None
        connection.commit()
    finally:
        connection.close()
    return state


def _consume_attempt(
    state: str, business_id: int, user_id: int, session_binding: str, status: str
) -> bool:
    if not isinstance(state, str) or not 20 <= len(state) <= 200:
        return False
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    session_hash = hashlib.sha256(session_binding.encode("utf-8")).hexdigest()
    connection = get_connection()
    try:
        cursor = connection.execute(
            """UPDATE whatsapp_onboarding_attempts SET status = ?, completed_at = CURRENT_TIMESTAMP
               WHERE state_hash = ? AND session_hash = ? AND business_id = ? AND user_id = ? AND status = 'initiated'
                 AND expires_at > CURRENT_TIMESTAMP""",
            (status, state_hash, session_hash, business_id, user_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def cancel_onboarding(state: str, business_id: int, user_id: int, session_binding: str) -> bool:
    return _consume_attempt(state, business_id, user_id, session_binding, "cancelled")


def fail_onboarding(state: str, business_id: int, user_id: int, session_binding: str) -> bool:
    """Close a finished SDK session that returned no exchangeable OAuth code."""
    return _consume_attempt(state, business_id, user_id, session_binding, "failed")


def _graph_request(
    path: str,
    *,
    method: str = "GET",
    params: dict[str, str] | None = None,
    bearer: str | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, Any]:
    config = meta_configuration()
    if not config["graph_version"]:
        raise EmbeddedSignupError("Versión de Graph API inválida")
    if not path.startswith("/") or ".." in path:
        raise EmbeddedSignupError("Ruta de Graph API inválida")
    url = f"https://{_GRAPH_HOST}/{config['graph_version']}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {"Accept": "application/json"}
    data = urllib.parse.urlencode(form).encode("ascii") if form else None
    if form:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.loads(response.read(1024 * 1024).decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError, UnicodeDecodeError):
        raise EmbeddedSignupError("Meta no respondió correctamente; podés reintentar") from None
    if not isinstance(result, dict) or result.get("error"):
        raise EmbeddedSignupError("Meta rechazó la operación; revisá permisos y activos")
    return result


def _exchange_code(code: str) -> str:
    if not isinstance(code, str) or not code or len(code) > 4096:
        raise EmbeddedSignupError("Código de autorización inválido")
    config = meta_configuration()
    result = _graph_request(
        "/oauth/access_token",
        params={"client_id": config["app_id"], "client_secret": config["app_secret"], "code": code},
    )
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise EmbeddedSignupError("Meta no devolvió una credencial válida")
    return token


def _phone_belongs_to_account(
    token: str, messaging_account_id: str, phone_number_id: str
) -> dict[str, Any]:
    after = None
    for _ in range(10):
        params = {"fields": "id,display_phone_number,verified_name", "limit": "100"}
        if after:
            params["after"] = after
        result = _graph_request(
            f"/{messaging_account_id}/phone_numbers", params=params, bearer=token
        )
        data = result.get("data")
        if not isinstance(data, list):
            raise EmbeddedSignupError("Meta devolvió un listado de números inválido")
        match = next(
            (item for item in data if isinstance(item, dict) and item.get("id") == phone_number_id),
            None,
        )
        if match is not None:
            return match
        paging = result.get("paging")
        cursors = paging.get("cursors") if isinstance(paging, dict) else None
        after = cursors.get("after") if isinstance(cursors, dict) else None
        if not after:
            break
    raise EmbeddedSignupError("El número no pertenece a la cuenta conectada")


def complete_onboarding(
    *,
    state: str,
    business_id: int,
    user_id: int,
    code: str,
    event: str,
    phone_number_id: str,
    messaging_account_id: str,
    primary_waac_id: str | None,
    is_on_biz_app: bool,
    session_binding: str,
    registration_pin: str | None = None,
) -> dict[str, Any]:
    """Exchange and validate v5 assets, subscribe webhooks, save encrypted token."""
    if event not in {"FINISH", "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING"}:
        raise EmbeddedSignupError("El evento de finalización de Meta no es válido")
    if (
        not isinstance(is_on_biz_app, bool)
        or (event == "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING") != is_on_biz_app
    ):
        raise EmbeddedSignupError("El modo de incorporación de Meta no coincide")
    phone_number_id = _validate_meta_id(phone_number_id, "phone_number_id")
    messaging_account_id = _validate_meta_id(messaging_account_id, "messaging_account_id")
    if primary_waac_id is not None:
        primary_waac_id = _validate_meta_id(primary_waac_id, "primary_waac_id")
    if not is_on_biz_app and (
        not isinstance(registration_pin, str) or not re.fullmatch(r"[0-9]{6}", registration_pin)
    ):
        raise EmbeddedSignupError("Ingresá el PIN de verificación de seis dígitos de Meta")
    if not _consume_attempt(state, business_id, user_id, session_binding, "completed"):
        raise EmbeddedSignupError("La sesión de conexión expiró o ya fue utilizada")
    try:
        token = _exchange_code(code)
        account = _graph_request(f"/{messaging_account_id}", params={"fields": "id"}, bearer=token)
        if account.get("id") != messaging_account_id:
            raise EmbeddedSignupError("La cuenta devuelta por Meta no coincide")
        phone = _phone_belongs_to_account(token, messaging_account_id, phone_number_id)
        _graph_request(
            f"/{messaging_account_id}/subscribed_apps", method="POST", bearer=token, form={}
        )
        if not is_on_biz_app:
            _graph_request(
                f"/{phone_number_id}/register",
                method="POST",
                bearer=token,
                form={"messaging_product": "whatsapp", "pin": registration_pin or ""},
            )
        saved = save_business_whatsapp_account(
            business_id,
            waba_id=messaging_account_id,
            messaging_account_id=messaging_account_id,
            primary_waac_id=primary_waac_id,
            phone_number_id=phone_number_id,
            display_phone_number=phone.get("display_phone_number"),
            is_on_biz_app=is_on_biz_app,
            access_token=token,
        )
        return {"status": "connected", "account": saved}
    except EmbeddedSignupError:
        raise
    except Exception:
        # Avoid returning database, Graph, OAuth or credential details.
        raise EmbeddedSignupError("No se pudo guardar la conexión; podés reintentar") from None


def disconnect_meta_account(business_id: int) -> bool:
    """Unsubscribe remotely when possible, then always revoke the local token."""
    settings = get_business_whatsapp_settings(business_id)
    account = settings.get("account")
    token = get_business_whatsapp_access_token(business_id)
    unsubscribed = False
    if account and token:
        messaging_account_id = account.get("messaging_account_id") or account.get("waba_id")
        try:
            _graph_request(
                f"/{_validate_meta_id(messaging_account_id, 'messaging_account_id')}/subscribed_apps",
                method="DELETE",
                bearer=token,
            )
            unsubscribed = True
        except EmbeddedSignupError:
            # Local revocation must succeed even if Meta is temporarily unavailable.
            pass
    disconnect_business_whatsapp_account(business_id)
    return unsubscribed
