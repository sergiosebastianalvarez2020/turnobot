"""Motor comercial de suscripciones por comercio (A-15.6).

Administra asignación de planes, prueba gratuita, períodos (mensual, trimestral,
semestral y anual con manejo de fin de mes), cambios explícitos de plan,
renovación manual, vencimiento, reactivación y cancelación.

Reutiliza el catálogo y ``calculate_effective_offer()`` de A-15.5, congela
snapshots históricos inmutables en ARS, separa estado comercial de estado
operativo, y expone el contrato para A-15.7 sin implementar cobros.
"""

from __future__ import annotations

import calendar
import datetime as dt
import json
import sqlite3
import uuid
from contextlib import contextmanager
from typing import Any, NotRequired, TypedDict, Unpack

from database import database as db
from services import commercial_plans as plans_svc

CURRENCY_ARS = plans_svc.CURRENCY_ARS
_SUBSCRIPTION_LOCK_BASE = 5_000_000_000

COMMERCIAL_STATUSES: dict[str, str] = {
    "trialing": "En prueba",
    "active": "Activa",
    "past_due": "Vencida (gracia)",
    "expired": "Vencida",
    "canceled": "Cancelada",
}

OPERATIONAL_STATUSES: dict[str, str] = {
    "enabled": "Habilitada",
    "grace": "En gracia",
    "restricted": "Restringida",
    "suspended": "Suspendida",
}

PERIOD_MONTHS: dict[str, int] = {"monthly": 1, "quarterly": 3, "semiannual": 6, "annual": 12}

_RENEWABLE_STATUSES = frozenset({"trialing", "active", "past_due"})
_REACTIVATABLE_STATUSES = frozenset({"past_due", "expired"})
_CANCELABLE_STATUSES = frozenset({"trialing", "active", "past_due", "expired"})


class SubscriptionError(ValueError):
    """Error de validación o regla de negocio del motor de suscripciones."""


class SubscriptionNotFoundError(SubscriptionError):
    """Suscripción o entidad asociada no encontrada."""


class SubscriptionConflictError(SubscriptionError):
    """Conflicto de unicidad o estado incompatible de suscripción."""


