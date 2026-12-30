"""Servicio comercial de planes, precios, promociones y condiciones especiales.

Administrado exclusivamente a nivel de plataforma (superadmin).
Utiliza aritmética exacta en centavos (ARS) y puntos básicos (bps),
versionado inmutable de precios y transacciones atómicas compatibles
con SQLite y PostgreSQL.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from contextlib import contextmanager
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from database import database as db

CURRENCY_ARS = "ARS"
CODE_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_COMMERCIAL_LOCK_BASE = 4_000_000_000
_LABEL_DESCRIPTION = "Descripción"
_SELECT_PLAN_BY_ID_SQL = "SELECT * FROM commercial_plans WHERE id = ?"

BILLING_PERIODS: dict[str, str] = {
    "monthly": "Mensual",
    "quarterly": "Trimestral",
    "semiannual": "Semestral",
    "annual": "Anual",
}

SERVICE_MODES: dict[str, str] = {
    "self_service": "Autogestión",
    "assisted": "Gestión asistida",
    "hybrid": "Híbrida (autogestión + asistida)",
}

PLAN_STATUSES: dict[str, str] = {"draft": "Borrador", "active": "Activo", "archived": "Archivado"}

PROMOTION_STATUSES: dict[str, str] = {
    "active": "Activa",
    "inactive": "Inactiva",
    "archived": "Archivada",
}

DISCOUNT_TYPES: dict[str, str] = {
    "percentage": "Descuento porcentual",
    "fixed_amount": "Descuento por importe fijo",
    "setup_fee_waiver": "Bonificación de costo inicial",
    "custom_trial": "Período de prueba personalizado",
}

CONDITION_TYPES: dict[str, str] = {
    "special_price": "Precio especial por comercio",
    "percentage_discount": "Descuento porcentual",
    "fixed_discount": "Descuento por importe fijo",
    "setup_fee_waiver": "Bonificación de costo inicial",
    "custom_trial": "Período de prueba personalizado",
}

FEATURE_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "key": "max_resources",
        "label": "Recursos o profesionales",
        "kind": "int",
        "min": 1,
        "max": 500,
        "default": 2,
    },
    {
        "key": "max_admins",
        "label": "Administradores",
        "kind": "int",
        "min": 1,
        "max": 100,
        "default": 1,
    },
    {
        "key": "visual_customization",
        "label": "Personalización visual",
        "kind": "enum",
        "options": {
            "basic": "Básica",
            "custom_brand": "Marca propia",
            "full_locked": "Completa con bloqueos",
        },
        "default": "basic",
    },
    {
        "key": "metrics_reports",
        "label": "Métricas y reportes",
        "kind": "enum",
        "options": {"none": "Sin reportes", "basic": "Básicos", "advanced": "Avanzados"},
        "default": "basic",
    },
    {"key": "google_calendar", "label": "Google Calendar", "kind": "bool", "default": False},
    {"key": "whatsapp", "label": "WhatsApp", "kind": "bool", "default": False},
    {"key": "ai_assistant", "label": "Asistente de IA", "kind": "bool", "default": False},
    {
        "key": "support_level",
        "label": "Soporte técnico",
        "kind": "enum",
        "options": {"email": "Email", "priority": "Prioritario", "dedicated": "Dedicado"},
        "default": "email",
    },
    {"key": "assisted_setup", "label": "Configuración asistida", "kind": "bool", "default": False},
    {
        "key": "loyalty_program",
        "label": "Fidelización por puntos",
        "kind": "bool",
        "default": False,
    },
    {"key": "customer_portal", "label": "Portal de clientes", "kind": "bool", "default": True},
    {"key": "custom_domain", "label": "Dominio propio", "kind": "bool", "default": False},
)

_FEATURE_SPEC_BY_KEY = {spec["key"]: spec for spec in FEATURE_CATALOG}


class CommercialError(ValueError):
    """Error controlado de validación o regla de negocio comercial."""


class CommercialNotFoundError(CommercialError):
    """Entidad comercial no encontrada."""


def _now_utc() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def _format_utc(value: dt.datetime) -> str:
    return value.astimezone(dt.UTC).replace(microsecond=0).isoformat()


def _parse_iso_datetime(value: Any, *, required: bool, label: str) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        if required:
            raise CommercialError(f"{label}: indicá una fecha válida.")
        return None
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = dt.datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise CommercialError(f"{label}: formato de fecha inválido.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.UTC)
    return _format_utc(parsed)


def _to_datetime(value: Any) -> dt.datetime:
    if isinstance(value, dt.datetime):
        return value.astimezone(dt.UTC) if value.tzinfo else value.replace(tzinfo=dt.UTC)
    raw = str(value or "").strip()
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    parsed = dt.datetime.fromisoformat(normalized)
    return parsed.astimezone(dt.UTC) if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)


def parse_ars_to_cents(value: Any, *, label: str = "Importe", allow_zero: bool = True) -> int:
    """Convierte un importe ARS decimal a centavos enteros exactos (sin float)."""
    raw = str(value if value is not None else "").strip().replace(",", ".")
    if not raw:
        if allow_zero:
            return 0
        raise CommercialError(f"{label}: ingresá un importe válido.")
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise CommercialError(f"{label}: formato numérico inválido.") from exc
    if not dec.is_finite():
        raise CommercialError(f"{label}: importe inválido.")
    cents = int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents < 0 or (not allow_zero and cents == 0):
        op = "mayor o igual a 0" if allow_zero else "mayor a 0"
        raise CommercialError(f"{label}: debe ser {op}.")
    return cents


def format_cents_ars(cents: int) -> str:
    """Formatea centavos enteros como moneda ARS legible ($ 12.345,00)."""
    dec = (Decimal(int(cents)) / Decimal("100")).quantize(Decimal("0.01"))
    sign = "-" if dec < 0 else ""
    abs_str = f"{abs(dec):,.2f}"
    es_str = abs_str.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{sign}$ {es_str} ARS"


def cents_to_decimal_input(cents: int | None) -> str:
    if cents is None:
        return ""
    dec = (Decimal(int(cents)) / Decimal("100")).quantize(Decimal("0.01"))
    return f"{dec}"


def parse_percent_to_bps(value: Any, *, label: str = "Porcentaje") -> int:
    """Convierte un porcentaje (0.01..100) a puntos básicos enteros (1..10000)."""
    raw = str(value if value is not None else "").strip().replace(",", ".")
    if not raw:
        raise CommercialError(f"{label}: ingresá un porcentaje entre 0,01 % y 100 %.")
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise CommercialError(f"{label}: formato de porcentaje inválido.") from exc
    if not dec.is_finite():
        raise CommercialError(f"{label}: porcentaje inválido.")
    bps = int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if bps <= 0 or bps > 10000:
        raise CommercialError(f"{label}: debe estar entre 0,01 % y 100 %.")
    return bps


def bps_to_percent_str(bps: int | None) -> str:
    if bps is None:
        return ""
    dec = (Decimal(int(bps)) / Decimal("100")).quantize(Decimal("0.01"))
    return f"{dec}".rstrip("0").rstrip(".")


def _parse_int_range(
    value: Any, *, min_val: int, max_val: int, label: str, default: int | None = None
) -> int:
    raw = str(value if value is not None else "").strip()
    if not raw:
        if default is not None:
            return default
        raise CommercialError(f"{label}: valor requerido.")
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise CommercialError(f"{label}: debe ser un número entero.") from exc
    if parsed < min_val or parsed > max_val:
        raise CommercialError(f"{label}: debe estar entre {min_val} y {max_val}.")
    return parsed


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "on", "yes", "si", "sí"}


def _clean_text(value: Any, limit: int, label: str, *, required: bool = False) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise CommercialError(f"{label}: campo obligatorio.")
    if len(text) > limit:
        raise CommercialError(f"{label}: máximo {limit} caracteres.")
    return text


def _validate_code(value: Any, label: str = "Código") -> str:
    code = _clean_text(value, 64, label, required=True).lower()
    if not CODE_RE.fullmatch(code):
        raise CommercialError(f"{label}: solo admite minúsculas, números y guiones.")
    return code


def validate_features(data: dict[str, Any]) -> dict[str, Any]:
    """Valida y normaliza el catálogo controlado de características del plan."""
    result: dict[str, Any] = {}
    for spec in FEATURE_CATALOG:
        key = spec["key"]
        raw = data.get(f"feature_{key}", data.get(key))
        kind = spec["kind"]
        if kind == "int":
            result[key] = _parse_int_range(
                raw,
                min_val=spec["min"],
                max_val=spec["max"],
                label=spec["label"],
                default=spec["default"],
            )
        elif kind == "enum":
            val = str(raw if raw is not None else spec["default"]).strip()
            if val not in spec["options"]:
                raise CommercialError(f"{spec['label']}: opción inválida.")
            result[key] = val
        else:
            result[key] = _parse_bool(raw)
    return result


def _validate_version_fields(data: dict[str, Any]) -> dict[str, Any]:
    billing_period = str(data.get("billing_period") or "monthly").strip()
    if billing_period not in BILLING_PERIODS:
        raise CommercialError("Periodicidad de facturación inválida.")
    service_mode = str(data.get("service_mode") or "self_service").strip()
    if service_mode not in SERVICE_MODES:
        raise CommercialError("Modalidad de servicio inválida.")
    price_cents = parse_ars_to_cents(data.get("price_ars"), label="Precio ARS", allow_zero=True)
    setup_fee_cents = parse_ars_to_cents(
        data.get("setup_fee_ars", 0), label="Costo inicial ARS", allow_zero=True
    )
    trial_days = _parse_int_range(
        data.get("trial_days", 0), min_val=0, max_val=365, label="Días de prueba", default=0
    )
    features = validate_features(data)
    return {
        "billing_period": billing_period,
        "price_cents": price_cents,
        "setup_fee_cents": setup_fee_cents,
        "trial_days": trial_days,
        "service_mode": service_mode,
        "features": features,
        "features_json": json.dumps(features, sort_keys=True, ensure_ascii=False),
    }


@contextmanager
def _commercial_write_tx(lock_id: int = 1):
    conn = db.get_connection()
    try:
        if db.get_backend() == "postgresql":
            conn.execute(
                "SELECT pg_advisory_xact_lock(?::bigint)", (_COMMERCIAL_LOCK_BASE + lock_id,)
            )
        else:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _audit(
    conn: Any, actor: dict[str, Any], action: str, detail: str, *, business_id: int | None = None
) -> None:
    db._insert_platform_action(
        conn,
        actor.get("id"),
        actor.get("email", ""),
        business_id,
        action,
        detail,
        actor.get("ip", ""),
    )


def _hydrate_version(row: Any) -> dict[str, Any]:
    item = dict(row)
    try:
        item["features"] = json.loads(item["features_json"])
    except (TypeError, ValueError):
        item["features"] = {}
    item["price_formatted"] = format_cents_ars(item["price_cents"])
    item["setup_fee_formatted"] = format_cents_ars(item["setup_fee_cents"])
    item["price_input"] = cents_to_decimal_input(item["price_cents"])
    item["setup_fee_input"] = cents_to_decimal_input(item["setup_fee_cents"])
    item["billing_period_label"] = BILLING_PERIODS.get(
        item["billing_period"], item["billing_period"]
    )
    item["service_mode_label"] = SERVICE_MODES.get(item["service_mode"], item["service_mode"])
    return item


def _hydrate_plan(row: Any, version_row: Any | None = None) -> dict[str, Any]:
    plan = dict(row)
    plan["available_for_new"] = bool(plan["available_for_new"])
    plan["status_label"] = PLAN_STATUSES.get(plan["status"], plan["status"])
    plan["current_version"] = _hydrate_version(version_row) if version_row else None
    return plan


def _is_unique_error(exc: Exception) -> bool:
    if isinstance(exc, sqlite3.IntegrityError):
        return True
    sqlstate = getattr(getattr(exc, "__cause__", None), "sqlstate", None)
    return sqlstate == "23505" or "unique" in str(exc).lower()


def create_plan(data: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    """Crea un nuevo plan comercial con su versión inicial inmutable (v1)."""
    code = _validate_code(data.get("code"), "Código del plan")
    name = _clean_text(data.get("name"), 120, "Nombre del plan", required=True)
    description = _clean_text(data.get("description"), 1000, _LABEL_DESCRIPTION)
    status = str(data.get("status") or "draft").strip()
    if status not in ("draft", "active"):
        raise CommercialError("Un plan nuevo solo puede crearse en estado borrador o activo.")
    available_for_new = _parse_bool(data.get("available_for_new", True))
    display_order = _parse_int_range(
        data.get("display_order", 0), min_val=0, max_val=9999, label="Orden", default=0
    )
    vfields = _validate_version_fields(data)
    now_iso = _format_utc(_now_utc())
    effective_from = (
        _parse_iso_datetime(data.get("effective_from"), required=False, label="Vigencia desde")
        or now_iso
    )
    change_reason = (
        _clean_text(data.get("change_reason"), 300, "Motivo") or "Creación inicial del plan"
    )

    try:
        with _commercial_write_tx(lock_id=1) as conn:
            cur = conn.execute(
                """
                INSERT INTO commercial_plans (
                    code, name, description, status, available_for_new,
                    display_order, currency, created_by_platform_user_id,
                    created_by_email, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    code,
                    name,
                    description,
                    status,
                    bool(available_for_new),
                    display_order,
                    CURRENCY_ARS,
                    actor.get("id"),
                    actor.get("email", ""),
                    now_iso,
                    now_iso,
                ),
            )
            plan_id = int(cur.lastrowid)
            vcur = conn.execute(
                """
                INSERT INTO commercial_plan_versions (
                    plan_id, version_number, billing_period, price_cents,
                    setup_fee_cents, trial_days, service_mode, features_json,
                    effective_from, change_reason, changed_by_platform_user_id,
                    changed_by_email, created_at
                ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_id,
                    vfields["billing_period"],
                    vfields["price_cents"],
                    vfields["setup_fee_cents"],
                    vfields["trial_days"],
                    vfields["service_mode"],
                    vfields["features_json"],
                    effective_from,
                    change_reason,
                    actor.get("id"),
                    actor.get("email", ""),
                    now_iso,
                ),
            )
            version_id = int(vcur.lastrowid)
            conn.execute(
                "UPDATE commercial_plans SET current_version_id = ? WHERE id = ?",
                (version_id, plan_id),
            )
            _audit(
                conn,
                actor,
                "commercial_plan_created",
                f"plan={code} v1 price={vfields['price_cents']} ARS_cents status={status}",
            )
    except Exception as exc:
        if _is_unique_error(exc):
            raise CommercialError(f"Ya existe un plan con el código '{code}'.") from exc
        raise

    plan = get_plan_detail(plan_id)
    assert plan is not None
    return plan


def _version_changed(current: dict[str, Any], candidate: dict[str, Any]) -> bool:
    keys = (
        "billing_period",
        "price_cents",
        "setup_fee_cents",
        "trial_days",
        "service_mode",
        "features_json",
    )
    return any(current[k] != candidate[k] for k in keys)


def update_plan_and_version(
    plan_id: int, data: dict[str, Any], actor: dict[str, Any]
) -> dict[str, Any]:
    """Actualiza metadatos del plan y crea una nueva versión inmutable si cambian precio o condiciones."""
    name = _clean_text(data.get("name"), 120, "Nombre del plan", required=True)
    description = _clean_text(data.get("description"), 1000, _LABEL_DESCRIPTION)
    available_for_new = _parse_bool(data.get("available_for_new", False))
    display_order = _parse_int_range(
        data.get("display_order", 0), min_val=0, max_val=9999, label="Orden", default=0
    )
    vfields = _validate_version_fields(data)
    now_iso = _format_utc(_now_utc())
    effective_from = (
        _parse_iso_datetime(data.get("effective_from"), required=False, label="Vigencia desde")
        or now_iso
    )
    change_reason = _clean_text(data.get("change_reason"), 300, "Motivo del cambio")

    with _commercial_write_tx(lock_id=1000 + int(plan_id)) as conn:
        plan_row = conn.execute(_SELECT_PLAN_BY_ID_SQL, (plan_id,)).fetchone()
        if not plan_row:
            raise CommercialNotFoundError("Plan comercial no encontrado.")
        if plan_row["status"] == "archived":
            raise CommercialError(
                "No se puede editar un plan archivado. Reactivalo primero si corresponde."
            )
        ver_row = conn.execute(
            "SELECT * FROM commercial_plan_versions WHERE id = ?", (plan_row["current_version_id"],)
        ).fetchone()
        if not ver_row:
            raise CommercialNotFoundError("Versión actual del plan no encontrada.")

        new_version_created = False
        if _version_changed(dict(ver_row), vfields):
            if not change_reason:
                raise CommercialError("Indicá el motivo del cambio de precio o condiciones.")
            next_num = int(ver_row["version_number"]) + 1
            conn.execute(
                "UPDATE commercial_plan_versions SET effective_until = ? WHERE id = ?",
                (effective_from, ver_row["id"]),
            )
            vcur = conn.execute(
                """
                INSERT INTO commercial_plan_versions (
                    plan_id, version_number, billing_period, price_cents,
                    setup_fee_cents, trial_days, service_mode, features_json,
                    effective_from, change_reason, changed_by_platform_user_id,
                    changed_by_email, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_id,
                    next_num,
                    vfields["billing_period"],
                    vfields["price_cents"],
                    vfields["setup_fee_cents"],
                    vfields["trial_days"],
                    vfields["service_mode"],
                    vfields["features_json"],
                    effective_from,
                    change_reason,
                    actor.get("id"),
                    actor.get("email", ""),
                    now_iso,
                ),
            )
            new_version_id = int(vcur.lastrowid)
            conn.execute(
                """
                UPDATE commercial_plans
                SET name = ?, description = ?, available_for_new = ?,
                    display_order = ?, current_version_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name,
                    description,
                    bool(available_for_new),
                    display_order,
                    new_version_id,
                    now_iso,
                    plan_id,
                ),
            )
            _audit(
                conn,
                actor,
                "commercial_plan_version_created",
                f"plan={plan_row['code']} v{next_num} price={vfields['price_cents']} reason={change_reason}",
            )
            new_version_created = True
        else:
            conn.execute(
                """
                UPDATE commercial_plans
                SET name = ?, description = ?, available_for_new = ?,
                    display_order = ?, updated_at = ?
                WHERE id = ?
                """,
                (name, description, bool(available_for_new), display_order, now_iso, plan_id),
            )
            _audit(conn, actor, "commercial_plan_updated", f"plan={plan_row['code']} metadata_only")
        detail = _fetch_plan_detail(conn, plan_id)

    assert detail is not None
    detail["version_created"] = new_version_created
    return detail


def set_plan_status(
    plan_id: int, new_status: str, actor: dict[str, Any], *, reason: str = ""
) -> dict[str, Any]:
    """Activa, pasa a borrador o archiva un plan sin eliminar registros históricos."""
    if new_status not in PLAN_STATUSES:
        raise CommercialError("Estado de plan inválido.")
    now_iso = _format_utc(_now_utc())
    with _commercial_write_tx(lock_id=1000 + int(plan_id)) as conn:
        row = conn.execute(_SELECT_PLAN_BY_ID_SQL, (plan_id,)).fetchone()
        if not row:
            raise CommercialNotFoundError("Plan comercial no encontrado.")
        archived_at = now_iso if new_status == "archived" else None
        available = False if new_status == "archived" else bool(row["available_for_new"])
        conn.execute(
            """
            UPDATE commercial_plans
            SET status = ?, available_for_new = ?, archived_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_status, bool(available), archived_at, now_iso, plan_id),
        )
        _audit(
            conn,
            actor,
            f"commercial_plan_{new_status}",
            f"plan={row['code']} reason={_clean_text(reason, 200, 'Motivo')}",
        )
    detail = get_plan_detail(plan_id)
    assert detail is not None
    return detail


