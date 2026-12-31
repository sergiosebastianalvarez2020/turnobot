"""Public, session-scoped routes for the isolated commercial demo runtime."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import UTC, date, datetime, timedelta

from flask import abort, current_app, jsonify, redirect, render_template, request, session, url_for

from database.database import get_connection
from extensions import _is_request_allowed, csrf_token, valid_csrf_token

SESSION_TTL_MINUTES = 45
PAIR_TTL_SECONDS = 120
DEMO_BADGE = "DEMOSTRACIÓN — NO ES UNA RESERVA REAL"
RUBROS = {
    "barberia": {
        "name": "Barbería Demo",
        "category": "Barbería",
        "type": "Barbería",
        "description": "Cortes y barba con dos profesionales ficticios.",
        "slot": 30,
        "services": [
            ("Corte clásico", 30, 9500),
            ("Barba", 20, 6000),
            ("Corte + barba", 50, 14000),
        ],
        "resources": ["Alex Demo", "Sam Demo"],
    },
    "padel": {
        "name": "Pádel Demo",
        "category": "Cancha de pádel",
        "type": "Deporte y recreación",
        "description": "Dos canchas ficticias con reservas en bloques de 90 minutos.",
        "slot": 90,
        "services": [("Alquiler de cancha", 90, 18000)],
        "resources": ["Cancha Demo 1", "Cancha Demo 2"],
    },
    "estetica": {
        "name": "Estética Demo",
        "category": "Centro de estética",
        "type": "Estética y bienestar",
        "description": "Tratamientos ficticios de duración variable.",
        "slot": 30,
        "services": [
            ("Limpieza facial", 45, 12000),
            ("Masaje relajante", 60, 16000),
            ("Manos express", 30, 8000),
        ],
        "resources": ["Pat Demo", "Lee Demo"],
    },
}


def _now():
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def _ensure_demo_schema(connection):
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS demo_sessions (
            session_hash TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS demo_session_appointments (
            session_hash TEXT NOT NULL REFERENCES demo_sessions(session_hash) ON DELETE CASCADE,
            appointment_id INTEGER NOT NULL REFERENCES appointments(id) ON DELETE CASCADE,
            business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
            PRIMARY KEY (session_hash, appointment_id)
        );
        CREATE TABLE IF NOT EXISTS demo_pairing_codes (
            code_hash TEXT PRIMARY KEY,
            session_hash TEXT NOT NULL REFERENCES demo_sessions(session_hash) ON DELETE CASCADE,
            expires_at TEXT NOT NULL,
            used_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_demo_session_expiry ON demo_sessions(expires_at);
        CREATE INDEX IF NOT EXISTS idx_demo_pairing_expiry ON demo_pairing_codes(expires_at);
        """
    )
    connection.commit()


