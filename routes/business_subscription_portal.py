"""Read-only business-facing subscription portal (A-15.8)."""

from __future__ import annotations

import datetime as dt
from typing import Any

from flask import abort, g, render_template

from routes.admin import _check_route_slug, _require_admin_membership
from routes.auth import get_current_business_id
from services import commercial_plans as plans_svc
from services import subscriptions as subs_svc

SUPPORT_EMAIL = "turnobot.sistema@gmail.com"

_FEATURE_LABELS = {
    "max_resources": "Recursos o profesionales",
    "max_admins": "Administradores",
    "visual_customization": "Personalización visual",
    "metrics_reports": "Métricas y reportes",
    "google_calendar": "Google Calendar",
    "whatsapp": "WhatsApp",
    "ai_assistant": "Asistente de IA",
    "support_level": "Nivel de soporte",
    "assisted_setup": "Configuración asistida",
    "loyalty_program": "Fidelización por puntos",
    "customer_portal": "Portal de clientes",
    "custom_domain": "Dominio propio",
}

_FEATURE_VALUES = {
    "visual_customization": {
        "basic": "Básica",
        "custom_brand": "Marca propia",
        "full_locked": "Completa",
    },
    "metrics_reports": {"none": "No incluido", "basic": "Básicos", "advanced": "Avanzados"},
    "support_level": {"email": "Por email", "priority": "Prioritario", "dedicated": "Dedicado"},
}


def _parse_datetime(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.UTC)
    return parsed.astimezone(dt.UTC)


def _date_label(value: Any) -> str | None:
    parsed = _parse_datetime(value)
    return parsed.strftime("%d/%m/%Y") if parsed else None


def _trial_days_remaining(value: Any, *, now: dt.datetime | None = None) -> int | None:
    trial_end = _parse_datetime(value)
    if trial_end is None:
        return None
    current = now or dt.datetime.now(dt.UTC)
    return max(0, (trial_end - current).days + int((trial_end - current).seconds > 0))


def _feature_labels(snapshot: Any) -> list[str]:
    if not isinstance(snapshot, dict):
        return []
    labels = []
    for key, title in _FEATURE_LABELS.items():
        value = snapshot.get(key)
        if value is None or value is False or value == "none":
            continue
        if isinstance(value, bool):
            detail = "Incluido"
        elif key in _FEATURE_VALUES:
            detail = _FEATURE_VALUES[key].get(str(value), str(value))
        elif key in {"max_resources", "max_admins"}:
            detail = f"Hasta {value}"
        else:
            detail = str(value)
        labels.append(f"{title}: {detail}")
    return labels


def _latest_contract(business_id: int) -> dict[str, Any] | None:
    subscriptions = subs_svc.list_business_subscriptions(business_id)
    if not subscriptions:
        return None
    latest = subscriptions[0]
    return subs_svc.get_subscription_billing_contract(int(latest["id"]))


def _portal_subscription(contract: dict[str, Any] | None) -> dict[str, Any] | None:
    if contract is None:
        return None
    price_cents = int(contract["effective_price_cents"])
    setup_fee_cents = int(contract["effective_setup_fee_cents"])
    period = str(contract["billing_period"])
    status = str(contract["commercial_status"])
    trial_end = contract.get("trial_ends_at") if status == "trialing" else None
    return {
        "plan_name": str(contract["plan_name"]),
        "price": plans_svc.format_cents_ars(price_cents),
        "setup_fee": plans_svc.format_cents_ars(setup_fee_cents) if setup_fee_cents else None,
        "billing_period": plans_svc.BILLING_PERIODS.get(period, "Según contrato"),
        "status": subs_svc.COMMERCIAL_STATUSES.get(status, "Estado no disponible"),
        "status_key": status,
        "period_start": _date_label(contract.get("current_period_start")),
        "period_end": _date_label(contract.get("current_period_end")),
        "next_billing_date": _date_label(contract.get("next_billing_at"))
        if status != "canceled"
        else None,
        "trial_days_remaining": _trial_days_remaining(trial_end),
        "features": _feature_labels(contract.get("features_snapshot")),
    }


def business_subscription_portal(slug: str | None = None):
    """Show only the current tenant's own plan contract; never delegated access."""
    if getattr(g, "delegated_management", None) is not None:
        abort(403)
    denied = _require_admin_membership()
    if denied:
        return denied
    _check_route_slug(slug)
    business_id = get_current_business_id()
    if business_id is None:
        abort(404)

    business = getattr(g, "current_business", None)
    business_name = (
        business.get("name", "Mi comercio") if isinstance(business, dict) else "Mi comercio"
    )
    business_slug = business.get("slug") if isinstance(business, dict) else None
    admin_prefix = f"/b/{business_slug}" if business_id != 1 and business_slug else ""
    contract = _latest_contract(int(business_id))
    return render_template(
        "admin_subscription_portal.html",
        business_name=business_name,
        admin_prefix=admin_prefix,
        subscription=_portal_subscription(contract),
        support_email=SUPPORT_EMAIL,
        billing_details_available=False,
    )
