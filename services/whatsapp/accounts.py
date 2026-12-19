"""Persistencia tenant-scoped para conexión y estado WhatsApp.

Este módulo no inicia OAuth, no llama a Meta y no habilita mensajería por sí
mismo. Nunca devuelve el token cifrado salvo mediante la función interna de
lectura destinada a futuros servicios de transporte.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from database.database import get_connection
from services.whatsapp.crypto import current_key_version, decrypt_secret, encrypt_secret


class WhatsAppConfigurationError(ValueError):
    """Configuración WhatsApp ausente, insegura o inválida."""


_INVALID_BUSINESS_ID = "business_id debe ser un entero positivo"


def _positive_business_id(value: int) -> int:
    if isinstance(value, bool):
        raise WhatsAppConfigurationError(_INVALID_BUSINESS_ID)
    try:
        business_id = int(value)
    except (TypeError, ValueError):
        raise WhatsAppConfigurationError(_INVALID_BUSINESS_ID) from None
    if business_id <= 0:
        raise WhatsAppConfigurationError(_INVALID_BUSINESS_ID)
    return business_id


def _required_text(value: str, field: str, max_length: int = 255) -> str:
    if not isinstance(value, str):
        raise WhatsAppConfigurationError(f"{field} debe ser texto")
    result = value.strip()
    if not result:
        raise WhatsAppConfigurationError(f"{field} no puede estar vacío")
    if len(result) > max_length:
        raise WhatsAppConfigurationError(f"{field} excede el largo permitido")
    return result


def _account_summary(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": row["id"],
        "business_id": row["business_id"],
        "waba_id": row["waba_id"],
        "messaging_account_id": row["messaging_account_id"] or row["waba_id"],
        "primary_waac_id": row["primary_waac_id"],
        "is_on_biz_app": bool(row["is_on_biz_app"]),
        "phone_number_id": row["phone_number_id"],
        "display_phone_number": row["display_phone_number"],
        "status": row["status"],
        "has_credentials": bool(row["access_token_encrypted"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_business_whatsapp_settings(business_id: int) -> dict[str, Any]:
    """Lee el estado opcional del tenant; si no existe, WhatsApp está apagado."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT s.business_id, s.enabled, s.created_at, s.updated_at,
                   a.id AS account_id, a.waba_id, a.messaging_account_id,
                   a.primary_waac_id, a.is_on_biz_app, a.phone_number_id,
                   a.display_phone_number, a.status AS account_status,
                   a.access_token_encrypted
            FROM business_whatsapp_settings s
            LEFT JOIN business_whatsapp_accounts a ON a.business_id = s.business_id
            WHERE s.business_id = ?
            """,
            (business_id,),
        ).fetchone()
        if row is None:
            account_row = connection.execute(
                """
                SELECT id, business_id, waba_id, messaging_account_id, primary_waac_id,
                       is_on_biz_app, phone_number_id, display_phone_number,
                       status, access_token_encrypted, created_at, updated_at
                FROM business_whatsapp_accounts WHERE business_id = ?
                """,
                (business_id,),
            ).fetchone()
            return {
                "business_id": business_id,
                "enabled": False,
                "account": _account_summary(account_row),
            }

        account = None
        if row["account_id"] is not None:
            account = {
                "id": row["account_id"],
                "business_id": business_id,
                "waba_id": row["waba_id"],
                "messaging_account_id": row["messaging_account_id"] or row["waba_id"],
                "primary_waac_id": row["primary_waac_id"],
                "is_on_biz_app": bool(row["is_on_biz_app"]),
                "phone_number_id": row["phone_number_id"],
                "display_phone_number": row["display_phone_number"],
                "status": row["account_status"],
                "has_credentials": bool(row["access_token_encrypted"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        return {
            "business_id": business_id,
            "enabled": bool(row["enabled"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "account": account,
        }
    finally:
        connection.close()


def save_business_whatsapp_account(
    business_id: int,
    *,
    waba_id: str,
    phone_number_id: str,
    access_token: str,
    display_phone_number: str | None = None,
    messaging_account_id: str | None = None,
    primary_waac_id: str | None = None,
    is_on_biz_app: bool = False,
) -> dict[str, Any]:
    """Guarda/actualiza una conexión sin activar el canal.

    La reserva única por negocio y el `UNIQUE(phone_number_id)` protegen el
    vínculo tenant/número. El token se cifra antes de entrar a la base.
    """
    business_id = _positive_business_id(business_id)
    waba_id = _required_text(waba_id, "waba_id")
    messaging_account_id = _required_text(messaging_account_id or waba_id, "messaging_account_id")
    if primary_waac_id is not None:
        primary_waac_id = _required_text(primary_waac_id, "primary_waac_id")
    if not isinstance(is_on_biz_app, bool):
        raise WhatsAppConfigurationError("is_on_biz_app debe ser booleano")
    phone_number_id = _required_text(phone_number_id, "phone_number_id")
    access_token = _required_text(access_token, "access_token", max_length=8192)
    if display_phone_number is not None:
        display_phone_number = _required_text(
            display_phone_number, "display_phone_number", max_length=64
        )
    token_encrypted = encrypt_secret(
        access_token, associated_data=f"whatsapp:business:{business_id}:access-token".encode()
    )
    connection = get_connection()
    try:
        connection.execute(
            """
            INSERT INTO business_whatsapp_accounts
                (business_id, waba_id, messaging_account_id, primary_waac_id,
                 is_on_biz_app, phone_number_id, display_phone_number,
                 status, access_token_encrypted, credential_key_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'connected', ?, ?)
            ON CONFLICT (business_id) DO UPDATE SET
                waba_id = excluded.waba_id,
                messaging_account_id = excluded.messaging_account_id,
                primary_waac_id = excluded.primary_waac_id,
                is_on_biz_app = excluded.is_on_biz_app,
                phone_number_id = excluded.phone_number_id,
                display_phone_number = excluded.display_phone_number,
                status = 'connected',
                access_token_encrypted = excluded.access_token_encrypted,
                credential_key_version = excluded.credential_key_version,
                disconnected_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                business_id,
                waba_id,
                messaging_account_id,
                primary_waac_id,
                is_on_biz_app,
                phone_number_id,
                display_phone_number,
                token_encrypted,
                current_key_version(),
            ),
        )
        connection.commit()
    except sqlite3.IntegrityError as exc:
        connection.rollback()
        # Do not include SQL parameters or credentials in the raised message.
        raise WhatsAppConfigurationError(
            "El negocio, WABA o número de WhatsApp ya está asociado a otra conexión"
        ) from exc
    finally:
        connection.close()

    result = get_business_whatsapp_settings(business_id)
    account = result["account"]
    if account is None:  # defensive: successful upsert must be observable
        raise WhatsAppConfigurationError("No se pudo leer la conexión guardada")
    return account


