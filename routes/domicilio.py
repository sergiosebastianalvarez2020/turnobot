"""Administración de las fundaciones de Domicilio."""

import json
from decimal import Decimal, InvalidOperation

from flask import abort, jsonify, redirect, render_template, request, session, url_for

from application.platform import _platform_current_user
from application.tenant import get_current_business_id
from database.database import acquire_business_write_lock, get_connection
from extensions import valid_csrf_token
from routes.admin import _check_route_slug, membership_required
from routes.superadmin import _superadmin_gate
from services import (
    domicilio,
    domicilio_booking,
    domicilio_distance_pricing,
    domicilio_group_bookings,
    domicilio_preparation,
    domicilio_route_estimator,
    domicilio_saved_addresses,
    domicilio_technical_visits,
    domicilio_visits,
)
from services import domicilio_confirmation_notices as confirmation_notices


def _csrf() -> None:
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        abort(403)
    if not valid_csrf_token(request.form.get("csrf_token")):
        abort(400)


@membership_required("owner", "admin")
def business_settings(slug=None):
    _check_route_slug(slug)
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    error = ""
    config = domicilio.get_settings(business_id)
    agenda = (
        domicilio.get_agenda_settings(business_id)
        if config["global_enabled"] and config["authorized"]
        else {"resources": [], "members": [], "professionals": [], "schedules": {}, "travel": {}}
    )
    if request.method == "POST":
        _csrf()
        try:
            modes = {}
            for key in request.form:
                if key.startswith("service_"):
                    suffix = key.removeprefix("service_")
                    if not suffix.isdecimal() or len(request.form.getlist(key)) != 1:
                        raise domicilio.DomicilioError("Servicio inválido.")
                    modes[int(suffix)] = request.form[key]
            enabled = request.form.get("enabled", "0")
            if enabled not in {"0", "1"}:
                raise domicilio.DomicilioError("Activación inválida.")
            professionals = []
            schedules = {}
            for resource in agenda["resources"]:
                resource_id = resource["id"]
                user_value = request.form.get(f"professional_{resource_id}", "")
                if not user_value:
                    continue
                if (
                    not user_value.isdecimal()
                    or len(request.form.getlist(f"professional_{resource_id}")) != 1
                ):
                    raise domicilio.DomicilioError("Profesional inválido.")
                user_id = int(user_value)
                professionals.append({"user_id": user_id, "resource_id": resource_id})
                for modality in ("local", "domicilio"):
                    for day in range(7):
                        field = f"hours_{resource_id}_{modality}_{day}"
                        schedules[(user_id, resource_id, modality, day)] = (
                            domicilio.parse_schedule_intervals(request.form.get(field, ""))
                        )
            travel = {
                field: request.form.get(field, "0")
                for field in ("local_to_domicilio", "domicilio_to_local", "domicilio_to_domicilio")
            }
            domicilio.save_settings(
                business_id,
                enabled == "1",
                request.form.get("mode", ""),
                modes,
                int(session["user_id"]),
                agenda_professionals=professionals,
                weekly_schedules=schedules,
                travel=travel,
            )
        except domicilio.DomicilioError as exc:
            error = str(exc)
        else:
            return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))
    return render_template(
        "domicilio_settings.html",
        config=domicilio.get_settings(business_id),
        agenda=domicilio.get_agenda_settings(business_id)
        if config["global_enabled"] and config["authorized"]
        else agenda,
        error=error,
        entries=domicilio.audit_entries(business_id),
        coverage=_coverage_settings(business_id),
        visit_preferences=_visit_preferences(business_id),
        saved_addresses_enabled=_saved_addresses_enabled(business_id),
        confirmation_preferences=_confirmation_preferences(business_id),
        preparation_preferences=_preparation_preferences(business_id),
        preparation_items=_preparation_items(business_id),
        group_preferences=_group_preferences(business_id),
        technical_visit_settings=_technical_visit_settings(business_id),
        route_estimation_settings=_route_estimation_settings(business_id),
        distance_pricing=_distance_pricing_settings(business_id),
    ), (400 if error else 200)