def seed_demo_data():
    """Provision deterministic fictitious tenants in the isolated demo DB."""
    from services.business_templates import starter_payload

    connection = get_connection()
    try:
        _ensure_demo_schema(connection)
        connection.execute("BEGIN IMMEDIATE")
        # This legacy fixture is created by the project's first tenant migration.
        # It is disabled in the demo DB so only the three explicit demo tenants show.
        connection.execute("UPDATE businesses SET active=0 WHERE slug='el-corte'")
        for slug, spec in RUBROS.items():
            row = connection.execute(
                "SELECT id FROM businesses WHERE slug=?", (f"demo-{slug}",)
            ).fetchone()
            if row:
                business_id = int(row["id"])
                connection.execute(
                    "UPDATE businesses SET name=?,active=1,pending=0 WHERE id=?",
                    (spec["name"], business_id),
                )
            else:
                cursor = connection.execute(
                    "INSERT INTO businesses(name,slug,active,pending,created_at) VALUES(?,?,1,0,CURRENT_TIMESTAMP)",
                    (spec["name"], f"demo-{slug}"),
                )
                business_id = int(cursor.lastrowid)
            connection.execute(
                """INSERT INTO business_settings
                   (business_name,business_type,business_initials,business_description,timezone,
                    slot_duration,break_between_slots,notifications_enabled,business_id)
                   VALUES(?,?,?,?,?,?,0,0,?)
                   ON CONFLICT(business_id) DO UPDATE SET business_name=excluded.business_name,
                     business_type=excluded.business_type,business_initials=excluded.business_initials,
                     business_description=excluded.business_description,slot_duration=excluded.slot_duration,
                     notifications_enabled=0""",
                (
                    spec["name"],
                    spec["type"],
                    "TD",
                    spec["description"],
                    "America/Argentina/Buenos_Aires",
                    spec["slot"],
                    business_id,
                ),
            )
            connection.execute("DELETE FROM services WHERE business_id=?", (business_id,))
            for service_name, duration, price in spec["services"]:
                connection.execute(
                    "INSERT INTO services(business_id,name,price,duration,active,description) VALUES(?,?,?,?,1,?)",
                    (
                        business_id,
                        service_name,
                        price,
                        duration,
                        f"Servicio ficticio de {duration} minutos.",
                    ),
                )
            for resource_name in spec["resources"]:
                connection.execute(
                    "INSERT INTO resources(business_id,name,active) VALUES(?,?,1) "
                    "ON CONFLICT(business_id,name) DO UPDATE SET active=1",
                    (business_id, resource_name),
                )
            for weekday in range(7):
                is_open = weekday < 6
                connection.execute(
                    """INSERT INTO weekly_schedules
                       (business_id,day_of_week,is_open,morning_start,morning_end,afternoon_start,afternoon_end)
                       VALUES(?,?,?,?,?,?,?) ON CONFLICT(business_id,day_of_week) DO UPDATE SET
                       is_open=excluded.is_open,morning_start=excluded.morning_start,
                       morning_end=excluded.morning_end,afternoon_start=excluded.afternoon_start,
                       afternoon_end=excluded.afternoon_end""",
                    (
                        business_id,
                        weekday,
                        int(is_open),
                        "09:00" if is_open else None,
                        "13:00" if is_open else None,
                        "14:00" if is_open else None,
                        "19:00" if is_open else None,
                    ),
                )
            # Reuse the existing template preset for visual identity defaults.
            template = starter_payload(spec["category"])
            connection.execute(
                """INSERT INTO business_visual_identity(business_id,config,locked_options)
                   VALUES(?,?, '[]') ON CONFLICT(business_id) DO UPDATE SET config=excluded.config""",
                (business_id, json.dumps(template["visual"], ensure_ascii=False, sort_keys=True)),
            )
            connection.execute(
                """INSERT INTO business_public_presentation(business_id,presentation)
                   VALUES(?,?) ON CONFLICT(business_id) DO UPDATE SET presentation=excluded.presentation""",
                (
                    business_id,
                    json.dumps(
                        {"welcome_title": spec["name"], "welcome_description": DEMO_BADGE},
                        ensure_ascii=False,
                    ),
                ),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _cleanup_expired(connection):
    now = _now().isoformat(sep=" ")
    expired = connection.execute(
        "SELECT session_hash FROM demo_sessions WHERE expires_at<=?", (now,)
    ).fetchall()
    for row in expired:
        session_hash = row["session_hash"]
        appointments = connection.execute(
            "SELECT appointment_id,business_id FROM demo_session_appointments WHERE session_hash=?",
            (session_hash,),
        ).fetchall()
        for appointment in appointments:
            connection.execute(
                "DELETE FROM appointments WHERE id=? AND business_id=?",
                (appointment["appointment_id"], appointment["business_id"]),
            )
        connection.execute("DELETE FROM demo_sessions WHERE session_hash=?", (session_hash,))
    connection.execute(
        "DELETE FROM demo_pairing_codes WHERE expires_at<=? OR used_at IS NOT NULL", (now,)
    )
    connection.commit()


def _sid():
    value = session.get("demo_sid")
    if not isinstance(value, str) or len(value) != 64:
        return None
    connection = get_connection()
    try:
        _cleanup_expired(connection)
        row = connection.execute(
            "SELECT session_hash FROM demo_sessions WHERE session_hash=? AND expires_at>?",
            (value, _now().isoformat(sep=" ")),
        ).fetchone()
        return value if row else None
    finally:
        connection.close()


def _business(slug):
    if slug not in RUBROS:
        abort(404)
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT id,name,slug FROM businesses WHERE slug=? AND active=1 AND pending=0",
            (f"demo-{slug}",),
        ).fetchone()
        if not row:
            abort(404)
        return dict(row)
    finally:
        connection.close()