def _now_utc() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def _format_utc(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(dt.UTC).replace(microsecond=0).isoformat()


def _parse_at_time(at_time: dt.datetime | str | None) -> dt.datetime:
    if at_time is None:
        return _now_utc()
    if isinstance(at_time, dt.datetime):
        parsed = at_time if at_time.tzinfo else at_time.replace(tzinfo=dt.UTC)
        return parsed.astimezone(dt.UTC).replace(microsecond=0)
    raw = str(at_time).strip()
    if not raw:
        return _now_utc()
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = dt.datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise SubscriptionError("Formato de fecha inválido para la operación.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.UTC)
    return parsed.astimezone(dt.UTC).replace(microsecond=0)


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


def add_billing_period(
    start_dt: dt.datetime, billing_period: str, *, anchor_day: int | None = None
) -> dt.datetime:
    """Suma 1, 3, 6 o 12 meses calendario manejando fin de mes y años bisiestos."""
    if billing_period not in PERIOD_MONTHS:
        raise SubscriptionError("Periodicidad de facturación inválida.")
    months = PERIOD_MONTHS[billing_period]
    base = start_dt.astimezone(dt.UTC) if start_dt.tzinfo else start_dt.replace(tzinfo=dt.UTC)
    total_months = (base.year * 12 + (base.month - 1)) + months
    target_year = total_months // 12
    target_month = (total_months % 12) + 1
    desired_day = anchor_day if anchor_day is not None else base.day
    max_day = calendar.monthrange(target_year, target_month)[1]
    target_day = min(max(1, int(desired_day)), max_day)
    return base.replace(year=target_year, month=target_month, day=target_day)


def _clean_idempotency_key(value: str | None) -> str:
    if value is None:
        return uuid.uuid4().hex
    cleaned = str(value).strip()
    if not cleaned:
        return uuid.uuid4().hex
    if len(cleaned) > 128:
        raise SubscriptionError("La clave de idempotencia no puede superar 128 caracteres.")
    return cleaned


def _clean_text(value: Any, limit: int, label: str, *, required: bool = False) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise SubscriptionError(f"{label}: campo obligatorio.")
    if len(text) > limit:
        raise SubscriptionError(f"{label}: no puede superar {limit} caracteres.")
    return text


def _is_unique_error(exc: Exception) -> bool:
    if isinstance(exc, sqlite3.IntegrityError):
        return True
    sqlstate = getattr(exc, "sqlstate", None) or getattr(
        getattr(exc, "__cause__", None), "sqlstate", None
    )
    return (
        sqlstate == "23505" or "unique" in str(exc).lower() or "duplicate key" in str(exc).lower()
    )


@contextmanager
def _subscription_write_tx(business_id: int):
    conn = db.get_connection()
    try:
        if db.get_backend() == "postgresql":
            conn.execute(
                "SELECT pg_advisory_xact_lock(?::bigint)",
                (_SUBSCRIPTION_LOCK_BASE + int(business_id),),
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


def _audit(conn: Any, actor: dict[str, Any], action: str, detail: str, *, business_id: int) -> None:
    db._insert_platform_action(
        conn,
        actor.get("id"),
        actor.get("email", ""),
        business_id,
        action,
        detail,
        actor.get("ip", ""),
    )


def _hydrate_event(row: Any) -> dict[str, Any]:
    item = dict(row)
    for key in ("features_snapshot", "applied_rules", "metadata"):
        json_key = f"{key}_json" if key != "metadata" else "metadata_json"
        try:
            item[key] = json.loads(item[json_key])
        except (TypeError, ValueError):
            item[key] = [] if key == "applied_rules" else {}
    item["effective_price_formatted"] = plans_svc.format_cents_ars(item["effective_price_cents"])
    item["effective_setup_fee_formatted"] = plans_svc.format_cents_ars(
        item["effective_setup_fee_cents"]
    )
    return item


def _hydrate_subscription(
    row: Any, *, events: list[dict[str, Any]] | None = None, idempotent_replay: bool = False
) -> dict[str, Any]:
    item = dict(row)
    try:
        item["features_snapshot"] = json.loads(item["features_snapshot_json"])
    except (TypeError, ValueError):
        item["features_snapshot"] = {}
    try:
        item["applied_rules"] = json.loads(item["applied_rules_json"])
    except (TypeError, ValueError):
        item["applied_rules"] = []
    item["commercial_status_label"] = COMMERCIAL_STATUSES.get(
        item["commercial_status"], item["commercial_status"]
    )
    item["operational_status_label"] = OPERATIONAL_STATUSES.get(
        item["operational_status"], item["operational_status"]
    )
    item["billing_period_label"] = plans_svc.BILLING_PERIODS.get(
        item["billing_period"], item["billing_period"]
    )
    item["service_mode_label"] = plans_svc.SERVICE_MODES.get(
        item["service_mode"], item["service_mode"]
    )
    item["base_price_formatted"] = plans_svc.format_cents_ars(item["base_price_cents"])
    item["effective_price_formatted"] = plans_svc.format_cents_ars(item["effective_price_cents"])
    item["base_setup_fee_formatted"] = plans_svc.format_cents_ars(item["base_setup_fee_cents"])
    item["effective_setup_fee_formatted"] = plans_svc.format_cents_ars(
        item["effective_setup_fee_cents"]
    )
    item["idempotent_replay"] = idempotent_replay
    if events is not None:
        item["events"] = events
    return item


def _fetch_subscription_row(conn: Any, subscription_id: int) -> Any:
    row = conn.execute(
        """
        SELECT s.*, b.name AS business_name, b.slug AS business_slug, b.active AS business_active
        FROM business_subscriptions s
        JOIN businesses b ON b.id = s.business_id
        WHERE s.id = ?
        """,
        (subscription_id,),
    ).fetchone()
    if not row:
        raise SubscriptionNotFoundError("Suscripción no encontrada.")
    return row


def _fetch_events(conn: Any, subscription_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM subscription_events WHERE subscription_id = ? ORDER BY id DESC",
        (subscription_id,),
    ).fetchall()
    return [_hydrate_event(r) for r in rows]


def _load_business(conn: Any, business_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id, name, slug, active FROM businesses WHERE id = ?", (business_id,)
    ).fetchone()
    if not row:
        raise SubscriptionNotFoundError("Comercio no encontrado.")
    return dict(row)


def _load_available_plan_and_version(
    conn: Any, plan_id: int, at_dt: dt.datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    plan_row = conn.execute("SELECT * FROM commercial_plans WHERE id = ?", (plan_id,)).fetchone()
    if not plan_row:
        raise SubscriptionNotFoundError("Plan comercial no encontrado.")
    plan = dict(plan_row)
    if plan["status"] != "active":
        raise SubscriptionError("El plan seleccionado no está activo.")
    if not bool(plan["available_for_new"]):
        raise SubscriptionError(
            "El plan seleccionado no está disponible para nuevas contrataciones."
        )
    if not plan.get("current_version_id"):
        raise SubscriptionError("El plan seleccionado no tiene una versión vigente.")

    ver_row = conn.execute(
        "SELECT * FROM commercial_plan_versions WHERE id = ? AND plan_id = ?",
        (plan["current_version_id"], plan_id),
    ).fetchone()
    if not ver_row:
        raise SubscriptionError("La versión vigente del plan no fue encontrada.")
    version = plans_svc._hydrate_version(ver_row)
    eff_from = _to_datetime(version["effective_from"])
    eff_until = _to_datetime(version["effective_until"])
    if eff_from is not None and eff_from > at_dt:
        raise SubscriptionError("La versión del plan aún no se encuentra vigente.")
    if eff_until is not None and eff_until < at_dt:
        raise SubscriptionError("La versión del plan ya no se encuentra vigente.")
    return plan, version


def _load_valid_promotion(
    conn: Any, promotion_id: int | None, plan_id: int, at_dt: dt.datetime
) -> dict[str, Any] | None:
    if promotion_id is None:
        return None
    row = conn.execute(
        "SELECT * FROM commercial_promotions WHERE id = ?", (promotion_id,)
    ).fetchone()
    if not row:
        raise SubscriptionNotFoundError("Promoción comercial no encontrada.")
    promo = plans_svc._hydrate_promotion(row)
    if not plans_svc._is_window_active(promo, at_dt, plan_id):
        raise SubscriptionError("La promoción no está vigente o no aplica al plan seleccionado.")
    return promo


def _load_valid_condition(
    conn: Any, condition_id: int | None, business_id: int, plan_id: int, at_dt: dt.datetime
) -> dict[str, Any] | None:
    if condition_id is None:
        return None
    row = conn.execute(
        "SELECT * FROM commercial_business_conditions WHERE id = ?", (condition_id,)
    ).fetchone()
    if not row:
        raise SubscriptionNotFoundError("Condición comercial del comercio no encontrada.")
    cond = plans_svc._hydrate_condition(row)
    if int(cond["business_id"]) != int(business_id):
        raise SubscriptionError("La condición comercial pertenece a otro comercio.")
    if not plans_svc._is_window_active(cond, at_dt, plan_id):
        raise SubscriptionError(
            "La condición comercial no está vigente o no aplica al plan seleccionado."
        )
    return cond


class _SubscriptionEventData(TypedDict):
    subscription_id: int
    business_id: int
    event_type: str
    idempotency_key: str
    from_commercial_status: str
    to_commercial_status: str
    from_operational_status: str
    to_operational_status: str
    plan_version_id: int
    effective_price_cents: int
    effective_setup_fee_cents: int
    billing_period: str
    features_snapshot_json: str
    applied_rules_json: str
    period_start: str | None
    period_end: str | None
    reason: str
    actor: dict[str, Any]
    metadata: NotRequired[dict[str, Any] | None]


def _record_event(conn: Any, **event: Unpack[_SubscriptionEventData]) -> None:
    conn.execute(
        """
        INSERT INTO subscription_events (
            subscription_id, business_id, event_type, idempotency_key,
            from_commercial_status, to_commercial_status,
            from_operational_status, to_operational_status,
            plan_version_id, currency, effective_price_cents, effective_setup_fee_cents,
            billing_period, features_snapshot_json, applied_rules_json,
            period_start, period_end, reason, metadata_json,
            actor_platform_user_id, actor_email
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event["subscription_id"],
            event["business_id"],
            event["event_type"],
            event["idempotency_key"],
            event["from_commercial_status"],
            event["to_commercial_status"],
            event["from_operational_status"],
            event["to_operational_status"],
            event["plan_version_id"],
            CURRENCY_ARS,
            event["effective_price_cents"],
            event["effective_setup_fee_cents"],
            event["billing_period"],
            event["features_snapshot_json"],
            event["applied_rules_json"],
            event["period_start"],
            event["period_end"],
            event["reason"],
            json.dumps(event.get("metadata") or {}, sort_keys=True),
            event["actor"].get("id"),
            event["actor"].get("email", ""),
        ),
    )


def _find_event_replay(
    conn: Any,
    subscription_id: int,
    event_type: str,
    idempotency_key: str,
    *,
    to_commercial_status: str | None = None,
) -> dict[str, Any] | None:
    query = """
        SELECT id FROM subscription_events
        WHERE subscription_id = ? AND event_type = ? AND idempotency_key = ?
        """
    params: tuple[Any, ...] = (subscription_id, event_type, idempotency_key)
    if to_commercial_status is not None:
        query += " AND to_commercial_status = ?"
        params = (*params, to_commercial_status)
    existing = conn.execute(query, params).fetchone()
    if not existing:
        return None
    row = _fetch_subscription_row(conn, subscription_id)
    return _hydrate_subscription(
        row, events=_fetch_events(conn, subscription_id), idempotent_replay=True
    )


def create_subscription(
    business_id: int,
    plan_id: int,
    actor: dict[str, Any],
    *,
    promotion_id: int | None = None,
    business_condition_id: int | None = None,
    use_trial: bool | None = None,
    operational_status: str = "enabled",
    idempotency_key: str | None = None,
    notes: str = "",
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    """Asigna un plan comercial a un comercio congelando versión, precio y alcance."""
    if operational_status not in OPERATIONAL_STATUSES:
        raise SubscriptionError("Estado operativo inválido.")
    idem_key = _clean_idempotency_key(idempotency_key)
    cleaned_notes = _clean_text(notes, 500, "Notas")
    at_dt = _parse_at_time(at_time)

    with _subscription_write_tx(business_id) as conn:
        replay = conn.execute(
            """
            SELECT s.*, b.name AS business_name, b.slug AS business_slug,
                   b.active AS business_active
            FROM business_subscriptions s
            JOIN businesses b ON b.id = s.business_id
            WHERE s.business_id = ? AND s.idempotency_key = ?
            """,
            (business_id, idem_key),
        ).fetchone()
        if replay:
            return _hydrate_subscription(
                replay, events=_fetch_events(conn, replay["id"]), idempotent_replay=True
            )

        current = conn.execute(
            """
            SELECT id, commercial_status FROM business_subscriptions
            WHERE business_id = ? AND commercial_status != 'canceled'
            """,
            (business_id,),
        ).fetchone()
        if current:
            raise SubscriptionConflictError(
                "El comercio ya posee una suscripción vigente; cancelala antes de contratar otra."
            )

        _load_business(conn, business_id)
        plan, version = _load_available_plan_and_version(conn, plan_id, at_dt)
        promo = _load_valid_promotion(conn, promotion_id, plan_id, at_dt)
        cond = _load_valid_condition(conn, business_condition_id, business_id, plan_id, at_dt)

        offer = plans_svc.calculate_effective_offer(
            version, promotion=promo, business_condition=cond, at_time=at_dt
        )
        trial_days = int(offer["effective_trial_days"])
        if use_trial is True and trial_days <= 0:
            raise SubscriptionError("La oferta seleccionada no incluye días de prueba gratuita.")
        start_in_trial = (trial_days > 0) if use_trial is None else bool(use_trial)

        started_iso = _format_utc(at_dt)
        if start_in_trial:
            commercial_status = "trialing"
            trial_starts_iso = started_iso
            trial_ends_dt = at_dt + dt.timedelta(days=trial_days)
            trial_ends_iso = _format_utc(trial_ends_dt)
            period_start_iso = started_iso
            period_end_iso = trial_ends_iso
        else:
            commercial_status = "active"
            trial_starts_iso = None
            trial_ends_iso = None
            period_start_iso = started_iso
            period_end_iso = _format_utc(
                add_billing_period(at_dt, version["billing_period"], anchor_day=at_dt.day)
            )

        features_json = json.dumps(version["features"], sort_keys=True)
        rules_json = json.dumps(offer["applied_rules"], ensure_ascii=False)

        try:
            cur = conn.execute(
                """
                INSERT INTO business_subscriptions (
                    business_id, plan_id, plan_version_id, promotion_id, business_condition_id,
                    commercial_status, operational_status,
                    plan_code_snapshot, plan_name_snapshot, version_number_snapshot,
                    currency, billing_period, service_mode,
                    base_price_cents, effective_price_cents,
                    base_setup_fee_cents, effective_setup_fee_cents,
                    trial_days_snapshot, features_snapshot_json, applied_rules_json,
                    billing_anchor_day, started_at, trial_starts_at, trial_ends_at,
                    current_period_start, current_period_end,
                    idempotency_key, notes,
                    created_by_platform_user_id, created_by_email,
                    updated_by_platform_user_id, updated_by_email
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    business_id,
                    plan["id"],
                    version["id"],
                    promo["id"] if promo else None,
                    cond["id"] if cond else None,
                    commercial_status,
                    operational_status,
                    plan["code"],
                    plan["name"],
                    version["version_number"],
                    CURRENCY_ARS,
                    version["billing_period"],
                    version["service_mode"],
                    offer["base_price_cents"],
                    offer["final_price_cents"],
                    offer["base_setup_fee_cents"],
                    offer["final_setup_fee_cents"],
                    trial_days,
                    features_json,
                    rules_json,
                    at_dt.day,
                    started_iso,
                    trial_starts_iso,
                    trial_ends_iso,
                    period_start_iso,
                    period_end_iso,
                    idem_key,
                    cleaned_notes,
                    actor.get("id"),
                    actor.get("email", ""),
                    actor.get("id"),
                    actor.get("email", ""),
                ),
            )
            sub_id = int(cur.lastrowid)
        except Exception as exc:
            if _is_unique_error(exc):
                conn.rollback()
                raise SubscriptionConflictError(
                    "Conflicto de concurrencia o idempotencia al crear la suscripción."
                ) from exc
            raise

        _record_event(
            conn,
            subscription_id=sub_id,
            business_id=business_id,
            event_type="created",
            idempotency_key=idem_key,
            from_commercial_status="",
            to_commercial_status=commercial_status,
            from_operational_status="",
            to_operational_status=operational_status,
            plan_version_id=version["id"],
            effective_price_cents=offer["final_price_cents"],
            effective_setup_fee_cents=offer["final_setup_fee_cents"],
            billing_period=version["billing_period"],
            features_snapshot_json=features_json,
            applied_rules_json=rules_json,
            period_start=period_start_iso,
            period_end=period_end_iso,
            reason=cleaned_notes or "Alta de suscripción",
            actor=actor,
            metadata={"use_trial": start_in_trial, "trial_days": trial_days},
        )
        _audit(
            conn,
            actor,
            "subscription_created",
            (
                f"sub={sub_id} plan={plan['code']} v{version['version_number']} "
                f"status={commercial_status} price={offer['final_price_cents']}"
            ),
            business_id=business_id,
        )
        row = _fetch_subscription_row(conn, sub_id)
        events = _fetch_events(conn, sub_id)

    return _hydrate_subscription(row, events=events)


def _subscription_business_id(subscription_id: int) -> int:
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT business_id FROM business_subscriptions WHERE id = ?", (subscription_id,)
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise SubscriptionNotFoundError("Suscripción no encontrada.")
    return int(row["business_id"])


def renew_subscription(
    subscription_id: int,
    actor: dict[str, Any],
    *,
    reason: str = "",
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    """Renueva manualmente la suscripción conservando precios y sin reiniciar prueba."""
    idem_key = _clean_idempotency_key(idempotency_key)
    cleaned_reason = _clean_text(reason, 300, "Motivo") or "Renovación manual"
    at_dt = _parse_at_time(at_time)
    business_id = _subscription_business_id(subscription_id)

    with _subscription_write_tx(business_id) as conn:
        replay = _find_event_replay(conn, subscription_id, "renewed", idem_key)
        if replay is not None:
            return replay

        sub = dict(_fetch_subscription_row(conn, subscription_id))
        status = sub["commercial_status"]
        if status not in _RENEWABLE_STATUSES:
            raise SubscriptionConflictError(
                f"No se puede renovar una suscripción en estado '{status}'."
            )

        if status == "active":
            prev_end = _to_datetime(sub["current_period_end"])
            base_start = prev_end if (prev_end is not None and prev_end > at_dt) else at_dt
        else:
            base_start = at_dt

        new_end = add_billing_period(
            base_start, sub["billing_period"], anchor_day=int(sub["billing_anchor_day"])
        )
        period_start_iso = _format_utc(base_start)
        period_end_iso = _format_utc(new_end)
        now_iso = _format_utc(at_dt)
        new_renewal_count = int(sub["renewal_count"]) + 1

        conn.execute(
            """
            UPDATE business_subscriptions
            SET commercial_status = 'active',
                current_period_start = ?,
                current_period_end = ?,
                expired_at = NULL,
                renewal_count = ?,
                updated_by_platform_user_id = ?,
                updated_by_email = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                period_start_iso,
                period_end_iso,
                new_renewal_count,
                actor.get("id"),
                actor.get("email", ""),
                now_iso,
                subscription_id,
            ),
        )
        _record_event(
            conn,
            subscription_id=subscription_id,
            business_id=business_id,
            event_type="renewed",
            idempotency_key=idem_key,
            from_commercial_status=status,
            to_commercial_status="active",
            from_operational_status=sub["operational_status"],
            to_operational_status=sub["operational_status"],
            plan_version_id=sub["plan_version_id"],
            effective_price_cents=sub["effective_price_cents"],
            effective_setup_fee_cents=sub["effective_setup_fee_cents"],
            billing_period=sub["billing_period"],
            features_snapshot_json=sub["features_snapshot_json"],
            applied_rules_json=sub["applied_rules_json"],
            period_start=period_start_iso,
            period_end=period_end_iso,
            reason=cleaned_reason,
            actor=actor,
            metadata={"renewal_count": new_renewal_count},
        )
        _audit(
            conn,
            actor,
            "subscription_renewed",
            (
                f"sub={subscription_id} renewal={new_renewal_count} "
                f"price={sub['effective_price_cents']} end={period_end_iso}"
            ),
            business_id=business_id,
        )
        row = _fetch_subscription_row(conn, subscription_id)
        events = _fetch_events(conn, subscription_id)

    return _hydrate_subscription(row, events=events)


def change_subscription_plan(
    subscription_id: int,
    new_plan_id: int,
    actor: dict[str, Any],
    *,
    promotion_id: int | None = None,
    business_condition_id: int | None = None,
    reason: str = "",
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    """Cambia explícitamente el plan de una suscripción vigente y congela el nuevo snapshot."""
    idem_key = _clean_idempotency_key(idempotency_key)
    cleaned_reason = _clean_text(reason, 300, "Motivo del cambio", required=True)
    at_dt = _parse_at_time(at_time)
    business_id = _subscription_business_id(subscription_id)

    with _subscription_write_tx(business_id) as conn:
        replay = _find_event_replay(conn, subscription_id, "plan_changed", idem_key)
        if replay is not None:
            return replay

        sub = dict(_fetch_subscription_row(conn, subscription_id))
        status = sub["commercial_status"]
        if status not in _RENEWABLE_STATUSES:
            raise SubscriptionConflictError(f"No se puede cambiar el plan en estado '{status}'.")

        plan, version = _load_available_plan_and_version(conn, new_plan_id, at_dt)
        promo = _load_valid_promotion(conn, promotion_id, new_plan_id, at_dt)
        cond = _load_valid_condition(conn, business_condition_id, business_id, new_plan_id, at_dt)
        offer = plans_svc.calculate_effective_offer(
            version, promotion=promo, business_condition=cond, at_time=at_dt
        )

        features_json = json.dumps(version["features"], sort_keys=True)
        rules_json = json.dumps(offer["applied_rules"], ensure_ascii=False)
        now_iso = _format_utc(at_dt)

        if status == "trialing":
            period_start_iso = sub["current_period_start"]
            period_end_iso = sub["current_period_end"]
        else:
            period_start_iso = now_iso
            period_end_iso = _format_utc(
                add_billing_period(
                    at_dt, version["billing_period"], anchor_day=int(sub["billing_anchor_day"])
                )
            )

        conn.execute(
            """
            UPDATE business_subscriptions
            SET plan_id = ?,
                plan_version_id = ?,
                promotion_id = ?,
                business_condition_id = ?,
                plan_code_snapshot = ?,
                plan_name_snapshot = ?,
                version_number_snapshot = ?,
                billing_period = ?,
                service_mode = ?,
                base_price_cents = ?,
                effective_price_cents = ?,
                base_setup_fee_cents = ?,
                effective_setup_fee_cents = ?,
                features_snapshot_json = ?,
                applied_rules_json = ?,
                current_period_start = ?,
                current_period_end = ?,
                updated_by_platform_user_id = ?,
                updated_by_email = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                plan["id"],
                version["id"],
                promo["id"] if promo else None,
                cond["id"] if cond else None,
                plan["code"],
                plan["name"],
                version["version_number"],
                version["billing_period"],
                version["service_mode"],
                offer["base_price_cents"],
                offer["final_price_cents"],
                offer["base_setup_fee_cents"],
                offer["final_setup_fee_cents"],
                features_json,
                rules_json,
                period_start_iso,
                period_end_iso,
                actor.get("id"),
                actor.get("email", ""),
                now_iso,
                subscription_id,
            ),
        )
        _record_event(
            conn,
            subscription_id=subscription_id,
            business_id=business_id,
            event_type="plan_changed",
            idempotency_key=idem_key,
            from_commercial_status=status,
            to_commercial_status=status,
            from_operational_status=sub["operational_status"],
            to_operational_status=sub["operational_status"],
            plan_version_id=version["id"],
            effective_price_cents=offer["final_price_cents"],
            effective_setup_fee_cents=offer["final_setup_fee_cents"],
            billing_period=version["billing_period"],
            features_snapshot_json=features_json,
            applied_rules_json=rules_json,
            period_start=period_start_iso,
            period_end=period_end_iso,
            reason=cleaned_reason,
            actor=actor,
            metadata={"previous_plan_version_id": sub["plan_version_id"]},
        )
        _audit(
            conn,
            actor,
            "subscription_plan_changed",
            (
                f"sub={subscription_id} new_plan={plan['code']} v{version['version_number']} "
                f"price={offer['final_price_cents']} reason={cleaned_reason}"
            ),
            business_id=business_id,
        )
        row = _fetch_subscription_row(conn, subscription_id)
        events = _fetch_events(conn, subscription_id)

    return _hydrate_subscription(row, events=events)


def expire_subscription(
    subscription_id: int,
    actor: dict[str, Any],
    *,
    to_status: str = "expired",
    reason: str = "",
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    """Marca una suscripción como vencida (past_due o expired) sin suspender el comercio."""
    if to_status not in {"past_due", "expired"}:
        raise SubscriptionError("El estado de vencimiento debe ser 'past_due' o 'expired'.")
    idem_key = _clean_idempotency_key(idempotency_key)
    cleaned_reason = _clean_text(reason, 300, "Motivo") or "Vencimiento de período"
    at_dt = _parse_at_time(at_time)
    business_id = _subscription_business_id(subscription_id)

    with _subscription_write_tx(business_id) as conn:
        replay = _find_event_replay(
            conn, subscription_id, "expired", idem_key, to_commercial_status=to_status
        )
        if replay is not None:
            return replay

        sub = dict(_fetch_subscription_row(conn, subscription_id))
        status = sub["commercial_status"]
        if status not in _RENEWABLE_STATUSES:
            raise SubscriptionConflictError(
                f"No se puede vencer una suscripción en estado '{status}'."
            )
        if status == "past_due" and to_status == "past_due":
            raise SubscriptionConflictError("La suscripción ya se encuentra en estado 'past_due'.")

        now_iso = _format_utc(at_dt)
        conn.execute(
            """
            UPDATE business_subscriptions
            SET commercial_status = ?,
                expired_at = ?,
                updated_by_platform_user_id = ?,
                updated_by_email = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (to_status, now_iso, actor.get("id"), actor.get("email", ""), now_iso, subscription_id),
        )
        _record_event(
            conn,
            subscription_id=subscription_id,
            business_id=business_id,
            event_type="expired",
            idempotency_key=idem_key,
            from_commercial_status=status,
            to_commercial_status=to_status,
            from_operational_status=sub["operational_status"],
            to_operational_status=sub["operational_status"],
            plan_version_id=sub["plan_version_id"],
            effective_price_cents=sub["effective_price_cents"],
            effective_setup_fee_cents=sub["effective_setup_fee_cents"],
            billing_period=sub["billing_period"],
            features_snapshot_json=sub["features_snapshot_json"],
            applied_rules_json=sub["applied_rules_json"],
            period_start=sub["current_period_start"],
            period_end=sub["current_period_end"],
            reason=cleaned_reason,
            actor=actor,
        )
        _audit(
            conn,
            actor,
            "subscription_expired",
            f"sub={subscription_id} from={status} to={to_status} reason={cleaned_reason}",
            business_id=business_id,
        )
        row = _fetch_subscription_row(conn, subscription_id)
        events = _fetch_events(conn, subscription_id)

    return _hydrate_subscription(row, events=events)


def reactivate_subscription(
    subscription_id: int,
    actor: dict[str, Any],
    *,
    reason: str = "",
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    """Reactiva una suscripción vencida preservando precio congelado y sin reiniciar prueba."""
    idem_key = _clean_idempotency_key(idempotency_key)
    cleaned_reason = _clean_text(reason, 300, "Motivo") or "Reactivación manual"
    at_dt = _parse_at_time(at_time)
    business_id = _subscription_business_id(subscription_id)

    with _subscription_write_tx(business_id) as conn:
        replay = _find_event_replay(conn, subscription_id, "reactivated", idem_key)
        if replay is not None:
            return replay

        sub = dict(_fetch_subscription_row(conn, subscription_id))
        status = sub["commercial_status"]
        if status not in _REACTIVATABLE_STATUSES:
            raise SubscriptionConflictError(
                f"Solo se pueden reactivar suscripciones vencidas (estado actual: '{status}')."
            )

        period_start_iso = _format_utc(at_dt)
        period_end_iso = _format_utc(
            add_billing_period(
                at_dt, sub["billing_period"], anchor_day=int(sub["billing_anchor_day"])
            )
        )
        now_iso = _format_utc(at_dt)

        conn.execute(
            """
            UPDATE business_subscriptions
            SET commercial_status = 'active',
                current_period_start = ?,
                current_period_end = ?,
                expired_at = NULL,
                updated_by_platform_user_id = ?,
                updated_by_email = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                period_start_iso,
                period_end_iso,
                actor.get("id"),
                actor.get("email", ""),
                now_iso,
                subscription_id,
            ),
        )
        _record_event(
            conn,
            subscription_id=subscription_id,
            business_id=business_id,
            event_type="reactivated",
            idempotency_key=idem_key,
            from_commercial_status=status,
            to_commercial_status="active",
            from_operational_status=sub["operational_status"],
            to_operational_status=sub["operational_status"],
            plan_version_id=sub["plan_version_id"],
            effective_price_cents=sub["effective_price_cents"],
            effective_setup_fee_cents=sub["effective_setup_fee_cents"],
            billing_period=sub["billing_period"],
            features_snapshot_json=sub["features_snapshot_json"],
            applied_rules_json=sub["applied_rules_json"],
            period_start=period_start_iso,
            period_end=period_end_iso,
            reason=cleaned_reason,
            actor=actor,
        )
        _audit(
            conn,
            actor,
            "subscription_reactivated",
            f"sub={subscription_id} from={status} end={period_end_iso}",
            business_id=business_id,
        )
        row = _fetch_subscription_row(conn, subscription_id)
        events = _fetch_events(conn, subscription_id)

    return _hydrate_subscription(row, events=events)


def cancel_subscription(
    subscription_id: int,
    actor: dict[str, Any],
    *,
    reason: str = "",
    idempotency_key: str | None = None,
    at_time: dt.datetime | str | None = None,
) -> dict[str, Any]:
    """Cancela la suscripción conservando su historial y liberando nuevas contrataciones."""
    idem_key = _clean_idempotency_key(idempotency_key)
    cleaned_reason = _clean_text(reason, 300, "Motivo de cancelación", required=True)
    at_dt = _parse_at_time(at_time)
    business_id = _subscription_business_id(subscription_id)

    with _subscription_write_tx(business_id) as conn:
        replay = _find_event_replay(conn, subscription_id, "canceled", idem_key)
        if replay is not None:
            return replay

        sub = dict(_fetch_subscription_row(conn, subscription_id))
        status = sub["commercial_status"]
        if status not in _CANCELABLE_STATUSES:
            raise SubscriptionConflictError("La suscripción ya se encuentra cancelada.")

        now_iso = _format_utc(at_dt)
        conn.execute(
            """
            UPDATE business_subscriptions
            SET commercial_status = 'canceled',
                canceled_at = ?,
                cancel_reason = ?,
                updated_by_platform_user_id = ?,
                updated_by_email = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                now_iso,
                cleaned_reason,
                actor.get("id"),
                actor.get("email", ""),
                now_iso,
                subscription_id,
            ),
        )
        _record_event(
            conn,
            subscription_id=subscription_id,
            business_id=business_id,
            event_type="canceled",
            idempotency_key=idem_key,
            from_commercial_status=status,
            to_commercial_status="canceled",
            from_operational_status=sub["operational_status"],
            to_operational_status=sub["operational_status"],
            plan_version_id=sub["plan_version_id"],
            effective_price_cents=sub["effective_price_cents"],
            effective_setup_fee_cents=sub["effective_setup_fee_cents"],
            billing_period=sub["billing_period"],
            features_snapshot_json=sub["features_snapshot_json"],
            applied_rules_json=sub["applied_rules_json"],
            period_start=sub["current_period_start"],
            period_end=sub["current_period_end"],
            reason=cleaned_reason,
            actor=actor,
        )
        _audit(
            conn,
            actor,
            "subscription_canceled",
            f"sub={subscription_id} from={status} reason={cleaned_reason}",
            business_id=business_id,
        )
        row = _fetch_subscription_row(conn, subscription_id)
        events = _fetch_events(conn, subscription_id)

    return _hydrate_subscription(row, events=events)


def set_operational_status(
    subscription_id: int,
    operational_status: str,
    actor: dict[str, Any],
    *,
    reason: str = "",
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Actualiza el estado operativo de la suscripción de forma independiente al comercial."""
    if operational_status not in OPERATIONAL_STATUSES:
        raise SubscriptionError("Estado operativo inválido.")
    idem_key = _clean_idempotency_key(idempotency_key)
    cleaned_reason = _clean_text(reason, 300, "Motivo") or "Actualización de estado operativo"
    business_id = _subscription_business_id(subscription_id)

    with _subscription_write_tx(business_id) as conn:
        replay = _find_event_replay(conn, subscription_id, "operational_status_changed", idem_key)
        if replay is not None:
            return replay

        sub = dict(_fetch_subscription_row(conn, subscription_id))
        if sub["commercial_status"] == "canceled":
            raise SubscriptionConflictError(
                "No se puede modificar el estado operativo de una suscripción cancelada."
            )
        prev_op = sub["operational_status"]
        now_iso = _format_utc(_now_utc())

        conn.execute(
            """
            UPDATE business_subscriptions
            SET operational_status = ?,
                updated_by_platform_user_id = ?,
                updated_by_email = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (operational_status, actor.get("id"), actor.get("email", ""), now_iso, subscription_id),
        )
        _record_event(
            conn,
            subscription_id=subscription_id,
            business_id=business_id,
            event_type="operational_status_changed",
            idempotency_key=idem_key,
            from_commercial_status=sub["commercial_status"],
            to_commercial_status=sub["commercial_status"],
            from_operational_status=prev_op,
            to_operational_status=operational_status,
            plan_version_id=sub["plan_version_id"],
            effective_price_cents=sub["effective_price_cents"],
            effective_setup_fee_cents=sub["effective_setup_fee_cents"],
            billing_period=sub["billing_period"],
            features_snapshot_json=sub["features_snapshot_json"],
            applied_rules_json=sub["applied_rules_json"],
            period_start=sub["current_period_start"],
            period_end=sub["current_period_end"],
            reason=cleaned_reason,
            actor=actor,
        )
        _audit(
            conn,
            actor,
            "subscription_operational_status_changed",
            f"sub={subscription_id} from={prev_op} to={operational_status} reason={cleaned_reason}",
            business_id=business_id,
        )
        row = _fetch_subscription_row(conn, subscription_id)
        events = _fetch_events(conn, subscription_id)

    return _hydrate_subscription(row, events=events)


def get_subscription(subscription_id: int) -> dict[str, Any] | None:
    conn = db.get_connection()
    try:
        row = conn.execute(
            """
            SELECT s.*, b.name AS business_name, b.slug AS business_slug,
                   b.active AS business_active
            FROM business_subscriptions s
            JOIN businesses b ON b.id = s.business_id
            WHERE s.id = ?
            """,
            (subscription_id,),
        ).fetchone()
        if not row:
            return None
        events = _fetch_events(conn, subscription_id)
        return _hydrate_subscription(row, events=events)
    finally:
        conn.close()


def get_active_subscription(business_id: int) -> dict[str, Any] | None:
    conn = db.get_connection()
    try:
        row = conn.execute(
            """
            SELECT s.*, b.name AS business_name, b.slug AS business_slug,
                   b.active AS business_active
            FROM business_subscriptions s
            JOIN businesses b ON b.id = s.business_id
            WHERE s.business_id = ? AND s.commercial_status != 'canceled'
            """,
            (business_id,),
        ).fetchone()
        if not row:
            return None
        return _hydrate_subscription(row)
    finally:
        conn.close()


def list_business_subscriptions(business_id: int) -> list[dict[str, Any]]:
    conn = db.get_connection()
    try:
        rows = conn.execute(
            """
            SELECT s.*, b.name AS business_name, b.slug AS business_slug,
                   b.active AS business_active
            FROM business_subscriptions s
            JOIN businesses b ON b.id = s.business_id
            WHERE s.business_id = ?
            ORDER BY s.id DESC
            """,
            (business_id,),
        ).fetchall()
        return [_hydrate_subscription(r) for r in rows]
    finally:
        conn.close()


def list_subscriptions(filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    filters = filters or {}
    where: list[str] = []
    params: list[Any] = []

    if filters.get("business_id"):
        where.append("s.business_id = ?")
        params.append(int(filters["business_id"]))
    if filters.get("commercial_status"):
        where.append("s.commercial_status = ?")
        params.append(str(filters["commercial_status"]).strip())
    if filters.get("operational_status"):
        where.append("s.operational_status = ?")
        params.append(str(filters["operational_status"]).strip())
    if filters.get("q"):
        q = f"%{str(filters['q']).strip().lower()}%"
        where.append(
            "(LOWER(b.name) LIKE ? OR LOWER(b.slug) LIKE ? OR LOWER(s.plan_code_snapshot) LIKE ?)"
        )
        params.extend([q, q, q])

    clause = ("WHERE " + " AND ".join(where)) if where else ""
    conn = db.get_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT s.*, b.name AS business_name, b.slug AS business_slug,
                   b.active AS business_active
            FROM business_subscriptions s
            JOIN businesses b ON b.id = s.business_id
            {clause}
            ORDER BY s.id DESC
            """,
            tuple(params),
        ).fetchall()
        return [_hydrate_subscription(r) for r in rows]
    finally:
        conn.close()


def _build_billing_contract(sub: dict[str, Any]) -> dict[str, Any]:
    status = sub["commercial_status"]
    is_initial_paid = status == "active" and int(sub["renewal_count"]) == 0
    setup_applicable = is_initial_paid and int(sub["effective_setup_fee_cents"]) > 0
    if status == "canceled":
        next_charge_cents = 0
        billable_now = False
    elif status == "trialing":
        next_charge_cents = int(sub["effective_price_cents"]) + int(
            sub["effective_setup_fee_cents"]
        )
        billable_now = False
    else:
        next_charge_cents = int(sub["effective_price_cents"]) + (
            int(sub["effective_setup_fee_cents"]) if setup_applicable else 0
        )
        billable_now = True

    return {
        "subscription_id": int(sub["id"]),
        "business_id": int(sub["business_id"]),
        "commercial_status": status,
        "operational_status": sub["operational_status"],
        "plan_id": int(sub["plan_id"]),
        "plan_code": sub["plan_code_snapshot"],
        "plan_name": sub["plan_name_snapshot"],
        "plan_version_id": int(sub["plan_version_id"]),
        "version_number": int(sub["version_number_snapshot"]),
        "currency": sub["currency"],
        "billing_period": sub["billing_period"],
        "service_mode": sub["service_mode"],
        "base_price_cents": int(sub["base_price_cents"]),
        "effective_price_cents": int(sub["effective_price_cents"]),
        "base_setup_fee_cents": int(sub["base_setup_fee_cents"]),
        "effective_setup_fee_cents": int(sub["effective_setup_fee_cents"]),
        "setup_fee_applicable": setup_applicable,
        "next_charge_cents": next_charge_cents,
        "billable_now": billable_now,
        "trial_days": int(sub["trial_days_snapshot"]),
        "trial_starts_at": sub["trial_starts_at"],
        "trial_ends_at": sub["trial_ends_at"],
        "current_period_start": sub["current_period_start"],
        "current_period_end": sub["current_period_end"],
        "next_billing_at": sub["current_period_end"],
        "renewal_count": int(sub["renewal_count"]),
        "features_snapshot": sub["features_snapshot"],
        "applied_rules": sub["applied_rules"],
    }


def get_subscription_billing_contract(subscription_id: int) -> dict[str, Any] | None:
    """Expone el contrato comercial congelado de una suscripción para A-15.7."""
    sub = get_subscription(subscription_id)
    if sub is None:
        return None
    return _build_billing_contract(sub)


def get_billing_contract(business_id: int) -> dict[str, Any] | None:
    """Expone el contrato comercial vigente de un comercio para A-15.7."""
    sub = get_active_subscription(business_id)
    if sub is None:
        return None
    return _build_billing_contract(sub)
