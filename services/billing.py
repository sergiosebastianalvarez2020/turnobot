"""Motor de cobros manuales, pagos, constancias y resumenes financieros (A-15.7).

Trabaja exclusivamente en centavos enteros ARS y sobre snapshots congelados de
A-15.6. Expone el contrato de lecturas y comandos que consumira A-15.8.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from database import database as db
from services import commercial_plans as plans_svc
from services import subscriptions as subs_svc

CURRENCY = plans_svc.CURRENCY_ARS
ARGENTINA_TZ = ZoneInfo("America/Argentina/Buenos_Aires")
MIN_AMOUNT_CENTS = 1
MAX_AMOUNT_CENTS = 99_999_999_999
MAX_ALLOCATIONS_PER_REQUEST = 200

SUBSCRIPTION_NOT_FOUND = "Suscripcion no encontrada."
PAYMENT_NOT_FOUND = "Pago no encontrado."
CHARGE_NOT_FOUND = "Cargo no encontrado."
DUPLICATE_ACK_REASON_LABEL = "Motivo de reconocimiento de duplicado"
PAYMENT_DATE_IN_FUTURE = "La fecha del pago no puede ser futura."
_SUBSCRIPTION_LOCK_BASE = subs_svc._SUBSCRIPTION_LOCK_BASE
_PLATFORM_LOCK_KEY = 5_000_000_001

AMOUNT_RE = re.compile(r"^(0|[1-9]\d{0,8})(\.\d{1,2})?$", re.ASCII)
_REFERENCE_CLEAN_RE = re.compile(r"[\s_-]+")

SETUP_POLICIES = ("direct_only", "direct_and_trial", "waived")
SETUP_POLICY_LABELS = {
    "direct_only": "Solo contratacion paga directa",
    "direct_and_trial": "Contratacion directa y conversion de prueba",
    "waived": "Bonificar siempre",
}
WAIVED_REASONS = (
    "contract_zero",
    "policy_direct_only",
    "policy_waived",
    "trial_not_included",
    "manual_waiver",
)
WAIVED_REASON_LABELS = {
    "contract_zero": "Contrato con costo inicial en cero",
    "policy_direct_only": "La politica solo cobra contratacion directa",
    "policy_waived": "La politica bonifica siempre",
    "trial_not_included": "Conversion de prueba no incluida en la politica",
    "manual_waiver": "Bonificacion manual del superadmin",
}

CHARGE_TYPES = ("period", "initial_setup", "manual_exception")
CHARGE_TYPE_LABELS = {
    "period": "Periodo contratado",
    "initial_setup": "Costo inicial",
    "manual_exception": "Excepcion manual",
}
CHARGE_STATUSES = ("pending", "partial", "paid", "written_off", "settled", "void")
CHARGE_STATUS_LABELS = {
    "pending": "Pendiente",
    "partial": "Parcial",
    "paid": "Pagado",
    "written_off": "Condonado",
    "settled": "Saldado",
    "void": "Anulado",
}

PAYMENT_STATUSES = ("pending", "confirmed", "rejected", "voided")
PAYMENT_STATUS_LABELS = {
    "pending": "Pendiente",
    "confirmed": "Confirmado",
    "rejected": "Rechazado",
    "voided": "Anulado",
}
PAYMENT_METHODS = ("cash", "bank_transfer", "mercado_pago_manual", "other")
PAYMENT_METHOD_LABELS = {
    "cash": "Efectivo",
    "bank_transfer": "Transferencia bancaria",
    "mercado_pago_manual": "Mercado Pago (registro manual)",
    "other": "Otro medio manual",
}
CONFIRMATION_MODES = ("two_step", "one_step")
CONFIRMATION_MODE_LABELS = {"two_step": "Dos pasos", "one_step": "Accion unica atomica"}

EVENT_TYPE_LABELS = {
    "charge_issued": "Cargo emitido",
    "charge_voided": "Cargo anulado",
    "charge_due_date_changed": "Vencimiento modificado",
    "charge_written_off": "Saldo condonado",
    "charge_status_changed": "Estado del cargo actualizado",
    "payment_registered": "Pago registrado",
    "payment_confirmed": "Pago confirmado",
    "payment_rejected": "Pago rechazado",
    "payment_voided": "Pago anulado",
    "credit_applied": "Saldo a favor aplicado",
    "payment_duplicate_flagged": "Posible duplicado reconocido",
    "setup_fee_decided": "Costo inicial decidido",
}

PAID_OPENING_EVENTS = ("created", "renewed", "reactivated", "plan_changed")
RECEIPT_LEGEND = (
    "CONSTANCIA INTERNA DE PAGO - NO ES FACTURA NI COMPROBANTE FISCAL. Sin validez tributaria."
)


class BillingError(ValueError):
    """Error base del dominio financiero."""

    code = "billing_error"


class BillingValidationError(BillingError):
    code = "billing_validation_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class BillingNotFoundError(BillingError):
    code = "billing_not_found"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class BillingConflictError(BillingError):
    code = "billing_conflict"

    def __init__(
        self, message: str, *, code: str | None = None, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        if code:
            self.code = code
        self.details = details or {}


class BillingIdempotencyConflictError(BillingConflictError):
    code = "billing_idempotency_conflict"


class BillingDuplicateSuspectedError(BillingConflictError):
    code = "payment_duplicate_suspected"

    def __init__(self, candidates: list[dict[str, Any]], window_days: int) -> None:
        super().__init__(
            "Posible pago duplicado: confirme explicitamente que no es un duplicado "
            "con un motivo para continuar.",
            code="payment_duplicate_suspected",
            details={"candidates": candidates, "duplicate_window_days": window_days},
        )
        self.candidates = candidates
        self.window_days = window_days
        self.requires_acknowledgement = True


def _now_utc() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def parse_local_datetime(value: Any, label: str = "Fecha y hora") -> str:
    """Interpreta controles ``datetime-local`` como hora argentina y guarda UTC."""
    try:
        parsed = dt.datetime.fromisoformat(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise BillingValidationError(f"{label}: fecha y hora inválidas.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ARGENTINA_TZ)
    return parsed.astimezone(dt.UTC).replace(microsecond=0).isoformat()


def format_datetime_argentina(value: Any, *, date_only: bool = False) -> str:
    """Presenta una fecha almacenada en UTC en horario civil argentino."""
    parsed = _to_datetime(value)
    if parsed is None:
        return ""
    local = parsed.astimezone(ARGENTINA_TZ)
    return local.strftime("%d/%m/%Y" if date_only else "%d/%m/%Y %H:%M")


def datetime_local_value(value: Any) -> str:
    """Devuelve el valor para un ``datetime-local`` en horario argentino."""
    parsed = _to_datetime(value)
    return parsed.astimezone(ARGENTINA_TZ).strftime("%Y-%m-%dT%H:%M") if parsed else ""


def _format_utc(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.UTC)
    return value.astimezone(dt.UTC).replace(microsecond=0).isoformat()


def _iso_any(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return _format_utc(value)
    parsed = _to_datetime(value)
    return _format_utc(parsed) if parsed is not None else str(value)


def _to_datetime(value: Any) -> dt.datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        parsed = value if value.tzinfo else value.replace(tzinfo=dt.UTC)
        return parsed.astimezone(dt.UTC).replace(microsecond=0)
    raw = str(value).strip()
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    parsed = dt.datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.UTC)
    return parsed.astimezone(dt.UTC).replace(microsecond=0)


def _parse_utc(
    value: Any, label: str, *, required: bool = True, default: dt.datetime | None = None
) -> dt.datetime | None:
    if value is None or value == "":
        if required and default is None:
            raise BillingValidationError(f"{label}: campo obligatorio.")
        return default
    try:
        parsed = _to_datetime(value)
    except (TypeError, ValueError) as exc:
        raise BillingValidationError(f"{label}: fecha ISO UTC invalida.") from exc
    if parsed is None:
        if required:
            raise BillingValidationError(f"{label}: campo obligatorio.")
        return default
    return parsed


def _resolve_at_time(at_time: dt.datetime | str | None) -> dt.datetime:
    if at_time is None or at_time == "":
        return _now_utc()
    parsed = _parse_utc(at_time, "Momento de la operacion")
    assert parsed is not None
    return parsed


def _fingerprint_time(at_time: dt.datetime | str | None) -> str | None:
    if at_time is None or at_time == "":
        return None
    parsed = _parse_utc(at_time, "Momento de la operacion")
    return _format_utc(parsed)


def parse_ars_to_cents(value: Any, *, label: str = "Importe") -> int:
    """Convierte texto ARS estricto a centavos enteros (sin float ni redondeo)."""
    if isinstance(value, bool) or value is None:
        raise BillingValidationError(f"{label}: ingrese un importe valido.")
    if isinstance(value, (int, float, Decimal)):
        raise BillingValidationError(f"{label}: envie el importe como texto decimal.")
    raw = str(value).strip()
    if not raw:
        raise BillingValidationError(f"{label}: ingrese un importe.")
    if not AMOUNT_RE.fullmatch(raw):
        raise BillingValidationError(
            f"{label}: use hasta 9 enteros y hasta 2 decimales con punto (por ejemplo 1250.50)."
        )
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise BillingValidationError(f"{label}: formato numerico invalido.") from exc
    if not dec.is_finite():
        raise BillingValidationError(f"{label}: importe invalido.")
    cents = int((dec * Decimal("100")).to_integral_exact())
    if cents < MIN_AMOUNT_CENTS:
        raise BillingValidationError(f"{label}: debe ser mayor a cero.")
    if cents > MAX_AMOUNT_CENTS:
        raise BillingValidationError(f"{label}: supera el maximo permitido.")
    return cents


def validate_amount_cents(value: Any, *, label: str = "Importe", allow_zero: bool = False) -> int:
    """Valida un importe entero ya expresado en centavos."""
    if type(value) is not int:
        raise BillingValidationError(f"{label}: el importe debe ser un entero en centavos.")
    minimum = 0 if allow_zero else MIN_AMOUNT_CENTS
    if value < minimum:
        comparator = "mayor o igual a cero" if allow_zero else "mayor a cero"
        raise BillingValidationError(f"{label}: debe ser {comparator}.")
    if value > MAX_AMOUNT_CENTS:
        raise BillingValidationError(f"{label}: supera el maximo permitido.")
    return value


def _clean_text(
    value: Any, limit: int, label: str, *, required: bool = False, min_len: int = 0
) -> str:
    text = str(value if value is not None else "").strip()
    if required and not text:
        raise BillingValidationError(f"{label}: campo obligatorio.")
    if text and len(text) < min_len:
        raise BillingValidationError(f"{label}: debe tener al menos {min_len} caracteres.")
    if len(text) > limit:
        raise BillingValidationError(f"{label}: no puede superar {limit} caracteres.")
    return text


def _clean_reason(value: Any, label: str = "Motivo", *, required: bool = True) -> str:
    return _clean_text(value, 300, label, required=required, min_len=3 if required else 0)


def _clean_idempotency_key(value: str | None) -> str:
    if value is None:
        return uuid.uuid4().hex
    cleaned = str(value).strip()
    if not cleaned:
        return uuid.uuid4().hex
    if len(cleaned) > 128:
        raise BillingValidationError("La clave de idempotencia no puede superar 128 caracteres.")
    return cleaned


def _clean_actor(actor: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(actor, dict) or not actor.get("id"):
        raise BillingValidationError("Actor de plataforma obligatorio.")
    return {
        "id": actor.get("id"),
        "email": str(actor.get("email") or "").strip(),
        "ip": str(actor.get("ip") or "").strip(),
    }


def _fingerprint(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _json_dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def _json_loads(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _is_unique_error(exc: Exception) -> bool:
    if isinstance(exc, sqlite3.IntegrityError):
        return "unique" in str(exc).lower()
    sqlstate = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    return sqlstate == "23505" or "duplicate key" in str(exc).lower()


@contextmanager
def _write_tx(business_id: int | None) -> Iterator[Any]:
    conn = db.get_connection()
    try:
        if db.get_backend() == "postgresql":
            lock_key = (
                _PLATFORM_LOCK_KEY
                if business_id is None
                else _SUBSCRIPTION_LOCK_BASE + int(business_id)
            )
            conn.execute("SELECT pg_advisory_xact_lock(?::bigint)", (lock_key,))
        else:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def _read_conn() -> Iterator[Any]:
    conn = db.get_connection()
    try:
        yield conn
    finally:
        conn.close()


def _audit(
    conn: Any, actor: dict[str, Any], action: str, detail: str, *, business_id: int | None
) -> None:
    db._insert_platform_action(
        conn,
        actor.get("id"),
        actor.get("email", ""),
        business_id,
        action,
        detail[:400],
        actor.get("ip", ""),
    )


def _operation_lookup(
    conn: Any, business_id: int | None, operation_type: str, idempotency_key: str, fingerprint: str
) -> dict[str, Any] | None:
    if business_id is None:
        row = conn.execute(
            """
            SELECT * FROM billing_operations
            WHERE business_id IS NULL AND operation_type = ? AND idempotency_key = ?
            """,
            (operation_type, idempotency_key),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT * FROM billing_operations
            WHERE business_id = ? AND operation_type = ? AND idempotency_key = ?
            """,
            (business_id, operation_type, idempotency_key),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    if item["request_fingerprint"] != fingerprint:
        raise BillingIdempotencyConflictError(
            "La clave de idempotencia ya fue usada con contenido distinto."
        )
    result = _json_loads(item["result_json"], {})
    if not isinstance(result, dict):
        result = {}
    result["idempotent_replay"] = True
    return result


def _operation_start(
    conn: Any,
    *,
    business_id: int | None,
    operation_type: str,
    idempotency_key: str,
    fingerprint: str,
    actor: dict[str, Any],
    at_dt: dt.datetime,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO billing_operations (
            business_id, operation_type, idempotency_key, request_fingerprint,
            result_json, actor_platform_user_id, actor_email, created_at
        ) VALUES (?, ?, ?, ?, '{}', ?, ?, ?)
        """,
        (
            business_id,
            operation_type,
            idempotency_key,
            fingerprint,
            actor.get("id"),
            actor.get("email", ""),
            _format_utc(at_dt),
        ),
    )
    return int(cursor.lastrowid)


def _operation_finish(
    conn: Any,
    op_id: int,
    result: dict[str, Any],
    *,
    resource_type: str = "",
    resource_id: int | None = None,
) -> dict[str, Any]:
    conn.execute(
        """
        UPDATE billing_operations
        SET result_json = ?, resource_type = ?, resource_id = ?
        WHERE id = ?
        """,
        (_json_dumps(result), resource_type, resource_id, op_id),
    )
    return result


def _record_event(
    conn: Any,
    *,
    business_id: int,
    event_type: str,
    idempotency_key: str,
    actor: dict[str, Any],
    occurred_at: dt.datetime,
    operation_id: int | None = None,
    subscription_id: int | None = None,
    charge_id: int | None = None,
    payment_id: int | None = None,
    amount_cents: int | None = None,
    reason: str = "",
    metadata: dict[str, Any] | None = None,
) -> int:
    meta = dict(metadata or {})
    if operation_id is not None:
        meta["operation_id"] = operation_id
    cursor = conn.execute(
        """
        INSERT INTO billing_events (
            business_id, subscription_id, charge_id, payment_id, event_type,
            idempotency_key, currency, amount_cents, reason, metadata_json,
            occurred_at, actor_platform_user_id, actor_email, actor_ip
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            business_id,
            subscription_id,
            charge_id,
            payment_id,
            event_type,
            idempotency_key,
            CURRENCY if amount_cents is not None else None,
            amount_cents,
            reason[:300],
            _json_dumps(meta),
            _format_utc(occurred_at),
            actor.get("id"),
            actor.get("email", ""),
            actor.get("ip", ""),
        ),
    )
    return int(cursor.lastrowid)


def _normalize_reference(reference: str) -> str:
    return _REFERENCE_CLEAN_RE.sub("", reference.strip().upper())


def _status_rank(status: str) -> int:
    order = {"pending": 0, "partial": 1, "paid": 2, "written_off": 3, "settled": 4, "void": 5}
    return order.get(status, 99)