def _csrf_ok():
    return valid_csrf_token(request.form.get("csrf_token"))


def _owned_appointment(sid, appointment_id):
    connection = get_connection()
    try:
        row = connection.execute(
            """SELECT a.* FROM appointments a JOIN demo_session_appointments d
               ON d.appointment_id=a.id AND d.business_id=a.business_id
               WHERE d.session_hash=? AND a.id=? AND a.status='confirmed'""",
            (sid, appointment_id),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def _render_rubro(slug, error=None):
    business = _business(slug)
    from services.visual_identity import load_identity

    visual_config, _locked_options = load_identity(business["id"])
    if not _sid():
        return render_template(
            "demo_rubro.html",
            spec=RUBROS[slug],
            slug=slug,
            business=business,
            visual_config=visual_config,
            csrf_token=csrf_token(),
            idempotency_key=secrets.token_urlsafe(24),
            session_active=False,
            error=error,
        )
    connection = get_connection()
    try:
        services = [
            dict(row)
            for row in connection.execute(
                "SELECT id,name,price,duration FROM services WHERE business_id=? AND active=1 ORDER BY id",
                (business["id"],),
            ).fetchall()
        ]
        resources = [
            dict(row)
            for row in connection.execute(
                "SELECT id,name FROM resources WHERE business_id=? AND active=1 ORDER BY id",
                (business["id"],),
            ).fetchall()
        ]
        sid = _sid()
        bookings = [
            dict(row)
            for row in connection.execute(
                """SELECT a.id,a.service,a.appointment_date,a.appointment_time,a.appointment_end,
                      a.status,a.resource_id,r.name AS resource_name
               FROM demo_session_appointments d JOIN appointments a
                 ON a.id=d.appointment_id AND a.business_id=d.business_id
               LEFT JOIN resources r ON r.id=a.resource_id AND r.business_id=a.business_id
               WHERE d.session_hash=? AND d.business_id=? AND a.status='confirmed'
               ORDER BY a.appointment_date,a.appointment_time""",
                (sid, business["id"]),
            ).fetchall()
        ]
    finally:
        connection.close()
    from application.qr_code import generate_qr_code

    base_url = current_app.config["PUBLIC_BASE_URL"].rstrip("/")
    qr = generate_qr_code(base_url + url_for("demo_rubro", rubro=slug), box_size=5)
    return render_template(
        "demo_rubro.html",
        spec=RUBROS[slug],
        slug=slug,
        business=business,
        services=services,
        resources=resources,
        bookings=bookings,
        qr=qr,
        visual_config=visual_config,
        csrf_token=csrf_token(),
        idempotency_key=secrets.token_urlsafe(24),
        session_active=True,
        error=error,
        demo_badge=DEMO_BADGE,
        min_date=date.today().isoformat(),
    )


def index():
    return render_template("demo_home.html", rubros=RUBROS, csrf_token=csrf_token())


def start_session():
    if not _csrf_ok():
        abort(400)
    if not _is_request_allowed(f"demo-start:{request.remote_addr or 'unknown'}", 8):
        return "Demasiados intentos de iniciar una demo.", 429
    slug = request.form.get("rubro", "barberia")
    if slug not in RUBROS:
        abort(404)
    raw = secrets.token_urlsafe(48)
    session_hash = hashlib.sha256(raw.encode()).hexdigest()
    now = _now()
    connection = get_connection()
    try:
        _cleanup_expired(connection)
        connection.execute(
            "INSERT INTO demo_sessions(session_hash,created_at,expires_at) VALUES(?,?,?)",
            (
                session_hash,
                now.isoformat(sep=" "),
                (now + timedelta(minutes=SESSION_TTL_MINUTES)).isoformat(sep=" "),
            ),
        )
        connection.commit()
    finally:
        connection.close()
    session.clear()
    session.permanent = True
    session["demo_sid"] = session_hash
    csrf_token()
    return redirect(url_for("demo_rubro", rubro=slug))


def rubro(rubro):
    return _render_rubro(rubro)


def availability(rubro):
    business = _business(rubro)
    selected_date = request.args.get("fecha", "")
    service_name = request.args.get("servicio", "")
    try:
        selected = date.fromisoformat(selected_date)
        if selected < date.today() or selected.weekday() == 6:
            raise ValueError
    except ValueError:
        return jsonify({"success": False, "slots": []}), 400
    from services.appointments import get_available_slots

    slots = get_available_slots(selected_date, business["id"], service=service_name)
    connection = get_connection()
    try:
        rows = connection.execute(
            "SELECT appointment_time,appointment_end,resource_id FROM appointments "
            "WHERE business_id=? AND appointment_date=? AND status='confirmed'",
            (business["id"], selected_date),
        ).fetchall()
        service = connection.execute(
            "SELECT duration FROM services WHERE business_id=? AND name=? AND active=1",
            (business["id"], service_name),
        ).fetchone()
        resource_rows = connection.execute(
            "SELECT id FROM resources WHERE business_id=? AND active=1 ORDER BY id",
            (business["id"],),
        ).fetchall()
    finally:
        connection.close()
    if not service:
        return jsonify({"success": False, "slots": []}), 400
    duration = int(service["duration"])
    available = []
    for slot in slots:
        start_minutes = int(slot[:2]) * 60 + int(slot[3:5])
        end_minutes = start_minutes + duration
        resources = [
            resource["id"]
            for resource in resource_rows
            if not any(
                row["resource_id"] == resource["id"]
                and start_minutes
                < int(row["appointment_end"][:2]) * 60 + int(row["appointment_end"][3:5])
                and end_minutes
                > int(row["appointment_time"][:2]) * 60 + int(row["appointment_time"][3:5])
                for row in rows
            )
        ]
        if resources:
            available.append({"time": slot, "resource_ids": resources})
    return jsonify({"success": True, "slots": available})


def reserve():
    if not _csrf_ok():
        abort(400)
    sid = _sid()
    slug = request.form.get("rubro", "")
    if sid is None or slug not in RUBROS:
        abort(403)
    business = _business(slug)
    if not _is_request_allowed(f"demo-book:{sid}", 8):
        return _render_rubro(slug, "Llegaste al límite de pruebas por el momento."), 429
    connection = get_connection()
    try:
        session_booking_count = connection.execute(
            "SELECT COUNT(*) FROM demo_session_appointments WHERE session_hash=?", (sid,)
        ).fetchone()[0]
    finally:
        connection.close()
    if session_booking_count >= 12:
        return _render_rubro(slug, "Esta sesión alcanzó el máximo de reservas de prueba."), 429
    service_name = (request.form.get("servicio") or "").strip()
    appointment_date = (request.form.get("fecha") or "").strip()
    appointment_time = (request.form.get("hora") or "").strip()
    resource_raw = (request.form.get("resource_id") or "").strip()
    try:
        resource_id = int(resource_raw)
    except ValueError:
        return _render_rubro(slug, "Elegí un recurso disponible."), 400
    from services.appointments import create_appointment

    result = create_appointment(
        customer_name="Visitante Demo",
        phone="0000000000",
        service=service_name,
        appointment_date=appointment_date,
        appointment_time=appointment_time,
        business_id=business["id"],
        resource_id=resource_id,
        email=None,
        idempotency_key=request.form.get("idempotency_key") or secrets.token_urlsafe(24),
    )
    if not result.get("success"):
        return _render_rubro(slug, "Ese horario ya no está disponible. Elegí otro."), 409
    appointment_id = int(result["appointment_id"])
    connection = get_connection()
    try:
        connection.execute(
            "INSERT OR IGNORE INTO demo_session_appointments(session_hash,appointment_id,business_id) VALUES(?,?,?)",
            (sid, appointment_id, business["id"]),
        )
        connection.commit()
    finally:
        connection.close()
    if result.get("management_token"):
        tokens = session.get("demo_tokens", {})
        if not isinstance(tokens, dict):
            tokens = {}
        tokens[str(appointment_id)] = result["management_token"]
        session["demo_tokens"] = tokens
    return redirect(url_for("demo_rubro", rubro=slug) + "#agenda", code=303)


def cancel():
    if not _csrf_ok():
        abort(400)
    sid = _sid()
    try:
        appointment_id = int(request.form.get("appointment_id", ""))
    except ValueError:
        abort(404)
    row = _owned_appointment(sid, appointment_id) if sid else None
    if not row:
        abort(404)
    from database.database import update_appointment_status_scoped

    update_appointment_status_scoped(appointment_id, "cancelled", row["business_id"])
    return redirect(
        url_for(
            "demo_rubro",
            rubro=row["business_slug"]
            if "business_slug" in row
            else _slug_for_business(row["business_id"]),
        )
        + "#agenda"
    )


def _slug_for_business(business_id):
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT slug FROM businesses WHERE id=?", (business_id,)
        ).fetchone()
        return row["slug"].removeprefix("demo-") if row else "barberia"
    finally:
        connection.close()


