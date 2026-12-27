"""WhatsApp Flow Endpoint: cifrado RSA-OAEP/AES-GCM, sesiones y motor de reservas."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from database.database import get_connection
from services.appointments import (
    create_appointment,
    get_active_services_scoped,
    get_available_times,
    validate_appointment_date,
    validate_appointment_time,
)
from services.whatsapp.crypto import encrypt_secret


class FlowDecryptionError(Exception):
    """Error al descifrar la solicitud del Flow Endpoint (HTTP 421)."""


class FlowTokenError(Exception):
    """Flow token inválido, vencido o ya utilizado."""


def ensure_flow_keypair(
    business_id: int, account_id: int, messaging_account_id: str
) -> dict[str, Any]:
    """Obtiene o genera el par RSA-2048 dedicado para una Messaging Account."""
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, business_id, account_id, messaging_account_id, endpoint_token,
                   public_key_pem, key_version
            FROM whatsapp_flow_keys
            WHERE messaging_account_id = ?
            """,
            (messaging_account_id,),
        ).fetchone()
        if row is not None:
            return dict(row)

        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")
        public_pem = (
            private_key.public_key()
            .public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode("utf-8")
        )
        endpoint_token = secrets.token_urlsafe(24)
        private_enc = encrypt_secret(private_pem)
        connection.execute(
            """
            INSERT INTO whatsapp_flow_keys
                (business_id, account_id, messaging_account_id, endpoint_token,
                 public_key_pem, private_key_encrypted)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                business_id,
                account_id,
                messaging_account_id,
                endpoint_token,
                public_pem,
                private_enc,
            ),
        )
        connection.commit()
        created = connection.execute(
            """
            SELECT id, business_id, account_id, messaging_account_id, endpoint_token,
                   public_key_pem, key_version
            FROM whatsapp_flow_keys
            WHERE messaging_account_id = ?
            """,
            (messaging_account_id,),
        ).fetchone()
        return dict(created)
    finally:
        connection.close()


def get_flow_key_by_endpoint_token(endpoint_token: str) -> dict[str, Any] | None:
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, business_id, account_id, messaging_account_id, endpoint_token,
                   public_key_pem, private_key_encrypted, key_version
            FROM whatsapp_flow_keys
            WHERE endpoint_token = ?
            """,
            (endpoint_token,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def decrypt_flow_request(
    private_key_pem: str, body: dict[str, Any]
) -> tuple[bytes, bytes, dict[str, Any]]:
    """Descifra encrypted_aes_key (RSA-OAEP SHA-256) y encrypted_flow_data (AES-GCM)."""
    try:
        enc_aes_b64 = body["encrypted_aes_key"]
        enc_data_b64 = body["encrypted_flow_data"]
        iv_b64 = body["initial_vector"]
        enc_aes_key = base64.b64decode(enc_aes_b64)
        enc_data = base64.b64decode(enc_data_b64)
        iv = base64.b64decode(iv_b64)

        private_key = serialization.load_pem_private_key(
            private_key_pem.encode("utf-8"), password=None
        )
        if not isinstance(private_key, rsa.RSAPrivateKey):
            raise FlowDecryptionError("Clave privada inválida")
        aes_key = private_key.decrypt(
            enc_aes_key,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None
            ),
        )
        plaintext = AESGCM(aes_key).decrypt(iv, enc_data, None)
        payload = json.loads(plaintext.decode("utf-8"))
        if not isinstance(payload, dict):
            raise FlowDecryptionError("Payload descifrado inválido")
        return aes_key, iv, payload
    except FlowDecryptionError:
        raise
    except Exception as exc:
        raise FlowDecryptionError("No se pudo descifrar la solicitud del Flow") from exc


def encrypt_flow_response(aes_key: bytes, iv: bytes, response_obj: dict[str, Any]) -> str:
    """Cifra la respuesta con la misma clave AES y el IV invertido bit a bit."""
    flipped_iv = bytes(b ^ 0xFF for b in iv)
    plaintext = json.dumps(response_obj, separators=(",", ":")).encode("utf-8")
    encrypted = AESGCM(aes_key).encrypt(flipped_iv, plaintext, None)
    return base64.b64encode(encrypted).decode("ascii")


def create_flow_session(
    *,
    business_id: int,
    account_id: int,
    sender_bsuid: str | None,
    sender_phone: str | None,
    flow_id: str | None = None,
    ttl_minutes: int = 30,
) -> tuple[str, str]:
    """Crea una sesión de Flow y devuelve (flow_token, idempotency_key)."""
    flow_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(flow_token.encode("utf-8")).hexdigest()
    idempotency_key = f"wa-flow-{secrets.token_hex(16)}"
    expires_at = (datetime.now(UTC) + timedelta(minutes=ttl_minutes)).strftime("%Y-%m-%d %H:%M:%S")
    connection = get_connection()
    try:
        connection.execute(
            """
            INSERT INTO whatsapp_flow_sessions
                (business_id, account_id, flow_token_hash, flow_id, sender_bsuid,
                 sender_phone, status, idempotency_key, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (
                business_id,
                account_id,
                token_hash,
                flow_id,
                sender_bsuid,
                sender_phone,
                idempotency_key,
                expires_at,
            ),
        )
        connection.commit()
        return flow_token, idempotency_key
    finally:
        connection.close()


def validate_flow_token(
    flow_token: str, *, business_id: int, allow_completed: bool = False
) -> dict[str, Any]:
    if not isinstance(flow_token, str) or not flow_token.strip():
        raise FlowTokenError("flow_token faltante")
    token_hash = hashlib.sha256(flow_token.encode("utf-8")).hexdigest()
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, business_id, account_id, flow_id, sender_bsuid, sender_phone,
                   status, appointment_id, idempotency_key, expires_at
            FROM whatsapp_flow_sessions
            WHERE flow_token_hash = ? AND business_id = ?
            """,
            (token_hash, business_id),
        ).fetchone()
        if row is None:
            raise FlowTokenError("flow_token desconocido")
        if row["status"] == "completed" and not allow_completed:
            raise FlowTokenError("flow_token ya utilizado")
        if row["status"] not in ("active", "completed"):
            raise FlowTokenError("flow_token inactivo")
        now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        exp = row["expires_at"]
        exp_str = exp.strftime("%Y-%m-%d %H:%M:%S") if hasattr(exp, "strftime") else str(exp)
        if exp_str <= now_str and row["status"] == "active":
            raise FlowTokenError("flow_token vencido")
        return dict(row)
    finally:
        connection.close()


def mark_flow_session_completed(session_id: int, appointment_id: int) -> None:
    connection = get_connection()
    try:
        connection.execute(
            """
            UPDATE whatsapp_flow_sessions
            SET status = 'completed', appointment_id = ?, completed_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (appointment_id, session_id),
        )
        connection.commit()
    finally:
        connection.close()


def _datetime_error_response(
    business_id: int, date_str: str, service_name: str, message: str
) -> dict[str, Any]:
    alternatives = get_available_times(
        date_str, business_id=business_id, service=service_name or None
    )
    return {
        "screen": "SELECT_DATETIME",
        "data": {"error_message": message, "times": [{"id": t, "title": t} for t in alternatives]},
    }


def _times_step(business_id: int, data: dict[str, Any]) -> dict[str, Any]:
    date_str = str(data.get("date", ""))
    service_name = str(data.get("service", ""))
    resource_id = data.get("resource_id")
    if not validate_appointment_date(date_str, business_id):
        return {
            "screen": "SELECT_DATETIME",
            "data": {"error_message": "Fecha no disponible", "times": []},
        }
    times = get_available_times(
        date_str, business_id=business_id, service=service_name or None, resource_id=resource_id
    )
    return {"screen": "SELECT_DATETIME", "data": {"times": [{"id": t, "title": t} for t in times]}}


def _confirm_step(
    business_id: int, session: dict[str, Any], data: dict[str, Any]
) -> dict[str, Any]:
    date_str = str(data.get("date", ""))
    time_str = str(data.get("time", ""))
    service_name = str(data.get("service", ""))
    customer_name = str(data.get("customer_name", "")).strip()
    email = data.get("email")
    resource_id = data.get("resource_id")

    if not validate_appointment_date(date_str, business_id) or not validate_appointment_time(
        date_str, time_str, business_id=business_id
    ):
        return _datetime_error_response(
            business_id, date_str, service_name, "El horario seleccionado no es válido."
        )

    from services.legal_acceptance import optional_terms_acceptance

    terms_acceptance, terms_error = optional_terms_acceptance(
        data,
        subject_type="customer",
        subject_id=str(session.get("sender_phone") or session.get("sender_bsuid") or "unknown"),
        channel="whatsapp_flow",
    )
    if terms_error is not None:
        return _datetime_error_response(
            business_id,
            date_str,
            service_name,
            "Debés aceptar los Términos y Condiciones vigentes para continuar.",
        )

    from services.identity.whatsapp import authenticated_flow_sender

    with authenticated_flow_sender(
        business_id, session.get("sender_phone"), session.get("sender_bsuid")
    ):
        result = create_appointment(
            customer_name=customer_name,
            phone=session.get("sender_phone"),
            service=service_name,
            appointment_date=date_str,
            appointment_time=time_str,
            business_id=business_id,
            email=email,
            resource_id=resource_id,
            idempotency_key=session["idempotency_key"],
            external_customer_id=session.get("sender_bsuid"),
            authenticated_customer_id=session.get("authenticated_customer_id"),
            terms_acceptance=terms_acceptance,
        )

    if not result.get("success"):
        return _datetime_error_response(
            business_id, date_str, service_name, "El horario dejó de estar disponible. Elegí otro."
        )
    mark_flow_session_completed(session["id"], int(result["appointment_id"]))
    return {
        "screen": "SUCCESS",
        "data": {
            "appointment_id": result["appointment_id"],
            "service": service_name,
            "date": date_str,
            "time": time_str,
        },
    }


def _data_exchange_step(
    business_id: int, session: dict[str, Any], data: dict[str, Any]
) -> dict[str, Any] | None:
    step = data.get("step", "")
    if step == "times":
        return _times_step(business_id, data)
    if step == "confirm":
        return _confirm_step(business_id, session, data)
    return None


def handle_flow_action(business_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Procesa acciones INIT, data_exchange, BACK, ping y error_notification."""
    action = payload.get("action")
    if action == "ping":
        return {"data": {"status": "active"}}
    if action == "error_notification" or payload.get("data", {}).get("error"):
        return {"data": {"acknowledged": True}}

    flow_token = payload.get("flow_token", "")
    session = validate_flow_token(flow_token, business_id=business_id)
    data = payload.get("data") or {}
    if not isinstance(data, dict):
        data = {}

    if action == "INIT":
        services = get_active_services_scoped(business_id)
        return {
            "screen": "SELECT_SERVICE",
            "data": {"services": [{"id": s["name"], "title": s["name"]} for s in services]},
        }

    if action == "BACK":
        return {"screen": data.get("previous_screen", "SELECT_SERVICE"), "data": {}}

    if action == "data_exchange":
        result = _data_exchange_step(business_id, session, data)
        if result is not None:
            return result

    return {"screen": "SELECT_SERVICE", "data": {}}
