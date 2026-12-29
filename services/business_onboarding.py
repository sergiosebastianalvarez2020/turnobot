"""Assisted business setup with platform-only, tenant-scoped writes."""

from __future__ import annotations

import re
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import closing
from typing import Any

from werkzeug.security import generate_password_hash

from database import database as db
from email_validation import is_valid_email
from services import platform

SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
FIND_DRAFT_BY_KEY_SQL = "SELECT business_id FROM business_onboarding WHERE creation_key=?"
MAX_STEP = 7


class OnboardingError(ValueError):
    """A safe, user-displayable rejection of onboarding input."""


def _unique_violation(error: sqlite3.IntegrityError) -> bool:
    return getattr(error.__cause__, "sqlstate", None) == "23505" or "unique" in str(error).lower()


def _text(value: Any, limit: int, label: str, *, required: bool = False) -> str:
    result = str(value or "").strip()
    if len(result) > limit or (required and not result):
        raise OnboardingError(f"{label}: ingresá hasta {limit} caracteres.")
    return result


def validate_commercial(data: dict[str, Any]) -> dict[str, str]:
    name = _text(data.get("name"), 120, "Nombre", required=True)
    if len(name) < 2:
        raise OnboardingError("Ingresá un nombre de comercio válido.")
    slug = _text(data.get("slug"), 120, "Enlace", required=True).lower()
    if not SLUG_RE.fullmatch(slug):
        raise OnboardingError("El enlace solo admite letras minúsculas, números y guiones.")
    owner_email = _text(data.get("owner_email"), 254, "Email del responsable", required=True)
    owner_email = owner_email.lower()
    if not is_valid_email(owner_email):
        raise OnboardingError("Ingresá un email válido para el responsable.")
    contact_email = _text(data.get("contact_email"), 254, "Email de contacto").lower()
    if contact_email and not is_valid_email(contact_email):
        raise OnboardingError("Ingresá un email de contacto válido.")
    return {
        "name": name,
        "slug": slug,
        "owner_email": owner_email,
        "business_type": _text(data.get("business_type"), 80, "Rubro", required=True),
        "description": _text(data.get("description"), 1000, "Descripción"),
        "responsible_name": _text(data.get("responsible_name"), 120, "Responsable", required=True),
        "locality": _text(data.get("locality"), 120, "Localidad"),
        "address": _text(data.get("address"), 240, "Dirección"),
        "contact_email": contact_email,
        "contact_phone": _text(data.get("contact_phone"), 40, "Teléfono de contacto"),
    }


def create_draft(data: dict[str, Any], creation_key: str, actor: dict[str, Any]) -> dict[str, Any]:
    """Provision and persist the first step in one transaction.

    A repeated POST with the same server-issued key returns the same draft.
    The database's unique slug and owner email constraints serialize other
    concurrent attempts. No public endpoint is enabled by this operation.
    """
    if not re.fullmatch(r"[a-f0-9]{32}", creation_key):
        raise OnboardingError("La solicitud venció. Volvé a abrir el asistente.")
    with closing(db.get_connection()) as conn:
        existing = conn.execute(FIND_DRAFT_BY_KEY_SQL, (creation_key,)).fetchone()
    if existing:
        return {"success": True, "business_id": existing["business_id"], "reused": True}
    fields = validate_commercial(data)
    onboarding = {**fields, "creation_key": creation_key, "mode": "assisted"}
    try:
        result = platform.provision_business(
            fields["name"],
            fields["slug"],
            fields["owner_email"],
            onboarding=onboarding,
            actor=actor,
        )
    except sqlite3.IntegrityError as exc:
        # The PostgreSQL adapter translates unique violations to sqlite3.
        # Only known uniqueness races are expected input errors.
        if not _unique_violation(exc):
            raise
        with closing(db.get_connection()) as conn:
            existing = conn.execute(FIND_DRAFT_BY_KEY_SQL, (creation_key,)).fetchone()
        if existing:
            return {"success": True, "business_id": existing["business_id"], "reused": True}
        raise OnboardingError("Ya existe un comercio con ese enlace o email.") from None
    if not result["success"]:
        # A concurrent retry can commit after the initial key lookup.
        with closing(db.get_connection()) as conn:
            existing = conn.execute(FIND_DRAFT_BY_KEY_SQL, (creation_key,)).fetchone()
        if existing:
            return {"success": True, "business_id": existing["business_id"], "reused": True}
        raise OnboardingError("Ya existe un comercio con ese enlace o email.")
    return {"success": True, "business_id": result["business_id"], "reused": False}