def reschedule():
    if not _csrf_ok():
        abort(400)
    sid = _sid()
    try:
        appointment_id = int(request.form.get("appointment_id", ""))
    except ValueError:
        abort(404)
    row = _owned_appointment(sid, appointment_id) if sid else None
    tokens = session.get("demo_tokens", {})
    token = tokens.get(str(appointment_id)) if isinstance(tokens, dict) else None
    if not row or not isinstance(token, str):
        abort(404)
    from services.appointments import reschedule_appointment

    result = reschedule_appointment(
        appointment_id,
        request.form.get("fecha", ""),
        request.form.get("hora", ""),
        "0000000000",
        business_id=row["business_id"],
        management_token=token,
    )
    if not result.get("success"):
        return _render_rubro(
            _slug_for_business(row["business_id"]),
            "No se pudo mover el turno. Revisá el horario disponible.",
        ), 409
    return redirect(url_for("demo_rubro", rubro=_slug_for_business(row["business_id"])) + "#agenda")


def assistant():
    if not _csrf_ok():
        abort(400)
    if _sid() is None:
        abort(403)
    message = (request.form.get("mensaje") or "").strip().casefold()
    if len(message) > 500:
        return jsonify({"success": False, "error": "El mensaje es demasiado largo."}), 400
    if "horario" in message or "abren" in message:
        answer = "La agenda de demostración funciona de lunes a sábado, de 09:00 a 13:00 y de 14:00 a 19:00."
    elif "servicio" in message or "precio" in message:
        answer = "Podés revisar servicios, duraciones y precios ficticios en esta página."
    elif "reserva" in message or "turno" in message:
        answer = (
            "Elegí un servicio y horario. Tu reserva queda aislada y marcada como demostración."
        )
    else:
        answer = "Soy un asistente simulado. Puedo contarte sobre horarios, servicios y reservas de prueba."
    return jsonify({"success": True, "answer": answer, "simulated": True})


