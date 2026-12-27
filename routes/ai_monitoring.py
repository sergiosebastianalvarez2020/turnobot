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


def monitoring():
    denied = _superadmin_gate()
    if denied:
        return denied
    error = ""
    if request.method == "POST":
        if not valid_csrf_token(request.form.get("csrf_token")):
            return "Solicitud no válida", 400
        from application.requests import get_client_ip

        ip = get_client_ip()
        if not _check_ia_rate_limit(ip, "adaptive_ai_admin"):
            return "Esperá unos minutos", 429
        action = request.form.get("action", "")
        try:
            if action == "config":
                cfg = store.load_config()
                cfg.update(
                    enabled=request.form.get("enabled") == "1",
                    mode=request.form.get("mode", "auto"),
                    alert_email=request.form.get("alert_email", ""),
                )
                for key in [
                    "individual_timeout",
                    "minimum_samples",
                    "window_seconds",
                    "half_life_seconds",
                    "hysteresis",
                    "failures_to_open",
                    "cooldown_seconds",
                    "max_cooldown_seconds",
                    "retention_days",
                ]:
                    if key in request.form:
                        cfg[key] = (
                            float(request.form[key])
                            if key in {"individual_timeout", "hysteresis"}
                            else int(request.form[key])
                        )
                cfg["provider_timeouts"] = {
                    name: float(request.form.get("timeout_" + name, value))
                    for name, value in cfg["provider_timeouts"].items()
                }
                cfg["weights"] = {
                    k: float(request.form["weight_" + k]) for k in DEFAULTS["weights"]
                }
                cfg["alerts"] = [
                    s for s in DEFAULTS["alerts"] if request.form.get("alert_" + s) == "1"
                ]
                admin.save_config(cfg)
            elif action == "model":
                options: dict[str, Any] = {
                    k: request.form.get(k) == "1"
                    for k in ["enabled", "authorized", "approved", "tools"]
                }
                options["priority"] = int(request.form.get("priority", "999"))
                for key in ["rpm", "tpm", "rpd", "input_price", "output_price"]:
                    if request.form.get(key):
                        options[key] = float(request.form[key])
                options.update(
                    timezone=request.form.get("timezone", "UTC"),
                    quota_group=request.form.get("quota_group", ""),
                )
                credential = (
                    int(request.form["credential_id"])
                    if request.form.get("credential_id")
                    else None
                )
                admin.save_model(
                    request.form.get("provider", ""),
                    request.form.get("model", ""),
                    options,
                    credential,
                )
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
                    "/superadmin/ia/monitoreo?probe=" + ("ok" if result else "unavailable"),
                    code=303,
                )
            elif action == "reevaluate" and request.form.get("confirm") == "1":
                # Release selection hysteresis, but NEVER bypass confirmed quota/circuit state.
                with store.transaction() as db:
                    store.save_state(db, "selection", {})
            elif action == "test_email" and request.form.get("confirm") == "1":
                import uuid

                with store.transaction() as db:
                    store.incident(
                        db, "test_" + uuid.uuid4().hex, "IMPORTANTE", "manual_test", time.time()
                    )
            else:
                raise ValueError("Acción o confirmación inválida")
            user, _ = _platform_current_user()
            platform_service.log_platform_action(
                user["id"],
                user["email"],
                None,
                "adaptive_ai_" + action,
                detail="Configuración de plataforma actualizada",
                ip_address=ip,
            )
            return redirect("/superadmin/ia/monitoreo?saved=1", code=303)
        except (ValueError, KeyError, TypeError):
            error = "Revisá los valores y las confirmaciones del formulario."
    start = end = None
    try:
        days = int(request.args.get("days", "1"))
        if days not in {1, 7, 30}:
            raise ValueError
        for key in ["start", "end"]:
            value = request.args.get(key)
            if value:
                stamp = datetime.fromisoformat(value).replace(tzinfo=UTC).timestamp()
                if key == "start":
                    start = stamp
                else:
                    end = stamp + 86400 - 0.001
        data = admin.snapshot(days, start, end)
    except ValueError:
        return "Período inválido", 400
    if request.args.get("format") == "json":
        return jsonify(data)
    return render_template(
        "ai_monitoring.html", data=data, error=error, saved=request.args.get("saved") == "1"
    )