def get_business_whatsapp_access_token(business_id: int) -> str | None:
    """Descifra el token de una conexión activa para uso interno del servidor."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT access_token_encrypted, credential_key_version
            FROM business_whatsapp_accounts
            WHERE business_id = ? AND status = 'connected'
            """,
            (business_id,),
        ).fetchone()
        if row is None or not row["access_token_encrypted"]:
            return None
        return decrypt_secret(
            row["access_token_encrypted"],
            associated_data=f"whatsapp:business:{business_id}:access-token".encode(),
            expected_key_version=row["credential_key_version"],
        )
    finally:
        connection.close()


def set_business_whatsapp_enabled(business_id: int, enabled: bool) -> bool:
    """Actualiza la preferencia tenant; el estado inicial es siempre desactivado."""
    business_id = _positive_business_id(business_id)
    if not isinstance(enabled, bool):
        raise WhatsAppConfigurationError("enabled debe ser booleano")
    connection = get_connection()
    try:
        if enabled:
            account = connection.execute(
                """
                SELECT id FROM business_whatsapp_accounts
                WHERE business_id = ? AND status = 'connected'
                  AND access_token_encrypted IS NOT NULL
                """,
                (business_id,),
            ).fetchone()
            if account is None:
                raise WhatsAppConfigurationError(
                    "Conectá una cuenta WhatsApp antes de activar el canal"
                )
        connection.execute(
            """
            INSERT INTO business_whatsapp_settings (business_id, enabled)
            VALUES (?, ?)
            ON CONFLICT (business_id) DO UPDATE SET
                enabled = excluded.enabled,
                updated_at = CURRENT_TIMESTAMP
            """,
            (business_id, enabled),
        )
        connection.commit()
        return True
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def disconnect_business_whatsapp_account(business_id: int) -> bool:
    """Revoca localmente el acceso y desactiva el canal sin borrar historial."""
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        connection.execute(
            """
            UPDATE business_whatsapp_accounts
            SET status = 'disconnected', access_token_encrypted = NULL,
                disconnected_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE business_id = ?
            """,
            (business_id,),
        )
        connection.execute(
            """
            INSERT INTO business_whatsapp_settings (business_id, enabled)
            VALUES (?, FALSE)
            ON CONFLICT (business_id) DO UPDATE SET
                enabled = FALSE,
                updated_at = CURRENT_TIMESTAMP
            """,
            (business_id,),
        )
        connection.commit()
        return True
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()
