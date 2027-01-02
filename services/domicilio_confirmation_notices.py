"""Opt-in, transaction-bound reminders for prior visit confirmation."""

from __future__ import annotations

import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlsplit

from flask import current_app, has_app_context

from database.customer_identity import is_identity_enabled
from database.database import acquire_business_write_lock, get_connection
from services import domicilio
from services.domicilio_visits import CHANNELS, NOTICE_LIFETIME, _expires_at
from services.identity import config
from services.identity.business_customers import get_business_customer
from services.identity.channels import InvalidPhoneError, normalize_phone_e164
from services.whatsapp.crypto import decrypt_secret, encrypt_secret, is_configured


def preferences(conn, business_id):
    row = conn.execute(
        "SELECT * FROM domicilio_confirmation_settings WHERE business_id=?", (business_id,)
    ).fetchone()
    return (
        dict(row)
        if row
        else {"enabled": 0, "advance_minutes": 1440, "channel": "none", "revision": ""}
    )


def _enabled(conn, business_id):
    return (
        domicilio.feature_active(conn, business_id)
        and is_identity_enabled(conn, business_id)
        and config.load(conn)["enabled"]
    )


def configure(business_id, actor_id, enabled, advance_minutes, channel):
    if type(enabled) is not bool or channel not in CHANNELS:
        raise ValueError("Configuración inválida")
    if type(advance_minutes) is not int or not 15 <= advance_minutes <= 10080:
        raise ValueError("La anticipación debe estar entre 15 y 10080 minutos")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        if not _enabled(conn, business_id):
            raise ValueError("Se requiere Domicilio autorizado e identidad habilitada")
        if enabled and channel in {"email", "both"} and not is_configured():
            raise ValueError("El cifrado de la cola no está configurado")
        old = preferences(conn, business_id)
        if (bool(old["enabled"]), old["advance_minutes"], old["channel"]) != (
            enabled,
            advance_minutes,
            channel,
        ):
            conn.execute(
                "INSERT INTO domicilio_confirmation_settings(business_id,enabled,advance_minutes,channel,revision,updated_by) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(business_id) DO UPDATE SET enabled=excluded.enabled,"
                "advance_minutes=excluded.advance_minutes,channel=excluded.channel,revision=excluded.revision,"
                "updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP RETURNING business_id",
                (
                    business_id,
                    int(enabled),
                    advance_minutes,
                    channel,
                    secrets.token_hex(16),
                    actor_id,
                ),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _visit(conn, business_id, appointment_id):
    row = conn.execute(
        "SELECT a.* FROM appointments a JOIN domicilio_appointment_details d "
        "ON d.appointment_id=a.id AND d.business_id=a.business_id "
        "JOIN customers c ON c.id=a.customer_id "
        "WHERE a.id=? AND a.business_id=? AND a.modality='domicilio' "
        "AND a.status='confirmed' AND c.status='verified'",
        (appointment_id, business_id),
    ).fetchone()
    if row is None or not _enabled(conn, business_id):
        return None
    link = get_business_customer(conn, business_id, row["customer_id"])
    if link and link["link_status"] == "blocked":
        return None
    start = _expires_at(conn, business_id, row) - NOTICE_LIFETIME
    pref = preferences(conn, business_id)
    now = datetime.now(UTC)
    if not pref["enabled"] or not start - timedelta(minutes=pref["advance_minutes"]) <= now < start:
        return None
    return row


def generate_for_visit(business_id, appointment_id):
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        row = _visit(conn, business_id, appointment_id)
        if row is None:
            conn.rollback()
            return False
        day, hour = str(row["appointment_date"])[:10], str(row["appointment_time"])[:5]
        old = conn.execute(
            "SELECT * FROM domicilio_visit_confirmations WHERE appointment_id=? AND business_id=?",
            (appointment_id, business_id),
        ).fetchone()
        if old and (
            str(old["appointment_date"])[:10],
            str(old["appointment_time"])[:5],
            old["customer_id"],
        ) != (day, hour, row["customer_id"]):
            conn.execute(
                "DELETE FROM domicilio_visit_confirmations WHERE appointment_id=? AND business_id=?",
                (appointment_id, business_id),
            )
            old = None
        if old and old["status"] == "confirmed":
            conn.rollback()
            return False
        key = old["notice_key"] if old and old["notice_key"] else secrets.token_hex(16)
        conn.execute(
            "INSERT INTO domicilio_visit_confirmations(appointment_id,business_id,customer_id,appointment_date,appointment_time,notice_key) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(appointment_id) DO UPDATE SET notice_key=excluded.notice_key RETURNING appointment_id",
            (appointment_id, business_id, row["customer_id"], day, hour, key),
        )
        pref = preferences(conn, business_id)
        if pref["channel"] in {"email", "both"} and row["customer_email"] and is_configured():
            payload = encrypt_secret(
                json.dumps(
                    {"appointment_id": appointment_id, "key": key, "revision": pref["revision"]}
                )
            )
            now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                "INSERT INTO notification_queue(business_id,channel,notification_type,destination,payload_encrypted,idempotency_key,status,scheduled_at,created_at,updated_at) "
                "VALUES(?,'email','domicilio_confirmation',?,?,?,'queued',?,?,?) ON CONFLICT(business_id,idempotency_key) DO NOTHING",
                (
                    business_id,
                    row["customer_email"],
                    payload,
                    f"dom-confirm:{key}:{pref['revision']}",
                    now,
                    now,
                    now,
                ),
            )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def generate_due():
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT a.business_id,a.id FROM appointments a JOIN domicilio_confirmation_settings s "
            "ON s.business_id=a.business_id WHERE s.enabled=1 AND a.status='confirmed' "
            "AND a.modality='domicilio' AND a.customer_id IS NOT NULL"
        ).fetchall()
    finally:
        conn.close()
    for row in rows:
        generate_for_visit(row[0], row[1])


