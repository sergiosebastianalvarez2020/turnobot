"""Validated global limits; deployment never enables customer identity automatically."""

from __future__ import annotations

import json
import os
from typing import Any

from database.database import get_connection

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "absolute_days": 90,
    "idle_days": 30,
    "shared_hours": 12,
    "recent_minutes": 15,
    "rotate_hours": 24,
    "retention_days": 30,
}


def load(conn: Any = None) -> dict[str, Any]:
    owns = conn is None
    if owns:
        conn = get_connection()
    try:
        row = conn.execute("SELECT document FROM customer_identity_config WHERE id=1").fetchone()
        return validate(json.loads(row[0]) if row else {})
    finally:
        if owns:
            conn.close()


def validate(document: dict[str, Any]) -> dict[str, Any]:
    if set(document) - set(DEFAULTS):
        raise ValueError("Configuración desconocida")
    result = {**DEFAULTS, **document}
    if type(result["enabled"]) is not bool:
        raise ValueError("Estado inválido")
    for name, low, high in [
        ("absolute_days", 1, 90),
        ("idle_days", 1, 90),
        ("shared_hours", 1, 24),
        ("recent_minutes", 1, 60),
        ("rotate_hours", 1, 168),
        ("retention_days", 1, 365),
    ]:
        value = result[name]
        if type(value) is not int or not low <= value <= high:
            raise ValueError("Límite inválido: " + name)
    if result["idle_days"] > result["absolute_days"]:
        raise ValueError("La inactividad supera el plazo absoluto")
    return result


def save(document: dict[str, Any]) -> None:
    value = validate(document)
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO customer_identity_config(id,document) VALUES (1,?) ON CONFLICT(id) DO UPDATE SET document=excluded.document",
            (json.dumps(value),),
        )
        if not value["enabled"]:
            conn.execute(
                "UPDATE customer_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE revoked_at IS NULL"
            )
            conn.execute(
                "UPDATE trusted_devices SET revoked_at=CURRENT_TIMESTAMP WHERE revoked_at IS NULL"
            )
        conn.commit()
    finally:
        conn.close()


def lock(conn: Any) -> dict[str, Any]:
    """Serialize session issuance/rotation with global disable and revocation."""
    conn.execute(
        "INSERT INTO customer_identity_config(id,document) VALUES (1,?) ON CONFLICT(id) DO NOTHING",
        (json.dumps(DEFAULTS),),
    )
    conn.execute("UPDATE customer_identity_config SET document=document WHERE id=1")
    return load(conn)


def operational() -> dict[str, bool]:
    return {
        "otp_secret": bool(os.getenv("TURNOBOT_OTP_SECRET")),
        "email": bool(
            os.getenv("SMTP_HOST") and os.getenv("SMTP_USER") and os.getenv("SMTP_PASSWORD")
        ),
        "whatsapp_delivery": False,
    }
