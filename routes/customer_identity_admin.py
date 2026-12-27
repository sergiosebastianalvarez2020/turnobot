"""Extend the existing superadmin/admin surfaces with bounded identity controls."""

from __future__ import annotations

from typing import Any

from flask import g, render_template, request, session

from database.database import get_connection
from extensions import valid_csrf_token
from services.identity import config, sessions


def platform_controls():
    from routes.superadmin import _platform_current_user, _superadmin_gate

    denied = _superadmin_gate()
    if denied:
        return denied
    error = ""
    cfg = config.load()
    if request.method == "POST":
        if not valid_csrf_token(request.form.get("csrf_token")):
            return "Solicitud inválida", 403
        try:
            if request.form.get("action") == "revoke":
                public_id = request.form.get("customer_public_id", "")
                db = get_connection()
                try:
                    row = db.execute(
                        "SELECT id FROM customers WHERE public_id=?", (public_id,)
                    ).fetchone()
                    if row:
                        sessions.revoke_all(db, row[0])
                    db.commit()
                finally:
                    db.close()
            else:
                document = {
                    key: int(request.form.get(key, cfg[key])) for key in cfg if key != "enabled"
                }
                document["enabled"] = request.form.get("enabled") == "1"
                state = config.operational()
                if document["enabled"] and not (state["otp_secret"] and state["email"]):
                    raise ValueError(
                        "Para activar, configurá primero el secreto OTP y al menos un transporte de entrega operativo."
                    )
                config.save(document)
                cfg = config.load()
            from services.platform import log_platform_action

            actor, _ = _platform_current_user()
            log_platform_action(
                actor["id"],
                actor["email"],
                None,
                "customer_identity_security",
                detail="Configuración o revocación de identidad",
            )
        except (ValueError, TypeError):
            error = "Revisá los límites y la configuración operativa de OTP. No se crearon secretos ni canales."
    db = get_connection()
    try:
        counts = {
            name: db.execute("SELECT count(*) FROM " + name).fetchone()[0]
            for name in [
                "customers",
                "customer_sessions",
                "trusted_devices",
                "contact_verifications",
            ]
        }
        events = [
            dict(row)
            for row in db.execute(
                "SELECT action,created_at,actor_type FROM audit_log WHERE action LIKE 'customer_identity_%' ORDER BY id DESC LIMIT 30"
            ).fetchall()
        ]
    finally:
        db.close()
    return render_template(
        "customer_identity_admin.html",
        platform=True,
        config=cfg,
        operational=config.operational(),
        counts=counts,
        events=events,
        error=error,
    )


def business_controls(slug: str | None = None):
    from routes.admin import _check_route_slug, _require_admin_membership

    _check_route_slug(slug)
    denied = _require_admin_membership()
    if denied:
        return denied
    bid = g.current_business["id"]
    db = get_connection()
    error = ""
    try:
        if request.method == "POST":
            if not valid_csrf_token(request.form.get("csrf_token")):
                return "Solicitud inválida", 403
            try:
                enabled = request.form.get("enabled") == "1"
                level = int(request.form.get("level", "2"))
                fallback = request.form.get("fallback", "block_until_verified")
                if level not in {1, 2, 3} or fallback not in {
                    "block_until_verified",
                    "allow_unverified_booking",
                }:
                    raise ValueError
                if enabled and not config.load(db)["enabled"]:
                    raise ValueError
                if request.form.get("action") == "block":
                    from services.identity.business_customers import block_link

                    block_link(db, bid, int(request.form["customer_id"]))
                else:
                    db.execute(
                        "UPDATE business_settings SET customer_identity_enabled=?,customer_security_level=?,unverified_fallback=? WHERE business_id=?",
                        (enabled, level, fallback, bid),
                    )
                db.execute(
                    "INSERT INTO audit_log(business_id,action,detail,actor_type,actor_id) VALUES (?,'customer_identity_business_settings','Cambio autorizado de seguridad','business_user',?)",
                    (bid, session["user_id"]),
                )
                db.commit()
            except (ValueError, TypeError):
                db.rollback()
                error = "Revisá los valores. La activación requiere habilitación global y OTP operativo."
        row = db.execute(
            "SELECT customer_identity_enabled,customer_security_level,unverified_fallback FROM business_settings WHERE business_id=?",
            (bid,),
        ).fetchone()
        clients = [
            dict(r)
            for r in db.execute(
                "SELECT customer_id,display_name,link_status,bookings_count,no_shows_count FROM business_customers WHERE business_id=? ORDER BY id DESC LIMIT 100",
                (bid,),
            ).fetchall()
        ]
    finally:
        db.close()
    return render_template(
        "customer_identity_admin.html",
        platform=False,
        business=g.current_business,
        settings=row,
        clients=clients,
        error=error,
    )


def register(app: Any) -> None:
    app.add_url_rule(
        "/superadmin/clientes",
        endpoint="superadmin_customer_identity",
        view_func=platform_controls,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/admin/clientes",
        endpoint="admin_customer_identity",
        view_func=business_controls,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/b/<slug>/admin/clientes",
        endpoint="business_customer_identity",
        view_func=business_controls,
        methods=["GET", "POST"],
    )