def _confirmation_preferences(business_id):
    conn = get_connection()
    try:
        return confirmation_notices.preferences(conn, business_id)
    finally:
        conn.close()


def _preparation_preferences(business_id):
    conn = get_connection()
    try:
        return domicilio_preparation.settings(conn, business_id)
    finally:
        conn.close()


def _preparation_items(business_id):
    conn = get_connection()
    try:
        return domicilio_preparation.admin_items(conn, business_id)
    finally:
        conn.close()


def _group_preferences(business_id):
    conn = get_connection()
    try:
        return domicilio_group_bookings.settings(conn, business_id)
    finally:
        conn.close()


def _technical_visit_settings(business_id):
    conn = get_connection()
    try:
        return domicilio_technical_visits.admin_service_settings(conn, business_id)
    finally:
        conn.close()


def _route_estimation_settings(business_id):
    conn = get_connection()
    try:
        return domicilio_route_estimator.settings(conn, business_id)
    finally:
        conn.close()


def _distance_pricing_settings(business_id):
    conn = get_connection()
    try:
        return domicilio_distance_pricing.admin_settings(conn, business_id)
    finally:
        conn.close()


@membership_required("owner", "admin")
def save_distance_pricing(slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    enabled = request.form.get("enabled", "0")
    base_mode = request.form.get("base_mode", "")
    fallback = request.form.get("fallback_policy", "")
    zone_values = request.form.getlist("zone_ids")
    if enabled not in {"0", "1"} or any(not value.isdecimal() for value in zone_values):
        abort(400)
    try:
        included = Decimal(request.form.get("included_km", "0"))
        rate = Decimal(request.form.get("rate_per_km", "0"))
        maximum = Decimal(request.form.get("max_fee", "0"))
        if (
            not included.is_finite()
            or included < 0
            or included > 1000
            or included.as_tuple().exponent < -3
            or not rate.is_finite()
            or rate < 0
            or rate > 1000000
            or rate.as_tuple().exponent < -2
            or not maximum.is_finite()
            or maximum < 0
            or maximum > 1000000
            or maximum.as_tuple().exponent < -2
        ):
            abort(400)
        latitude = request.form.get("origin_latitude", "").strip()
        longitude = request.form.get("origin_longitude", "").strip()
        origin = {"latitude": latitude, "longitude": longitude} if latitude or longitude else None
        domicilio_distance_pricing.configure(
            business_id,
            int(session["user_id"]),
            enabled == "1",
            base_mode,
            int(included * 1000),
            int(rate * 100),
            int(maximum * 100),
            fallback,
            [int(value) for value in zone_values],
            origin,
        )
    except (ValueError, InvalidOperation) as exc:
        return str(exc), 400
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


@membership_required("owner", "admin")
def distance_pricing_preview(slug=None):
    _check_route_slug(slug)
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    raw_zone, raw_km = request.args.get("zone_id", ""), request.args.get("distance_km", "")
    if not raw_zone.isdecimal():
        abort(400)
    conn = get_connection()
    try:
        value = domicilio_distance_pricing.preview(
            conn, business_id, int(raw_zone), Decimal(raw_km)
        )
    except (ValueError, InvalidOperation) as exc:
        return str(exc), 400
    finally:
        conn.close()
    return render_template("domicilio_distance_preview.html", quote=value)


@membership_required("owner", "admin")
def save_route_estimation_settings(slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    enabled = request.form.get("enabled", "0")
    ttl = request.form.get("cache_ttl_seconds", "900")
    if enabled not in {"0", "1"} or not ttl.isdecimal():
        abort(400)
    try:
        domicilio_route_estimator.configure(business_id, enabled == "1", int(ttl))
    except ValueError as exc:
        return str(exc), 400
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


@membership_required("owner", "admin")
def save_technical_visit_settings(slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    values = [
        request.form.get("service_id", ""),
        request.form.get("enabled", "0"),
        request.form.get("visit_fee", ""),
        request.form.get("duration_minutes", "60"),
    ]
    service_raw, enabled_raw, fee_raw, duration_raw = values
    if not service_raw.isdecimal() or enabled_raw not in {"0", "1"} or not duration_raw.isdecimal():
        abort(400)
    try:
        fee_value = Decimal(fee_raw)
        if not fee_value.is_finite() or fee_value < 0 or fee_value > Decimal("999999999.99"):
            abort(400)
        fee_cents = int((fee_value * 100).quantize(Decimal("1")))
        domicilio_technical_visits.configure_service(
            business_id,
            int(service_raw),
            int(session["user_id"]),
            enabled_raw == "1",
            fee_cents,
            int(duration_raw),
            request.form.get("currency", "ARS"),
        )
    except (ValueError, InvalidOperation) as exc:
        return str(exc), 400
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


@membership_required("owner", "admin")
def save_group_preferences(slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    enabled = request.form.get("enabled", "0")
    limit = request.form.get("max_participants", "5")
    if enabled not in {"0", "1"} or not limit.isdecimal():
        abort(400)
    try:
        domicilio_group_bookings.configure(
            business_id, int(session["user_id"]), enabled == "1", int(limit)
        )
    except ValueError as exc:
        return str(exc), 400
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


@membership_required("owner", "admin")
def save_preparation_settings(slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    enabled = request.form.get("enabled", "0")
    include = request.form.get("include_in_notices", "0")
    if enabled not in {"0", "1"} or include not in {"0", "1"}:
        abort(400)
    try:
        domicilio_preparation.configure(
            business_id, int(session["user_id"]), enabled == "1", include == "1"
        )
    except ValueError as exc:
        return str(exc), 400
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


@membership_required("owner", "admin")
def save_preparation_item(slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    try:
        raw_id = request.form.get("item_id", "")
        raw_service = request.form.get("service_id", "")
        raw_position = request.form.get("position", "0")
        if (
            (raw_id and not raw_id.isdecimal())
            or not raw_service.isdecimal()
            or not raw_position.isdecimal()
        ):
            abort(400)
        if request.form.get("operation") == "delete":
            domicilio_preparation.delete_item(business_id, int(raw_id))
        else:
            domicilio_preparation.save_item(
                business_id,
                int(raw_id) if raw_id else None,
                int(raw_service),
                request.form.get("instruction", ""),
                int(raw_position),
            )
    except ValueError as exc:
        return str(exc), 400
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


@membership_required("owner", "admin")
def save_confirmation_preferences(slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    try:
        value = request.form.get("enabled", "0")
        if value not in {"0", "1"}:
            raise ValueError("Activación inválida")
        confirmation_notices.configure(
            business_id,
            int(session["user_id"]),
            value == "1",
            int(request.form.get("advance_minutes", "")),
            request.form.get("channel", ""),
        )
    except ValueError as exc:
        return str(exc), 400
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


def _coverage_settings(business_id):
    conn = get_connection()
    try:
        return domicilio_booking.admin_config(conn, business_id)
    finally:
        conn.close()


def _visit_preferences(business_id):
    conn = get_connection()
    try:
        return domicilio_visits.get_preferences(conn, business_id)
    finally:
        conn.close()


def _saved_addresses_enabled(business_id):
    conn = get_connection()
    try:
        return domicilio_saved_addresses.enabled(conn, business_id)
    finally:
        conn.close()


@membership_required("owner", "admin")
def save_address_preferences(slug=None):
    from database.customer_identity import is_identity_enabled
    from services.identity import config as identity_config

    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    value = request.form.get("enabled")
    if value not in {"0", "1"}:
        abort(400)
    conn = get_connection()
    try:
        if value == "1" and (
            not domicilio.is_active(business_id)
            or not domicilio_booking.encryption_ready()
            or not is_identity_enabled(conn, business_id)
            or not identity_config.load(conn)["enabled"]
        ):
            abort(409)
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        conn.execute(
            "INSERT INTO domicilio_saved_address_settings(business_id,enabled) VALUES(?,?) "
            "ON CONFLICT(business_id) DO UPDATE SET enabled=excluded.enabled "
            "RETURNING business_id",
            (business_id, value == "1"),
        )
        conn.commit()
    finally:
        conn.close()
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


@membership_required("owner", "admin")
def save_visit_preferences(slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    try:
        domicilio_visits.configure(
            business_id,
            int(session["user_id"]),
            request.form.get("en_route_channel", ""),
            request.form.get("arrived_channel", ""),
        )
    except ValueError as exc:
        return str(exc), 400
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


@membership_required("owner", "admin")
def save_coverage(slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    config = domicilio.get_settings(business_id)
    if not config["global_enabled"] or not config["authorized"]:
        abort(403)
    kind = request.form.get("kind")
    currency = request.form.get("currency", "ARS").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        abort(400)
    try:
        fee = Decimal(request.form.get("fee", "0"))
        if not fee.is_finite() or fee < 0 or fee > 1000000 or fee.as_tuple().exponent < -2:
            abort(400)
        cents = int(fee * 100)
    except (InvalidOperation, TypeError):
        abort(400)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        if kind == "pricing":
            mode = request.form.get("tariff_mode")
            if mode not in {"free", "fixed", "zone"}:
                abort(400)
            conn.execute(
                "INSERT INTO domicilio_pricing(business_id,tariff_mode,fixed_fee_cents,currency) "
                "VALUES(?,?,?,?) ON CONFLICT(business_id) DO UPDATE SET "
                "tariff_mode=excluded.tariff_mode,fixed_fee_cents=excluded.fixed_fee_cents,"
                "currency=excluded.currency",
                (business_id, mode, cents, currency),
            )
        elif kind == "zone":
            locality = " ".join(request.form.get("locality", "").split())
            name = " ".join(request.form.get("name", "").split())
            if not locality or not name or len(locality) > 100 or len(name) > 100:
                abort(400)
            active = request.form.get("active") == "1"
            raw_id = request.form.get("zone_id", "")
            if raw_id:
                if not raw_id.isdecimal():
                    abort(400)
                updated = conn.execute(
                    "UPDATE domicilio_zones SET locality=?,name=?,fee_cents=?,currency=?,active=? "
                    "WHERE id=? AND business_id=?",
                    (locality, name, cents, currency, active, int(raw_id), business_id),
                )
                if updated.rowcount != 1:
                    abort(404)
            else:
                conn.execute(
                    "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents,currency,active) "
                    "VALUES(?,?,?,?,?,?)",
                    (business_id, locality, name, cents, currency, active),
                )
        else:
            abort(400)
        conn.commit()
    finally:
        conn.close()
    return redirect(url_for("admin_domicilio", **({"slug": slug} if slug else {})))


def public_quote(slug):
    from app import get_client_ip, is_api_request_allowed, resolve_business

    business = resolve_business(slug)
    if business is None:
        abort(404)
    business_id = business["id"]
    if not is_api_request_allowed(get_client_ip(), "api:disponibilidad", business_id):
        return jsonify({"success": False, "error": "Demasiadas solicitudes."}), 429
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    conn = get_connection()
    try:
        from services import domicilio as domain

        group_services = data.get("group_services")
        requested_service = (
            group_services[0]
            if isinstance(group_services, list)
            and group_services
            and isinstance(group_services[0], str)
            else data.get("service")
        )
        service = conn.execute(
            "SELECT id FROM services WHERE business_id=? AND name=? AND active=TRUE",
            (business_id, requested_service),
        ).fetchone()
        permitted = bool(
            service and domain.mode_permitted(conn, business_id, service["id"], "domicilio")
        )
        if not permitted and session.get("user_id"):
            permitted = bool(
                conn.execute(
                    "SELECT 1 FROM business_users bu JOIN roles r ON r.id=bu.role_id "
                    "WHERE bu.business_id=? AND bu.user_id=? AND r.name IN ('owner','admin')",
                    (business_id, session["user_id"]),
                ).fetchone()
            )
        if not permitted and data.get("appointment_id") and data.get("management_token"):
            from services.appointments import get_appointment_by_token

            managed = get_appointment_by_token(
                data["appointment_id"], business_id, data["management_token"]
            )
            permitted = bool(
                managed
                and managed["modality"] == "domicilio"
                and managed["service"] == requested_service
            )
        if not permitted:
            return jsonify({"success": False, "error": "Servicio a domicilio no disponible."}), 400
        try:
            technical_visit = data.get("technical_visit") is True
            if technical_visit and group_services is not None:
                return jsonify(
                    {"success": False, "error": "Una visita técnica no puede ser grupal."}
                ), 400
            if group_services is not None:
                group = domicilio_group_bookings.quote_group(
                    conn, business_id, group_services, data.get("location")
                )
                value = group["snapshot"]
                value["group_duration_minutes"] = group["duration"]
                value["participant_count"] = len(group["participants"])
            else:
                value = domicilio_booking.quote(
                    conn, business_id, data.get("service"), data.get("location")
                )
                if technical_visit:
                    config = domicilio_technical_visits.configuration_for_booking(
                        conn, business_id, data.get("service")
                    )
                    if config is None:
                        raise ValueError("La visita técnica no está disponible para este servicio")
                    value["service_cents"] = int(config["visit_fee_cents"])
                    value["total_cents"] = value["service_cents"] + int(value["travel_cents"])
                    value["duration_minutes"] = int(config["duration_minutes"])
                    value["currency"] = config["currency"]
        except (domicilio_booking.DomicilioBookingError, ValueError) as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
        return jsonify(
            {
                "success": True,
                "service_cents": value["service_cents"],
                "travel_cents": value["travel_cents"],
                "total_cents": value["total_cents"],
                "currency": value["currency"],
                "zone": value["zone_name"],
                "duration_minutes": value.get("group_duration_minutes", value["duration_minutes"]),
                "participant_count": value.get("participant_count", 1),
                "technical_visit": technical_visit,
                "distance_quote": value.get("distance_quote"),
            }
        )
    finally:
        conn.close()


@membership_required("owner", "admin")
def appointment_location(appointment_id, slug=None):
    _check_route_slug(slug)
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    error = ""
    if request.method == "POST":
        _csrf()
        from services.appointments import reschedule_appointment_admin

        raw_total = request.form.get("accepted_total_cents", "")
        location = {
            field: request.form.get(field, "")
            for field in (
                "locality",
                "zone",
                "street",
                "reference",
                "floor",
                "instructions",
                "latitude",
                "longitude",
            )
        }
        result = reschedule_appointment_admin(
            appointment_id,
            request.form.get("new_date", ""),
            request.form.get("new_time", ""),
            business_id=business_id,
            domicilio_location=location,
            accepted_total_cents=int(raw_total) if raw_total.isdecimal() else None,
            new_service=request.form.get("service") or None,
        )
        if result["success"]:
            return redirect(
                url_for(
                    "admin_domicilio_turno",
                    appointment_id=appointment_id,
                    **({"slug": slug} if slug else {}),
                )
            )
        error = "No se pudo reprogramar. Revisá fecha, cobertura y precio."
    conn = get_connection()
    try:
        detail = domicilio_booking.private_detail(conn, business_id, appointment_id)
        if detail is None:
            abort(404)
        appointment = conn.execute(
            "SELECT service,appointment_date,appointment_time,status,phone,customer_name FROM appointments "
            "WHERE id=? AND business_id=?",
            (appointment_id, business_id),
        ).fetchone()
        business_slug = conn.execute(
            "SELECT slug FROM businesses WHERE id=?", (business_id,)
        ).fetchone()["slug"]
        config = domicilio.get_settings(business_id)
        services = (
            [
                row
                for row in config["services"]
                if row["active"] and "domicilio" in domicilio.MODES[row["mode"]]
            ]
            if config["effective"]
            else []
        )
        visit = conn.execute(
            "SELECT state,appointment_date,appointment_time FROM domicilio_visit_state "
            "WHERE appointment_id=? AND business_id=?",
            (appointment_id, business_id),
        ).fetchone()
        visit_state = "confirmed"
        if (
            visit
            and str(visit["appointment_date"])[:10] == str(appointment["appointment_date"])[:10]
            and str(visit["appointment_time"])[:5] == str(appointment["appointment_time"])[:5]
        ):
            visit_state = visit["state"]
        return render_template(
            "domicilio_appointment.html",
            detail=detail,
            appointment=appointment,
            business_slug=business_slug,
            services=services,
            error=error,
            maps_url=domicilio_visits.maps_link(detail["location"]) if detail["location"] else None,
            visit_state=visit_state,
            visit_expired=domicilio_visits.visit_expired(conn, business_id, appointment),
            manual_whatsapp_url=domicilio_visits.manual_whatsapp(conn, business_id, appointment_id),
            confirmation_whatsapp_url=confirmation_notices.manual_whatsapp(
                conn, business_id, appointment_id
            ),
            group_booking=domicilio_group_bookings.group_for_admin(
                conn, business_id, appointment_id
            ),
            technical_visit=domicilio_technical_visits.visit_for_admin(
                conn, business_id, appointment_id
            ),
        ), (400 if error else 200)
    finally:
        conn.close()


@membership_required("owner", "admin")
def create_technical_estimate(appointment_id, slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    try:
        items = json.loads(request.form.get("items_json", ""))
        duration = int(request.form.get("execution_duration_minutes", ""))
        domicilio_technical_visits.create_estimate(
            business_id,
            appointment_id,
            int(session["user_id"]),
            request.form.get("work_description", ""),
            items,
            request.form.get("valid_until", ""),
            duration,
            request.form.get("observations", ""),
        )
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        return str(exc), 400
    return redirect(
        url_for(
            "admin_domicilio_turno",
            appointment_id=appointment_id,
            **({"slug": slug} if slug else {}),
        )
    )


@membership_required("owner", "admin")
def visit_action(appointment_id, slug=None):
    _check_route_slug(slug)
    _csrf()
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    try:
        domicilio_visits.transition(
            business_id, appointment_id, int(session["user_id"]), request.form.get("state", "")
        )
    except ValueError as exc:
        return str(exc), 409
    return redirect(
        url_for(
            "admin_domicilio_turno",
            appointment_id=appointment_id,
            **({"slug": slug} if slug else {}),
        )
    )


def platform_settings(business_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    user, _ = _platform_current_user()
    if not user:
        abort(403)
    error = ""
    try:
        config = domicilio.get_settings(business_id)
    except domicilio.DomicilioError:
        abort(404)
    if request.method == "POST":
        _csrf()
        value = request.form.get("authorized")
        if value not in {"0", "1"}:
            abort(400)
        try:
            domicilio.set_authorization(business_id, value == "1", int(user["id"]))
        except domicilio.DomicilioError as exc:
            error = str(exc)
        else:
            return redirect(url_for("superadmin_domicilio", business_id=business_id))
    return render_template(
        "domicilio_platform.html",
        business_id=business_id,
        config=config,
        error=error,
        entries=domicilio.audit_entries(business_id),
    ), (400 if error else 200)


def register_admin(app):
    for rule in (
        "/admin/domicilio/tarifas/distancia",
        "/b/<slug>/admin/domicilio/tarifas/distancia",
    ):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_distance_pricing",
            view_func=save_distance_pricing,
            methods=["POST"],
        )
    for rule in (
        "/admin/domicilio/tarifas/distancia/vista-previa",
        "/b/<slug>/admin/domicilio/tarifas/distancia/vista-previa",
    ):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_distance_preview",
            view_func=distance_pricing_preview,
            methods=["GET"],
        )
    for rule in ("/admin/domicilio/estimacion-rutas", "/b/<slug>/admin/domicilio/estimacion-rutas"):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_route_estimation",
            view_func=save_route_estimation_settings,
            methods=["POST"],
        )
    for rule in (
        "/admin/domicilio/turno/<int:appointment_id>/presupuesto",
        "/b/<slug>/admin/domicilio/turno/<int:appointment_id>/presupuesto",
    ):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_technical_estimate",
            view_func=create_technical_estimate,
            methods=["POST"],
        )
    for rule in ("/admin/domicilio/visitas-tecnicas", "/b/<slug>/admin/domicilio/visitas-tecnicas"):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_technical_visits",
            view_func=save_technical_visit_settings,
            methods=["POST"],
        )
    for rule in ("/admin/domicilio/grupal", "/b/<slug>/admin/domicilio/grupal"):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_group",
            view_func=save_group_preferences,
            methods=["POST"],
        )
    for rule in ("/admin/domicilio/preparacion", "/b/<slug>/admin/domicilio/preparacion"):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_preparation_settings",
            view_func=save_preparation_settings,
            methods=["POST"],
        )
    for rule in (
        "/admin/domicilio/preparacion/instruccion",
        "/b/<slug>/admin/domicilio/preparacion/instruccion",
    ):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_preparation_item",
            view_func=save_preparation_item,
            methods=["POST"],
        )
    for rule in (
        "/admin/domicilio/confirmacion-previa",
        "/b/<slug>/admin/domicilio/confirmacion-previa",
    ):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_confirmation",
            view_func=save_confirmation_preferences,
            methods=["POST"],
        )
    for rule in ("/admin/domicilio/domicilios", "/b/<slug>/admin/domicilio/domicilios"):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_saved_addresses",
            view_func=save_address_preferences,
            methods=["POST"],
        )
    for rule in ("/admin/domicilio/avisos", "/b/<slug>/admin/domicilio/avisos"):
        app.add_url_rule(
            rule,
            endpoint="admin_domicilio_avisos",
            view_func=save_visit_preferences,
            methods=["POST"],
        )
    for rule in (
        "/admin/domicilio/turno/<int:appointment_id>/visita",
        "/b/<slug>/admin/domicilio/turno/<int:appointment_id>/visita",
    ):
        app.add_url_rule(
            rule, endpoint="admin_domicilio_visit", view_func=visit_action, methods=["POST"]
        )
    app.add_url_rule(
        "/admin/domicilio/turno/<int:appointment_id>",
        endpoint="admin_domicilio_turno",
        view_func=appointment_location,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/b/<slug>/admin/domicilio/turno/<int:appointment_id>",
        endpoint="admin_domicilio_turno",
        view_func=appointment_location,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/admin/domicilio/zones",
        endpoint="admin_domicilio_zones",
        view_func=save_coverage,
        methods=["POST"],
    )
    app.add_url_rule(
        "/b/<slug>/admin/domicilio/zones",
        endpoint="admin_domicilio_zones",
        view_func=save_coverage,
        methods=["POST"],
    )
    app.add_url_rule(
        "/b/<slug>/api/domicilio/quote",
        endpoint="public_domicilio_quote",
        view_func=public_quote,
        methods=["POST"],
    )
    app.add_url_rule(
        "/admin/domicilio",
        endpoint="admin_domicilio",
        view_func=business_settings,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/b/<slug>/admin/domicilio",
        endpoint="admin_domicilio",
        view_func=business_settings,
        methods=["GET", "POST"],
    )


def register_platform(app):
    app.add_url_rule(
        "/superadmin/negocios/<int:business_id>/domicilio",
        endpoint="superadmin_domicilio",
        view_func=platform_settings,
        methods=["GET", "POST"],
    )
