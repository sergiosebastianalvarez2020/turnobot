"""Transiciones operativas y avisos de visitas domiciliarias."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database.database import acquire_business_write_lock, get_connection
from services.domicilio import globally_enabled
from services.identity.channels import InvalidPhoneError, normalize_phone_e164
from services.whatsapp.crypto import decrypt_secret, encrypt_secret

CHANNELS = {"none", "whatsapp_manual", "email", "both"}
NOTICE_LIFETIME = timedelta(hours=2)


def _expires_at(conn, business_id, appointment):
    setting = conn.execute(
        "SELECT timezone FROM business_settings WHERE business_id=?", (business_id,)
    ).fetchone()
    try:
        timezone = ZoneInfo(str(setting["timezone"] or "America/Argentina/Buenos_Aires"))
    except (TypeError, KeyError, ZoneInfoNotFoundError):
        timezone = ZoneInfo("America/Argentina/Buenos_Aires")
    day = str(appointment["appointment_date"])[:10]
    hour = str(appointment["appointment_time"])[:5]
    return (
        datetime.fromisoformat(f"{day}T{hour}").replace(tzinfo=timezone) + NOTICE_LIFETIME
    ).astimezone(UTC)


def visit_expired(conn, business_id, appointment) -> bool:
    return datetime.now(UTC) > _expires_at(conn, business_id, appointment)


def get_preferences(conn, business_id):
    row = conn.execute(
        "SELECT en_route_channel,arrived_channel FROM domicilio_visit_settings WHERE business_id=?",
        (business_id,),
    ).fetchone()
    return dict(row) if row else {"en_route_channel": "none", "arrived_channel": "none"}


def configure(business_id: int, actor_id: int, en_route: str, arrived: str) -> None:
    if en_route not in CHANNELS or arrived not in CHANNELS:
        raise ValueError("Preferencia de aviso inválida")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        enabled = conn.execute(
            "SELECT authorized,module_active FROM domicilio_settings WHERE business_id=?",
            (business_id,),
        ).fetchone()
        if (
            not globally_enabled()
            or not enabled
            or not enabled["authorized"]
            or not enabled["module_active"]
        ):
            raise ValueError("Domicilio no está habilitado")
        conn.execute(
            "INSERT INTO domicilio_visit_settings(business_id,en_route_channel,arrived_channel,updated_by) "
            "VALUES(?,?,?,?) ON CONFLICT(business_id) DO UPDATE SET "
            "en_route_channel=excluded.en_route_channel,arrived_channel=excluded.arrived_channel,"
            "updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP RETURNING business_id",
            (business_id, en_route, arrived, actor_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def transition(business_id: int, appointment_id: int, actor_id: int, target: str) -> dict:
    if target not in {"en_route", "arrived"}:
        raise ValueError("Transición inválida")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, appointment_id)
        appt = conn.execute(
            "SELECT a.* FROM appointments a JOIN domicilio_appointment_details d "
            "ON d.appointment_id=a.id AND d.business_id=a.business_id "
            "JOIN domicilio_settings s ON s.business_id=a.business_id "
            "WHERE a.id=? AND a.business_id=? AND a.status='confirmed' "
            "AND a.modality='domicilio' AND s.authorized=1 AND s.module_active=1",
            (appointment_id, business_id),
        ).fetchone()
        if not globally_enabled() or not appt:
            raise ValueError("Visita inexistente o incompatible")
        if visit_expired(conn, business_id, appt):
            raise ValueError("La visita caducó")
        old = conn.execute(
            "SELECT visit_version,state,appointment_date,appointment_time FROM domicilio_visit_state "
            "WHERE appointment_id=? AND business_id=?",
            (appointment_id, business_id),
        ).fetchone()
        same_booking = bool(
            old
            and str(old["appointment_date"])[:10] == str(appt["appointment_date"])[:10]
            and str(old["appointment_time"])[:5] == str(appt["appointment_time"])[:5]
        )
        if same_booking and old["state"] == target:
            conn.commit()
            return {"changed": False, "state": old["state"]}
        if same_booking and (old["state"] != "en_route" or target != "arrived"):
            raise ValueError("Transición de visita inválida")
        version = int(old["visit_version"]) + (0 if same_booking else 1) if old else 1
        now = datetime.now(UTC).replace(microsecond=0)
        if old:
            conn.execute(
                "UPDATE domicilio_visit_state SET visit_version=?,appointment_date=?,appointment_time=?,"
                "state=?,changed_by=?,changed_at=? WHERE appointment_id=? AND business_id=?",
                (
                    version,
                    str(appt["appointment_date"])[:10],
                    str(appt["appointment_time"])[:5],
                    target,
                    actor_id,
                    now.isoformat(),
                    appointment_id,
                    business_id,
                ),
            )
        else:
            conn.execute(
                "INSERT INTO domicilio_visit_state(appointment_id,business_id,visit_version,"
                "appointment_date,appointment_time,state,changed_by,changed_at) "
                "VALUES(?,?,?,?,?,?,?,?) RETURNING appointment_id",
                (
                    appointment_id,
                    business_id,
                    version,
                    str(appt["appointment_date"])[:10],
                    str(appt["appointment_time"])[:5],
                    target,
                    actor_id,
                    now.isoformat(),
                ),
            )
        conn.execute(
            "INSERT INTO domicilio_visit_history(appointment_id,business_id,visit_version,state,changed_by,changed_at) VALUES(?,?,?,?,?,?)",
            (appointment_id, business_id, version, target, actor_id, now.isoformat()),
        )
        mode = get_preferences(conn, business_id)[f"{target}_channel"]
        if mode in {"email", "both"} and appt["customer_email"]:
            payload = encrypt_secret(
                json.dumps(
                    {
                        "appointment_id": appointment_id,
                        "visit_version": version,
                        "event": target,
                        "appointment_date": str(appt["appointment_date"])[:10],
                        "appointment_time": str(appt["appointment_time"])[:5],
                    },
                    separators=(",", ":"),
                )
            )
            conn.execute(
                "INSERT INTO notification_queue(business_id,channel,notification_type,destination,subject,payload_encrypted,idempotency_key,status,scheduled_at,created_at,updated_at) VALUES(?,'email',?,?,?, ?,?,'queued',?,?,?) ON CONFLICT(business_id,idempotency_key) DO NOTHING",
                (
                    business_id,
                    "domicilio_" + target,
                    appt["customer_email"],
                    "Aviso de tu visita",
                    payload,
                    f"domicilio:{appointment_id}:{version}:{target}",
                    now.isoformat(),
                    now.isoformat(),
                    now.isoformat(),
                ),
            )
        conn.commit()
        return {"changed": True, "state": target, "channel": mode}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def validate_email_task(conn, task: dict) -> tuple[dict | None, str | None]:
    """Revalida estado, preferencia, destinatario y vencimiento antes de entregar."""
    event = task["notification_type"].removeprefix("domicilio_")
    if not globally_enabled():
        return None, "visit_disabled"
    if event not in {"en_route", "arrived"} or task["channel"] != "email":
        return None, "invalid_visit_event"
    try:
        payload = json.loads(decrypt_secret(task["payload_encrypted"]))
        appointment_id = int(payload["appointment_id"])
        version = int(payload["visit_version"])
    except Exception:
        return None, "invalid_visit_payload"
    if not isinstance(payload, dict) or payload.get("event") != event:
        return None, "invalid_visit_payload"
    row = conn.execute(
        "SELECT a.*,v.state,v.visit_version,v.appointment_date AS visit_date,"
        "v.appointment_time AS visit_time,s.authorized,s.module_active "
        "FROM appointments a JOIN domicilio_appointment_details d "
        "ON d.appointment_id=a.id AND d.business_id=a.business_id "
        "JOIN domicilio_visit_state v ON v.appointment_id=a.id AND v.business_id=a.business_id "
        "JOIN domicilio_settings s ON s.business_id=a.business_id "
        "WHERE a.id=? AND a.business_id=?",
        (appointment_id, task["business_id"]),
    ).fetchone()
    if not row or row["status"] != "confirmed" or row["modality"] != "domicilio":
        return None, "visit_not_active"
    if not row["authorized"] or not row["module_active"]:
        return None, "visit_disabled"
    if row["state"] != event or row["visit_version"] != version:
        return None, "visit_state_changed"
    if (
        str(row["visit_date"])[:10] != str(row["appointment_date"])[:10]
        or str(row["visit_time"])[:5] != str(row["appointment_time"])[:5]
    ):
        return None, "visit_rescheduled"
    if str(row["appointment_date"])[:10] != payload.get("appointment_date") or str(
        row["appointment_time"]
    )[:5] != payload.get("appointment_time"):
        return None, "visit_rescheduled"
    if not row["customer_email"] or row["customer_email"] != task["destination"]:
        return None, "visit_recipient_changed"
    if get_preferences(conn, task["business_id"])[f"{event}_channel"] not in {"email", "both"}:
        return None, "visit_notice_disabled"
    if visit_expired(conn, task["business_id"], row):
        return None, "visit_notice_expired"
    return dict(row), None


def manual_whatsapp(conn, business_id: int, appointment_id: int) -> str | None:
    if not globally_enabled():
        return None
    row = conn.execute(
        "SELECT a.*,v.state,v.appointment_date AS visit_date,"
        "v.appointment_time AS visit_time FROM appointments a JOIN domicilio_visit_state v "
        "ON v.appointment_id=a.id AND v.business_id=a.business_id "
        "JOIN domicilio_settings s ON s.business_id=a.business_id "
        "WHERE a.id=? AND a.business_id=? AND a.status='confirmed' AND a.modality='domicilio' "
        "AND s.authorized=1 AND s.module_active=1",
        (appointment_id, business_id),
    ).fetchone()
    if not row or visit_expired(conn, business_id, row):
        return None
    if (
        str(row["visit_date"])[:10] != str(row["appointment_date"])[:10]
        or str(row["visit_time"])[:5] != str(row["appointment_time"])[:5]
    ):
        return None
    if get_preferences(conn, business_id)[f"{row['state']}_channel"] not in {
        "whatsapp_manual",
        "both",
    }:
        return None
    business = conn.execute("SELECT name FROM businesses WHERE id=?", (business_id,)).fetchone()
    try:
        from services.domicilio_preparation import included_in_notices

        preparation = included_in_notices(conn, business_id, row["service"])
        return whatsapp_link(
            {
                "phone": row["phone"],
                "state": row["state"],
                "customer_name": row["customer_name"],
                "business_name": business["name"],
                "time": row["appointment_time"],
                "preparation_instructions": preparation,
            }
        )[0]
    except ValueError:
        return None


def whatsapp_link(result: dict) -> tuple[str, str]:
    try:
        digits = normalize_phone_e164(str(result.get("phone") or ""), "AR").lstrip("+")
    except InvalidPhoneError:
        raise ValueError("El cliente no tiene un teléfono válido") from None
    text = (
        f"Hola, {result['customer_name']}. Somos {result['business_name']}. Tu profesional está en camino para el turno de las {result['time']}. ¡Nos vemos pronto!"
        if result["state"] == "en_route"
        else f"Hola, {result['customer_name']}. Tu profesional de {result['business_name']} ya llegó al domicilio del turno."
    )
    instructions = result.get("preparation_instructions") or []
    if instructions:
        text += "\nPreparación para la visita:\n" + "\n".join(
            f"• {value}" for value in instructions
        )
    return f"https://wa.me/{digits}?text={quote(text)}", text


def maps_link(location: dict) -> str:
    latitude, longitude = location.get("latitude"), location.get("longitude")
    if latitude not in (None, "") and longitude not in (None, ""):
        try:
            lat, lon = float(latitude), float(longitude)
        except (TypeError, ValueError):
            raise ValueError("Coordenadas inválidas") from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Coordenadas inválidas")
        destination = f"{lat},{lon}"
    else:
        destination = ", ".join(
            str(location.get(key) or "").strip()
            for key in ("street", "locality")
            if location.get(key)
        )
        if not destination:
            raise ValueError("Dirección incompleta")
    return "https://www.google.com/maps/dir/?" + urlencode({"api": "1", "destination": destination})