def list_plans(filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Lista planes con filtros de búsqueda, estado, periodicidad, modalidad y disponibilidad."""
    flt = filters or {}
    clauses = ["1=1"]
    params: list[Any] = []
    q = str(flt.get("q") or "").strip().lower()
    if q:
        clauses.append(
            "(LOWER(p.name) LIKE ? OR LOWER(p.code) LIKE ? OR LOWER(p.description) LIKE ?)"
        )
        like = f"%{q}%"
        params.extend([like, like, like])
    status = str(flt.get("status") or "").strip()
    if status in PLAN_STATUSES:
        clauses.append("p.status = ?")
        params.append(status)
    period = str(flt.get("billing_period") or "").strip()
    if period in BILLING_PERIODS:
        clauses.append("v.billing_period = ?")
        params.append(period)
    mode = str(flt.get("service_mode") or "").strip()
    if mode in SERVICE_MODES:
        clauses.append("v.service_mode = ?")
        params.append(mode)
    if _parse_bool(flt.get("available_only")):
        clauses.append("p.available_for_new = ? AND p.status = 'active'")
        params.append(True)

    sql = f"""
        SELECT p.*,
               v.id AS v_id, v.plan_id AS v_plan_id, v.version_number,
               v.billing_period, v.price_cents, v.setup_fee_cents, v.trial_days,
               v.service_mode, v.features_json, v.effective_from, v.effective_until,
               v.change_reason, v.changed_by_email, v.created_at AS v_created_at
        FROM commercial_plans p
        LEFT JOIN commercial_plan_versions v ON v.id = p.current_version_id
        WHERE {" AND ".join(clauses)}
        ORDER BY p.display_order ASC, p.id ASC
    """
    conn = db.get_connection()
    try:
        rows = conn.execute(sql, tuple(params)).fetchall()
    finally:
        conn.close()

    results: list[dict[str, Any]] = []
    for row in rows:
        raw = dict(row)
        ver = None
        if raw.get("v_id") is not None:
            ver = {
                "id": raw["v_id"],
                "plan_id": raw["v_plan_id"],
                "version_number": raw["version_number"],
                "billing_period": raw["billing_period"],
                "price_cents": raw["price_cents"],
                "setup_fee_cents": raw["setup_fee_cents"],
                "trial_days": raw["trial_days"],
                "service_mode": raw["service_mode"],
                "features_json": raw["features_json"],
                "effective_from": raw["effective_from"],
                "effective_until": raw["effective_until"],
                "change_reason": raw["change_reason"],
                "changed_by_email": raw["changed_by_email"],
                "created_at": raw["v_created_at"],
            }
        plan_dict = {
            k: raw[k]
            for k in raw
            if not k.startswith("v_")
            and k
            not in (
                "version_number",
                "billing_period",
                "price_cents",
                "setup_fee_cents",
                "trial_days",
                "service_mode",
                "features_json",
                "effective_from",
                "effective_until",
                "change_reason",
                "changed_by_email",
            )
        }
        results.append(_hydrate_plan(plan_dict, ver))
    return results


def _fetch_plan_detail(conn: Any, plan_id: int) -> dict[str, Any] | None:
    plan_row = conn.execute(_SELECT_PLAN_BY_ID_SQL, (plan_id,)).fetchone()
    if not plan_row:
        return None
    versions = conn.execute(
        """
        SELECT * FROM commercial_plan_versions
        WHERE plan_id = ?
        ORDER BY version_number DESC
        """,
        (plan_id,),
    ).fetchall()
    hydrated_versions = [_hydrate_version(v) for v in versions]
    current = next(
        (v for v in hydrated_versions if v["id"] == plan_row["current_version_id"]),
        hydrated_versions[0] if hydrated_versions else None,
    )
    plan = _hydrate_plan(plan_row, None)
    plan["current_version"] = current
    plan["versions"] = hydrated_versions
    return plan


def get_plan_detail(plan_id: int) -> dict[str, Any] | None:
    """Devuelve un plan con su versión actual y su historial completo inmutable."""
    conn = db.get_connection()
    try:
        return _fetch_plan_detail(conn, plan_id)
    finally:
        conn.close()


def get_plan_version(version_id: int) -> dict[str, Any] | None:
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM commercial_plan_versions WHERE id = ?", (version_id,)
        ).fetchone()
    finally:
        conn.close()
    return _hydrate_version(row) if row else None


def _validate_date_window(starts_raw: Any, ends_raw: Any) -> tuple[str, str | None]:
    starts_at = _parse_iso_datetime(starts_raw, required=True, label="Fecha de inicio")
    assert starts_at is not None
    ends_at = _parse_iso_datetime(ends_raw, required=False, label="Fecha de fin")
    if ends_at is not None and _to_datetime(ends_at) <= _to_datetime(starts_at):
        raise CommercialError("La fecha de fin debe ser posterior a la fecha de inicio.")
    return starts_at, ends_at


def _validate_promotion_payload(data: dict[str, Any]) -> dict[str, Any]:
    code = _validate_code(data.get("code"), "Código de promoción")
    name = _clean_text(data.get("name"), 120, "Nombre de promoción", required=True)
    description = _clean_text(data.get("description"), 500, _LABEL_DESCRIPTION)
    discount_type = str(data.get("discount_type") or "").strip()
    if discount_type not in DISCOUNT_TYPES:
        raise CommercialError("Tipo de promoción inválido.")

    plan_id_raw = str(data.get("plan_id") or "").strip()
    plan_id = int(plan_id_raw) if plan_id_raw else None

    discount_bps = None
    discount_cents = None
    bonus_trial_days = None
    waive_setup_fee = _parse_bool(data.get("waive_setup_fee"))

    if discount_type == "percentage":
        discount_bps = parse_percent_to_bps(
            data.get("discount_percent"), label="Porcentaje de descuento"
        )
    elif discount_type == "fixed_amount":
        discount_cents = parse_ars_to_cents(
            data.get("discount_ars"), label="Descuento fijo ARS", allow_zero=False
        )
    elif discount_type == "setup_fee_waiver":
        waive_setup_fee = True
    elif discount_type == "custom_trial":
        bonus_trial_days = _parse_int_range(
            data.get("bonus_trial_days"),
            min_val=1,
            max_val=365,
            label="Días de prueba promocionales",
        )

    starts_at, ends_at = _validate_date_window(data.get("starts_at"), data.get("ends_at"))
    priority = _parse_int_range(
        data.get("priority", 100), min_val=1, max_val=1000, label="Prioridad", default=100
    )
    stackable = _parse_bool(data.get("stackable"))
    if discount_type == "fixed_amount" and stackable:
        raise CommercialError(
            "Los descuentos por importe fijo no pueden marcarse como acumulables."
        )

    return {
        "code": code,
        "name": name,
        "description": description,
        "plan_id": plan_id,
        "discount_type": discount_type,
        "discount_bps": discount_bps,
        "discount_cents": discount_cents,
        "bonus_trial_days": bonus_trial_days,
        "waive_setup_fee": waive_setup_fee,
        "stackable": stackable,
        "priority": priority,
        "starts_at": starts_at,
        "ends_at": ends_at,
    }


def create_promotion(data: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    """Crea una promoción temporal o descuento comercial validado."""
    payload = _validate_promotion_payload(data)
    now_iso = _format_utc(_now_utc())
    try:
        with _commercial_write_tx(lock_id=2) as conn:
            if payload["plan_id"] is not None:
                exists = conn.execute(
                    "SELECT id FROM commercial_plans WHERE id = ?", (payload["plan_id"],)
                ).fetchone()
                if not exists:
                    raise CommercialNotFoundError("El plan asociado a la promoción no existe.")
            cur = conn.execute(
                """
                INSERT INTO commercial_promotions (
                    code, name, description, plan_id, discount_type,
                    discount_bps, discount_cents, bonus_trial_days,
                    waive_setup_fee, stackable, priority, starts_at, ends_at,
                    status, created_by_platform_user_id, created_by_email,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                """,
                (
                    payload["code"],
                    payload["name"],
                    payload["description"],
                    payload["plan_id"],
                    payload["discount_type"],
                    payload["discount_bps"],
                    payload["discount_cents"],
                    payload["bonus_trial_days"],
                    bool(payload["waive_setup_fee"]),
                    bool(payload["stackable"]),
                    payload["priority"],
                    payload["starts_at"],
                    payload["ends_at"],
                    actor.get("id"),
                    actor.get("email", ""),
                    now_iso,
                    now_iso,
                ),
            )
            promo_id = int(cur.lastrowid)
            _audit(
                conn,
                actor,
                "commercial_promotion_created",
                f"promo={payload['code']} type={payload['discount_type']} priority={payload['priority']}",
            )
    except Exception as exc:
        if _is_unique_error(exc):
            raise CommercialError(
                f"Ya existe una promoción con el código '{payload['code']}'."
            ) from exc
        raise
    return get_promotion(promo_id)  # type: ignore[return-value]


def _hydrate_promotion(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["waive_setup_fee"] = bool(item["waive_setup_fee"])
    item["stackable"] = bool(item["stackable"])
    item["discount_type_label"] = DISCOUNT_TYPES.get(item["discount_type"], item["discount_type"])
    item["status_label"] = PROMOTION_STATUSES.get(item["status"], item["status"])
    item["discount_percent_str"] = bps_to_percent_str(item.get("discount_bps"))
    item["discount_formatted"] = (
        format_cents_ars(item["discount_cents"]) if item.get("discount_cents") else ""
    )
    return item


def get_promotion(promo_id: int) -> dict[str, Any] | None:
    conn = db.get_connection()
    try:
        row = conn.execute(
            """
            SELECT pr.*, p.name AS plan_name, p.code AS plan_code
            FROM commercial_promotions pr
            LEFT JOIN commercial_plans p ON p.id = pr.plan_id
            WHERE pr.id = ?
            """,
            (promo_id,),
        ).fetchone()
    finally:
        conn.close()
    return _hydrate_promotion(row) if row else None


def list_promotions(*, status: str | None = None) -> list[dict[str, Any]]:
    clauses = ["1=1"]
    params: list[Any] = []
    if status in PROMOTION_STATUSES:
        clauses.append("pr.status = ?")
        params.append(status)
    conn = db.get_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT pr.*, p.name AS plan_name, p.code AS plan_code
            FROM commercial_promotions pr
            LEFT JOIN commercial_plans p ON p.id = pr.plan_id
            WHERE {" AND ".join(clauses)}
            ORDER BY pr.priority ASC, pr.id DESC
            """,
            tuple(params),
        ).fetchall()
    finally:
        conn.close()
    return [_hydrate_promotion(r) for r in rows]


def set_promotion_status(promo_id: int, new_status: str, actor: dict[str, Any]) -> dict[str, Any]:
    if new_status not in PROMOTION_STATUSES:
        raise CommercialError("Estado de promoción inválido.")
    now_iso = _format_utc(_now_utc())
    with _commercial_write_tx(lock_id=2000 + int(promo_id)) as conn:
        row = conn.execute(
            "SELECT * FROM commercial_promotions WHERE id = ?", (promo_id,)
        ).fetchone()
        if not row:
            raise CommercialNotFoundError("Promoción no encontrada.")
        conn.execute(
            "UPDATE commercial_promotions SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now_iso, promo_id),
        )
        _audit(conn, actor, f"commercial_promotion_{new_status}", f"promo={row['code']}")
    return get_promotion(promo_id)  # type: ignore[return-value]


def _validate_condition_payload(data: dict[str, Any]) -> dict[str, Any]:
    business_id = _parse_int_range(
        data.get("business_id"), min_val=1, max_val=10**12, label="Comercio"
    )
    plan_id_raw = str(data.get("plan_id") or "").strip()
    plan_id = int(plan_id_raw) if plan_id_raw else None
    condition_type = str(data.get("condition_type") or "").strip()
    if condition_type not in CONDITION_TYPES:
        raise CommercialError("Tipo de condición especial inválido.")

    special_price_cents = None
    discount_bps = None
    discount_cents = None
    custom_trial_days = None
    waive_setup_fee = _parse_bool(data.get("waive_setup_fee"))

    if condition_type == "special_price":
        special_price_cents = parse_ars_to_cents(
            data.get("special_price_ars"), label="Precio especial ARS", allow_zero=True
        )
    elif condition_type == "percentage_discount":
        discount_bps = parse_percent_to_bps(
            data.get("discount_percent"), label="Porcentaje especial"
        )
    elif condition_type == "fixed_discount":
        discount_cents = parse_ars_to_cents(
            data.get("discount_ars"), label="Descuento fijo ARS", allow_zero=False
        )
    elif condition_type == "setup_fee_waiver":
        waive_setup_fee = True
    elif condition_type == "custom_trial":
        custom_trial_days = _parse_int_range(
            data.get("custom_trial_days"), min_val=0, max_val=365, label="Días de prueba"
        )

    starts_at, ends_at = _validate_date_window(data.get("starts_at"), data.get("ends_at"))
    notes = _clean_text(data.get("notes"), 500, "Notas comerciales")
    return {
        "business_id": business_id,
        "plan_id": plan_id,
        "condition_type": condition_type,
        "special_price_cents": special_price_cents,
        "discount_bps": discount_bps,
        "discount_cents": discount_cents,
        "waive_setup_fee": waive_setup_fee,
        "custom_trial_days": custom_trial_days,
        "notes": notes,
        "starts_at": starts_at,
        "ends_at": ends_at,
    }


def create_business_condition(data: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    """Registra una condición comercial especial aislada por comercio."""
    payload = _validate_condition_payload(data)
    now_iso = _format_utc(_now_utc())
    with _commercial_write_tx(lock_id=3000 + payload["business_id"]) as conn:
        biz = conn.execute(
            "SELECT id FROM businesses WHERE id = ?", (payload["business_id"],)
        ).fetchone()
        if not biz:
            raise CommercialNotFoundError("El comercio indicado no existe.")
        if payload["plan_id"] is not None:
            plan = conn.execute(
                "SELECT id FROM commercial_plans WHERE id = ?", (payload["plan_id"],)
            ).fetchone()
            if not plan:
                raise CommercialNotFoundError("El plan indicado no existe.")
        cur = conn.execute(
            """
            INSERT INTO commercial_business_conditions (
                business_id, plan_id, condition_type, special_price_cents,
                discount_bps, discount_cents, waive_setup_fee, custom_trial_days,
                notes, starts_at, ends_at, status,
                created_by_platform_user_id, created_by_email, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
            """,
            (
                payload["business_id"],
                payload["plan_id"],
                payload["condition_type"],
                payload["special_price_cents"],
                payload["discount_bps"],
                payload["discount_cents"],
                bool(payload["waive_setup_fee"]),
                payload["custom_trial_days"],
                payload["notes"],
                payload["starts_at"],
                payload["ends_at"],
                actor.get("id"),
                actor.get("email", ""),
                now_iso,
                now_iso,
            ),
        )
        cond_id = int(cur.lastrowid)
        _audit(
            conn,
            actor,
            "commercial_business_condition_created",
            f"condition_id={cond_id} type={payload['condition_type']}",
            business_id=payload["business_id"],
        )
    return get_business_condition(cond_id)  # type: ignore[return-value]


def _hydrate_condition(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["waive_setup_fee"] = bool(item["waive_setup_fee"])
    item["condition_type_label"] = CONDITION_TYPES.get(
        item["condition_type"], item["condition_type"]
    )
    item["status_label"] = PROMOTION_STATUSES.get(item["status"], item["status"])
    item["special_price_formatted"] = (
        format_cents_ars(item["special_price_cents"])
        if item.get("special_price_cents") is not None
        else ""
    )
    item["discount_formatted"] = (
        format_cents_ars(item["discount_cents"]) if item.get("discount_cents") else ""
    )
    item["discount_percent_str"] = bps_to_percent_str(item.get("discount_bps"))
    return item


def get_business_condition(condition_id: int) -> dict[str, Any] | None:
    conn = db.get_connection()
    try:
        row = conn.execute(
            """
            SELECT c.*, b.name AS business_name, b.slug AS business_slug,
                   p.name AS plan_name, p.code AS plan_code
            FROM commercial_business_conditions c
            JOIN businesses b ON b.id = c.business_id
            LEFT JOIN commercial_plans p ON p.id = c.plan_id
            WHERE c.id = ?
            """,
            (condition_id,),
        ).fetchone()
    finally:
        conn.close()
    return _hydrate_condition(row) if row else None


def list_business_conditions(
    business_id: int | None = None, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Lista condiciones especiales; si se pasa business_id, filtra estrictamente por ese tenant."""
    clauses = ["1=1"]
    params: list[Any] = []
    if business_id is not None:
        clauses.append("c.business_id = ?")
        params.append(int(business_id))
    if status in PROMOTION_STATUSES:
        clauses.append("c.status = ?")
        params.append(status)
    conn = db.get_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT c.*, b.name AS business_name, b.slug AS business_slug,
                   p.name AS plan_name, p.code AS plan_code
            FROM commercial_business_conditions c
            JOIN businesses b ON b.id = c.business_id
            LEFT JOIN commercial_plans p ON p.id = c.plan_id
            WHERE {" AND ".join(clauses)}
            ORDER BY c.id DESC
            """,
            tuple(params),
        ).fetchall()
    finally:
        conn.close()
    return [_hydrate_condition(r) for r in rows]


def set_business_condition_status(
    condition_id: int, new_status: str, actor: dict[str, Any]
) -> dict[str, Any]:
    if new_status not in PROMOTION_STATUSES:
        raise CommercialError("Estado de condición inválido.")
    now_iso = _format_utc(_now_utc())
    with _commercial_write_tx(lock_id=4000 + int(condition_id)) as conn:
        row = conn.execute(
            "SELECT * FROM commercial_business_conditions WHERE id = ?", (condition_id,)
        ).fetchone()
        if not row:
            raise CommercialNotFoundError("Condición especial no encontrada.")
        conn.execute(
            "UPDATE commercial_business_conditions SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now_iso, condition_id),
        )
        _audit(
            conn,
            actor,
            f"commercial_business_condition_{new_status}",
            f"condition_id={condition_id}",
            business_id=row["business_id"],
        )
    return get_business_condition(condition_id)  # type: ignore[return-value]


def _is_window_active(item: dict[str, Any], at_dt: dt.datetime, plan_id: int) -> bool:
    if item.get("status") != "active":
        return False
    if item.get("plan_id") is not None and int(item["plan_id"]) != int(plan_id):
        return False
    starts = _to_datetime(item["starts_at"])
    ends = _to_datetime(item["ends_at"]) if item.get("ends_at") else None
    return starts <= at_dt and (ends is None or ends >= at_dt)


def _apply_percentage(cents: int, bps: int) -> int:
    discount = (Decimal(cents) * Decimal(bps) / Decimal(10000)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return max(0, cents - int(discount))


def _apply_condition_effect(
    cond: dict[str, Any], price_cents: int, setup_cents: int, trial_days: int
) -> tuple[int, int, int, str]:
    ctype = cond["condition_type"]
    if ctype == "special_price":
        price_cents = int(cond["special_price_cents"])
    elif ctype == "percentage_discount":
        price_cents = _apply_percentage(price_cents, int(cond["discount_bps"]))
    elif ctype == "fixed_discount":
        price_cents = max(0, price_cents - int(cond["discount_cents"]))
    elif ctype == "custom_trial":
        trial_days = int(cond["custom_trial_days"])
    if cond.get("waive_setup_fee") or ctype == "setup_fee_waiver":
        setup_cents = 0
    return (
        price_cents,
        setup_cents,
        trial_days,
        f"Condición especial de comercio ({CONDITION_TYPES[ctype]})",
    )


def _apply_promo_effect(
    promo: dict[str, Any], price_cents: int, setup_cents: int, trial_days: int
) -> tuple[int, int, int, str]:
    ptype = promo["discount_type"]
    if ptype == "percentage":
        price_cents = _apply_percentage(price_cents, int(promo["discount_bps"]))
    elif ptype == "fixed_amount":
        price_cents = max(0, price_cents - int(promo["discount_cents"]))
    elif ptype == "custom_trial":
        trial_days = max(trial_days, int(promo["bonus_trial_days"]))
    if promo.get("waive_setup_fee") or ptype == "setup_fee_waiver":
        setup_cents = 0
    return (
        price_cents,
        setup_cents,
        trial_days,
        f"Promoción '{promo['code']}' (prioridad {promo['priority']})",
    )


def calculate_effective_offer(
    plan_version: dict[str, Any],
    *,
    promotion: dict[str, Any] | None = None,
    business_condition: dict[str, Any] | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    """Calcula la oferta comercial efectiva aplicando reglas explícitas de prioridad.

    Reglas de prioridad y compatibilidad:
    1. Una condición especial de comercio vigente tiene precedencia sobre promociones generales.
    2. Si la condición especial es `special_price`, nunca se acumula con promociones.
    3. Una promoción solo se acumula sobre otra condición si `stackable=True`.
    4. Los importes finales nunca son negativos (piso en 0 centavos).
    """
    at_dt = _to_datetime(at_time) if at_time is not None else _now_utc()
    plan_id = int(plan_version["plan_id"])
    price_cents = int(plan_version["price_cents"])
    setup_cents = int(plan_version["setup_fee_cents"])
    trial_days = int(plan_version["trial_days"])
    applied_rules: list[str] = []

    cond_active = bool(business_condition and _is_window_active(business_condition, at_dt, plan_id))
    promo_active = bool(promotion and _is_window_active(promotion, at_dt, plan_id))

    if cond_active and business_condition is not None:
        price_cents, setup_cents, trial_days, msg = _apply_condition_effect(
            business_condition, price_cents, setup_cents, trial_days
        )
        applied_rules.append(msg)
        can_stack = (
            promo_active
            and promotion is not None
            and bool(promotion.get("stackable"))
            and business_condition["condition_type"] != "special_price"
        )
        if can_stack and promotion is not None:
            price_cents, setup_cents, trial_days, pmsg = _apply_promo_effect(
                promotion, price_cents, setup_cents, trial_days
            )
            applied_rules.append(pmsg + " [acumulada]")
    elif promo_active and promotion is not None:
        price_cents, setup_cents, trial_days, pmsg = _apply_promo_effect(
            promotion, price_cents, setup_cents, trial_days
        )
        applied_rules.append(pmsg)

    return {
        "currency": CURRENCY_ARS,
        "plan_version_id": plan_version["id"],
        "version_number": plan_version["version_number"],
        "base_price_cents": int(plan_version["price_cents"]),
        "final_price_cents": price_cents,
        "final_price_formatted": format_cents_ars(price_cents),
        "base_setup_fee_cents": int(plan_version["setup_fee_cents"]),
        "final_setup_fee_cents": setup_cents,
        "final_setup_fee_formatted": format_cents_ars(setup_cents),
        "effective_trial_days": trial_days,
        "applied_rules": applied_rules,
    }