def _hydrate_settings(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["initial_setup_policy_label"] = SETUP_POLICY_LABELS.get(
        item["initial_setup_policy"], item["initial_setup_policy"]
    )
    item["updated_at"] = _iso_any(item.get("updated_at"))
    return item


def _load_settings(conn: Any) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM billing_settings WHERE id = 1").fetchone()
    if not row:
        return {
            "id": 1,
            "initial_setup_policy": "direct_only",
            "initial_setup_policy_label": SETUP_POLICY_LABELS["direct_only"],
            "duplicate_window_days": 3,
            "updated_by_platform_user_id": None,
            "updated_by_email": "",
            "updated_at": None,
        }
    return _hydrate_settings(row)


def get_billing_settings() -> dict[str, Any]:
    with _read_conn() as conn:
        return _load_settings(conn)


def update_billing_settings(
    initial_setup_policy: str,
    duplicate_window_days: int,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    policy = str(initial_setup_policy or "").strip()
    if policy not in SETUP_POLICIES:
        raise BillingValidationError("Politica de costo inicial invalida.")
    if type(duplicate_window_days) is not int or not 0 <= duplicate_window_days <= 30:
        raise BillingValidationError(
            "La ventana de duplicados debe ser un entero entre 0 y 30 dias."
        )
    at_dt = _resolve_at_time(at_time)
    fingerprint = _fingerprint(
        {
            "operation_type": "update_settings",
            "initial_setup_policy": policy,
            "duplicate_window_days": duplicate_window_days,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    with _write_tx(None) as conn:
        replay = _operation_lookup(conn, None, "update_settings", key, fingerprint)
        if replay is not None:
            return replay
        previous = _load_settings(conn)
        op_id = _operation_start(
            conn,
            business_id=None,
            operation_type="update_settings",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        conn.execute(
            """
            UPDATE billing_settings
            SET initial_setup_policy = ?, duplicate_window_days = ?,
                updated_by_platform_user_id = ?, updated_by_email = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                policy,
                duplicate_window_days,
                clean_actor["id"],
                clean_actor["email"],
                _format_utc(at_dt),
            ),
        )
        updated = _load_settings(conn)
        _audit(
            conn,
            clean_actor,
            "billing_settings_updated",
            (
                f"Politica costo inicial: {previous['initial_setup_policy']} -> {policy}; "
                f"ventana duplicados: {previous['duplicate_window_days']} -> "
                f"{duplicate_window_days} dias."
            ),
            business_id=None,
        )
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "settings": updated,
            "previous_settings": previous,
        }
        _operation_finish(conn, op_id, result, resource_type="billing_settings", resource_id=1)
        return {**result, "idempotent_replay": False}


def _load_subscription_row(conn: Any, subscription_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, b.name AS business_name
        FROM business_subscriptions s
        JOIN businesses b ON b.id = s.business_id
        WHERE s.id = ?
        """,
        (subscription_id,),
    ).fetchone()
    if not row:
        raise BillingNotFoundError(SUBSCRIPTION_NOT_FOUND)
    item = dict(row)
    for field in (
        "started_at",
        "trial_starts_at",
        "trial_ends_at",
        "current_period_start",
        "current_period_end",
        "expired_at",
        "canceled_at",
        "created_at",
        "updated_at",
    ):
        item[field] = _iso_any(item.get(field))
    return item


def _subscription_business_id(subscription_id: int) -> int:
    with _read_conn() as conn:
        row = conn.execute(
            "SELECT business_id FROM business_subscriptions WHERE id = ?", (subscription_id,)
        ).fetchone()
    if not row:
        raise BillingNotFoundError(SUBSCRIPTION_NOT_FOUND)
    return int(row["business_id"])


def _hydrate_subscription_event(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["period_start"] = _iso_any(item.get("period_start"))
    item["period_end"] = _iso_any(item.get("period_end"))
    item["created_at"] = _iso_any(item.get("created_at"))
    item["features_snapshot"] = _json_loads(item.get("features_snapshot_json"), {})
    item["applied_rules"] = _json_loads(item.get("applied_rules_json"), [])
    item["metadata"] = _json_loads(item.get("metadata_json"), {})
    item["effective_price_cents"] = int(item.get("effective_price_cents") or 0)
    item["effective_setup_fee_cents"] = int(item.get("effective_setup_fee_cents") or 0)
    return item


def _load_subscription_events(conn: Any, subscription_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM subscription_events WHERE subscription_id = ? ORDER BY id ASC",
        (subscription_id,),
    ).fetchall()
    return [_hydrate_subscription_event(row) for row in rows]


def _load_subscription_event(
    conn: Any, subscription_id: int, event_id: int, business_id: int
) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT * FROM subscription_events
        WHERE id = ? AND subscription_id = ? AND business_id = ?
        """,
        (event_id, subscription_id, business_id),
    ).fetchone()
    if not row:
        raise BillingNotFoundError("Evento contractual no encontrado para la suscripcion.")
    return _hydrate_subscription_event(row)


def _event_opens_paid_period(event: dict[str, Any]) -> bool:
    event_type = event["event_type"]
    to_status = event.get("to_commercial_status")
    from_status = event.get("from_commercial_status")
    if event_type == "created":
        return to_status == "active"
    if event_type in ("renewed", "reactivated"):
        return to_status == "active"
    if event_type == "plan_changed":
        return to_status == "active" and from_status != "trialing"
    return False


def _is_setup_trigger(event: dict[str, Any], policy: str) -> bool:
    if policy == "waived":
        return False
    if event["event_type"] == "created" and event.get("to_commercial_status") == "active":
        return True
    return bool(
        policy == "direct_and_trial"
        and event["event_type"] == "renewed"
        and event.get("from_commercial_status") == "trialing"
        and event.get("to_commercial_status") == "active"
    )


def _cancel_reference(
    sub: dict[str, Any], events: list[dict[str, Any]]
) -> tuple[int, dt.datetime] | None:
    cancel_event = next((e for e in events if e["event_type"] == "canceled"), None)
    canceled_at_raw = sub.get("canceled_at")
    if cancel_event is not None:
        canceled_at = _to_datetime(canceled_at_raw or cancel_event.get("created_at"))
        if canceled_at is not None:
            return int(cancel_event["id"]), canceled_at
    if canceled_at_raw:
        canceled_at = _to_datetime(canceled_at_raw)
        if canceled_at is not None:
            return 0, canceled_at
    return None


def _event_blocked_by_cancel(
    sub: dict[str, Any], events: list[dict[str, Any]], event: dict[str, Any]
) -> bool:
    ref = _cancel_reference(sub, events)
    if ref is None:
        return False
    cancel_event_id, canceled_at = ref
    period_start = _to_datetime(event.get("period_start"))
    if cancel_event_id and int(event["id"]) > cancel_event_id:
        return True
    if period_start is not None and period_start >= canceled_at:
        return True
    return False


def _load_charges_for_eligibility(
    conn: Any, business_id: int, subscription_id: int
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, subscription_id, source_subscription_event_id, charge_type, status,
               period_start, period_end, amount_cents
        FROM billing_charges
        WHERE business_id = ? AND subscription_id = ?
        ORDER BY id ASC
        """,
        (business_id, subscription_id),
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["period_start"] = _iso_any(item.get("period_start"))
        item["period_end"] = _iso_any(item.get("period_end"))
        items.append(item)
    return items


def _setup_trigger_candidates(events: list[dict[str, Any]], policy: str) -> list[dict[str, Any]]:
    return [event for event in events if _is_setup_trigger(event, policy)]


def _evaluate_setup_eligibility(
    sub: dict[str, Any],
    events: list[dict[str, Any]],
    charges: list[dict[str, Any]],
    decision: dict[str, Any] | None,
    policy: str,
) -> dict[str, Any]:
    setup_charges = [c for c in charges if c["charge_type"] == "initial_setup"]
    if decision:
        item = {
            "status": "decided",
            "outcome": decision["outcome"],
            "waived_reason": decision.get("waived_reason"),
            "policy_value": decision.get("policy_value"),
            "amount_cents": int(decision.get("amount_cents") or 0),
            "decision_id": decision.get("id"),
            "charge_id": decision.get("charge_id"),
            "trigger_event_id": decision.get("trigger_event_id"),
            "reason": decision.get("reason") or "",
            "charge_status": setup_charges[0]["status"] if setup_charges else None,
        }
        return item
    triggers = _setup_trigger_candidates(events, policy)
    eligible_triggers = [e for e in triggers if not _event_blocked_by_cancel(sub, events, e)]
    base = {
        "policy_value": policy,
        "decision_id": None,
        "charge_id": None,
        "outcome": None,
        "waived_reason": None,
        "reason": "",
        "charge_status": None,
    }
    if policy == "waived":
        return {
            **base,
            "status": "pending",
            "can_decide": True,
            "trigger_event_id": None,
            "amount_cents": 0,
            "suggested_outcome": "waived",
            "suggested_reason": "policy_waived",
        }
    if eligible_triggers:
        trigger = eligible_triggers[0]
        amount = int(trigger.get("effective_setup_fee_cents") or 0)
        return {
            **base,
            "status": "pending",
            "can_decide": True,
            "trigger_event_id": int(trigger["id"]),
            "amount_cents": amount,
            "suggested_outcome": "charged" if amount > 0 else "waived",
            "suggested_reason": None if amount > 0 else "contract_zero",
        }
    if triggers:
        return {
            **base,
            "status": "not_applicable",
            "can_decide": False,
            "trigger_event_id": int(triggers[0]["id"]),
            "amount_cents": int(triggers[0].get("effective_setup_fee_cents") or 0),
            "suggested_reason": "canceled_before_trigger",
        }
    return {
        **base,
        "status": "not_applicable",
        "can_decide": False,
        "trigger_event_id": None,
        "amount_cents": 0,
        "suggested_reason": "no_setup_trigger",
    }


def _load_setup_decision(conn: Any, subscription_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM billing_setup_fee_decisions WHERE subscription_id = ?", (subscription_id,)
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["created_at"] = _iso_any(item.get("created_at"))
    item["amount_cents"] = int(item.get("amount_cents") or 0)
    return item


def _evaluate_periods_for_events(
    sub: dict[str, Any], events: list[dict[str, Any]], charges: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    period_charges = [c for c in charges if c["charge_type"] == "period"]
    result: list[dict[str, Any]] = []
    for event in events:
        period_start = event.get("period_start")
        period_end = event.get("period_end")
        start_dt = _to_datetime(period_start)
        end_dt = _to_datetime(period_end)
        existing = next(
            (
                c
                for c in period_charges
                if c.get("source_subscription_event_id") == event["id"]
                or (
                    c.get("period_start") == period_start
                    and c.get("period_end") == period_end
                    and period_start is not None
                )
            ),
            None,
        )
        base: dict[str, Any] = {
            "event_id": int(event["id"]),
            "event_type": event["event_type"],
            "from_commercial_status": event.get("from_commercial_status"),
            "to_commercial_status": event.get("to_commercial_status"),
            "period_start": period_start,
            "period_end": period_end,
            "effective_price_cents": int(event.get("effective_price_cents") or 0),
            "effective_setup_fee_cents": int(event.get("effective_setup_fee_cents") or 0),
            "plan_version_id": event.get("plan_version_id"),
            "event_created_at": event.get("created_at"),
            "charge_id": None,
            "charge_status": None,
            "state": "not_eligible",
            "reason": None,
            "overlap_charge_ids": [],
        }
        if existing:
            base.update(
                {
                    "state": "charged",
                    "reason": "already_charged",
                    "charge_id": int(existing["id"]),
                    "charge_status": existing["status"],
                }
            )
            result.append(base)
            continue
        reason = _period_ineligibility_reason(sub, events, event, start_dt, end_dt)
        if reason:
            base["reason"] = reason
            result.append(base)
            continue
        overlaps = _period_overlap_ids(period_charges, start_dt, end_dt)
        if overlaps:
            base["reason"] = "overlap"
            base["overlap_charge_ids"] = overlaps
            result.append(base)
            continue
        base["state"] = "eligible"
        base["reason"] = "eligible"
        result.append(base)
    return result


def _period_ineligibility_reason(
    sub: dict[str, Any],
    events: list[dict[str, Any]],
    event: dict[str, Any],
    start_dt: dt.datetime | None,
    end_dt: dt.datetime | None,
) -> str | None:
    if not _event_opens_paid_period(event):
        is_trial = event.get("to_commercial_status") == "trialing" or (
            event["event_type"] == "plan_changed"
            and event.get("from_commercial_status") == "trialing"
        )
        return "trial" if is_trial else "no_paid_event"
    if start_dt is None or end_dt is None or end_dt <= start_dt:
        return "no_paid_event"
    if _event_blocked_by_cancel(sub, events, event):
        return "canceled"
    if int(event.get("effective_price_cents") or 0) <= 0:
        return "zero_price"
    return None


def _period_overlap_ids(
    period_charges: list[dict[str, Any]], start_dt: dt.datetime | None, end_dt: dt.datetime | None
) -> list[int]:
    if start_dt is None or end_dt is None:
        return []
    overlaps = []
    for charge in period_charges:
        if charge["status"] == "void":
            continue
        other_start = _to_datetime(charge.get("period_start"))
        other_end = _to_datetime(charge.get("period_end"))
        if other_start is None or other_end is None:
            continue
        if start_dt < other_end and end_dt > other_start:
            overlaps.append(int(charge["id"]))
    return overlaps


def get_charge_eligibility(
    subscription_id: int, at_time: dt.datetime | str | None = None
) -> dict[str, Any]:
    with _read_conn() as conn:
        sub = _load_subscription_row(conn, subscription_id)
        events = _load_subscription_events(conn, subscription_id)
        charges = _load_charges_for_eligibility(conn, sub["business_id"], subscription_id)
        decision = _load_setup_decision(conn, subscription_id)
        settings = _load_settings(conn)
        periods = _evaluate_periods_for_events(sub, events, charges)
        setup = _evaluate_setup_eligibility(
            sub, events, charges, decision, settings["initial_setup_policy"]
        )
    return {
        "subscription_id": int(subscription_id),
        "business_id": int(sub["business_id"]),
        "commercial_status": sub["commercial_status"],
        "generated_at": _format_utc(_resolve_at_time(at_time)),
        "periods": periods,
        "eligible_periods": [p for p in periods if p["state"] == "eligible"],
        "setup_decision": setup,
        "settings": settings,
    }


def list_billable_periods(
    subscription_id: int, at_time: dt.datetime | str | None = None
) -> list[dict[str, Any]]:
    return get_charge_eligibility(subscription_id, at_time=at_time)["periods"]


def _charge_applied_cents(conn: Any, business_id: int, charge_id: int) -> int:
    row = conn.execute(
        """
        SELECT COALESCE(SUM(a.amount_cents), 0) AS total
        FROM billing_payment_allocations a
        JOIN billing_payments p ON p.id = a.payment_id AND p.business_id = a.business_id
        WHERE a.business_id = ? AND a.charge_id = ? AND p.status = 'confirmed'
        """,
        (business_id, charge_id),
    ).fetchone()
    return int(row["total"] or 0)


def _charge_written_off_cents(conn: Any, business_id: int, charge_id: int) -> int:
    row = conn.execute(
        """
        SELECT COALESCE(SUM(amount_cents), 0) AS total
        FROM billing_charge_adjustments
        WHERE business_id = ? AND charge_id = ?
        """,
        (business_id, charge_id),
    ).fetchone()
    return int(row["total"] or 0)


def _hydrate_charge_row(
    conn: Any, row: Any, *, as_of: dt.datetime, include_business: bool = True
) -> dict[str, Any]:
    item = dict(row)
    if "business_name" not in item and include_business:
        business = conn.execute(
            "SELECT name, slug FROM businesses WHERE id = ?", (item["business_id"],)
        ).fetchone()
        if business:
            item["business_name"] = business["name"]
            item["business_slug"] = business["slug"]
    charge_id = int(item["id"])
    business_id = int(item["business_id"])
    amount = int(item["amount_cents"])
    applied = _charge_applied_cents(conn, business_id, charge_id)
    written_off = _charge_written_off_cents(conn, business_id, charge_id)
    outstanding = max(0, amount - applied - written_off)
    is_void = item["status"] == "void"
    due_dt = _to_datetime(item.get("due_at"))
    if is_void:
        outstanding = 0
    item["amount_cents"] = amount
    item["paid_applied_cents"] = applied
    item["written_off_cents"] = written_off
    item["outstanding_cents"] = outstanding
    item["is_void"] = is_void
    item["is_overdue"] = bool(
        not is_void and outstanding > 0 and due_dt is not None and due_dt < as_of
    )
    for field in (
        "period_start",
        "period_end",
        "service_started_at",
        "due_at",
        "created_at",
        "updated_at",
        "voided_at",
    ):
        item[field] = _iso_any(item.get(field))
    item["source_snapshot"] = _json_loads(item.get("source_snapshot_json"), {})
    item["charge_type_label"] = CHARGE_TYPE_LABELS.get(item["charge_type"], item["charge_type"])
    item["status_label"] = CHARGE_STATUS_LABELS.get(item["status"], item["status"])
    item["amount_formatted"] = plans_svc.format_cents_ars(amount)
    item["paid_applied_formatted"] = plans_svc.format_cents_ars(applied)
    item["written_off_formatted"] = plans_svc.format_cents_ars(written_off)
    item["outstanding_formatted"] = plans_svc.format_cents_ars(outstanding)
    item["overdue_label"] = "Vencido" if item["is_overdue"] else "No vencido"
    return item


def _fetch_charge_row(conn: Any, charge_id: int) -> Any:
    row = conn.execute(
        """
        SELECT c.*, b.name AS business_name, b.slug AS business_slug
        FROM billing_charges c
        JOIN businesses b ON b.id = c.business_id
        WHERE c.id = ?
        """,
        (charge_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def _hydrate_events_for(
    conn: Any, business_id: int, *, charge_id: int | None = None, payment_id: int | None = None
) -> list[dict[str, Any]]:
    if charge_id is not None:
        rows = conn.execute(
            """
            SELECT * FROM billing_events
            WHERE business_id = ? AND charge_id = ?
            ORDER BY id DESC
            """,
            (business_id, charge_id),
        ).fetchall()
    elif payment_id is not None:
        rows = conn.execute(
            """
            SELECT * FROM billing_events
            WHERE business_id = ? AND payment_id = ?
            ORDER BY id DESC
            """,
            (business_id, payment_id),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM billing_events WHERE business_id = ? ORDER BY id DESC", (business_id,)
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["occurred_at"] = _iso_any(item.get("occurred_at"))
        item["amount_cents"] = (
            int(item["amount_cents"]) if item.get("amount_cents") is not None else None
        )
        item["amount_formatted"] = (
            plans_svc.format_cents_ars(item["amount_cents"])
            if item["amount_cents"] is not None
            else ""
        )
        item["metadata"] = _json_loads(item.get("metadata_json"), {})
        item["event_type_label"] = EVENT_TYPE_LABELS.get(item["event_type"], item["event_type"])
        items.append(item)
    return items


def _charge_list_query(
    conn: Any, filters: dict[str, Any], *, as_of: dt.datetime
) -> list[dict[str, Any]]:
    where: list[str] = []
    params: list[Any] = []
    if filters.get("business_id") not in (None, ""):
        where.append("c.business_id = ?")
        params.append(int(filters["business_id"]))
    if filters.get("subscription_id") not in (None, ""):
        where.append("c.subscription_id = ?")
        params.append(int(filters["subscription_id"]))
    if filters.get("status"):
        where.append("c.status = ?")
        params.append(str(filters["status"]).strip())
    if filters.get("charge_type"):
        where.append("c.charge_type = ?")
        params.append(str(filters["charge_type"]).strip())
    if filters.get("due_from"):
        parsed = _parse_utc(filters["due_from"], "Vencimiento desde")
        where.append("c.due_at >= ?")
        params.append(_format_utc(parsed))
    if filters.get("due_to"):
        parsed = _parse_utc(filters["due_to"], "Vencimiento hasta")
        where.append("c.due_at <= ?")
        params.append(_format_utc(parsed))
    if filters.get("business_q"):
        pattern = f"%{str(filters['business_q']).strip()}%"
        where.append("(b.name LIKE ? OR CAST(b.id AS TEXT) LIKE ?)")
        params.extend([pattern, pattern])
    sql = """
        SELECT c.*, b.name AS business_name, b.slug AS business_slug
        FROM billing_charges c
        JOIN businesses b ON b.id = c.business_id
    """
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY c.due_at ASC, c.id DESC"
    if filters.get("limit") not in (None, ""):
        sql += " LIMIT ?"
        params.append(int(filters["limit"]))
    rows = conn.execute(sql, tuple(params)).fetchall()
    items = [_hydrate_charge_row(conn, row, as_of=as_of) for row in rows]
    overdue_filter = filters.get("overdue")
    if overdue_filter not in (None, "", "any"):
        want_overdue = overdue_filter in (True, "1", "true", "yes", "si", "SI")
        items = [item for item in items if item["is_overdue"] is want_overdue]
    return items


def list_charges(
    filters: dict[str, Any] | None = None, as_of: dt.datetime | str | None = None
) -> list[dict[str, Any]]:
    clean = dict(filters or {})
    as_of_dt = _resolve_at_time(as_of)
    with _read_conn() as conn:
        return _charge_list_query(conn, clean, as_of=as_of_dt)


def _hydrate_charge_allocations(
    conn: Any, business_id: int, charge_id: int
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT a.*, p.status AS payment_status, p.method AS payment_method,
               p.paid_at AS payment_paid_at, p.external_reference AS payment_reference,
               p.confirmation_mode AS payment_confirmation_mode
        FROM billing_payment_allocations a
        JOIN billing_payments p ON p.id = a.payment_id AND p.business_id = a.business_id
        WHERE a.business_id = ? AND a.charge_id = ?
        ORDER BY a.id ASC
        """,
        (business_id, charge_id),
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["created_at"] = _iso_any(item.get("created_at"))
        item["payment_paid_at"] = _iso_any(item.get("payment_paid_at"))
        item["amount_cents"] = int(item["amount_cents"])
        item["amount_formatted"] = plans_svc.format_cents_ars(item["amount_cents"])
        items.append(item)
    return items


def _hydrate_charge_adjustments(
    conn: Any, business_id: int, charge_id: int
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM billing_charge_adjustments
        WHERE business_id = ? AND charge_id = ?
        ORDER BY id ASC
        """,
        (business_id, charge_id),
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["created_at"] = _iso_any(item.get("created_at"))
        item["amount_cents"] = int(item["amount_cents"])
        item["amount_formatted"] = plans_svc.format_cents_ars(item["amount_cents"])
        items.append(item)
    return items


def get_charge_detail(
    charge_id: int, as_of: dt.datetime | str | None = None
) -> dict[str, Any] | None:
    as_of_dt = _resolve_at_time(as_of)
    with _read_conn() as conn:
        row = _fetch_charge_row(conn, charge_id)
        if not row:
            return None
        item = _hydrate_charge_row(conn, row, as_of=as_of_dt)
        business_id = int(item["business_id"])
        item["allocations"] = _hydrate_charge_allocations(conn, business_id, charge_id)
        item["adjustments"] = _hydrate_charge_adjustments(conn, business_id, charge_id)
        item["events"] = _hydrate_events_for(conn, business_id, charge_id=charge_id)
        item["as_of"] = _format_utc(as_of_dt)
        if item.get("subscription_id"):
            sub = conn.execute(
                "SELECT id, commercial_status, plan_code_snapshot, plan_name_snapshot FROM business_subscriptions WHERE id = ? AND business_id = ?",
                (item["subscription_id"], business_id),
            ).fetchone()
            item["subscription"] = dict(sub) if sub else None
        else:
            item["subscription"] = None
        return item


def _plan_snapshot_for_event(
    conn: Any, event: dict[str, Any], sub: dict[str, Any]
) -> dict[str, Any]:
    plan_version_id = event.get("plan_version_id") or sub.get("plan_version_id")
    row = conn.execute(
        """
        SELECT p.code AS plan_code, p.name AS plan_name,
               v.version_number, v.billing_period
        FROM commercial_plan_versions v
        JOIN commercial_plans p ON p.id = v.plan_id
        WHERE v.id = ?
        """,
        (plan_version_id,),
    ).fetchone()
    if row:
        return dict(row)
    return {
        "plan_code": sub.get("plan_code_snapshot") or "",
        "plan_name": sub.get("plan_name_snapshot") or "",
        "version_number": sub.get("version_number_snapshot"),
        "billing_period": event.get("billing_period") or sub.get("billing_period"),
    }


def _source_snapshot(event: dict[str, Any]) -> str:
    snapshot = {
        "event_id": int(event["id"]),
        "event_type": event["event_type"],
        "event_created_at": event.get("created_at"),
        "from_commercial_status": event.get("from_commercial_status"),
        "to_commercial_status": event.get("to_commercial_status"),
        "plan_version_id": event.get("plan_version_id"),
        "currency": event.get("currency") or CURRENCY,
        "billing_period": event.get("billing_period"),
        "effective_price_cents": int(event.get("effective_price_cents") or 0),
        "effective_setup_fee_cents": int(event.get("effective_setup_fee_cents") or 0),
        "features": event.get("features_snapshot") or {},
        "applied_rules": event.get("applied_rules") or [],
    }
    return _json_dumps(snapshot)


@dataclass(frozen=True, kw_only=True)
class _ChargeInsert:
    business_id: int
    subscription_id: int | None
    source_subscription_event_id: int | None
    charge_type: str
    amount_cents: int
    plan_version_id: int | None
    plan_code_snapshot: str
    plan_name_snapshot: str
    version_number_snapshot: int | None
    billing_period: str | None
    source_snapshot_json: str
    period_start: str | None
    period_end: str | None
    service_started_at: str | None
    due_at: str
    reason: str
    idempotency_key: str
    actor: dict[str, Any]
    at_dt: dt.datetime


def _insert_charge(conn: Any, data: _ChargeInsert) -> int:
    cursor = conn.execute(
        """
        INSERT INTO billing_charges (
            business_id, subscription_id, source_subscription_event_id,
            charge_type, status, currency, amount_cents, plan_version_id,
            plan_code_snapshot, plan_name_snapshot, version_number_snapshot,
            billing_period, source_snapshot_json, period_start, period_end,
            service_started_at, due_at, reason, idempotency_key,
            created_at, updated_at, created_by_platform_user_id, created_by_email
        ) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data.business_id,
            data.subscription_id,
            data.source_subscription_event_id,
            data.charge_type,
            CURRENCY,
            data.amount_cents,
            data.plan_version_id,
            data.plan_code_snapshot,
            data.plan_name_snapshot,
            data.version_number_snapshot,
            data.billing_period,
            data.source_snapshot_json,
            data.period_start,
            data.period_end,
            data.service_started_at,
            data.due_at,
            data.reason,
            data.idempotency_key,
            _format_utc(data.at_dt),
            _format_utc(data.at_dt),
            data.actor.get("id"),
            data.actor.get("email", ""),
        ),
    )
    return int(cursor.lastrowid)


def _clean_business_id(value: Any, label: str = "Comercio") -> int:
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        if parsed > 0:
            return parsed
    raise BillingValidationError(f"{label}: identificador invalido.")


def _load_business_row(conn: Any, business_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id, name, slug, active FROM businesses WHERE id = ?", (business_id,)
    ).fetchone()
    if not row:
        raise BillingNotFoundError("Comercio no encontrado.")
    return dict(row)


def _hydrate_decision(decision: dict[str, Any] | None) -> dict[str, Any] | None:
    if not decision:
        return None
    item = dict(decision)
    item["amount_cents"] = int(item.get("amount_cents") or 0)
    item["amount_formatted"] = plans_svc.format_cents_ars(item["amount_cents"])
    item["outcome_label"] = "Cobrado" if item.get("outcome") == "charged" else "Bonificado"
    reason = item.get("waived_reason")
    item["waived_reason_label"] = WAIVED_REASON_LABELS.get(str(reason), str(reason or ""))
    item["created_at"] = _iso_any(item.get("created_at"))
    return item


def _record_charge_created(
    conn: Any,
    *,
    business_id: int,
    subscription_id: int | None,
    charge_id: int,
    charge_type: str,
    amount_cents: int,
    actor: dict[str, Any],
    at_dt: dt.datetime,
    operation_id: int,
    ref: str,
) -> None:
    _record_event(
        conn,
        business_id=business_id,
        event_type="charge_issued",
        idempotency_key=f"{ref}:charge-issued:{charge_id}",
        actor=actor,
        occurred_at=at_dt,
        operation_id=operation_id,
        subscription_id=subscription_id,
        charge_id=charge_id,
        amount_cents=amount_cents,
        metadata={"charge_type": charge_type},
    )
    _record_event(
        conn,
        business_id=business_id,
        event_type="charge_status_changed",
        idempotency_key=f"{ref}:charge-status:{charge_id}:initial",
        actor=actor,
        occurred_at=at_dt,
        operation_id=operation_id,
        subscription_id=subscription_id,
        charge_id=charge_id,
        amount_cents=amount_cents,
        metadata={
            "charge_type": charge_type,
            "from_status": None,
            "to_status": "pending",
            "initial": True,
        },
    )
    _audit(
        conn,
        actor,
        "billing_charge_issued",
        f"Cargo #{charge_id} emitido ({charge_type}) por {plans_svc.format_cents_ars(amount_cents)}.",
        business_id=business_id,
    )


def _create_setup_decision(
    conn: Any,
    *,
    sub: dict[str, Any],
    trigger_event: dict[str, Any] | None,
    outcome: str,
    waived_reason: str | None,
    policy: str,
    amount_cents: int,
    charge_id: int | None,
    reason: str,
    actor: dict[str, Any],
    at_dt: dt.datetime,
    operation_id: int,
    ref: str,
) -> dict[str, Any]:
    business_id = int(sub["business_id"])
    cursor = conn.execute(
        """
        INSERT INTO billing_setup_fee_decisions (
            business_id, subscription_id, trigger_event_id, outcome, waived_reason,
            policy_value, amount_cents, charge_id, reason, idempotency_key,
            decided_by_platform_user_id, decided_by_email, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            business_id,
            sub["id"],
            trigger_event["id"] if trigger_event else None,
            outcome,
            waived_reason,
            policy,
            amount_cents,
            charge_id,
            reason,
            f"{ref}:setup-decision",
            actor.get("id"),
            actor.get("email", ""),
            _format_utc(at_dt),
        ),
    )
    decision_id = int(cursor.lastrowid)
    _record_event(
        conn,
        business_id=business_id,
        event_type="setup_fee_decided",
        idempotency_key=f"{ref}:setup-fee-decided",
        actor=actor,
        occurred_at=at_dt,
        operation_id=operation_id,
        subscription_id=int(sub["id"]),
        charge_id=charge_id,
        amount_cents=amount_cents,
        reason=reason,
        metadata={
            "decision_id": decision_id,
            "outcome": outcome,
            "waived_reason": waived_reason,
            "policy_value": policy,
        },
    )
    _audit(
        conn,
        actor,
        "billing_setup_fee_decided",
        (
            f"Suscripcion #{sub['id']}: costo inicial {outcome}"
            f"{'/' + str(waived_reason) if waived_reason else ''} por "
            f"{plans_svc.format_cents_ars(amount_cents)}."
        ),
        business_id=business_id,
    )
    decision = _load_setup_decision(conn, int(sub["id"]))
    assert decision is not None
    return decision


def _setup_policy_waiver(
    conn: Any,
    *,
    sub: dict[str, Any],
    event: dict[str, Any] | None,
    policy: str,
    waived_reason: str,
    amount: int,
    actor: dict[str, Any],
    at_dt: dt.datetime,
    operation_id: int,
    ref: str,
) -> dict[str, Any]:
    decision = _create_setup_decision(
        conn,
        sub=sub,
        trigger_event=event,
        outcome="waived",
        waived_reason=waived_reason,
        policy=policy,
        amount_cents=amount,
        charge_id=None,
        reason="",
        actor=actor,
        at_dt=at_dt,
        operation_id=operation_id,
        ref=ref,
    )
    return _hydrate_decision(decision) or {}


def _charge_setup_for_trigger(
    conn: Any,
    *,
    sub: dict[str, Any],
    event: dict[str, Any],
    policy: str,
    actor: dict[str, Any],
    at_dt: dt.datetime,
    operation_id: int,
    ref: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
    amount = int(event.get("effective_setup_fee_cents") or 0)
    if amount <= 0:
        decision = _setup_policy_waiver(
            conn,
            sub=sub,
            event=event,
            policy=policy,
            waived_reason="contract_zero",
            amount=0,
            actor=actor,
            at_dt=at_dt,
            operation_id=operation_id,
            ref=ref,
        )
        return decision, None, False
    if not event.get("period_start"):
        raise BillingConflictError(
            "El evento habilitante no tiene fecha de inicio de servicio.",
            code="missing_service_start",
        )
    plan = _plan_snapshot_for_event(conn, event, sub)
    charge_id = _insert_charge(
        conn,
        _ChargeInsert(
            business_id=int(sub["business_id"]),
            subscription_id=int(sub["id"]),
            source_subscription_event_id=int(event["id"]),
            charge_type="initial_setup",
            amount_cents=amount,
            plan_version_id=int(event.get("plan_version_id") or sub["plan_version_id"]),
            plan_code_snapshot=str(plan.get("plan_code") or ""),
            plan_name_snapshot=str(plan.get("plan_name") or ""),
            version_number_snapshot=plan.get("version_number"),
            billing_period=plan.get("billing_period"),
            source_snapshot_json=_source_snapshot(event),
            period_start=None,
            period_end=None,
            service_started_at=_iso_any(event.get("period_start")),
            due_at=str(_iso_any(event.get("period_start"))),
            reason="",
            idempotency_key=f"{ref}:setup-charge",
            actor=actor,
            at_dt=at_dt,
        ),
    )
    _record_charge_created(
        conn,
        business_id=int(sub["business_id"]),
        subscription_id=int(sub["id"]),
        charge_id=charge_id,
        charge_type="initial_setup",
        amount_cents=amount,
        actor=actor,
        at_dt=at_dt,
        operation_id=operation_id,
        ref=ref,
    )
    decision = _create_setup_decision(
        conn,
        sub=sub,
        trigger_event=event,
        outcome="charged",
        waived_reason=None,
        policy=policy,
        amount_cents=amount,
        charge_id=charge_id,
        reason="",
        actor=actor,
        at_dt=at_dt,
        operation_id=operation_id,
        ref=ref,
    )
    row = _fetch_charge_row(conn, charge_id)
    setup_charge = _hydrate_charge_row(conn, row, as_of=at_dt) if row else None
    return _hydrate_decision(decision), setup_charge, False


def _setup_waiver_reason(policy: str, event: dict[str, Any]) -> str:
    if policy == "waived":
        return "policy_waived"
    is_trial_conversion = (
        policy == "direct_only"
        and event.get("event_type") == "renewed"
        and event.get("from_commercial_status") == "trialing"
    )
    return (
        "trial_not_included"
        if is_trial_conversion or policy != "direct_only"
        else "policy_direct_only"
    )


def _maybe_decide_setup(
    conn: Any,
    *,
    sub: dict[str, Any],
    events: list[dict[str, Any]],
    charges: list[dict[str, Any]],
    settings: dict[str, Any],
    chosen_event: dict[str, Any],
    actor: dict[str, Any],
    at_dt: dt.datetime,
    operation_id: int,
    ref: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
    existing = _load_setup_decision(conn, int(sub["id"]))
    if existing:
        return _hydrate_decision(existing), None, False
    policy = settings["initial_setup_policy"]
    if policy == "waived":
        decision = _setup_policy_waiver(
            conn,
            sub=sub,
            event=None,
            policy=policy,
            waived_reason="policy_waived",
            amount=0,
            actor=actor,
            at_dt=at_dt,
            operation_id=operation_id,
            ref=ref,
        )
        return decision, None, False
    eligibility = _evaluate_setup_eligibility(sub, events, charges, None, policy)
    if eligibility["status"] == "pending":
        if eligibility.get("trigger_event_id") != int(chosen_event["id"]):
            return None, None, True
        return _charge_setup_for_trigger(
            conn,
            sub=sub,
            event=chosen_event,
            policy=policy,
            actor=actor,
            at_dt=at_dt,
            operation_id=operation_id,
            ref=ref,
        )
    if eligibility["status"] == "not_applicable":
        if not _event_opens_paid_period(chosen_event):
            return None, None, False
        if _event_blocked_by_cancel(sub, events, chosen_event):
            return None, None, False
        decision = _setup_policy_waiver(
            conn,
            sub=sub,
            event=chosen_event,
            policy=policy,
            waived_reason=_setup_waiver_reason(policy, chosen_event),
            amount=int(chosen_event.get("effective_setup_fee_cents") or 0),
            actor=actor,
            at_dt=at_dt,
            operation_id=operation_id,
            ref=ref,
        )
        return decision, None, False
    return None, None, True


def _issue_charges_work(
    conn: Any,
    *,
    sub: dict[str, Any],
    events: list[dict[str, Any]],
    event: dict[str, Any],
    settings: dict[str, Any],
    actor: dict[str, Any],
    at_dt: dt.datetime,
    operation_id: int,
    ref: str,
) -> dict[str, Any]:
    business_id = int(sub["business_id"])
    raw_charges = _load_charges_for_eligibility(conn, business_id, int(sub["id"]))
    periods = _evaluate_periods_for_events(sub, events, raw_charges)
    chosen = next((p for p in periods if p["event_id"] == int(event["id"])), None)
    if chosen is None or chosen["state"] != "eligible":
        reason = chosen["reason"] if chosen else "no_paid_event"
        code = "already_charged" if chosen and chosen["state"] == "charged" else str(reason)
        details = {"event_id": int(event["id"]), "eligibility": chosen}
        raise BillingConflictError(
            f"El evento contractual no es elegible para emitir cargo ({reason}).",
            code=code,
            details=details,
        )
    price_cents = int(event.get("effective_price_cents") or 0)
    plan = _plan_snapshot_for_event(conn, event, sub)
    try:
        period_charge_id = _insert_charge(
            conn,
            _ChargeInsert(
                business_id=business_id,
                subscription_id=int(sub["id"]),
                source_subscription_event_id=int(event["id"]),
                charge_type="period",
                amount_cents=price_cents,
                plan_version_id=int(event.get("plan_version_id") or sub["plan_version_id"]),
                plan_code_snapshot=str(plan.get("plan_code") or ""),
                plan_name_snapshot=str(plan.get("plan_name") or ""),
                version_number_snapshot=plan.get("version_number"),
                billing_period=plan.get("billing_period"),
                source_snapshot_json=_source_snapshot(event),
                period_start=_iso_any(event.get("period_start")),
                period_end=_iso_any(event.get("period_end")),
                service_started_at=None,
                due_at=str(_iso_any(event.get("period_start"))),
                reason="",
                idempotency_key=f"{ref}:period-charge",
                actor=actor,
                at_dt=at_dt,
            ),
        )
    except Exception as exc:
        if _is_unique_error(exc):
            raise BillingConflictError(
                "El periodo contractual ya fue cargado.", code="already_charged"
            ) from exc
        raise
    _record_charge_created(
        conn,
        business_id=business_id,
        subscription_id=int(sub["id"]),
        charge_id=period_charge_id,
        charge_type="period",
        amount_cents=price_cents,
        actor=actor,
        at_dt=at_dt,
        operation_id=operation_id,
        ref=ref,
    )
    raw_charges.append(
        {
            "id": period_charge_id,
            "subscription_id": int(sub["id"]),
            "source_subscription_event_id": int(event["id"]),
            "charge_type": "period",
            "status": "pending",
            "period_start": _iso_any(event.get("period_start")),
            "period_end": _iso_any(event.get("period_end")),
            "amount_cents": price_cents,
        }
    )
    setup_decision, setup_charge, setup_pending = _maybe_decide_setup(
        conn,
        sub=sub,
        events=events,
        charges=raw_charges,
        settings=settings,
        chosen_event=event,
        actor=actor,
        at_dt=at_dt,
        operation_id=operation_id,
        ref=ref,
    )
    period_row = _fetch_charge_row(conn, period_charge_id)
    assert period_row is not None
    period_charge = _hydrate_charge_row(conn, period_row, as_of=at_dt)
    charges = [period_charge]
    if setup_charge:
        charges.append(setup_charge)
    result = {
        "operation_id": operation_id,
        "operation_at": _format_utc(at_dt),
        "business_id": business_id,
        "subscription_id": int(sub["id"]),
        "event_id": int(event["id"]),
        "period_charge": period_charge,
        "setup_charge": setup_charge,
        "setup_decision": setup_decision,
        "setup_pending": setup_pending,
        "charges": charges,
        "created_charge_ids": [int(c["id"]) for c in charges],
    }
    return result


def issue_charges_for_subscription_event(
    subscription_id: int,
    event_id: int,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    at_dt = _resolve_at_time(at_time)
    if type(event_id) is not int:
        raise BillingValidationError("Evento contractual invalido.")
    business_id = _subscription_business_id(subscription_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "issue_charges",
            "mode": "explicit_event",
            "subscription_id": int(subscription_id),
            "event_id": event_id,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"issue_charges:{key}"
    with _write_tx(business_id) as conn:
        replay = _operation_lookup(conn, business_id, "issue_charges", key, fingerprint)
        if replay is not None:
            return replay
        sub = _load_subscription_row(conn, subscription_id)
        if int(sub["business_id"]) != business_id:
            raise BillingNotFoundError(SUBSCRIPTION_NOT_FOUND)
        event = _load_subscription_event(conn, subscription_id, event_id, business_id)
        events = _load_subscription_events(conn, subscription_id)
        settings = _load_settings(conn)
        op_id = _operation_start(
            conn,
            business_id=business_id,
            operation_type="issue_charges",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        result = _issue_charges_work(
            conn,
            sub=sub,
            events=events,
            event=event,
            settings=settings,
            actor=clean_actor,
            at_dt=at_dt,
            operation_id=op_id,
            ref=ref,
        )
        _operation_finish(
            conn,
            op_id,
            result,
            resource_type="billing_charge",
            resource_id=int(result["period_charge"]["id"]),
        )
        return {**result, "idempotent_replay": False}


def issue_charges_for_current_period(
    subscription_id: int,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    at_dt = _resolve_at_time(at_time)
    business_id = _subscription_business_id(subscription_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "issue_charges",
            "mode": "current_period",
            "subscription_id": int(subscription_id),
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"issue_charges:{key}"
    with _write_tx(business_id) as conn:
        replay = _operation_lookup(conn, business_id, "issue_charges", key, fingerprint)
        if replay is not None:
            return replay
        sub = _load_subscription_row(conn, subscription_id)
        if int(sub["business_id"]) != business_id:
            raise BillingNotFoundError(SUBSCRIPTION_NOT_FOUND)
        events = _load_subscription_events(conn, subscription_id)
        paid_events = [e for e in events if _event_opens_paid_period(e)]
        if not paid_events:
            raise BillingConflictError(
                "La suscripcion no tiene eventos que hayan abierto un periodo pago.",
                code="no_paid_event",
            )
        event = paid_events[-1]
        settings = _load_settings(conn)
        op_id = _operation_start(
            conn,
            business_id=business_id,
            operation_type="issue_charges",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        result = _issue_charges_work(
            conn,
            sub=sub,
            events=events,
            event=event,
            settings=settings,
            actor=clean_actor,
            at_dt=at_dt,
            operation_id=op_id,
            ref=ref,
        )
        _operation_finish(
            conn,
            op_id,
            result,
            resource_type="billing_charge",
            resource_id=int(result["period_charge"]["id"]),
        )
        return {**result, "idempotent_replay": False}


def waive_setup_fee(
    subscription_id: int,
    reason: str,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    clean_reason = _clean_reason(reason, "Motivo de bonificacion")
    at_dt = _resolve_at_time(at_time)
    business_id = _subscription_business_id(subscription_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "waive_setup_fee",
            "subscription_id": int(subscription_id),
            "reason": clean_reason,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"waive_setup_fee:{key}"
    with _write_tx(business_id) as conn:
        replay = _operation_lookup(conn, business_id, "waive_setup_fee", key, fingerprint)
        if replay is not None:
            return replay
        sub = _load_subscription_row(conn, subscription_id)
        if int(sub["business_id"]) != business_id:
            raise BillingNotFoundError(SUBSCRIPTION_NOT_FOUND)
        existing = _load_setup_decision(conn, subscription_id)
        if existing:
            raise BillingConflictError(
                "El costo inicial ya tiene una decision definitiva.",
                code="setup_already_decided",
                details={"decision": _hydrate_decision(existing)},
            )
        settings = _load_settings(conn)
        op_id = _operation_start(
            conn,
            business_id=business_id,
            operation_type="waive_setup_fee",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        amount = int(sub.get("effective_setup_fee_cents") or 0)
        decision = _create_setup_decision(
            conn,
            sub=sub,
            trigger_event=None,
            outcome="waived",
            waived_reason="manual_waiver",
            policy=settings["initial_setup_policy"],
            amount_cents=amount,
            charge_id=None,
            reason=clean_reason,
            actor=clean_actor,
            at_dt=at_dt,
            operation_id=op_id,
            ref=ref,
        )
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business_id,
            "subscription_id": int(subscription_id),
            "setup_decision": _hydrate_decision(decision),
            "reason": clean_reason,
        }
        _operation_finish(
            conn,
            op_id,
            result,
            resource_type="billing_setup_fee_decision",
            resource_id=int(decision["id"]),
        )
        return {**result, "idempotent_replay": False}


def _normalize_allocation_item(raw: Any) -> tuple[int, int]:
    if isinstance(raw, dict):
        charge_raw = raw.get("charge_id")
        amount_raw = raw.get("amount_cents")
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        charge_raw, amount_raw = raw
    else:
        raise BillingValidationError("Asignacion invalida.")
    charge_id = _clean_business_id(charge_raw, "Cargo")
    amount = validate_amount_cents(amount_raw, label=f"Asignacion al cargo #{charge_id}")
    return charge_id, amount


def _normalize_allocations(allocations: Any) -> list[dict[str, int]]:
    if allocations is None:
        return []
    if isinstance(allocations, (str, bytes, dict)):
        raise BillingValidationError("Las asignaciones deben ser una lista de cargos e importes.")
    try:
        raw_items = list(allocations)
    except TypeError as exc:
        raise BillingValidationError("Las asignaciones deben ser una lista.") from exc
    if len(raw_items) > MAX_ALLOCATIONS_PER_REQUEST:
        raise BillingValidationError(
            f"No se permiten mas de {MAX_ALLOCATIONS_PER_REQUEST} asignaciones por operacion."
        )
    normalized: list[dict[str, int]] = []
    seen: set[int] = set()
    for raw in raw_items:
        charge_id, amount = _normalize_allocation_item(raw)
        if charge_id in seen:
            raise BillingValidationError(
                "No se puede repetir el mismo cargo en una operacion.",
                code="duplicate_charge_in_allocations",
            )
        seen.add(charge_id)
        normalized.append({"charge_id": charge_id, "amount_cents": amount})
    normalized.sort(key=lambda item: item["charge_id"])
    return normalized


def _payment_applied_cents(conn: Any, business_id: int, payment_id: int) -> int:
    row = conn.execute(
        """
        SELECT COALESCE(SUM(amount_cents), 0) AS total
        FROM billing_payment_allocations
        WHERE business_id = ? AND payment_id = ?
        """,
        (business_id, payment_id),
    ).fetchone()
    return int(row["total"] or 0)


def _hydrate_payment_allocations(
    conn: Any, business_id: int, payment_id: int
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT a.*, c.charge_type, c.status AS charge_status, c.due_at AS charge_due_at,
               c.plan_name_snapshot, c.period_start AS charge_period_start,
               c.period_end AS charge_period_end, c.amount_cents AS charge_amount_cents
        FROM billing_payment_allocations a
        JOIN billing_charges c ON c.id = a.charge_id AND c.business_id = a.business_id
        WHERE a.business_id = ? AND a.payment_id = ?
        ORDER BY a.id ASC
        """,
        (business_id, payment_id),
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["amount_cents"] = int(item["amount_cents"])
        item["charge_amount_cents"] = int(item.get("charge_amount_cents") or 0)
        item["amount_formatted"] = plans_svc.format_cents_ars(item["amount_cents"])
        for field in ("created_at", "charge_due_at", "charge_period_start", "charge_period_end"):
            item[field] = _iso_any(item.get(field))
        items.append(item)
    return items


def _receipt_row_for_payment(conn: Any, payment_id: int) -> Any:
    return conn.execute(
        "SELECT * FROM billing_payment_receipts WHERE payment_id = ?", (payment_id,)
    ).fetchone()


def _hydrate_receipt(receipt_row: Any, payment_status: str | None = None) -> dict[str, Any]:
    item = dict(receipt_row)
    item["issued_at"] = _iso_any(item.get("issued_at"))
    item["snapshot"] = _json_loads(item.get("snapshot_json"), {})
    item["snapshot_sha256_short"] = str(item.get("snapshot_sha256") or "")[:12].upper()
    state = "voided" if payment_status == "voided" else "valid"
    item["state"] = state
    item["is_valid"] = state == "valid"
    item["state_label"] = "ANULADA" if state == "voided" else "VIGENTE"
    return item


def _hydrate_payment_row(
    conn: Any,
    row: Any,
    *,
    include_children: bool = False,
    payment_status_override: str | None = None,
) -> dict[str, Any]:
    item = dict(row)
    business_id = int(item["business_id"])
    payment_id = int(item["id"])
    amount = int(item["amount_cents"])
    allocated = _payment_applied_cents(conn, business_id, payment_id)
    credit = max(0, amount - allocated) if item["status"] == "confirmed" else 0
    for field in ("paid_at", "registered_at", "confirmed_at", "rejected_at", "voided_at"):
        item[field] = _iso_any(item.get(field))
    item["amount_cents"] = amount
    item["allocated_cents"] = allocated
    item["credit_cents"] = credit
    item["amount_formatted"] = plans_svc.format_cents_ars(amount)
    item["allocated_formatted"] = plans_svc.format_cents_ars(allocated)
    item["credit_formatted"] = plans_svc.format_cents_ars(credit)
    item["status_label"] = PAYMENT_STATUS_LABELS.get(item["status"], item["status"])
    item["method_label"] = PAYMENT_METHOD_LABELS.get(item["method"], item["method"])
    item["confirmation_mode_label"] = CONFIRMATION_MODE_LABELS.get(
        item["confirmation_mode"], item["confirmation_mode"]
    )
    item["duplicate_acknowledged"] = bool(item.get("duplicate_acknowledged"))
    item["duplicate_check"] = _json_loads(item.get("duplicate_check_json"), {})
    if include_children:
        item["allocations"] = _hydrate_payment_allocations(conn, business_id, payment_id)
        item["events"] = _hydrate_events_for(conn, business_id, payment_id=payment_id)
        receipt_row = _receipt_row_for_payment(conn, payment_id)
        status_for_receipt = payment_status_override or item["status"]
        item["receipt"] = _hydrate_receipt(receipt_row, status_for_receipt) if receipt_row else None
        business = conn.execute(
            "SELECT name, slug FROM businesses WHERE id = ?", (business_id,)
        ).fetchone()
        if business:
            item["business_name"] = business["name"]
            item["business_slug"] = business["slug"]
    return item


def _fetch_payment_row(conn: Any, payment_id: int) -> Any:
    row = conn.execute("SELECT * FROM billing_payments WHERE id = ?", (payment_id,)).fetchone()
    return dict(row) if row is not None else None


def list_payments(filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    clean = dict(filters or {})
    where: list[str] = []
    params: list[Any] = []
    if clean.get("business_id") not in (None, ""):
        where.append("p.business_id = ?")
        params.append(int(clean["business_id"]))
    if clean.get("status"):
        where.append("p.status = ?")
        params.append(str(clean["status"]).strip())
    if clean.get("method"):
        where.append("p.method = ?")
        params.append(str(clean["method"]).strip())
    if clean.get("paid_from"):
        where.append("p.paid_at >= ?")
        params.append(_format_utc(_parse_utc(clean["paid_from"], "Fecha de pago desde")))
    if clean.get("paid_to"):
        where.append("p.paid_at <= ?")
        params.append(_format_utc(_parse_utc(clean["paid_to"], "Fecha de pago hasta")))
    if clean.get("business_q"):
        pattern = f"%{str(clean['business_q']).strip()}%"
        where.append("(b.name LIKE ? OR CAST(b.id AS TEXT) LIKE ?)")
        params.extend([pattern, pattern])
    sql = """
        SELECT p.*, b.name AS business_name, b.slug AS business_slug
        FROM billing_payments p
        JOIN businesses b ON b.id = p.business_id
    """
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY p.registered_at DESC, p.id DESC"
    if clean.get("limit") not in (None, ""):
        sql += " LIMIT ?"
        params.append(int(clean["limit"]))
    with _read_conn() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        items = [_hydrate_payment_row(conn, row) for row in rows]
    if clean.get("has_credit") in (True, "1", "true", "yes"):
        items = [item for item in items if item["credit_cents"] > 0]
    if clean.get("duplicate_flagged") in (True, "1", "true", "yes"):
        items = [item for item in items if item["duplicate_acknowledged"]]
    return items


def get_payment_detail(payment_id: int) -> dict[str, Any] | None:
    with _read_conn() as conn:
        row = _fetch_payment_row(conn, payment_id)
        if not row:
            return None
        return _hydrate_payment_row(conn, row, include_children=True)


def get_payment_receipt(payment_id: int) -> dict[str, Any] | None:
    with _read_conn() as conn:
        payment = _fetch_payment_row(conn, payment_id)
        if not payment:
            return None
        receipt_row = _receipt_row_for_payment(conn, payment_id)
        if not receipt_row:
            return None
        item = _hydrate_receipt(receipt_row, payment["status"])
        item["payment_status"] = payment["status"]
        item["payment_status_label"] = PAYMENT_STATUS_LABELS.get(
            payment["status"], payment["status"]
        )
        return item


def _duplicate_candidates(
    conn: Any,
    *,
    business_id: int,
    amount_cents: int,
    paid_at: dt.datetime,
    reference: str,
    window_days: int,
    exclude_payment_id: int | None = None,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, paid_at, amount_cents, external_reference, status
        FROM billing_payments
        WHERE business_id = ? AND amount_cents = ? AND status IN ('pending', 'confirmed')
        ORDER BY id DESC
        """,
        (business_id, amount_cents),
    ).fetchall()
    normalized_new = _normalize_reference(reference)
    max_delta = dt.timedelta(days=window_days)
    candidates: list[dict[str, Any]] = []
    for raw_row in rows:
        row = dict(raw_row)
        existing_id = int(row["id"])
        if exclude_payment_id is not None and existing_id == exclude_payment_id:
            continue
        existing_paid_at = _to_datetime(row["paid_at"])
        if existing_paid_at is None:
            continue
        same_day = existing_paid_at.date() == paid_at.date()
        within_window = abs(paid_at - existing_paid_at) <= max_delta
        if not (same_day or within_window):
            continue
        existing_normalized = _normalize_reference(str(row.get("external_reference") or ""))
        strong = bool(normalized_new and existing_normalized == normalized_new)
        candidates.append(
            {
                "id": existing_id,
                "paid_at": _format_utc(existing_paid_at),
                "amount_cents": int(row["amount_cents"]),
                "amount_formatted": plans_svc.format_cents_ars(int(row["amount_cents"])),
                "external_reference": str(row.get("external_reference") or ""),
                "status": row["status"],
                "status_label": PAYMENT_STATUS_LABELS.get(row["status"], row["status"]),
                "match_type": "reference" if strong else "amount_date",
                "same_calendar_day": same_day,
            }
        )
    return candidates


def _duplicate_check_payload(
    candidates: list[dict[str, Any]],
    window_days: int,
    at_dt: dt.datetime,
    *,
    acknowledged: bool,
    reason: str,
) -> str:
    return _json_dumps(
        {
            "checked_at": _format_utc(at_dt),
            "window_days": window_days,
            "candidates": candidates,
            "acknowledged": acknowledged,
            "ack_reason": reason,
        }
    )


def _clean_payment_inputs(
    *, amount_cents: Any, paid_at: Any, method: Any, external_reference: Any, notes: Any
) -> tuple[int, dt.datetime, str, str, str]:
    amount = validate_amount_cents(amount_cents, label="Importe del pago")
    paid_dt = _parse_utc(paid_at, "Fecha del pago")
    assert paid_dt is not None
    method_clean = str(method or "").strip()
    if method_clean not in PAYMENT_METHODS:
        raise BillingValidationError(
            "Metodo de pago invalido (use efectivo, transferencia u otro).",
            code="invalid_payment_method",
        )
    reference = _clean_text(external_reference, 200, "Referencia externa")
    notes_clean = _clean_text(notes, 500, "Notas")
    return amount, paid_dt, method_clean, reference, notes_clean


def _validate_payment_allocations(
    conn: Any, *, business_id: int, payment_amount: int, allocations: list[dict[str, int]]
) -> int:
    total = 0
    for allocation in allocations:
        charge_id = allocation["charge_id"]
        amount = allocation["amount_cents"]
        row = _fetch_charge_row(conn, charge_id)
        if not row or int(row["business_id"]) != business_id:
            raise BillingNotFoundError(
                "Cargo no encontrado para el comercio.", code="charge_not_found"
            )
        if row["status"] == "void":
            raise BillingConflictError(
                f"El cargo #{charge_id} esta anulado y no admite asignaciones.", code="charge_void"
            )
        applied = _charge_applied_cents(conn, business_id, charge_id)
        written_off = _charge_written_off_cents(conn, business_id, charge_id)
        outstanding = int(row["amount_cents"]) - applied - written_off
        if amount > outstanding:
            raise BillingConflictError(
                (
                    f"La asignacion al cargo #{charge_id} supera su saldo pendiente "
                    f"({plans_svc.format_cents_ars(max(0, outstanding))})."
                ),
                code="allocation_exceeds_balance",
                details={"charge_id": charge_id, "outstanding_cents": max(0, outstanding)},
            )
        total += amount
    if total > payment_amount:
        raise BillingConflictError(
            "La suma de asignaciones supera el importe del pago.", code="allocations_exceed_payment"
        )
    return total


def _insert_allocations(
    conn: Any,
    *,
    business_id: int,
    payment_id: int,
    allocations: list[dict[str, int]],
    actor: dict[str, Any],
    at_dt: dt.datetime,
    ref: str,
) -> None:
    for allocation in allocations:
        conn.execute(
            """
            INSERT INTO billing_payment_allocations (
                business_id, payment_id, charge_id, amount_cents, idempotency_key,
                created_by_platform_user_id, created_by_email, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                business_id,
                payment_id,
                allocation["charge_id"],
                allocation["amount_cents"],
                f"{ref}:alloc:{allocation['charge_id']}",
                actor.get("id"),
                actor.get("email", ""),
                _format_utc(at_dt),
            ),
        )


def _stored_allocations_for_payment(
    conn: Any, business_id: int, payment_id: int
) -> list[dict[str, int]]:
    rows = conn.execute(
        """
        SELECT charge_id, amount_cents FROM billing_payment_allocations
        WHERE business_id = ? AND payment_id = ?
        ORDER BY charge_id ASC
        """,
        (business_id, payment_id),
    ).fetchall()
    return [
        {"charge_id": int(row["charge_id"]), "amount_cents": int(row["amount_cents"])}
        for row in rows
    ]


def _compute_charge_status(amount: int, applied: int, written_off: int) -> str:
    outstanding = amount - applied - written_off
    if outstanding <= 0:
        if written_off > 0 and applied == 0:
            return "written_off"
        if written_off > 0 and applied > 0:
            return "settled"
        if applied >= amount:
            return "paid"
        return "settled"
    if applied > 0 or written_off > 0:
        return "partial"
    return "pending"


def _recompute_charge_status(
    conn: Any,
    *,
    business_id: int,
    charge_id: int,
    actor: dict[str, Any],
    at_dt: dt.datetime,
    operation_id: int,
    ref: str,
) -> dict[str, Any] | None:
    row = _fetch_charge_row(conn, charge_id)
    if not row or int(row["business_id"]) != business_id:
        return None
    if row["status"] == "void":
        return _hydrate_charge_row(conn, row, as_of=at_dt)
    amount = int(row["amount_cents"])
    applied = _charge_applied_cents(conn, business_id, charge_id)
    written_off = _charge_written_off_cents(conn, business_id, charge_id)
    new_status = _compute_charge_status(amount, applied, written_off)
    old_status = str(row["status"])
    if new_status != old_status:
        conn.execute(
            """
            UPDATE billing_charges SET status = ?, updated_at = ?
            WHERE id = ? AND business_id = ?
            """,
            (new_status, _format_utc(at_dt), charge_id, business_id),
        )
        _record_event(
            conn,
            business_id=business_id,
            event_type="charge_status_changed",
            idempotency_key=f"{ref}:charge-status:{charge_id}:{old_status}-{new_status}",
            actor=actor,
            occurred_at=at_dt,
            operation_id=operation_id,
            subscription_id=row["subscription_id"],
            charge_id=charge_id,
            amount_cents=amount,
            metadata={
                "from_status": old_status,
                "to_status": new_status,
                "paid_applied_cents": applied,
                "written_off_cents": written_off,
                "outstanding_cents": max(0, amount - applied - written_off),
            },
        )
    fresh = _fetch_charge_row(conn, charge_id)
    assert fresh is not None
    return _hydrate_charge_row(conn, fresh, as_of=at_dt)


def _create_receipt(
    conn: Any, *, business_id: int, payment_id: int, actor: dict[str, Any], at_dt: dt.datetime
) -> Any:
    existing = _receipt_row_for_payment(conn, payment_id)
    if existing:
        return existing
    payment = _fetch_payment_row(conn, payment_id)
    if not payment:
        raise BillingNotFoundError(PAYMENT_NOT_FOUND)
    business = conn.execute(
        "SELECT id, name, slug FROM businesses WHERE id = ?", (business_id,)
    ).fetchone()
    allocations = _hydrate_payment_allocations(conn, business_id, payment_id)
    receipt_code = f"CI-{business_id}-{payment_id}-{uuid.uuid4().hex[:8].upper()}"
    snapshot = {
        "receipt_code": receipt_code,
        "legend": RECEIPT_LEGEND,
        "business": {
            "id": business_id,
            "name": business["name"] if business else "",
            "slug": business["slug"] if business else "",
        },
        "payment": {
            "id": payment_id,
            "currency": CURRENCY,
            "amount_cents": int(payment["amount_cents"]),
            "paid_at": _iso_any(payment["paid_at"]),
            "method": payment["method"],
            "method_label": PAYMENT_METHOD_LABELS.get(payment["method"], payment["method"]),
            "external_reference": payment.get("external_reference") or "",
            "confirmation_mode": payment["confirmation_mode"],
            "confirmation_mode_label": CONFIRMATION_MODE_LABELS.get(
                payment["confirmation_mode"], payment["confirmation_mode"]
            ),
            "registered_by_platform_user_id": payment["registered_by_platform_user_id"],
            "registered_by_email": payment["registered_by_email"],
            "registered_at": _iso_any(payment["registered_at"]),
            "confirmed_by_platform_user_id": payment["confirmed_by_platform_user_id"],
            "confirmed_by_email": payment.get("confirmed_by_email") or "",
            "confirmed_at": _iso_any(payment["confirmed_at"]),
        },
        "allocations": [
            {
                "charge_id": int(item["charge_id"]),
                "charge_type": item.get("charge_type"),
                "amount_cents": int(item["amount_cents"]),
                "amount_formatted": item["amount_formatted"],
                "charge_due_at": item.get("charge_due_at"),
                "charge_period_start": item.get("charge_period_start"),
                "charge_period_end": item.get("charge_period_end"),
            }
            for item in allocations
        ],
        "allocated_cents": sum(int(item["amount_cents"]) for item in allocations),
        "credit_cents": max(
            0, int(payment["amount_cents"]) - sum(int(i["amount_cents"]) for i in allocations)
        ),
    }
    snapshot_json = _json_dumps(snapshot)
    sha = hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest()
    conn.execute(
        """
        INSERT INTO billing_payment_receipts (
            business_id, payment_id, receipt_code, snapshot_json, snapshot_sha256,
            issued_at, issued_by_platform_user_id, issued_by_email
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            business_id,
            payment_id,
            receipt_code,
            snapshot_json,
            sha,
            _format_utc(at_dt),
            actor.get("id"),
            actor.get("email", ""),
        ),
    )
    return _receipt_row_for_payment(conn, payment_id)


@dataclass(frozen=True, kw_only=True)
class _PaymentInsert:
    business_id: int
    status: str
    confirmation_mode: str
    amount_cents: int
    paid_at: dt.datetime
    method: str
    external_reference: str
    notes: str
    payment_key: str
    duplicate_check_json: str
    duplicate_acknowledged: bool
    duplicate_ack_reason: str
    registered_by: dict[str, Any]
    registered_at: dt.datetime
    confirmed_by: dict[str, Any] | None = None
    confirmed_at: dt.datetime | None = None


def _insert_payment_row(conn: Any, data: _PaymentInsert) -> int:
    cursor = conn.execute(
        """
        INSERT INTO billing_payments (
            business_id, status, confirmation_mode, currency, amount_cents,
            paid_at, method, external_reference, notes, idempotency_key,
            duplicate_check_json, duplicate_acknowledged, duplicate_ack_reason,
            registered_by_platform_user_id, registered_by_email, registered_at,
            confirmed_by_platform_user_id, confirmed_by_email, confirmed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data.business_id,
            data.status,
            data.confirmation_mode,
            CURRENCY,
            data.amount_cents,
            _format_utc(data.paid_at),
            data.method,
            data.external_reference,
            data.notes,
            data.payment_key,
            data.duplicate_check_json,
            1 if data.duplicate_acknowledged else 0,
            data.duplicate_ack_reason,
            data.registered_by.get("id"),
            data.registered_by.get("email", ""),
            _format_utc(data.registered_at),
            data.confirmed_by.get("id") if data.confirmed_by else None,
            data.confirmed_by.get("email", "") if data.confirmed_by else None,
            _format_utc(data.confirmed_at) if data.confirmed_at else None,
        ),
    )
    return int(cursor.lastrowid)


def _payment_business_id(payment_id: int) -> int:
    with _read_conn() as conn:
        row = conn.execute(
            "SELECT business_id FROM billing_payments WHERE id = ?", (payment_id,)
        ).fetchone()
    if not row:
        raise BillingNotFoundError(PAYMENT_NOT_FOUND)
    return int(row["business_id"])


def _charge_business_id(charge_id: int) -> int:
    with _read_conn() as conn:
        row = conn.execute(
            "SELECT business_id FROM billing_charges WHERE id = ?", (charge_id,)
        ).fetchone()
    if not row:
        raise BillingNotFoundError(CHARGE_NOT_FOUND)
    return int(row["business_id"])


def _previous_duplicate_candidate_ids(payment: dict[str, Any] | None) -> set[int]:
    if not payment:
        return set()
    previous = _json_loads(payment.get("duplicate_check_json"), {})
    if not isinstance(previous, dict):
        return set()
    candidates = previous.get("candidates", [])
    return {
        int(candidate["id"])
        for candidate in candidates
        if isinstance(candidate, dict) and candidate.get("id") is not None
    }


def _resolve_duplicate_acknowledgement(
    candidates: list[dict[str, Any]],
    *,
    acknowledged: bool,
    reason: str,
    existing_ack: bool,
    existing_reason: str,
    previous_ids: set[int],
    window_days: int,
) -> tuple[bool, str, bool]:
    if not candidates:
        return acknowledged or existing_ack, reason if acknowledged else existing_reason, False
    has_new_candidates = any(int(candidate["id"]) not in previous_ids for candidate in candidates)
    if acknowledged:
        return True, reason, True
    if existing_ack and not has_new_candidates:
        return True, existing_reason or reason, False
    raise BillingDuplicateSuspectedError(candidates, window_days)


def _evaluate_duplicate_gate(
    conn: Any,
    *,
    business_id: int,
    amount_cents: int,
    paid_at: dt.datetime,
    reference: str,
    window_days: int,
    at_dt: dt.datetime,
    duplicate_acknowledged: bool,
    duplicate_ack_reason: str,
    existing_payment: dict[str, Any] | None = None,
    exclude_payment_id: int | None = None,
) -> tuple[str, bool, str, bool]:
    ack = bool(duplicate_acknowledged)
    reason = _clean_reason(duplicate_ack_reason, DUPLICATE_ACK_REASON_LABEL) if ack else ""
    candidates = _duplicate_candidates(
        conn,
        business_id=business_id,
        amount_cents=amount_cents,
        paid_at=paid_at,
        reference=reference,
        window_days=window_days,
        exclude_payment_id=exclude_payment_id,
    )
    existing_ack = bool(existing_payment and existing_payment.get("duplicate_acknowledged"))
    existing_reason = str((existing_payment or {}).get("duplicate_ack_reason") or "")
    effective_ack, effective_reason, newly_acknowledged = _resolve_duplicate_acknowledgement(
        candidates,
        acknowledged=ack,
        reason=reason,
        existing_ack=existing_ack,
        existing_reason=existing_reason,
        previous_ids=_previous_duplicate_candidate_ids(existing_payment),
        window_days=window_days,
    )
    payload = _duplicate_check_payload(
        candidates, window_days, at_dt, acknowledged=effective_ack, reason=effective_reason
    )
    return payload, effective_ack, effective_reason, newly_acknowledged


def _record_duplicate_flagged(
    conn: Any,
    *,
    business_id: int,
    payment_id: int,
    candidates: list[dict[str, Any]],
    reason: str,
    window_days: int,
    actor: dict[str, Any],
    at_dt: dt.datetime,
    operation_id: int,
    ref: str,
) -> None:
    _record_event(
        conn,
        business_id=business_id,
        event_type="payment_duplicate_flagged",
        idempotency_key=f"{ref}:payment-duplicate-flagged",
        actor=actor,
        occurred_at=at_dt,
        operation_id=operation_id,
        payment_id=payment_id,
        reason=reason,
        metadata={
            "candidate_ids": [int(c["id"]) for c in candidates],
            "candidate_payment_ids": [int(c["id"]) for c in candidates],
            "window_days": window_days,
            "duplicate_acknowledged": True,
        },
    )
    _audit(
        conn,
        actor,
        "billing_payment_duplicate_flagged",
        (
            f"Pago #{payment_id}: posible duplicado reconocido con "
            f"{len(candidates)} candidato(s). Motivo: {reason}."
        ),
        business_id=business_id,
    )


def register_payment(
    business_id: int,
    amount_cents: int,
    paid_at: dt.datetime | str,
    method: str,
    external_reference: str = "",
    notes: str = "",
    allocations: Any = None,
    actor: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
    duplicate_acknowledged: bool = False,
    duplicate_ack_reason: str = "",
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    business = _clean_business_id(business_id)
    amount, paid_dt, method_clean, reference, notes_clean = _clean_payment_inputs(
        amount_cents=amount_cents,
        paid_at=paid_at,
        method=method,
        external_reference=external_reference,
        notes=notes,
    )
    allocations_norm = _normalize_allocations(allocations)
    at_dt = _resolve_at_time(at_time)
    ack = bool(duplicate_acknowledged)
    ack_reason_clean = (
        _clean_reason(duplicate_ack_reason, DUPLICATE_ACK_REASON_LABEL) if ack else ""
    )
    fingerprint = _fingerprint(
        {
            "operation_type": "register_payment",
            "business_id": business,
            "amount_cents": amount,
            "paid_at": _format_utc(paid_dt),
            "method": method_clean,
            "external_reference": reference,
            "notes": notes_clean,
            "allocations": allocations_norm,
            "duplicate_acknowledged": ack,
            "duplicate_ack_reason": ack_reason_clean,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"register_payment:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "register_payment", key, fingerprint)
        if replay is not None:
            return replay
        _load_business_row(conn, business)
        settings = _load_settings(conn)
        if paid_dt > at_dt:
            raise BillingValidationError(PAYMENT_DATE_IN_FUTURE, code="paid_at_in_future")
        duplicate_json, eff_ack, eff_reason, newly_flagged = _evaluate_duplicate_gate(
            conn,
            business_id=business,
            amount_cents=amount,
            paid_at=paid_dt,
            reference=reference,
            window_days=int(settings["duplicate_window_days"]),
            at_dt=at_dt,
            duplicate_acknowledged=ack,
            duplicate_ack_reason=ack_reason_clean,
        )
        _validate_payment_allocations(
            conn, business_id=business, payment_amount=amount, allocations=allocations_norm
        )
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="register_payment",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        payment_id = _insert_payment_row(
            conn,
            _PaymentInsert(
                business_id=business,
                status="pending",
                confirmation_mode="two_step",
                amount_cents=amount,
                paid_at=paid_dt,
                method=method_clean,
                external_reference=reference,
                notes=notes_clean,
                payment_key=f"register_payment:{key}",
                duplicate_check_json=duplicate_json,
                duplicate_acknowledged=eff_ack,
                duplicate_ack_reason=eff_reason,
                registered_by=clean_actor,
                registered_at=at_dt,
            ),
        )
        _insert_allocations(
            conn,
            business_id=business,
            payment_id=payment_id,
            allocations=allocations_norm,
            actor=clean_actor,
            at_dt=at_dt,
            ref=ref,
        )
        _record_event(
            conn,
            business_id=business,
            event_type="payment_registered",
            idempotency_key=f"{ref}:payment-registered",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            payment_id=payment_id,
            amount_cents=amount,
            metadata={
                "mode": "two_step",
                "method": method_clean,
                "paid_at": _format_utc(paid_dt),
                "allocations": allocations_norm,
            },
        )
        if newly_flagged:
            _record_duplicate_flagged(
                conn,
                business_id=business,
                payment_id=payment_id,
                candidates=_json_loads(duplicate_json, {}).get("candidates", []),
                reason=eff_reason,
                window_days=int(settings["duplicate_window_days"]),
                actor=clean_actor,
                at_dt=at_dt,
                operation_id=op_id,
                ref=ref,
            )
        _audit(
            conn,
            clean_actor,
            "billing_payment_registered",
            (
                f"Pago #{payment_id} registrado pendiente por "
                f"{plans_svc.format_cents_ars(amount)} via {method_clean}."
            ),
            business_id=business,
        )
        row = _fetch_payment_row(conn, payment_id)
        assert row is not None
        payment = _hydrate_payment_row(conn, row, include_children=True)
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "payment_id": payment_id,
            "payment": payment,
            "allocations": allocations_norm,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_payment", resource_id=payment_id
        )
        return {**result, "idempotent_replay": False}


def register_and_confirm_payment(
    business_id: int,
    amount_cents: int,
    paid_at: dt.datetime | str,
    method: str,
    external_reference: str = "",
    notes: str = "",
    allocations: Any = None,
    actor: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
    duplicate_acknowledged: bool = False,
    duplicate_ack_reason: str = "",
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    business = _clean_business_id(business_id)
    amount, paid_dt, method_clean, reference, notes_clean = _clean_payment_inputs(
        amount_cents=amount_cents,
        paid_at=paid_at,
        method=method,
        external_reference=external_reference,
        notes=notes,
    )
    allocations_norm = _normalize_allocations(allocations)
    at_dt = _resolve_at_time(at_time)
    ack = bool(duplicate_acknowledged)
    ack_reason_clean = (
        _clean_reason(duplicate_ack_reason, DUPLICATE_ACK_REASON_LABEL) if ack else ""
    )
    fingerprint = _fingerprint(
        {
            "operation_type": "register_and_confirm_payment",
            "business_id": business,
            "amount_cents": amount,
            "paid_at": _format_utc(paid_dt),
            "method": method_clean,
            "external_reference": reference,
            "notes": notes_clean,
            "allocations": allocations_norm,
            "duplicate_acknowledged": ack,
            "duplicate_ack_reason": ack_reason_clean,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"register_and_confirm_payment:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "register_and_confirm_payment", key, fingerprint)
        if replay is not None:
            return replay
        _load_business_row(conn, business)
        settings = _load_settings(conn)
        if paid_dt > at_dt:
            raise BillingValidationError(PAYMENT_DATE_IN_FUTURE, code="paid_at_in_future")
        duplicate_json, eff_ack, eff_reason, newly_flagged = _evaluate_duplicate_gate(
            conn,
            business_id=business,
            amount_cents=amount,
            paid_at=paid_dt,
            reference=reference,
            window_days=int(settings["duplicate_window_days"]),
            at_dt=at_dt,
            duplicate_acknowledged=ack,
            duplicate_ack_reason=ack_reason_clean,
        )
        _validate_payment_allocations(
            conn, business_id=business, payment_amount=amount, allocations=allocations_norm
        )
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="register_and_confirm_payment",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        payment_id = _insert_payment_row(
            conn,
            _PaymentInsert(
                business_id=business,
                status="confirmed",
                confirmation_mode="one_step",
                amount_cents=amount,
                paid_at=paid_dt,
                method=method_clean,
                external_reference=reference,
                notes=notes_clean,
                payment_key=f"register_and_confirm_payment:{key}",
                duplicate_check_json=duplicate_json,
                duplicate_acknowledged=eff_ack,
                duplicate_ack_reason=eff_reason,
                registered_by=clean_actor,
                registered_at=at_dt,
                confirmed_by=clean_actor,
                confirmed_at=at_dt,
            ),
        )
        _insert_allocations(
            conn,
            business_id=business,
            payment_id=payment_id,
            allocations=allocations_norm,
            actor=clean_actor,
            at_dt=at_dt,
            ref=ref,
        )
        _create_receipt(
            conn, business_id=business, payment_id=payment_id, actor=clean_actor, at_dt=at_dt
        )
        affected_ids = [a["charge_id"] for a in allocations_norm]
        for charge_id in affected_ids:
            _recompute_charge_status(
                conn,
                business_id=business,
                charge_id=charge_id,
                actor=clean_actor,
                at_dt=at_dt,
                operation_id=op_id,
                ref=ref,
            )
        _record_event(
            conn,
            business_id=business,
            event_type="payment_registered",
            idempotency_key=f"{ref}:payment-registered",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            payment_id=payment_id,
            amount_cents=amount,
            metadata={
                "mode": "one_step",
                "confirmation_mode": "one_step",
                "method": method_clean,
                "paid_at": _format_utc(paid_dt),
                "allocations": allocations_norm,
            },
        )
        _record_event(
            conn,
            business_id=business,
            event_type="payment_confirmed",
            idempotency_key=f"{ref}:payment-confirmed",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            payment_id=payment_id,
            amount_cents=amount,
            metadata={
                "mode": "one_step",
                "confirmation_mode": "one_step",
                "confirmed_at": _format_utc(at_dt),
            },
        )
        if newly_flagged:
            _record_duplicate_flagged(
                conn,
                business_id=business,
                payment_id=payment_id,
                candidates=_json_loads(duplicate_json, {}).get("candidates", []),
                reason=eff_reason,
                window_days=int(settings["duplicate_window_days"]),
                actor=clean_actor,
                at_dt=at_dt,
                operation_id=op_id,
                ref=ref,
            )
        _audit(
            conn,
            clean_actor,
            "billing_payment_registered",
            (
                f"Pago #{payment_id} registrado en accion unica por "
                f"{plans_svc.format_cents_ars(amount)} via {method_clean}."
            ),
            business_id=business,
        )
        _audit(
            conn,
            clean_actor,
            "billing_payment_confirmed",
            f"Pago #{payment_id} confirmado atomicamente por {plans_svc.format_cents_ars(amount)}.",
            business_id=business,
        )
        row = _fetch_payment_row(conn, payment_id)
        assert row is not None
        payment = _hydrate_payment_row(conn, row, include_children=True)
        charges = []
        for charge_id in affected_ids:
            charge_row = _fetch_charge_row(conn, charge_id)
            if charge_row:
                charges.append(_hydrate_charge_row(conn, charge_row, as_of=at_dt))
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "payment_id": payment_id,
            "payment": payment,
            "allocations": allocations_norm,
            "charges": charges,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_payment", resource_id=payment_id
        )
        return {**result, "idempotent_replay": False}


def _pending_payment_for_confirmation(conn: Any, business: int, payment_id: int) -> dict[str, Any]:
    row = _fetch_payment_row(conn, payment_id)
    if not row or int(row["business_id"]) != business:
        raise BillingNotFoundError(PAYMENT_NOT_FOUND)
    payment = dict(row)
    status = payment["status"]
    if status == "confirmed":
        raise BillingConflictError(
            "El pago ya esta confirmado; no se admite una segunda confirmacion.",
            code="payment_already_confirmed",
        )
    if status == "pending" and payment["confirmation_mode"] == "one_step":
        raise BillingConflictError(
            "El pago ya fue registrado en accion unica.", code="payment_already_confirmed"
        )
    if status != "pending":
        raise BillingConflictError(
            f"El pago no esta pendiente (estado actual: {status}).", code="payment_not_pending"
        )
    return payment


def confirm_payment(
    payment_id: int,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
    duplicate_acknowledged: bool = False,
    duplicate_ack_reason: str = "",
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    at_dt = _resolve_at_time(at_time)
    ack = bool(duplicate_acknowledged)
    ack_reason_clean = (
        _clean_reason(duplicate_ack_reason, DUPLICATE_ACK_REASON_LABEL) if ack else ""
    )
    business = _payment_business_id(payment_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "confirm_payment",
            "payment_id": int(payment_id),
            "duplicate_acknowledged": ack,
            "duplicate_ack_reason": ack_reason_clean,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"confirm_payment:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "confirm_payment", key, fingerprint)
        if replay is not None:
            return replay
        payment_row = _pending_payment_for_confirmation(conn, business, payment_id)
        allocations = _stored_allocations_for_payment(conn, business, payment_id)
        _validate_payment_allocations(
            conn,
            business_id=business,
            payment_amount=int(payment_row["amount_cents"]),
            allocations=allocations,
        )
        settings = _load_settings(conn)
        paid_dt = _to_datetime(payment_row["paid_at"])
        assert paid_dt is not None
        if paid_dt > at_dt:
            raise BillingValidationError(PAYMENT_DATE_IN_FUTURE, code="paid_at_in_future")
        duplicate_json, eff_ack, eff_reason, newly_flagged = _evaluate_duplicate_gate(
            conn,
            business_id=business,
            amount_cents=int(payment_row["amount_cents"]),
            paid_at=paid_dt,
            reference=str(payment_row.get("external_reference") or ""),
            window_days=int(settings["duplicate_window_days"]),
            at_dt=at_dt,
            duplicate_acknowledged=ack,
            duplicate_ack_reason=ack_reason_clean,
            existing_payment=payment_row,
            exclude_payment_id=payment_id,
        )
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="confirm_payment",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        conn.execute(
            """
            UPDATE billing_payments
            SET status = 'confirmed', confirmed_by_platform_user_id = ?,
                confirmed_by_email = ?, confirmed_at = ?,
                duplicate_check_json = ?, duplicate_acknowledged = ?,
                duplicate_ack_reason = ?
            WHERE id = ? AND business_id = ?
            """,
            (
                clean_actor["id"],
                clean_actor["email"],
                _format_utc(at_dt),
                duplicate_json,
                1 if eff_ack else 0,
                eff_reason,
                payment_id,
                business,
            ),
        )
        _create_receipt(
            conn, business_id=business, payment_id=payment_id, actor=clean_actor, at_dt=at_dt
        )
        affected_ids = sorted({a["charge_id"] for a in allocations})
        for charge_id in affected_ids:
            _recompute_charge_status(
                conn,
                business_id=business,
                charge_id=charge_id,
                actor=clean_actor,
                at_dt=at_dt,
                operation_id=op_id,
                ref=ref,
            )
        _record_event(
            conn,
            business_id=business,
            event_type="payment_confirmed",
            idempotency_key=f"{ref}:payment-confirmed",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            payment_id=payment_id,
            amount_cents=int(payment_row["amount_cents"]),
            metadata={
                "mode": "two_step",
                "confirmation_mode": "two_step",
                "confirmed_at": _format_utc(at_dt),
            },
        )
        if newly_flagged:
            _record_duplicate_flagged(
                conn,
                business_id=business,
                payment_id=payment_id,
                candidates=_json_loads(duplicate_json, {}).get("candidates", []),
                reason=eff_reason,
                window_days=int(settings["duplicate_window_days"]),
                actor=clean_actor,
                at_dt=at_dt,
                operation_id=op_id,
                ref=ref,
            )
        _audit(
            conn,
            clean_actor,
            "billing_payment_confirmed",
            (
                f"Pago #{payment_id} confirmado por "
                f"{plans_svc.format_cents_ars(int(payment_row['amount_cents']))}."
            ),
            business_id=business,
        )
        fresh = _fetch_payment_row(conn, payment_id)
        assert fresh is not None
        payment = _hydrate_payment_row(conn, fresh, include_children=True)
        charges = []
        for charge_id in affected_ids:
            charge_row = _fetch_charge_row(conn, charge_id)
            if charge_row:
                charges.append(_hydrate_charge_row(conn, charge_row, as_of=at_dt))
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "payment_id": payment_id,
            "payment": payment,
            "charges": charges,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_payment", resource_id=payment_id
        )
        return {**result, "idempotent_replay": False}


def reject_payment(
    payment_id: int,
    reason: str,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    clean_reason = _clean_reason(reason, "Motivo de rechazo")
    at_dt = _resolve_at_time(at_time)
    business = _payment_business_id(payment_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "reject_payment",
            "payment_id": int(payment_id),
            "reason": clean_reason,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"reject_payment:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "reject_payment", key, fingerprint)
        if replay is not None:
            return replay
        row = _fetch_payment_row(conn, payment_id)
        if not row or int(row["business_id"]) != business:
            raise BillingNotFoundError(PAYMENT_NOT_FOUND)
        if row["status"] != "pending":
            raise BillingConflictError(
                f"Solo se puede rechazar un pago pendiente (estado: {row['status']}).",
                code="payment_not_pending",
            )
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="reject_payment",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        conn.execute(
            """
            UPDATE billing_payments
            SET status = 'rejected', rejected_by_platform_user_id = ?,
                rejected_by_email = ?, rejected_at = ?, reject_reason = ?
            WHERE id = ? AND business_id = ?
            """,
            (
                clean_actor["id"],
                clean_actor["email"],
                _format_utc(at_dt),
                clean_reason,
                payment_id,
                business,
            ),
        )
        _record_event(
            conn,
            business_id=business,
            event_type="payment_rejected",
            idempotency_key=f"{ref}:payment-rejected",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            payment_id=payment_id,
            amount_cents=int(row["amount_cents"]),
            reason=clean_reason,
            metadata={"rejected_at": _format_utc(at_dt)},
        )
        _audit(
            conn,
            clean_actor,
            "billing_payment_rejected",
            f"Pago #{payment_id} rechazado. Motivo: {clean_reason}.",
            business_id=business,
        )
        fresh = _fetch_payment_row(conn, payment_id)
        assert fresh is not None
        payment = _hydrate_payment_row(conn, fresh, include_children=True)
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "payment_id": payment_id,
            "payment": payment,
            "reason": clean_reason,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_payment", resource_id=payment_id
        )
        return {**result, "idempotent_replay": False}


def void_payment(
    payment_id: int,
    reason: str,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    clean_reason = _clean_reason(reason, "Motivo de anulacion")
    at_dt = _resolve_at_time(at_time)
    business = _payment_business_id(payment_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "void_payment",
            "payment_id": int(payment_id),
            "reason": clean_reason,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"void_payment:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "void_payment", key, fingerprint)
        if replay is not None:
            return replay
        row = _fetch_payment_row(conn, payment_id)
        if not row or int(row["business_id"]) != business:
            raise BillingNotFoundError(PAYMENT_NOT_FOUND)
        if row["status"] != "confirmed":
            raise BillingConflictError(
                f"Solo se puede anular un pago confirmado (estado: {row['status']}).",
                code="payment_not_confirmed",
            )
        allocations = _stored_allocations_for_payment(conn, business, payment_id)
        affected_ids = sorted({a["charge_id"] for a in allocations})
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="void_payment",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        conn.execute(
            """
            UPDATE billing_payments
            SET status = 'voided', voided_by_platform_user_id = ?,
                voided_by_email = ?, voided_at = ?, void_reason = ?
            WHERE id = ? AND business_id = ?
            """,
            (
                clean_actor["id"],
                clean_actor["email"],
                _format_utc(at_dt),
                clean_reason,
                payment_id,
                business,
            ),
        )
        for charge_id in affected_ids:
            _recompute_charge_status(
                conn,
                business_id=business,
                charge_id=charge_id,
                actor=clean_actor,
                at_dt=at_dt,
                operation_id=op_id,
                ref=ref,
            )
        _record_event(
            conn,
            business_id=business,
            event_type="payment_voided",
            idempotency_key=f"{ref}:payment-voided",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            payment_id=payment_id,
            amount_cents=int(row["amount_cents"]),
            reason=clean_reason,
            metadata={"voided_at": _format_utc(at_dt)},
        )
        _audit(
            conn,
            clean_actor,
            "billing_payment_voided",
            f"Pago #{payment_id} anulado. Motivo: {clean_reason}.",
            business_id=business,
        )
        fresh = _fetch_payment_row(conn, payment_id)
        assert fresh is not None
        payment = _hydrate_payment_row(conn, fresh, include_children=True)
        charges = []
        for charge_id in affected_ids:
            charge_row = _fetch_charge_row(conn, charge_id)
            if charge_row:
                charges.append(_hydrate_charge_row(conn, charge_row, as_of=at_dt))
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "payment_id": payment_id,
            "payment": payment,
            "charges": charges,
            "reason": clean_reason,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_payment", resource_id=payment_id
        )
        return {**result, "idempotent_replay": False}


def apply_payment_credit(
    payment_id: int,
    charge_id: int,
    amount_cents: int,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    amount = validate_amount_cents(amount_cents, label="Importe a imputar")
    charge = _clean_business_id(charge_id, "Cargo")
    at_dt = _resolve_at_time(at_time)
    business = _payment_business_id(payment_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "apply_payment_credit",
            "payment_id": int(payment_id),
            "charge_id": charge,
            "amount_cents": amount,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"apply_payment_credit:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "apply_payment_credit", key, fingerprint)
        if replay is not None:
            return replay
        payment_row = _fetch_payment_row(conn, payment_id)
        if not payment_row or int(payment_row["business_id"]) != business:
            raise BillingNotFoundError(PAYMENT_NOT_FOUND)
        if payment_row["status"] != "confirmed":
            raise BillingConflictError(
                "Solo un pago confirmado puede aplicar saldo a favor.", code="payment_not_confirmed"
            )
        charge_row = _fetch_charge_row(conn, charge)
        if not charge_row or int(charge_row["business_id"]) != business:
            raise BillingNotFoundError(
                "Cargo no encontrado para el comercio.", code="charge_not_found"
            )
        if charge_row["status"] == "void":
            raise BillingConflictError(
                "El cargo esta anulado y no admite saldo a favor.", code="charge_void"
            )
        available_credit = int(payment_row["amount_cents"]) - _payment_applied_cents(
            conn, business, payment_id
        )
        if amount > available_credit:
            raise BillingConflictError(
                "El importe supera el saldo a favor disponible del pago.",
                code="credit_insufficient",
                details={"credit_cents": max(0, available_credit)},
            )
        applied = _charge_applied_cents(conn, business, charge)
        written_off = _charge_written_off_cents(conn, business, charge)
        outstanding = int(charge_row["amount_cents"]) - applied - written_off
        if amount > outstanding:
            raise BillingConflictError(
                "El importe supera el saldo pendiente del cargo.",
                code="allocation_exceeds_balance",
                details={"outstanding_cents": max(0, outstanding)},
            )
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="apply_payment_credit",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        conn.execute(
            """
            INSERT INTO billing_payment_allocations (
                business_id, payment_id, charge_id, amount_cents, idempotency_key,
                created_by_platform_user_id, created_by_email, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                business,
                payment_id,
                charge,
                amount,
                f"{ref}:credit-alloc",
                clean_actor.get("id"),
                clean_actor.get("email", ""),
                _format_utc(at_dt),
            ),
        )
        _recompute_charge_status(
            conn,
            business_id=business,
            charge_id=charge,
            actor=clean_actor,
            at_dt=at_dt,
            operation_id=op_id,
            ref=ref,
        )
        remaining_credit = available_credit - amount
        _record_event(
            conn,
            business_id=business,
            event_type="credit_applied",
            idempotency_key=f"{ref}:credit-applied",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            charge_id=charge,
            payment_id=payment_id,
            amount_cents=amount,
            metadata={
                "credit_before_cents": available_credit,
                "credit_after_cents": remaining_credit,
                "charge_id": charge,
            },
        )
        _audit(
            conn,
            clean_actor,
            "billing_payment_credit_applied",
            (
                f"Saldo a favor del pago #{payment_id} aplicado al cargo #{charge} por "
                f"{plans_svc.format_cents_ars(amount)}."
            ),
            business_id=business,
        )
        fresh_payment = _fetch_payment_row(conn, payment_id)
        assert fresh_payment is not None
        payment = _hydrate_payment_row(conn, fresh_payment, include_children=True)
        fresh_charge = _fetch_charge_row(conn, charge)
        assert fresh_charge is not None
        charge_hydrated = _hydrate_charge_row(conn, fresh_charge, as_of=at_dt)
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "payment_id": payment_id,
            "charge_id": charge,
            "amount_cents": amount,
            "payment": payment,
            "charge": charge_hydrated,
            "credit_remaining_cents": remaining_credit,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_payment", resource_id=payment_id
        )
        return {**result, "idempotent_replay": False}


def extend_charge_due_date(
    charge_id: int,
    new_due_at: dt.datetime | str,
    reason: str,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    clean_reason = _clean_reason(reason, "Motivo de prorroga")
    new_due = _parse_utc(new_due_at, "Nuevo vencimiento")
    assert new_due is not None
    at_dt = _resolve_at_time(at_time)
    business = _charge_business_id(charge_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "extend_due_date",
            "charge_id": int(charge_id),
            "new_due_at": _format_utc(new_due),
            "reason": clean_reason,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"extend_due_date:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "extend_due_date", key, fingerprint)
        if replay is not None:
            return replay
        row = _fetch_charge_row(conn, charge_id)
        if not row or int(row["business_id"]) != business:
            raise BillingNotFoundError(CHARGE_NOT_FOUND)
        if row["status"] not in ("pending", "partial"):
            raise BillingConflictError(
                "Solo se puede modificar el vencimiento de cargos pendientes o parciales.",
                code="charge_not_extendable",
            )
        outstanding = (
            int(row["amount_cents"])
            - _charge_applied_cents(conn, business, charge_id)
            - _charge_written_off_cents(conn, business, charge_id)
        )
        if outstanding <= 0:
            raise BillingConflictError(
                "El cargo no tiene saldo pendiente.", code="charge_not_extendable"
            )
        period_start = _to_datetime(row.get("period_start"))
        if period_start is not None and new_due < period_start:
            raise BillingValidationError(
                "El nuevo vencimiento no puede ser anterior al inicio del periodo.",
                code="due_before_period_start",
            )
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="extend_due_date",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        old_due = _iso_any(row.get("due_at"))
        conn.execute(
            """
            UPDATE billing_charges SET due_at = ?, updated_at = ?
            WHERE id = ? AND business_id = ?
            """,
            (_format_utc(new_due), _format_utc(at_dt), charge_id, business),
        )
        _record_event(
            conn,
            business_id=business,
            event_type="charge_due_date_changed",
            idempotency_key=f"{ref}:due-date-changed",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            subscription_id=row["subscription_id"],
            charge_id=charge_id,
            amount_cents=int(row["amount_cents"]),
            reason=clean_reason,
            metadata={"old_due_at": old_due, "new_due_at": _format_utc(new_due)},
        )
        _audit(
            conn,
            clean_actor,
            "billing_charge_due_date_changed",
            (
                f"Cargo #{charge_id}: vencimiento {old_due} -> {_format_utc(new_due)}. "
                f"Motivo: {clean_reason}."
            ),
            business_id=business,
        )
        fresh = _fetch_charge_row(conn, charge_id)
        assert fresh is not None
        charge = _hydrate_charge_row(conn, fresh, as_of=at_dt)
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "charge_id": charge_id,
            "old_due_at": old_due,
            "new_due_at": _format_utc(new_due),
            "reason": clean_reason,
            "charge": charge,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_charge", resource_id=charge_id
        )
        return {**result, "idempotent_replay": False}


def void_charge(
    charge_id: int,
    reason: str,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    clean_reason = _clean_reason(reason, "Motivo de anulacion")
    at_dt = _resolve_at_time(at_time)
    business = _charge_business_id(charge_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "void_charge",
            "charge_id": int(charge_id),
            "reason": clean_reason,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"void_charge:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "void_charge", key, fingerprint)
        if replay is not None:
            return replay
        row = _fetch_charge_row(conn, charge_id)
        if not row or int(row["business_id"]) != business:
            raise BillingNotFoundError(CHARGE_NOT_FOUND)
        if row["status"] == "void":
            raise BillingConflictError("El cargo ya esta anulado.", code="charge_already_void")
        active_alloc = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM billing_payment_allocations a
            JOIN billing_payments p ON p.id = a.payment_id AND p.business_id = a.business_id
            WHERE a.business_id = ? AND a.charge_id = ?
              AND p.status IN ('pending', 'confirmed')
            """,
            (business, charge_id),
        ).fetchone()
        adjustments = conn.execute(
            "SELECT COUNT(*) AS total FROM billing_charge_adjustments "
            "WHERE business_id = ? AND charge_id = ?",
            (business, charge_id),
        ).fetchone()
        if int(active_alloc["total"] or 0) > 0:
            raise BillingConflictError(
                "El cargo tiene pagos pendientes o confirmados asignados; rechace o anule primero.",
                code="charge_has_payments",
            )
        if int(adjustments["total"] or 0) > 0:
            raise BillingConflictError(
                "El cargo tiene condonaciones registradas y no puede anularse.",
                code="charge_has_adjustments",
            )
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="void_charge",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        conn.execute(
            """
            UPDATE billing_charges
            SET status = 'void', voided_at = ?, voided_by_platform_user_id = ?,
                voided_by_email = ?, void_reason = ?, updated_at = ?
            WHERE id = ? AND business_id = ?
            """,
            (
                _format_utc(at_dt),
                clean_actor["id"],
                clean_actor["email"],
                clean_reason,
                _format_utc(at_dt),
                charge_id,
                business,
            ),
        )
        _record_event(
            conn,
            business_id=business,
            event_type="charge_voided",
            idempotency_key=f"{ref}:charge-voided",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            subscription_id=row["subscription_id"],
            charge_id=charge_id,
            amount_cents=int(row["amount_cents"]),
            reason=clean_reason,
            metadata={"previous_status": row["status"]},
        )
        _audit(
            conn,
            clean_actor,
            "billing_charge_voided",
            f"Cargo #{charge_id} anulado. Motivo: {clean_reason}.",
            business_id=business,
        )
        fresh = _fetch_charge_row(conn, charge_id)
        assert fresh is not None
        charge = _hydrate_charge_row(conn, fresh, as_of=at_dt)
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "charge_id": charge_id,
            "reason": clean_reason,
            "charge": charge,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_charge", resource_id=charge_id
        )
        return {**result, "idempotent_replay": False}


def write_off_charge(
    charge_id: int,
    amount_cents: int,
    reason: str,
    actor: dict[str, Any],
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    amount = validate_amount_cents(amount_cents, label="Importe a condonar")
    clean_reason = _clean_reason(reason, "Motivo de condonacion")
    at_dt = _resolve_at_time(at_time)
    business = _charge_business_id(charge_id)
    fingerprint = _fingerprint(
        {
            "operation_type": "write_off_charge",
            "charge_id": int(charge_id),
            "amount_cents": amount,
            "reason": clean_reason,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"write_off_charge:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "write_off_charge", key, fingerprint)
        if replay is not None:
            return replay
        row = _fetch_charge_row(conn, charge_id)
        if not row or int(row["business_id"]) != business:
            raise BillingNotFoundError(CHARGE_NOT_FOUND)
        if row["status"] == "void":
            raise BillingConflictError(
                "El cargo esta anulado y no admite condonaciones.", code="charge_void"
            )
        applied = _charge_applied_cents(conn, business, charge_id)
        written = _charge_written_off_cents(conn, business, charge_id)
        outstanding = int(row["amount_cents"]) - applied - written
        if amount > outstanding:
            raise BillingConflictError(
                "El importe a condonar supera el saldo pendiente del cargo.",
                code="write_off_exceeds_balance",
                details={"outstanding_cents": max(0, outstanding)},
            )
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="write_off_charge",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        cursor = conn.execute(
            """
            INSERT INTO billing_charge_adjustments (
                business_id, charge_id, kind, amount_cents, reason, idempotency_key,
                actor_platform_user_id, actor_email, created_at
            ) VALUES (?, ?, 'write_off', ?, ?, ?, ?, ?, ?)
            """,
            (
                business,
                charge_id,
                amount,
                clean_reason,
                f"{ref}:write-off",
                clean_actor.get("id"),
                clean_actor.get("email", ""),
                _format_utc(at_dt),
            ),
        )
        adjustment_id = int(cursor.lastrowid)
        _record_event(
            conn,
            business_id=business,
            event_type="charge_written_off",
            idempotency_key=f"{ref}:charge-written-off",
            actor=clean_actor,
            occurred_at=at_dt,
            operation_id=op_id,
            subscription_id=row["subscription_id"],
            charge_id=charge_id,
            amount_cents=amount,
            reason=clean_reason,
            metadata={
                "adjustment_id": adjustment_id,
                "outstanding_before_cents": max(0, outstanding),
                "outstanding_after_cents": max(0, outstanding - amount),
            },
        )
        charge = _recompute_charge_status(
            conn,
            business_id=business,
            charge_id=charge_id,
            actor=clean_actor,
            at_dt=at_dt,
            operation_id=op_id,
            ref=ref,
        )
        _audit(
            conn,
            clean_actor,
            "billing_charge_written_off",
            (
                f"Cargo #{charge_id}: condonados {plans_svc.format_cents_ars(amount)}. "
                f"Motivo: {clean_reason}."
            ),
            business_id=business,
        )
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "charge_id": charge_id,
            "adjustment_id": adjustment_id,
            "amount_cents": amount,
            "reason": clean_reason,
            "charge": charge,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_charge", resource_id=charge_id
        )
        return {**result, "idempotent_replay": False}


def create_manual_charge(
    business_id: int,
    amount_cents: int,
    due_at: dt.datetime | str,
    reason: str,
    actor: dict[str, Any],
    subscription_id: int | None = None,
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    clean_actor = _clean_actor(actor)
    key = _clean_idempotency_key(idempotency_key)
    business = _clean_business_id(business_id)
    amount = validate_amount_cents(amount_cents, label="Importe del cargo excepcional")
    due_dt = _parse_utc(due_at, "Vencimiento")
    assert due_dt is not None
    due_at_utc = _format_utc(due_dt)
    assert due_at_utc is not None
    clean_reason = _clean_reason(reason, "Motivo del cargo excepcional")
    sub_id = None
    if subscription_id not in (None, ""):
        sub_id = _clean_business_id(subscription_id, "Suscripcion")
    at_dt = _resolve_at_time(at_time)
    fingerprint = _fingerprint(
        {
            "operation_type": "create_manual_charge",
            "business_id": business,
            "subscription_id": sub_id,
            "amount_cents": amount,
            "due_at": _format_utc(due_dt),
            "reason": clean_reason,
            "actor_id": clean_actor["id"],
            "actor_email": clean_actor["email"],
            "at_time": _fingerprint_time(at_time),
        }
    )
    ref = f"create_manual_charge:{key}"
    with _write_tx(business) as conn:
        replay = _operation_lookup(conn, business, "create_manual_charge", key, fingerprint)
        if replay is not None:
            return replay
        _load_business_row(conn, business)
        if sub_id is not None:
            sub_row = conn.execute(
                "SELECT id, business_id FROM business_subscriptions WHERE id = ?", (sub_id,)
            ).fetchone()
            if not sub_row or int(sub_row["business_id"]) != business:
                raise BillingNotFoundError(
                    "Suscripcion no encontrada para el comercio.", code="subscription_not_found"
                )
        op_id = _operation_start(
            conn,
            business_id=business,
            operation_type="create_manual_charge",
            idempotency_key=key,
            fingerprint=fingerprint,
            actor=clean_actor,
            at_dt=at_dt,
        )
        charge_id = _insert_charge(
            conn,
            _ChargeInsert(
                business_id=business,
                subscription_id=sub_id,
                source_subscription_event_id=None,
                charge_type="manual_exception",
                amount_cents=amount,
                plan_version_id=None,
                plan_code_snapshot="",
                plan_name_snapshot="",
                version_number_snapshot=None,
                billing_period=None,
                source_snapshot_json=_json_dumps({"manual": True, "reason": clean_reason}),
                period_start=None,
                period_end=None,
                service_started_at=None,
                due_at=due_at_utc,
                reason=clean_reason,
                idempotency_key=f"{ref}:manual-charge",
                actor=clean_actor,
                at_dt=at_dt,
            ),
        )
        _record_charge_created(
            conn,
            business_id=business,
            subscription_id=sub_id,
            charge_id=charge_id,
            charge_type="manual_exception",
            amount_cents=amount,
            actor=clean_actor,
            at_dt=at_dt,
            operation_id=op_id,
            ref=ref,
        )
        fresh = _fetch_charge_row(conn, charge_id)
        assert fresh is not None
        charge = _hydrate_charge_row(conn, fresh, as_of=at_dt)
        result = {
            "operation_id": op_id,
            "operation_at": _format_utc(at_dt),
            "business_id": business,
            "subscription_id": sub_id,
            "charge_id": charge_id,
            "charge": charge,
            "reason": clean_reason,
        }
        _operation_finish(
            conn, op_id, result, resource_type="billing_charge", resource_id=charge_id
        )
        return {**result, "idempotent_replay": False}


def _active_subscription_snapshot(conn: Any, business_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT id, plan_code_snapshot, plan_name_snapshot, plan_version_id,
               commercial_status
        FROM business_subscriptions
        WHERE business_id = ? AND commercial_status != 'canceled'
        ORDER BY id DESC LIMIT 1
        """,
        (business_id,),
    ).fetchone()
    if not row:
        return {
            "subscription_id": None,
            "plan_code": None,
            "plan_name": None,
            "plan_version_id": None,
            "commercial_status": None,
        }
    return {
        "subscription_id": int(row["id"]),
        "plan_code": row["plan_code_snapshot"],
        "plan_name": row["plan_name_snapshot"],
        "plan_version_id": row["plan_version_id"],
        "commercial_status": row["commercial_status"],
    }


def _summary_counts_from_current(
    charges: list[dict[str, Any]],
    payments: list[dict[str, Any]],
    overdue_ids: list[int],
    open_count: int,
) -> dict[str, int]:
    counts = {
        "charges_total": len(charges),
        "charges_active": sum(1 for c in charges if c["status"] != "void"),
        "charges_pending": sum(1 for c in charges if c["status"] == "pending"),
        "charges_partial": sum(1 for c in charges if c["status"] == "partial"),
        "charges_paid": sum(1 for c in charges if c["status"] == "paid"),
        "charges_written_off": sum(1 for c in charges if c["status"] == "written_off"),
        "charges_settled": sum(1 for c in charges if c["status"] == "settled"),
        "charges_void": sum(1 for c in charges if c["status"] == "void"),
        "charges_overdue": len(overdue_ids),
        "charges_with_balance": open_count,
        "payments_total": len(payments),
        "payments_pending": sum(1 for p in payments if p["status"] == "pending"),
        "payments_confirmed": sum(1 for p in payments if p["status"] == "confirmed"),
        "payments_rejected": sum(1 for p in payments if p["status"] == "rejected"),
        "payments_voided": sum(1 for p in payments if p["status"] == "voided"),
    }
    return counts


def _current_charge_summary(
    conn: Any, business_id: int, as_of: dt.datetime
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    charge_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, amount_cents, status, due_at FROM billing_charges
            WHERE business_id = ? ORDER BY id ASC
            """,
            (business_id,),
        ).fetchall()
    ]
    allocation_rows = conn.execute(
        """
        SELECT a.charge_id, COALESCE(SUM(a.amount_cents), 0) AS applied_cents
        FROM billing_payment_allocations a
        JOIN billing_payments p ON p.id = a.payment_id AND p.business_id = a.business_id
        WHERE a.business_id = ? AND p.status = 'confirmed'
        GROUP BY a.charge_id
        """,
        (business_id,),
    ).fetchall()
    applied_by_charge = {int(r["charge_id"]): int(r["applied_cents"] or 0) for r in allocation_rows}
    writeoff_rows = conn.execute(
        """
        SELECT charge_id, COALESCE(SUM(amount_cents), 0) AS written_cents
        FROM billing_charge_adjustments WHERE business_id = ?
        GROUP BY charge_id
        """,
        (business_id,),
    ).fetchall()
    written_by_charge = {int(r["charge_id"]): int(r["written_cents"] or 0) for r in writeoff_rows}
    totals = _aggregate_current_charges(charge_rows, applied_by_charge, written_by_charge, as_of)
    return totals, charge_rows


def _aggregate_current_charges(
    charge_rows: list[dict[str, Any]],
    applied_by_charge: dict[int, int],
    written_by_charge: dict[int, int],
    as_of: dt.datetime,
) -> dict[str, Any]:
    totals: dict[str, Any] = {
        "total_charged": 0,
        "applied_to_charges": 0,
        "written_off": 0,
        "outstanding": 0,
        "overdue": 0,
        "voided_charges": 0,
        "overdue_ids": [],
        "open_count": 0,
        "next_due": None,
    }
    for charge in charge_rows:
        charge_id = int(charge["id"])
        amount = int(charge["amount_cents"])
        if charge["status"] == "void":
            totals["voided_charges"] += amount
            continue
        applied = min(amount, applied_by_charge.get(charge_id, 0))
        written = min(amount - applied, written_by_charge.get(charge_id, 0))
        balance = max(0, amount - applied - written)
        totals["total_charged"] += amount
        totals["applied_to_charges"] += applied
        totals["written_off"] += written
        totals["outstanding"] += balance
        if balance > 0:
            totals["open_count"] += 1
            _update_current_due_totals(
                totals, charge_id, balance, _to_datetime(charge.get("due_at")), as_of
            )
    return totals


def _update_current_due_totals(
    totals: dict[str, Any],
    charge_id: int,
    balance: int,
    due_at: dt.datetime | None,
    as_of: dt.datetime,
) -> None:
    if due_at is None:
        return
    if totals["next_due"] is None or due_at < totals["next_due"]:
        totals["next_due"] = due_at
    if due_at < as_of:
        totals["overdue"] += balance
        totals["overdue_ids"].append(charge_id)


def _current_payment_summary(
    conn: Any, business_id: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    payment_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT p.id, p.amount_cents, p.status, p.confirmed_at,
                   COALESCE((
                       SELECT SUM(a.amount_cents)
                       FROM billing_payment_allocations a
                       WHERE a.business_id = p.business_id AND a.payment_id = p.id
                   ), 0) AS allocated_cents
            FROM billing_payments p
            WHERE p.business_id = ? ORDER BY p.id ASC
            """,
            (business_id,),
        ).fetchall()
    ]
    return _aggregate_current_payments(payment_rows), payment_rows


def _aggregate_current_payments(payment_rows: list[dict[str, Any]]) -> dict[str, int]:
    money_received = 0
    credit = 0
    voided_payments = 0
    for payment in payment_rows:
        amount = int(payment["amount_cents"])
        if payment["status"] == "confirmed":
            money_received += amount
            credit += max(0, amount - int(payment["allocated_cents"] or 0))
        elif payment["status"] == "voided":
            voided_payments += amount
    return {"money_received": money_received, "credit": credit, "voided_payments": voided_payments}


def _current_summary(
    conn: Any, business_id: int, as_of: dt.datetime, generated_at: dt.datetime
) -> dict[str, Any]:
    charge_totals, charge_rows = _current_charge_summary(conn, business_id, as_of)
    payment_totals, payment_rows = _current_payment_summary(conn, business_id)
    snapshot = _active_subscription_snapshot(conn, business_id)
    return _summary_from_current_rows(
        business_id,
        as_of,
        generated_at,
        snapshot,
        (charge_totals, charge_rows),
        (payment_totals, payment_rows),
    )


def _summary_from_current_rows(
    business_id: int,
    as_of: dt.datetime,
    generated_at: dt.datetime,
    snapshot: dict[str, Any],
    charge_data: tuple[dict[str, Any], list[dict[str, Any]]],
    payment_data: tuple[dict[str, Any], list[dict[str, Any]]],
) -> dict[str, Any]:
    charge_totals, charge_rows = charge_data
    payment_totals, payment_rows = payment_data
    counts = _summary_counts_from_current(
        charge_rows, payment_rows, charge_totals["overdue_ids"], charge_totals["open_count"]
    )
    return {
        "business_id": business_id,
        "currency": CURRENCY,
        "basis": "current",
        "as_of": _format_utc(as_of),
        "generated_at": _format_utc(generated_at),
        "ledger_complete": True,
        **snapshot,
        "total_charged_cents": charge_totals["total_charged"],
        "money_received_cents": payment_totals["money_received"],
        "applied_to_charges_cents": charge_totals["applied_to_charges"],
        "written_off_cents": charge_totals["written_off"],
        "outstanding_cents": charge_totals["outstanding"],
        "overdue_cents": charge_totals["overdue"],
        "not_due_cents": charge_totals["outstanding"] - charge_totals["overdue"],
        "credit_cents": payment_totals["credit"],
        "voided_charges_cents": charge_totals["voided_charges"],
        "voided_payments_cents": payment_totals["voided_payments"],
        "next_due_at": _format_utc(charge_totals["next_due"])
        if charge_totals["next_due"]
        else None,
        "counts": counts,
        "overdue_charge_ids": charge_totals["overdue_ids"],
    }


def _historical_charge_status_at_cutoff(payment: dict[str, Any], as_of: dt.datetime) -> str:
    confirmed = _to_datetime(payment.get("confirmed_event_at") or payment.get("confirmed_at"))
    voided = _to_datetime(payment.get("voided_event_at"))
    rejected = _to_datetime(payment.get("rejected_event_at") or payment.get("rejected_at"))
    confirmed_at_cutoff = confirmed is not None and confirmed <= as_of
    voided_at_cutoff = voided is not None and voided <= as_of
    rejected_at_cutoff = rejected is not None and rejected <= as_of
    if confirmed_at_cutoff and voided_at_cutoff:
        return "voided"
    if confirmed_at_cutoff:
        return "confirmed"
    if rejected_at_cutoff:
        return "rejected"
    return "pending"


def _historical_charge_rows(
    rows: list[dict[str, Any]], as_of: dt.datetime
) -> tuple[dict[int, dict[str, Any]], int, int]:
    included: dict[int, dict[str, Any]] = {}
    voided_amount = 0
    voided_count = 0
    for charge in rows:
        issued_at = _to_datetime(charge.get("issued_at") or charge.get("created_at"))
        if issued_at is None or issued_at > as_of:
            continue
        charge_id = int(charge["id"])
        voided_at = _to_datetime(charge.get("voided_event_at"))
        if voided_at is not None and voided_at <= as_of:
            voided_amount += int(charge["amount_cents"])
            voided_count += 1
            continue
        included[charge_id] = {
            "id": charge_id,
            "amount_cents": int(charge["amount_cents"]),
            "due_at": _to_datetime(charge.get("due_at")),
            "applied_cents": 0,
            "written_off_cents": 0,
        }
    return included, voided_amount, voided_count


def _historical_payment_rows(
    rows: list[dict[str, Any]], as_of: dt.datetime
) -> tuple[dict[int, dict[str, Any]], int, int, int, dict[str, int]]:
    active: dict[int, dict[str, Any]] = {}
    registered = 0
    received = 0
    voided = 0
    counts = {"pending": 0, "confirmed": 0, "rejected": 0, "voided": 0}
    for payment in rows:
        registered_at = _to_datetime(payment.get("registered_at"))
        if registered_at is not None and registered_at <= as_of:
            registered += 1
        if registered_at is not None and registered_at > as_of:
            continue
        state = _historical_charge_status_at_cutoff(payment, as_of)
        counts[state] += 1
        payment_id = int(payment["id"])
        amount = int(payment["amount_cents"])
        if state == "confirmed":
            active[payment_id] = {"id": payment_id, "amount_cents": amount, "allocated_cents": 0}
            received += amount
        elif state == "voided":
            voided += amount
    return active, registered, received, voided, counts


def _apply_historical_allocations(
    rows: list[dict[str, Any]],
    active_payments: dict[int, dict[str, Any]],
    included_charges: dict[int, dict[str, Any]],
    as_of: dt.datetime,
) -> int:
    applied_total = 0
    for allocation in rows:
        created_at = _to_datetime(allocation.get("created_at"))
        if created_at is None or created_at > as_of:
            continue
        active_payment = active_payments.get(int(allocation["payment_id"]))
        if active_payment is None:
            continue
        amount = int(allocation["amount_cents"])
        active_payment["allocated_cents"] += amount
        charge = included_charges.get(int(allocation["charge_id"]))
        if charge is not None:
            charge["applied_cents"] += amount
            applied_total += amount
    return applied_total


def _apply_historical_adjustments(
    rows: list[dict[str, Any]], included_charges: dict[int, dict[str, Any]], as_of: dt.datetime
) -> None:
    for adjustment in rows:
        created_at = _to_datetime(adjustment.get("created_at"))
        if created_at is None or created_at > as_of:
            continue
        charge = included_charges.get(int(adjustment["charge_id"]))
        if charge is not None:
            charge["written_off_cents"] += int(adjustment["amount_cents"])


def _historical_charge_totals(
    included_charges: dict[int, dict[str, Any]], as_of: dt.datetime
) -> dict[str, Any]:
    totals: dict[str, Any] = {
        "total_charged": 0,
        "written_off": 0,
        "outstanding": 0,
        "overdue": 0,
        "overdue_ids": [],
        "open_count": 0,
        "next_due": None,
        "status_counts": {"pending": 0, "partial": 0, "paid": 0, "written_off": 0, "settled": 0},
    }
    for charge in included_charges.values():
        amount = int(charge["amount_cents"])
        applied = min(amount, int(charge["applied_cents"]))
        written = min(amount - applied, int(charge["written_off_cents"]))
        balance = max(0, amount - applied - written)
        totals["total_charged"] += amount
        totals["written_off"] += written
        totals["outstanding"] += balance
        status = _compute_charge_status(amount, applied, written)
        totals["status_counts"][status] += 1
        if balance <= 0:
            continue
        totals["open_count"] += 1
        due_at = charge.get("due_at")
        if not isinstance(due_at, dt.datetime):
            continue
        if totals["next_due"] is None or due_at < totals["next_due"]:
            totals["next_due"] = due_at
        if due_at < as_of:
            totals["overdue"] += balance
            totals["overdue_ids"].append(int(charge["id"]))
    return totals


def _load_historical_ledger(conn: Any, business_id: int) -> tuple[list, list, list, list]:
    charge_rows = conn.execute(
        """
        SELECT c.id, c.amount_cents, c.due_at, c.created_at,
               (SELECT MIN(e.occurred_at) FROM billing_events e
                WHERE e.business_id = c.business_id AND e.charge_id = c.id
                  AND e.event_type = 'charge_issued') AS issued_at,
               (SELECT MIN(e.occurred_at) FROM billing_events e
                WHERE e.business_id = c.business_id AND e.charge_id = c.id
                  AND e.event_type = 'charge_voided') AS voided_event_at
        FROM billing_charges c
        WHERE c.business_id = ? ORDER BY c.id ASC
        """,
        (business_id,),
    ).fetchall()
    payment_rows = conn.execute(
        """
        SELECT p.id, p.amount_cents, p.registered_at, p.confirmed_at,
               p.rejected_at, p.voided_at,
               (SELECT MIN(e.occurred_at) FROM billing_events e
                WHERE e.business_id = p.business_id AND e.payment_id = p.id
                  AND e.event_type = 'payment_confirmed') AS confirmed_event_at,
               (SELECT MIN(e.occurred_at) FROM billing_events e
                WHERE e.business_id = p.business_id AND e.payment_id = p.id
                  AND e.event_type = 'payment_rejected') AS rejected_event_at,
               (SELECT MIN(e.occurred_at) FROM billing_events e
                WHERE e.business_id = p.business_id AND e.payment_id = p.id
                  AND e.event_type = 'payment_voided') AS voided_event_at
        FROM billing_payments p
        WHERE p.business_id = ? ORDER BY p.id ASC
        """,
        (business_id,),
    ).fetchall()
    allocation_rows = conn.execute(
        "SELECT payment_id, charge_id, amount_cents, created_at FROM billing_payment_allocations "
        "WHERE business_id = ? ORDER BY id ASC",
        (business_id,),
    ).fetchall()
    adjustment_rows = conn.execute(
        "SELECT charge_id, amount_cents, created_at FROM billing_charge_adjustments "
        "WHERE business_id = ? ORDER BY id ASC",
        (business_id,),
    ).fetchall()
    return (
        [dict(row) for row in charge_rows],
        [dict(row) for row in payment_rows],
        [dict(row) for row in allocation_rows],
        [dict(row) for row in adjustment_rows],
    )


def _historical_summary(
    conn: Any, business_id: int, as_of: dt.datetime, generated_at: dt.datetime
) -> dict[str, Any]:
    cutoff_text = _format_utc(as_of)
    assert cutoff_text is not None
    charge_rows, payment_rows, allocation_rows, adjustment_rows = _load_historical_ledger(
        conn, business_id
    )
    included_charges, voided_charges, voided_charge_count = _historical_charge_rows(
        charge_rows, as_of
    )
    active_payments, payments_registered, money_received, voided_payments, payment_counts = (
        _historical_payment_rows(payment_rows, as_of)
    )
    applied_to_charges = _apply_historical_allocations(
        allocation_rows, active_payments, included_charges, as_of
    )
    _apply_historical_adjustments(adjustment_rows, included_charges, as_of)
    credit = sum(
        max(0, int(payment["amount_cents"]) - int(payment["allocated_cents"]))
        for payment in active_payments.values()
    )
    totals = _historical_charge_totals(included_charges, as_of)
    snapshot = _active_subscription_snapshot(conn, business_id)
    status_counts = totals["status_counts"]
    overdue_ids = totals["overdue_ids"]
    counts = {
        "charges_total": len(included_charges) + voided_charge_count,
        "charges_active": len(included_charges),
        "charges_pending": status_counts["pending"],
        "charges_partial": status_counts["partial"],
        "charges_paid": status_counts["paid"],
        "charges_written_off": status_counts["written_off"],
        "charges_settled": status_counts["settled"],
        "charges_void": voided_charge_count,
        "charges_overdue": len(overdue_ids),
        "charges_with_balance": totals["open_count"],
        "payments_total": payments_registered,
        "payments_pending": payment_counts["pending"],
        "payments_confirmed": payment_counts["confirmed"],
        "payments_rejected": payment_counts["rejected"],
        "payments_voided": payment_counts["voided"],
    }
    return {
        "business_id": business_id,
        "currency": CURRENCY,
        "basis": "historical",
        "as_of": cutoff_text,
        "generated_at": _format_utc(generated_at),
        "ledger_complete": True,
        **snapshot,
        "total_charged_cents": totals["total_charged"],
        "money_received_cents": money_received,
        "applied_to_charges_cents": applied_to_charges,
        "written_off_cents": totals["written_off"],
        "outstanding_cents": totals["outstanding"],
        "overdue_cents": totals["overdue"],
        "not_due_cents": totals["outstanding"] - totals["overdue"],
        "credit_cents": credit,
        "voided_charges_cents": voided_charges,
        "voided_payments_cents": voided_payments,
        "next_due_at": _format_utc(totals["next_due"]) if totals["next_due"] else None,
        "counts": counts,
        "overdue_charge_ids": overdue_ids,
    }


def get_business_billing_summary(
    business_id: int, as_of: dt.datetime | str | None = None, basis: str = "current"
) -> dict[str, Any]:
    business = _clean_business_id(business_id)
    basis_clean = str(basis or "current").strip()
    if basis_clean not in ("current", "historical"):
        raise BillingValidationError(
            "Base de resumen invalida (use current o historical).", code="invalid_basis"
        )
    if basis_clean == "historical":
        if as_of in (None, ""):
            raise BillingValidationError(
                "El resumen historico requiere as_of en UTC.", code="as_of_required"
            )
        cutoff = _parse_utc(as_of, "Corte as_of")
        assert cutoff is not None
    else:
        cutoff = _resolve_at_time(as_of)
    generated_at = _now_utc()
    with _read_conn() as conn:
        _load_business_row(conn, business)
        if basis_clean == "historical":
            return _historical_summary(conn, business, cutoff, generated_at)
        return _current_summary(conn, business, cutoff, generated_at)


def get_collections_contract(
    business_id: int, as_of: dt.datetime | str | None = None
) -> dict[str, Any]:
    business = _clean_business_id(business_id)
    summary = get_business_billing_summary(business, as_of=as_of, basis="current")
    contract = subs_svc.get_billing_contract(business)
    return {
        "business_id": business,
        "currency": CURRENCY,
        "generated_at": summary["generated_at"],
        "informative": True,
        "authorizes_charges": False,
        "authorizes_collections": False,
        "billing_contract": contract,
        "commercial_contract": contract,
        "billing_summary": summary,
        "summary": summary,
    }


def get_business_portal_billing_contract(
    business_id: int, as_of: dt.datetime | str | None = None
) -> dict[str, Any]:
    """Contrato de lectura para A-15.8, sin acciones ni datos de operadores."""
    from services.billing_portal import get_business_portal_billing_contract as build_contract

    return build_contract(business_id, as_of)
