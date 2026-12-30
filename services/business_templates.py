"""Reusable, sanitized business setup suggestions with atomic application."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import time

from application.themes import MEDIA_KEYS, get_preset
from database.database import (
    _validate_weekly_schedule_entry,
    acquire_business_write_lock,
    get_backend,
    get_connection,
)
from services import visual_editor, visual_identity

CATEGORIES = (
    "Barbería",
    "Peluquería",
    "Centro de estética",
    "Cancha de pádel",
    "Consultorio",
    "Gimnasio",
    "Taller",
    "Otros servicios",
)
COMPONENTS = frozenset({"appearance", "texts", "services", "resources", "hours", "rules"})
_VISUAL_LOCK_KEY = 3_000_000_001
INVALID_SUGGESTED_HOURS = "Un horario sugerido no es válido."
TEMPLATE_NOT_FOUND = "La plantilla no existe."
STARTERS = {
    "Barbería": ("urbano", [("Corte", 30), ("Barba", 20)], ["Barbero"]),
    "Peluquería": ("elegante", [("Corte", 45), ("Peinado", 45)], ["Profesional"]),
    "Centro de estética": ("claro", [("Tratamiento facial", 60)], ["Cabina"]),
    "Cancha de pádel": ("urbano", [("Alquiler de cancha", 90)], ["Cancha"]),
    "Consultorio": ("corporativo", [("Consulta", 30)], ["Profesional"]),
    "Gimnasio": ("moderno", [("Clase", 60)], ["Instructor"]),
    "Taller": ("minimalista", [("Diagnóstico", 60)], ["Técnico"]),
    "Otros servicios": ("moderno", [("Servicio", 60)], ["Recurso"]),
}


class TemplateError(ValueError):
    """Safe validation message for the platform UI."""


def starter_payload(category):
    if category not in STARTERS:
        raise TemplateError("Rubro no válido.")
    preset, services, resources = STARTERS[category]
    return {
        "visual": get_preset(preset),
        "texts": {},
        "services": [
            {"name": name, "duration": duration, "description": ""} for name, duration in services
        ],
        "resources": [{"name": name} for name in resources],
        "hours": [],
        "rules": {},
    }


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _load(value):
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise TemplateError("La plantilla guardada no es válida.")
    return parsed


def _transaction(conn, business_id):
    if get_backend() != "postgresql":
        conn.execute("BEGIN IMMEDIATE")
    acquire_business_write_lock(conn, business_id)
    acquire_business_write_lock(conn, business_id, _VISUAL_LOCK_KEY)


def _audit(conn, actor, business_id, action, detail):
    conn.execute(
        """INSERT INTO audit_log(platform_user_id,actor_email,business_id,action,detail,ip_address)
           VALUES (?,?,?,?,?,'')""",
        (actor["id"], actor["email"], business_id, action, detail),
    )


def _suggestion_name(item):
    if not isinstance(item, dict):
        raise TemplateError("Una sugerencia no es válida.")
    name = str(item.get("name", "") or "").strip()
    if not name or len(name) > 120:
        raise TemplateError("El nombre de una sugerencia no es válido.")
    return name


def _service_suggestion(item, name):
    try:
        duration = int(item.get("duration", 60))
    except (TypeError, ValueError) as exc:
        raise TemplateError("La duración sugerida no es válida.") from exc
    if duration < 5 or duration > 480:
        raise TemplateError("La duración sugerida debe estar entre 5 y 480 minutos.")
    description = str(item.get("description", "") or "").strip()
    if len(description) > 500:
        raise TemplateError("La descripción sugerida es demasiado larga.")
    return {"name": name, "duration": duration, "description": description}


def _suggestions(items, *, resource=False):
    if not isinstance(items, list) or len(items) > 40:
        raise TemplateError("La lista de sugerencias no es válida.")
    normalized: list[dict[str, str | int]] = []
    seen = set()
    for item in items:
        name = _suggestion_name(item)
        if name.casefold() in seen:
            continue
        seen.add(name.casefold())
        normalized.append({"name": name} if resource else _service_suggestion(item, name))
    return normalized


def _schedule_time(value):
    if not value:
        return None
    try:
        parsed = time.fromisoformat(str(value))
    except ValueError as exc:
        raise TemplateError(INVALID_SUGGESTED_HOURS) from exc
    if parsed.second or parsed.microsecond:
        raise TemplateError("Un horario sugerido debe indicar horas y minutos.")
    return parsed.strftime("%H:%M")


def _normalize_hours(hours):
    if not isinstance(hours, list) or len(hours) > 7:
        raise TemplateError("Los horarios sugeridos no son válidos.")
    normalized_hours = []
    days = set()
    for row in hours:
        if not isinstance(row, dict):
            raise TemplateError(INVALID_SUGGESTED_HOURS)
        day = row.get("day_of_week")
        if not isinstance(day, int) or not 0 <= day <= 6 or day in days:
            raise TemplateError("El día sugerido no es válido.")
        days.add(day)
        normalized = {"day_of_week": day, "is_open": bool(row.get("is_open", False))}
        for key in ("morning_start", "morning_end", "afternoon_start", "afternoon_end"):
            normalized[key] = _schedule_time(row.get(key))
        try:
            _validate_weekly_schedule_entry(normalized)
        except ValueError as exc:
            raise TemplateError(INVALID_SUGGESTED_HOURS) from exc
        normalized_hours.append(normalized)
    return normalized_hours


def _normalize_rules(rules):
    if not isinstance(rules, dict):
        raise TemplateError("Las reglas sugeridas no son válidas.")
    normalized_rules = {}
    for key, minimum, maximum in (("slot_duration", 5, 480), ("break_between_slots", 0, 240)):
        if key in rules:
            try:
                value = int(rules[key])
            except (TypeError, ValueError) as exc:
                raise TemplateError("Una regla sugerida no es válida.") from exc
            if not minimum <= value <= maximum:
                raise TemplateError("Una regla sugerida está fuera de rango.")
            normalized_rules[key] = value
    return normalized_rules


def validate_payload(raw):
    if not isinstance(raw, dict):
        raise TemplateError("La plantilla no es válida.")
    visual, errors = visual_identity.validate_config(raw.get("visual") or get_preset("moderno"))
    if errors or visual_identity.check_contrast(visual):
        raise TemplateError("La identidad visual sugerida no es válida.")
    for key in MEDIA_KEYS:
        visual[key] = ""
    texts = visual_editor.validate_presentation(raw.get("texts") or {})
    for key in (
        "business_name",
        "business_description",
        "contact_email",
        "contact_phone",
        "instagram_url",
        "facebook_url",
        "website_url",
    ):
        texts[key] = ""
    return {
        "visual": visual,
        "texts": texts,
        "services": _suggestions(raw.get("services", [])),
        "resources": _suggestions(raw.get("resources", []), resource=True),
        "hours": _normalize_hours(raw.get("hours", [])),
        "rules": _normalize_rules(raw.get("rules", {})),
    }


def list_templates(*, category=None, include_archived=False):
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT id,name,category,payload,archived FROM business_templates ORDER BY category,name"
        ).fetchall()
    return [
        {**dict(row), "payload": _load(row["payload"])}
        for row in rows
        if (category is None or row["category"] == category)
        and (include_archived or not row["archived"])
    ]


def get_template(template_id, *, include_archived=False):
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT id,name,category,payload,archived FROM business_templates WHERE id=?",
            (template_id,),
        ).fetchone()
    if row is None or (row["archived"] and not include_archived):
        raise TemplateError(TEMPLATE_NOT_FOUND)
    return {**dict(row), "payload": _load(row["payload"])}


def save_template(name, category, raw_payload, actor, *, template_id=None):
    name = str(name or "").strip()
    if not name or len(name) > 100 or category not in CATEGORIES:
        raise TemplateError("Nombre o rubro no válido.")
    payload = validate_payload(raw_payload)
    with closing(get_connection()) as conn:
        try:
            if template_id is None:
                cursor = conn.execute(
                    "INSERT INTO business_templates(name,category,payload,created_by) VALUES (?,?,?,?)",
                    (name, category, _dump(payload), actor["id"]),
                )
                template_id = cursor.lastrowid
            else:
                updated = conn.execute(
                    """UPDATE business_templates SET name=?,category=?,payload=?,updated_at=CURRENT_TIMESTAMP
                       WHERE id=?""",
                    (name, category, _dump(payload), template_id),
                )
                if updated.rowcount != 1:
                    raise TemplateError(TEMPLATE_NOT_FOUND)
            _audit(conn, actor, None, "template_saved", f"Plantilla {template_id}")
            conn.commit()
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            if getattr(exc.__cause__, "sqlstate", None) == "23505" or "unique" in str(exc).lower():
                raise TemplateError("Ya existe una plantilla con ese nombre en el rubro.") from exc
            raise
        except Exception:
            conn.rollback()
            raise
    return template_id


def duplicate(template_id, new_name, actor):
    source = get_template(template_id)
    return save_template(new_name, source["category"], source["payload"], actor)


def archive(template_id, actor):
    with closing(get_connection()) as conn:
        try:
            changed = conn.execute(
                "UPDATE business_templates SET archived=TRUE WHERE id=?", (template_id,)
            )
            if changed.rowcount != 1:
                raise TemplateError(TEMPLATE_NOT_FOUND)
            _audit(conn, actor, None, "template_archived", f"Plantilla {template_id}")
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def from_business(business_id, name, category, actor):
    """Copy only allowlisted public setup; never copy media or commercial identity."""
    source_visual, _ = visual_identity.load_identity(business_id)
    visual = get_preset(source_visual.get("theme_preset"))
    with closing(get_connection()) as conn:
        if conn.execute("SELECT 1 FROM businesses WHERE id=?", (business_id,)).fetchone() is None:
            raise TemplateError("El comercio no existe.")
        services = conn.execute(
            "SELECT duration FROM services WHERE business_id=? AND active=TRUE", (business_id,)
        ).fetchall()
        resources = conn.execute(
            "SELECT id FROM resources WHERE business_id=? AND active=TRUE", (business_id,)
        ).fetchall()
        hours = conn.execute(
            """SELECT day_of_week,is_open,morning_start,morning_end,afternoon_start,afternoon_end
               FROM weekly_schedules WHERE business_id=?""",
            (business_id,),
        ).fetchall()
        settings = conn.execute(
            "SELECT slot_duration,break_between_slots FROM business_settings WHERE business_id=?",
            (business_id,),
        ).fetchone()
    payload = {
        "visual": visual,
        "texts": {},
        "services": [
            {"name": f"Servicio sugerido {index}", "duration": row["duration"], "description": ""}
            for index, row in enumerate(services, 1)
        ],
        "resources": [
            {"name": f"Recurso sugerido {index}"} for index, _ in enumerate(resources, 1)
        ],
        "hours": [dict(row) for row in hours],
        "rules": dict(settings) if settings else {},
    }
    return save_template(name, category, payload, actor)


def compare(business_id, template_id):
    template = get_template(template_id)
    with closing(get_connection()) as conn:
        services = conn.execute(
            "SELECT name FROM services WHERE business_id=?", (business_id,)
        ).fetchall()
        resources = conn.execute(
            "SELECT name FROM resources WHERE business_id=?", (business_id,)
        ).fetchall()
        hours = conn.execute(
            "SELECT day_of_week FROM weekly_schedules WHERE business_id=?", (business_id,)
        ).fetchall()
    current = visual_editor.load(business_id)
    return {
        "template": template,
        "current": current,
        "new_services": [
            item
            for item in template["payload"]["services"]
            if item["name"].casefold() not in {row["name"].casefold() for row in services}
        ],
        "new_resources": [
            item
            for item in template["payload"]["resources"]
            if item["name"].casefold() not in {row["name"].casefold() for row in resources}
        ],
        "new_hours": [
            item
            for item in template["payload"]["hours"]
            if item["day_of_week"] not in {row["day_of_week"] for row in hours}
        ],
    }


def _apply_services(conn, business_id, suggestions):
    for item in suggestions:
        exists = conn.execute(
            "SELECT 1 FROM services WHERE business_id=? AND LOWER(name)=LOWER(?)",
            (business_id, item["name"]),
        ).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO services(business_id,name,price,duration,description,active) VALUES (?,?,0,?,?,TRUE)",
                (business_id, item["name"], item["duration"], item["description"]),
            )


def _apply_resources(conn, business_id, suggestions):
    for item in suggestions:
        exists = conn.execute(
            "SELECT 1 FROM resources WHERE business_id=? AND LOWER(name)=LOWER(?)",
            (business_id, item["name"]),
        ).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO resources(business_id,name,active) VALUES (?,?,TRUE)",
                (business_id, item["name"]),
            )


def _apply_hours(conn, business_id, suggestions, replace_existing):
    for item in suggestions:
        exists = conn.execute(
            "SELECT 1 FROM weekly_schedules WHERE business_id=? AND day_of_week=?",
            (business_id, item["day_of_week"]),
        ).fetchone()
        if exists and not replace_existing:
            continue
        conn.execute(
            """INSERT INTO weekly_schedules(business_id,day_of_week,is_open,morning_start,morning_end,afternoon_start,afternoon_end)
               VALUES (?,?,?,?,?,?,?) ON CONFLICT(business_id,day_of_week) DO UPDATE SET
               is_open=excluded.is_open,morning_start=excluded.morning_start,morning_end=excluded.morning_end,
               afternoon_start=excluded.afternoon_start,afternoon_end=excluded.afternoon_end""",
            (
                business_id,
                item["day_of_week"],
                item["is_open"],
                item["morning_start"],
                item["morning_end"],
                item["afternoon_start"],
                item["afternoon_end"],
            ),
        )


def _apply_rules(conn, business_id, rules):
    if rules:
        conn.execute(
            "UPDATE business_settings SET slot_duration=?,break_between_slots=? WHERE business_id=?",
            (rules.get("slot_duration", 60), rules.get("break_between_slots", 0), business_id),
        )


def _apply_suggestions(conn, business_id, payload, components, replace_existing):
    if "services" in components:
        _apply_services(conn, business_id, payload["services"])
    if "resources" in components:
        _apply_resources(conn, business_id, payload["resources"])
    if "hours" in components:
        _apply_hours(conn, business_id, payload["hours"], replace_existing)
    if "rules" in components and replace_existing:
        _apply_rules(conn, business_id, payload["rules"])


def _apply_visual_draft(conn, business_id, actor, payload, selected, replace_existing):
    if "appearance" not in selected and "texts" not in selected:
        return
    current = visual_editor.load(business_id)
    has_existing_visual = (
        conn.execute(
            "SELECT 1 FROM business_visual_identity WHERE business_id=?", (business_id,)
        ).fetchone()
        is not None
    )
    draft = current["draft"] or {
        "visual": current["visual"],
        "presentation": current["presentation"],
    }
    visual = payload["visual"] if "appearance" in selected else draft["visual"]
    texts = payload["texts"] if "texts" in selected else draft["presentation"]
    if not replace_existing:
        if (has_existing_visual or current["draft"]) and "appearance" in selected:
            visual = draft["visual"]
        if (current["presentation"] or current["draft"]) and "texts" in selected:
            texts = draft["presentation"]
    conn.execute(
        """INSERT INTO business_visual_drafts(business_id,visual_config,presentation,updated_by)
           VALUES (?,?,?,?) ON CONFLICT(business_id) DO UPDATE SET visual_config=excluded.visual_config,
           presentation=excluded.presentation,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP
           RETURNING business_id""",
        (business_id, _dump(visual), _dump(texts), actor["id"]),
    )


def apply(business_id, template_id, actor, components, request_key, *, replace_existing=False):
    selected = set(components)
    if not selected or not selected <= COMPONENTS or not 12 <= len(request_key) <= 100:
        raise TemplateError("La selección o la clave de solicitud no es válida.")
    template = get_template(template_id)
    payload = template["payload"]
    with closing(get_connection()) as conn:
        try:
            _transaction(conn, business_id)
            if conn.execute(
                "SELECT 1 FROM business_template_applications WHERE business_id=? AND request_key=?",
                (business_id, request_key),
            ).fetchone():
                conn.rollback()
                return False
            if (
                conn.execute("SELECT 1 FROM businesses WHERE id=?", (business_id,)).fetchone()
                is None
            ):
                raise TemplateError("El comercio no existe.")
            _apply_suggestions(conn, business_id, payload, selected, replace_existing)
            _apply_visual_draft(conn, business_id, actor, payload, selected, replace_existing)
            conn.execute(
                "INSERT INTO business_template_applications(business_id,template_id,request_key,applied_by) VALUES (?,?,?,?)",
                (business_id, template_id, request_key, actor["id"]),
            )
            _audit(
                conn,
                actor,
                business_id,
                "template_applied",
                f"Plantilla {template_id}: {', '.join(sorted(selected))}",
            )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