def validate_email_task(conn, task):
    try:
        data = json.loads(decrypt_secret(task["payload_encrypted"]))
        row = _visit(conn, task["business_id"], int(data["appointment_id"]))
        pref = preferences(conn, task["business_id"])
        if (
            row is None
            or task["channel"] != "email"
            or pref["channel"] not in {"email", "both"}
            or pref["revision"] != data["revision"]
        ):
            return None, "confirmation_notice_expired"
        confirmation = conn.execute(
            "SELECT * FROM domicilio_visit_confirmations WHERE appointment_id=? AND business_id=?",
            (row["id"], task["business_id"]),
        ).fetchone()
        if (
            not confirmation
            or confirmation["status"] != "pending"
            or confirmation["notice_key"] != data["key"]
            or confirmation["customer_id"] != row["customer_id"]
            or str(confirmation["appointment_date"])[:10] != str(row["appointment_date"])[:10]
            or str(confirmation["appointment_time"])[:5] != str(row["appointment_time"])[:5]
            or row["customer_email"] != task["destination"]
        ):
            return None, "confirmation_notice_obsolete"
        return row, None
    except (ValueError, TypeError, KeyError):
        return None, "confirmation_notice_invalid"


def account_url(conn, business_id):
    base = (
        current_app.config.get("PUBLIC_BASE_URL", "")
        if has_app_context()
        else os.getenv("PUBLIC_BASE_URL", "")
    )
    parsed = urlsplit(str(base))
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        return None
    row = conn.execute("SELECT slug FROM businesses WHERE id=?", (business_id,)).fetchone()
    return f"{str(base).rstrip('/')}/b/{quote(row['slug'], safe='')}/cliente" if row else None


def message(url=None, instructions=()):
    text = "Confirmá tu asistencia a la visita desde tu cuenta verificada de TurnoBot. Allí también podés reprogramar o cancelar. Si no respondés, tu reserva se conserva."
    clean = [" ".join(str(value).split())[:240] for value in instructions if str(value).strip()]
    if clean:
        text += "\nPreparación para la visita:\n" + "\n".join(f"• {value}" for value in clean)
    return text + ("\n" + url if url else "")


def preparation_instructions_for_appointment(conn, business_id, appointment):
    """Collect opted-in preparation items for every service in an appointment group."""
    from services.domicilio_preparation import included_in_notices

    service_names = [str(appointment["service"])]
    from services.domicilio_group_bookings import group_for_admin

    try:
        appointment_id = appointment["id"]
    except (KeyError, IndexError):
        appointment_id = None
    group = (
        group_for_admin(conn, business_id, int(appointment_id))
        if appointment_id is not None
        else None
    )
    if group:
        service_names = [str(item["service_name"]) for item in group["participants"]]
    result = []
    for service_name in service_names:
        for instruction in included_in_notices(conn, business_id, service_name):
            if instruction not in result:
                result.append(instruction)
    return result


def manual_whatsapp(conn, business_id, appointment_id):
    row = _visit(conn, business_id, appointment_id)
    if row is None or preferences(conn, business_id)["channel"] not in {"whatsapp_manual", "both"}:
        return None
    confirmation = conn.execute(
        "SELECT * FROM domicilio_visit_confirmations WHERE appointment_id=? AND business_id=?",
        (appointment_id, business_id),
    ).fetchone()
    if (
        not confirmation
        or confirmation["status"] != "pending"
        or confirmation["customer_id"] != row["customer_id"]
        or str(confirmation["appointment_date"])[:10] != str(row["appointment_date"])[:10]
        or str(confirmation["appointment_time"])[:5] != str(row["appointment_time"])[:5]
    ):
        return None
    try:
        phone = normalize_phone_e164(str(row["phone"]), "AR").lstrip("+")
    except InvalidPhoneError:
        return None
    instructions = preparation_instructions_for_appointment(conn, business_id, row)
    return (
        f"https://wa.me/{phone}?text={quote(message(account_url(conn, business_id), instructions))}"
    )
