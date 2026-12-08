"""Cifrado autenticado para secretos asociados a WhatsApp.

Usa llaves dedicadas y un dominio HKDF separado de las credenciales de IA. La
llave anterior solo se acepta para descifrar durante una rotación controlada.
"""

from __future__ import annotations

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_CURRENT_KEY_VERSION = 1
_PREVIOUS_KEY_VERSION = 0
_CURRENT_ENV = "WHATSAPP_ENCRYPTION_KEY"
_PREVIOUS_ENV = "WHATSAPP_ENCRYPTION_KEY_PREVIOUS"
_MIN_KEY_LENGTH = 32
_NONCE_LENGTH = 12
_HKDF_INFO = b"turnobot-whatsapp-encryption-v1"


class WhatsAppEncryptionError(Exception):
    """Error controlado al cifrar o descifrar un secreto WhatsApp."""


def current_key_version() -> int:
    """Versión usada para las nuevas credenciales."""
    return _CURRENT_KEY_VERSION


def is_configured() -> bool:
    """Indica si existe una llave vigente con longitud suficiente."""
    key = os.getenv(_CURRENT_ENV)
    return bool(key and len(key) >= _MIN_KEY_LENGTH)


def _cipher_for_version(version: int) -> AESGCM:
    if version == _CURRENT_KEY_VERSION:
        env_name = _CURRENT_ENV
    elif version == _PREVIOUS_KEY_VERSION:
        env_name = _PREVIOUS_ENV
    else:
        raise WhatsAppEncryptionError("Versión de llave WhatsApp desconocida")

    raw_key = os.getenv(env_name)
    if not raw_key or len(raw_key) < _MIN_KEY_LENGTH:
        raise WhatsAppEncryptionError(f"{env_name} no está configurada correctamente")
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_HKDF_INFO).derive(
        raw_key.encode("utf-8")
    )
    return AESGCM(derived)


def encrypt_secret(secret: str, *, associated_data: bytes = b"") -> str:
    """Cifra un secreto como base64 versionado con AES-256-GCM."""
    return _encrypt_for_version(secret, _CURRENT_KEY_VERSION, associated_data)


def _encrypt_for_version(secret: str, version: int, associated_data: bytes = b"") -> str:
    """Cifrado interno versionado; la API pública siempre usa la llave vigente."""
    if not isinstance(secret, str) or not secret:
        raise WhatsAppEncryptionError("El secreto WhatsApp no puede estar vacío")
    cipher = _cipher_for_version(version)
    nonce = os.urandom(_NONCE_LENGTH)
    encrypted = cipher.encrypt(nonce, secret.encode("utf-8"), associated_data or None)
    return base64.b64encode(bytes([version]) + nonce + encrypted).decode("ascii")


def decrypt_secret(
    token: str, *, associated_data: bytes = b"", expected_key_version: int | None = None
) -> str:
    """Descifra un secreto versionado y autentica sus datos asociados."""
    try:
        data = base64.b64decode(token, validate=True)
    except (ValueError, TypeError):
        raise WhatsAppEncryptionError("Secreto WhatsApp corrupto o inválido") from None

    minimum_length = 1 + _NONCE_LENGTH + 16
    if len(data) < minimum_length:
        raise WhatsAppEncryptionError("Secreto WhatsApp corrupto o inválido")

    version = data[0]
    if expected_key_version is not None and version != expected_key_version:
        raise WhatsAppEncryptionError("La versión de llave no coincide con el registro")
    try:
        cipher = _cipher_for_version(version)
        plaintext = cipher.decrypt(
            data[1 : 1 + _NONCE_LENGTH], data[1 + _NONCE_LENGTH :], associated_data or None
        )
        return plaintext.decode("utf-8")
    except (InvalidTag, UnicodeDecodeError):
        raise WhatsAppEncryptionError("No se pudo autenticar el secreto WhatsApp") from None
