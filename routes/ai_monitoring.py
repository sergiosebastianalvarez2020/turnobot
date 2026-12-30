"""Superadmin-only adaptive routing controls. No credential material in views."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from flask import jsonify, redirect, render_template, request

from extensions import valid_csrf_token
from routes.superadmin import _check_ia_rate_limit, _platform_current_user, _superadmin_gate
from services import ai_adaptive_admin as admin
from services import ai_adaptive_store as store
from services import platform as platform_service
from services.ai_adaptive_policy import DEFAULTS

_CONFIG_NUMERIC_FIELDS = (
    "individual_timeout",
    "minimum_samples",
    "window_seconds",
    "half_life_seconds",
    "hysteresis",
    "failures_to_open",
    "cooldown_seconds",
    "max_cooldown_seconds",
    "retention_days",
)
_FLOAT_CONFIG_FIELDS = {"individual_timeout", "hysteresis"}
_MODEL_BOOLEAN_FIELDS = ("enabled", "authorized", "approved", "tools")
_MODEL_NUMERIC_FIELDS = ("rpm", "tpm", "rpd", "input_price", "output_price")


def _save_config_from_form() -> None:
    cfg = store.load_config()
    cfg.update(
        enabled=request.form.get("enabled") == "1",
        mode=request.form.get("mode", "auto"),
        alert_email=request.form.get("alert_email", ""),
    )
    for key in _CONFIG_NUMERIC_FIELDS:
        if key in request.form:
            converter = float if key in _FLOAT_CONFIG_FIELDS else int
            cfg[key] = converter(request.form[key])
    cfg["provider_timeouts"] = {
        name: float(request.form.get("timeout_" + name, value))
        for name, value in cfg["provider_timeouts"].items()
    }
    cfg["weights"] = {key: float(request.form["weight_" + key]) for key in DEFAULTS["weights"]}
    cfg["alerts"] = [
        severity for severity in DEFAULTS["alerts"] if request.form.get("alert_" + severity) == "1"
    ]
    admin.save_config(cfg)


def _model_options_from_form() -> tuple[str, str, dict[str, Any], int | None]:
    options: dict[str, Any] = {key: request.form.get(key) == "1" for key in _MODEL_BOOLEAN_FIELDS}
    options["priority"] = int(request.form.get("priority", "999"))
    for key in _MODEL_NUMERIC_FIELDS:
        if request.form.get(key):
            options[key] = float(request.form[key])
    options.update(
        timezone=request.form.get("timezone", "UTC"),
        quota_group=request.form.get("quota_group", ""),
    )
    raw_credential_id = request.form.get("credential_id")
    credential_id = int(raw_credential_id) if raw_credential_id else None
    return (request.form.get("provider", ""), request.form.get("model", ""), options, credential_id)


def _save_model_from_form() -> None:
    provider, model, options, credential_id = _model_options_from_form()
    admin.save_model(provider, model, options, credential_id)


def _run_monitoring_action(action: str, ip: str):
    if action == "config":
        _save_config_from_form()
    elif action == "model":
        _save_model_from_form()
    elif action == "defaults" and request.form.get("confirm") == "1":
        admin.save_config(DEFAULTS.copy())
    elif action == "probe" and request.form.get("confirm") == "1":
        result = admin.probe(int(request.form.get("model_id", "0")))
        user, _ = _platform_current_user()
        platform_service.log_platform_action(
            user["id"],
            user["email"],
            None,
            "adaptive_ai_probe",
            detail="success" if result else "unavailable",
            ip_address=ip,
        )
        return redirect(
            "/superadmin/ia/monitoreo?probe=" + ("ok" if result else "unavailable"), code=303
        )
    elif action == "reevaluate" and request.form.get("confirm") == "1":
        # Release selection hysteresis, but NEVER bypass confirmed quota/circuit state.
        with store.transaction() as db:
            store.save_state(db, "selection", {})
    elif action == "test_email" and request.form.get("confirm") == "1":
        import uuid

        with store.transaction() as db:
            store.incident(db, "test_" + uuid.uuid4().hex, "IMPORTANTE", "manual_test", time.time())
    else:
        raise ValueError("Acción o confirmación inválida")
    return None


def _monitoring_post():
    if not valid_csrf_token(request.form.get("csrf_token")):
        return ("Solicitud no válida", 400), ""
    from application.requests import get_client_ip

    ip = get_client_ip()
    if not _check_ia_rate_limit(ip, "adaptive_ai_admin"):
        return ("Esperá unos minutos", 429), ""
    action = request.form.get("action", "")
    try:
        redirect_response = _run_monitoring_action(action, ip)
        if redirect_response is not None:
            return redirect_response, ""
        user, _ = _platform_current_user()
        platform_service.log_platform_action(
            user["id"],
            user["email"],
            None,
            "adaptive_ai_" + action,
            detail="Configuración de plataforma actualizada",
            ip_address=ip,
        )
        return redirect("/superadmin/ia/monitoreo?saved=1", code=303), ""
    except (ValueError, KeyError, TypeError):
        return None, "Revisá los valores y las confirmaciones del formulario."


def _monitoring_period() -> tuple[int, float | None, float | None]:
    days = int(request.args.get("days", "1"))
    if days not in {1, 7, 30}:
        raise ValueError
    stamps: dict[str, float | None] = {"start": None, "end": None}
    for key in stamps:
        value = request.args.get(key)
        if value:
            stamp = datetime.fromisoformat(value).replace(tzinfo=UTC).timestamp()
            stamps[key] = stamp if key == "start" else stamp + 86400 - 0.001
    return days, stamps["start"], stamps["end"]


def monitoring():
    denied = _superadmin_gate()
    if denied:
        return denied
    error = ""
    if request.method == "POST":
        response, error = _monitoring_post()
        if response is not None:
            return response
    try:
        days, start, end = _monitoring_period()
        data = admin.snapshot(days, start, end)
    except ValueError:
        return "Período inválido", 400
    if request.args.get("format") == "json":
        return jsonify(data)
    return render_template(
        "ai_monitoring.html", data=data, error=error, saved=request.args.get("saved") == "1"
    )