def _audit(conn: Any, actor: dict[str, Any], business_id: int, action: str, detail: str) -> None:
    conn.execute(
        """INSERT INTO audit_log(platform_user_id, actor_email, business_id, action, detail, ip_address)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (actor["id"], actor["email"], business_id, action, detail, actor.get("ip", "")),
    )


def _write(
    business_id: int,
    actor: dict[str, Any],
    action: str,
    detail: str,
    mutation: Callable[[Any], Any],
) -> Any:
    conn = db.get_connection()
    try:
        if db.get_backend() != "postgresql":
            conn.execute("BEGIN IMMEDIATE")
        db.acquire_business_write_lock(conn, business_id)
        if not conn.execute("SELECT 1 FROM businesses WHERE id=?", (business_id,)).fetchone():
            raise OnboardingError("Comercio no encontrado.")
        result = mutation(conn)
        _audit(conn, actor, business_id, action, detail)
        conn.commit()
        return result
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        if _unique_violation(exc):
            raise OnboardingError("Ya existe un elemento con esos datos en el comercio.") from None
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def load(business_id: int) -> dict[str, Any]:
    with closing(db.get_connection()) as conn:
        row = conn.execute(
            """SELECT b.id, b.name, b.slug, b.pending, b.active,
                      s.business_type, s.business_description AS description,
                      s.slot_duration, s.break_between_slots,
                      o.creation_key, o.mode, o.current_step, o.invite_on_publish,
                      o.responsible_name, o.locality, o.address, o.contact_email,
                      o.contact_phone, o.commercial_reviewed, o.hours_reviewed,
                      u.email AS owner_email, u.active AS owner_active
               FROM businesses b
               JOIN business_settings s ON s.business_id=b.id
               LEFT JOIN business_onboarding o ON o.business_id=b.id
               LEFT JOIN users u ON u.id=(
                   SELECT bu.user_id FROM business_users bu
                   JOIN roles r ON r.id=bu.role_id AND r.name='owner'
                   WHERE bu.business_id=b.id ORDER BY bu.id LIMIT 1
               )
               WHERE b.id=?""",
            (business_id,),
        ).fetchone()
        if row is None:
            raise OnboardingError("Comercio no encontrado.")
        state = dict(row)
        state["mode"] = state["mode"] or "assisted"
        state["current_step"] = state["current_step"] or 1
        state["services"] = [
            dict(r)
            for r in conn.execute(
                """SELECT id,name,price,duration,description,active
                   FROM services WHERE business_id=? ORDER BY id""",
                (business_id,),
            ).fetchall()
        ]
        state["resources"] = [
            dict(r)
            for r in conn.execute(
                "SELECT id,name,active FROM resources WHERE business_id=? ORDER BY id",
                (business_id,),
            ).fetchall()
        ]
        state["schedules"] = [
            dict(r)
            for r in conn.execute(
                """SELECT day_of_week,is_open,morning_start,morning_end,
                          afternoon_start,afternoon_end FROM weekly_schedules
                   WHERE business_id=? ORDER BY day_of_week""",
                (business_id,),
            ).fetchall()
        ]
        state["visual_saved"] = bool(
            conn.execute(
                "SELECT 1 FROM business_visual_identity WHERE business_id=?", (business_id,)
            ).fetchone()
        )
    return state


def checklist(state: dict[str, Any]) -> dict[str, Any]:
    basic = bool(
        state["name"]
        and state["owner_email"]
        and state["business_type"]
        and (state["commercial_reviewed"] or state["creation_key"] is None)
    )
    services = any(item["active"] for item in state["services"])
    hours = any(item["is_open"] for item in state["schedules"])
    if state["creation_key"] is not None:
        hours = hours and bool(state["hours_reviewed"])
    ready = basic and (state["mode"] == "self" or (services and hours))
    return {
        "basic": basic,
        "services": services,
        "hours": hours,
        "ready": ready,
        "operational": basic and services and hours and bool(state["owner_active"]),
        "visual": bool(state["visual_saved"]),
    }


def save_commercial(business_id: int, data: dict[str, Any], actor: dict[str, Any]) -> None:
    fields = validate_commercial(data)

    def mutation(conn: Any) -> None:
        business = conn.execute(
            "SELECT slug, pending FROM businesses WHERE id=?", (business_id,)
        ).fetchone()
        if not business["pending"] and fields["slug"] != business["slug"]:
            raise OnboardingError("El enlace de un comercio publicado no puede cambiarse aquí.")
        owner = conn.execute(
            """SELECT u.id,u.email FROM users u JOIN business_users bu ON bu.user_id=u.id
               JOIN roles r ON r.id=bu.role_id AND r.name='owner'
               WHERE bu.business_id=? LIMIT 1""",
            (business_id,),
        ).fetchone()
        if not owner or fields["owner_email"] != owner["email"]:
            raise OnboardingError("El email del responsable requiere una nueva invitación segura.")
        conn.execute(
            "UPDATE businesses SET name=?, slug=? WHERE id=?",
            (fields["name"], fields["slug"], business_id),
        )
        conn.execute(
            """UPDATE business_settings SET business_name=?, business_type=?,
                      business_description=? WHERE business_id=?""",
            (fields["name"], fields["business_type"], fields["description"], business_id),
        )
        conn.execute(
            """INSERT INTO business_onboarding
               (business_id,responsible_name,locality,address,contact_email,contact_phone,commercial_reviewed)
               VALUES (?,?,?,?,?,?,TRUE)
               ON CONFLICT(business_id) DO UPDATE SET
               responsible_name=excluded.responsible_name, locality=excluded.locality,
               address=excluded.address, contact_email=excluded.contact_email,
               contact_phone=excluded.contact_phone, commercial_reviewed=TRUE,
               updated_at=CURRENT_TIMESTAMP RETURNING business_id""",
            (
                business_id,
                fields["responsible_name"],
                fields["locality"],
                fields["address"],
                fields["contact_email"],
                fields["contact_phone"],
            ),
        )

    _write(
        business_id, actor, "onboarding_commercial_saved", "Datos comerciales guardados", mutation
    )


def save_preference(
    business_id: int,
    actor: dict[str, Any],
    *,
    mode: str | None = None,
    invite: bool | None = None,
    step: int | None = None,
) -> None:
    if mode is not None and mode not in {"self", "assisted"}:
        raise OnboardingError("Elegí una modalidad válida.")
    if step is not None and not 1 <= step <= MAX_STEP:
        raise OnboardingError("Paso inválido.")

    def mutation(conn: Any) -> None:
        conn.execute(
            """INSERT INTO business_onboarding(business_id) VALUES (?)
               ON CONFLICT(business_id) DO NOTHING RETURNING business_id""",
            (business_id,),
        )
        if mode is not None:
            conn.execute(
                "UPDATE business_onboarding SET mode=?, updated_at=CURRENT_TIMESTAMP WHERE business_id=?",
                (mode, business_id),
            )
        if invite is not None:
            conn.execute(
                """UPDATE business_onboarding SET invite_on_publish=?,
                   updated_at=CURRENT_TIMESTAMP WHERE business_id=?""",
                (invite, business_id),
            )
        if step is not None:
            conn.execute(
                """UPDATE business_onboarding SET current_step=?,
                   updated_at=CURRENT_TIMESTAMP WHERE business_id=?""",
                (step, business_id),
            )

    _write(
        business_id, actor, "onboarding_progress_saved", "Progreso del asistente guardado", mutation
    )


def _assigned_owner(conn: Any, business_id: int, email: str) -> tuple[int, bool]:
    owner = conn.execute(
        """SELECT u.id,u.email,u.active FROM users u JOIN business_users bu ON bu.user_id=u.id
           JOIN roles r ON r.id=bu.role_id AND r.name='owner'
           WHERE bu.business_id=? LIMIT 1""",
        (business_id,),
    ).fetchone()
    if owner is not None:
        if owner["email"] != email:
            raise OnboardingError("El responsable actual requiere una gestión segura de membresía.")
        return owner["id"], bool(owner["active"])
    cursor = conn.execute(
        """INSERT INTO users(email,password_hash,active) VALUES (?,?,FALSE)
           ON CONFLICT(email) DO NOTHING""",
        (email, generate_password_hash(secrets.token_urlsafe(32))),
    )
    if cursor.rowcount != 1:
        raise OnboardingError("Ese email ya pertenece a otra cuenta.")
    role = conn.execute("SELECT id FROM roles WHERE name='owner'").fetchone()
    conn.execute(
        "INSERT INTO business_users(user_id,business_id,role_id) VALUES (?,?,?)",
        (cursor.lastrowid, business_id, role["id"]),
    )
    return cursor.lastrowid, False


def assign_owner(
    business_id: int,
    actor: dict[str, Any],
    email: str,
    responsible_name: str,
    *,
    invite_on_publish: bool,
) -> dict[str, Any] | None:
    """Assign an unclaimed owner without linking an existing account implicitly."""
    email = _text(email, 254, "Email del responsable", required=True).lower()
    responsible_name = _text(responsible_name, 120, "Responsable", required=True)
    if not is_valid_email(email):
        raise OnboardingError("Ingresá un email válido para el responsable.")
    token = secrets.token_urlsafe(32)
    expires_at = platform._invitation_expires_iso()

    def mutation(conn: Any) -> dict[str, Any] | None:
        business = conn.execute(
            "SELECT name,slug,active FROM businesses WHERE id=?", (business_id,)
        ).fetchone()
        owner_id, owner_active = _assigned_owner(conn, business_id, email)
        conn.execute(
            """INSERT INTO business_onboarding(business_id,responsible_name,invite_on_publish)
               VALUES (?,?,?) ON CONFLICT(business_id) DO UPDATE SET
               responsible_name=excluded.responsible_name,
               invite_on_publish=excluded.invite_on_publish,
               updated_at=CURRENT_TIMESTAMP
               RETURNING business_id""",
            (business_id, responsible_name, invite_on_publish),
        )
        if not business["active"] or not invite_on_publish or owner_active:
            return None
        if conn.execute(
            """SELECT 1 FROM invitations WHERE business_id=? AND user_id=?
               AND used_at IS NULL AND revoked_at IS NULL AND expires_at>CURRENT_TIMESTAMP
               LIMIT 1""",
            (business_id, owner_id),
        ).fetchone():
            return None
        conn.execute(
            """INSERT INTO invitations
               (business_id,user_id,role_name,email,token_hash,expires_at,used_at)
               VALUES (?,?,'owner',?,?,?,NULL)""",
            (business_id, owner_id, email, platform.hash_token(token), expires_at),
        )
        return {
            "email": email,
            "url": f"/b/{business['slug']}/invitacion/{token}",
            "expires_at": expires_at,
            "business_name": business["name"],
        }

    return _write(business_id, actor, "onboarding_owner_assigned", "Responsable asignado", mutation)


def _remove_service(conn: Any, business_id: int, service_id: int) -> Any:
    used = conn.execute(
        """SELECT 1 FROM appointments a JOIN services s
           ON s.name=a.service AND s.business_id=a.business_id
           WHERE s.id=? AND s.business_id=? LIMIT 1""",
        (service_id, business_id),
    ).fetchone()
    if used:
        return conn.execute(
            "UPDATE services SET active=FALSE WHERE id=? AND business_id=?",
            (service_id, business_id),
        )
    return conn.execute(
        "DELETE FROM services WHERE id=? AND business_id=?", (service_id, business_id)
    )


def _write_service_row(
    conn: Any,
    business_id: int,
    service_id: int | None,
    name: str,
    amount: float | None,
    minutes: int | None,
    description: str,
    active: bool,
    remove: bool,
) -> None:
    if service_id is None:
        if remove:
            raise OnboardingError("Servicio no encontrado.")
        conn.execute(
            """INSERT INTO services(business_id,name,price,duration,description,active)
               VALUES (?,?,?,?,?,?)""",
            (business_id, name, amount, minutes, description, active),
        )
        return
    if remove:
        cursor = _remove_service(conn, business_id, service_id)
    else:
        cursor = conn.execute(
            """UPDATE services SET name=?,price=?,duration=?,description=?,active=?
               WHERE id=? AND business_id=?""",
            (name, amount, minutes, description, active, service_id, business_id),
        )
    if cursor.rowcount != 1:
        raise OnboardingError("Servicio no encontrado en este comercio.")


def save_service(
    business_id: int,
    actor: dict[str, Any],
    *,
    service_id: int | None,
    name: str,
    price: str,
    duration: str,
    description: str,
    active: bool,
    remove: bool = False,
) -> None:
    amount: float | None = None
    minutes: int | None = None
    if not remove:
        name = _text(name, 120, "Servicio", required=True)
        description = _text(description, 500, "Descripción del servicio")
        if not re.fullmatch(r"\d{1,8}(?:\.\d{1,2})?", str(price)):
            raise OnboardingError("Ingresá un precio válido, con hasta dos decimales.")
        try:
            amount, minutes = float(price), int(duration)
        except (TypeError, ValueError):
            raise OnboardingError("Ingresá precio y duración válidos.") from None
        if not 0 <= amount <= 99999999.99 or not 5 <= minutes <= 1440:
            raise OnboardingError("Revisá el precio y la duración del servicio.")

    def mutation(conn: Any) -> None:
        _write_service_row(
            conn, business_id, service_id, name, amount, minutes, description, active, remove
        )

    _write(
        business_id,
        actor,
        "onboarding_service_saved",
        "Catálogo de servicios actualizado",
        mutation,
    )


def _remove_resource(conn: Any, business_id: int, resource_id: int) -> Any:
    used_by_appointments = conn.execute(
        "SELECT 1 FROM appointments WHERE resource_id=? AND business_id=? LIMIT 1",
        (resource_id, business_id),
    ).fetchone()
    used_by_calendar = None
    if not used_by_appointments:
        used_by_calendar = conn.execute(
            "SELECT 1 FROM google_calendar_hybrid WHERE resource_id=? AND business_id=? LIMIT 1",
            (resource_id, business_id),
        ).fetchone()
    if used_by_appointments or used_by_calendar:
        return conn.execute(
            "UPDATE resources SET active=FALSE WHERE id=? AND business_id=?",
            (resource_id, business_id),
        )
    return conn.execute(
        "DELETE FROM resources WHERE id=? AND business_id=?", (resource_id, business_id)
    )


def _write_resource_row(
    conn: Any, business_id: int, resource_id: int | None, name: str, active: bool, remove: bool
) -> None:
    if resource_id is None:
        if remove:
            raise OnboardingError("Recurso no encontrado.")
        conn.execute(
            "INSERT INTO resources(business_id,name,active) VALUES (?,?,?)",
            (business_id, name, active),
        )
        return
    if remove:
        cursor = _remove_resource(conn, business_id, resource_id)
    else:
        cursor = conn.execute(
            "UPDATE resources SET name=?,active=? WHERE id=? AND business_id=?",
            (name, active, resource_id, business_id),
        )
    if cursor.rowcount != 1:
        raise OnboardingError("Recurso no encontrado en este comercio.")


def save_resource(
    business_id: int,
    actor: dict[str, Any],
    *,
    resource_id: int | None,
    name: str,
    active: bool,
    remove: bool = False,
) -> None:
    if not remove:
        name = _text(name, 120, "Recurso", required=True)

    def mutation(conn: Any) -> None:
        _write_resource_row(conn, business_id, resource_id, name, active, remove)

    _write(business_id, actor, "onboarding_resource_saved", "Recursos actualizados", mutation)


def _booking_minutes(
    slot_duration: str | None, break_between_slots: str | None
) -> tuple[int | None, int | None]:
    try:
        slot = int(slot_duration) if slot_duration is not None else None
        pause = int(break_between_slots) if break_between_slots is not None else None
    except ValueError:
        raise OnboardingError("La duración y el intervalo deben ser números enteros.") from None
    if slot is not None and not 1 <= slot <= 1440:
        raise OnboardingError("La duración del turno debe estar entre 1 y 1440 minutos.")
    if pause is not None and not 0 <= pause <= 1440:
        raise OnboardingError("El intervalo entre turnos debe estar entre 0 y 1440 minutos.")
    return slot, pause


def save_hours(
    business_id: int,
    actor: dict[str, Any],
    schedules: list[dict[str, Any]],
    slot_duration: str | None = None,
    break_between_slots: str | None = None,
) -> None:
    # The database helper validates the complete batch before any write.
    try:
        validated = db._collect_validated_weekly_schedules(schedules, business_id)
    except (TypeError, ValueError):
        raise OnboardingError(
            "Revisá los horarios: cada tramo abierto necesita inicio y fin válidos."
        ) from None
    if len(validated) != 7:
        raise OnboardingError("Configurá los siete días de la semana.")
    slot, pause = _booking_minutes(slot_duration, break_between_slots)

    def mutation(conn: Any) -> None:
        for is_open, ms, me, afternoon_start, afternoon_end, bid, day in validated:
            cursor = conn.execute(
                """UPDATE weekly_schedules SET is_open=?,morning_start=?,morning_end=?,
                   afternoon_start=?,afternoon_end=? WHERE business_id=? AND day_of_week=?""",
                (is_open, ms, me, afternoon_start, afternoon_end, bid, day),
            )
            if cursor.rowcount != 1:
                raise OnboardingError("Falta un día de atención en este comercio.")
        if slot is not None and pause is not None:
            conn.execute(
                """UPDATE business_settings SET slot_duration=?, break_between_slots=?
                   WHERE business_id=?""",
                (slot, pause, business_id),
            )
        conn.execute(
            """INSERT INTO business_onboarding(business_id,hours_reviewed)
               VALUES (?,TRUE) ON CONFLICT(business_id) DO UPDATE SET
               hours_reviewed=TRUE, updated_at=CURRENT_TIMESTAMP RETURNING business_id""",
            (business_id,),
        )

    _write(business_id, actor, "onboarding_hours_saved", "Horario semanal guardado", mutation)


def _publish_state(conn: Any, business_id: int, business: Any) -> Any:
    if not business["pending"] or business["active"]:
        raise OnboardingError("Este comercio ya fue publicado o requiere otra gestión.")
    state = conn.execute(
        """SELECT commercial_reviewed,hours_reviewed,invite_on_publish,mode
           FROM business_onboarding WHERE business_id=?""",
        (business_id,),
    ).fetchone()
    if state is None or not state["commercial_reviewed"]:
        raise OnboardingError("Completá los datos comerciales.")
    if state["mode"] != "assisted":
        return state
    if not state["hours_reviewed"]:
        raise OnboardingError("Revisá los horarios antes de publicar.")
    if not conn.execute(
        "SELECT 1 FROM services WHERE business_id=? AND active LIMIT 1", (business_id,)
    ).fetchone():
        raise OnboardingError("Agregá al menos un servicio activo.")
    if not conn.execute(
        "SELECT 1 FROM weekly_schedules WHERE business_id=? AND is_open LIMIT 1", (business_id,)
    ).fetchone():
        raise OnboardingError("Abrí al menos un día de atención.")
    return state


def _publish_invitation(
    conn: Any, business_id: int, business: Any, owner: Any, state: Any, token: str, expires_at: str
) -> dict[str, Any] | None:
    if not state["invite_on_publish"] or owner["active"]:
        return None
    conn.execute(
        """INSERT INTO invitations
           (business_id,user_id,role_name,email,token_hash,expires_at,used_at)
           VALUES (?,?,'owner',?,?,?,NULL)""",
        (business_id, owner["id"], owner["email"], platform.hash_token(token), expires_at),
    )
    return {
        "email": owner["email"],
        "url": f"/b/{business['slug']}/invitacion/{token}",
        "expires_at": expires_at,
        "business_name": business["name"],
    }


def publish(business_id: int, actor: dict[str, Any]) -> dict[str, Any]:
    """Publish once, optionally creating an owner invitation in the same commit."""
    token = secrets.token_urlsafe(32)
    expires_at = platform._invitation_expires_iso()

    def mutation(conn: Any) -> dict[str, Any]:
        business = conn.execute(
            "SELECT name,slug,active,pending FROM businesses WHERE id=?", (business_id,)
        ).fetchone()
        state = _publish_state(conn, business_id, business)
        owner = conn.execute(
            """SELECT u.id,u.email,u.active FROM users u JOIN business_users bu ON bu.user_id=u.id
               JOIN roles r ON r.id=bu.role_id AND r.name='owner'
               WHERE bu.business_id=? LIMIT 1""",
            (business_id,),
        ).fetchone()
        if owner is None:
            raise OnboardingError("Asigná un responsable antes de publicar.")
        conn.execute("UPDATE businesses SET pending=FALSE,active=TRUE WHERE id=?", (business_id,))
        invitation = _publish_invitation(
            conn, business_id, business, owner, state, token, expires_at
        )
        return {"invitation": invitation}

    return _write(business_id, actor, "onboarding_published", "Comercio publicado", mutation)