def pair_create():
    if not _csrf_ok():
        abort(400)
    sid = _sid()
    if sid is None:
        abort(403)
    if not _is_request_allowed(f"demo-pair:{sid}", 3):
        return jsonify({"success": False, "error": "Esperá antes de crear otro código."}), 429
    code = f"{secrets.randbelow(100_000_000):08d}"
    now = _now()
    connection = get_connection()
    try:
        connection.execute("DELETE FROM demo_pairing_codes WHERE session_hash=?", (sid,))
        connection.execute(
            "INSERT INTO demo_pairing_codes(code_hash,session_hash,expires_at) VALUES(?,?,?)",
            (
                hashlib.sha256(code.encode()).hexdigest(),
                sid,
                (now + timedelta(seconds=PAIR_TTL_SECONDS)).isoformat(sep=" "),
            ),
        )
        connection.commit()
    finally:
        connection.close()
    return jsonify({"success": True, "code": code, "expires_in": PAIR_TTL_SECONDS})


def pair_join():
    if not _csrf_ok():
        abort(400)
    code = (request.form.get("code") or "").strip()
    if len(code) != 8 or not code.isdigit():
        return jsonify({"success": False, "error": "Código inválido o vencido."}), 400
    if not _is_request_allowed(f"demo-pair-join:{request.remote_addr or 'unknown'}", 5):
        return jsonify({"success": False, "error": "Demasiados intentos."}), 429
    now = _now().isoformat(sep=" ")
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT session_hash FROM demo_pairing_codes WHERE code_hash=? AND used_at IS NULL AND expires_at>?",
            (hashlib.sha256(code.encode()).hexdigest(), now),
        ).fetchone()
        if not row:
            connection.rollback()
            return jsonify({"success": False, "error": "Código inválido o vencido."}), 400
        connection.execute(
            "UPDATE demo_pairing_codes SET used_at=? WHERE code_hash=? AND used_at IS NULL",
            (now, hashlib.sha256(code.encode()).hexdigest()),
        )
        connection.commit()
        target_sid = row["session_hash"]
    finally:
        connection.close()
    session.clear()
    session.permanent = True
    session["demo_sid"] = target_sid
    csrf_token()
    return jsonify({"success": True, "redirect": url_for("demo_index")})


def reset_session():
    if not _csrf_ok():
        abort(400)
    sid = _sid()
    if sid is None:
        session.clear()
        return redirect(url_for("demo_index"))
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute(
            "SELECT appointment_id,business_id FROM demo_session_appointments WHERE session_hash=?",
            (sid,),
        ).fetchall()
        for row in rows:
            connection.execute(
                "DELETE FROM appointments WHERE id=? AND business_id=?",
                (row["appointment_id"], row["business_id"]),
            )
        connection.execute("DELETE FROM demo_sessions WHERE session_hash=?", (sid,))
        connection.commit()
    finally:
        connection.close()
    session.clear()
    return redirect(url_for("demo_index"))


def register(app):
    """Register only the safe public surface in demo mode."""
    with app.app_context():
        seed_demo_data()
    app.add_url_rule(
        "/health",
        endpoint="health",
        view_func=lambda: jsonify({"status": "ok", "mode": "demo"}),
        methods=["GET"],
    )
    app.add_url_rule(
        "/",
        endpoint="index",
        view_func=lambda: render_template("marketing_home.html"),
        methods=["GET"],
    )
    app.add_url_rule(
        "/privacidad",
        endpoint="privacy",
        view_func=lambda: render_template("privacidad.html"),
        methods=["GET"],
    )
    app.add_url_rule(
        "/terminos",
        endpoint="terms",
        view_func=lambda: render_template("terminos.html"),
        methods=["GET"],
    )
    app.add_url_rule(
        "/login",
        endpoint="login",
        view_func=lambda: ("El acceso administrativo está deshabilitado en la demo.", 404),
        methods=["GET", "POST"],
    )
    from routes.auth_public import registro

    app.add_url_rule("/registro", endpoint="registro", view_func=registro, methods=["GET", "POST"])
    app.add_url_rule("/demo", endpoint="demo_index", view_func=index, methods=["GET"])
    app.add_url_rule("/demo/<rubro>", endpoint="demo_rubro", view_func=rubro, methods=["GET"])
    app.add_url_rule(
        "/demo/sesion", endpoint="demo_start_session", view_func=start_session, methods=["POST"]
    )
    app.add_url_rule(
        "/demo/<rubro>/disponibilidad",
        endpoint="demo_availability",
        view_func=availability,
        methods=["GET"],
    )
    app.add_url_rule("/demo/reservar", endpoint="demo_reserve", view_func=reserve, methods=["POST"])
    app.add_url_rule("/demo/cancelar", endpoint="demo_cancel", view_func=cancel, methods=["POST"])
    app.add_url_rule(
        "/demo/reprogramar", endpoint="demo_reschedule", view_func=reschedule, methods=["POST"]
    )
    app.add_url_rule(
        "/demo/asistente", endpoint="demo_assistant", view_func=assistant, methods=["POST"]
    )
    app.add_url_rule(
        "/demo/emparejar", endpoint="demo_pair_create", view_func=pair_create, methods=["POST"]
    )
    app.add_url_rule(
        "/demo/emparejar/unir", endpoint="demo_pair_join", view_func=pair_join, methods=["POST"]
    )
    app.add_url_rule(
        "/demo/restablecer", endpoint="demo_reset", view_func=reset_session, methods=["POST"]
    )


def demo_unavailable():
    """Prevent the demo URLs from accidentally using a normal app database."""
    return "El modo demo corre como un proceso local aislado.", 404
