"""Rutas del módulo "Mi agenda y avisos".

Provee:
- Dashboard del comerciante con resumen de citas del día
- Configuración de canales de notificación (Email, WhatsApp, Google Calendar, IA)
- Configuración de reportes automáticos (PDF/Excel)
- Conexión OAuth con Google Calendar
- Historial de notificaciones
- Descarga de reportes generados

Patrón de registro: add_url_rule() con endpoint names globales, sin Blueprints.
Cada ruta existe en dos formas: /admin/agenda/... y /b/<slug>/admin/agenda/...
"""

from __future__ import annotations

from flask import (
    abort,
    flash,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from database.database import get_resources_scoped
from extensions import valid_csrf_token
from routes.admin import _check_route_slug, _require_admin_membership
from routes.auth import _is_authenticated, get_current_business_id
from services.agenda import (
    get_ai_assistant_config,
    get_channel_statuses,
    get_dashboard_summary,
    get_google_calendar_connection,
    get_notification_history,
    get_scheduled_reports,
    upsert_scheduled_reports,
)
from services.calendar_hybrid_settings import (
    calendar_mode_status,
    configure_calendar_mode,
    schedule_calendar_refresh,
)
from services.google_calendar import (
    consume_google_oauth_state,
    exchange_google_oauth_code,
    generate_google_oauth_url,
    google_oauth_configured,
    is_google_calendar_connected,
    parse_google_oauth_state,
    save_google_oauth_state,
)
from services.memberships import get_membership_scoped
from services.notifications_queue import get_queue_stats, requeue_errored_tasks
from services.reports import (
    generate_appointment_report_excel,
    generate_appointment_report_pdf,
    generate_report_filename,
)
from services.whatsapp_dispatcher import is_whatsapp_configured


def _admin_business():
    """Valida membresía de admin y devuelve (business_id, error_response)."""
    denied = _require_admin_membership()
    if denied:
        return None, denied
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    return business_id, None


def _csrf_ok():
    """Valida el token CSRF para peticiones mutantes."""
    if not valid_csrf_token(request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")):
        return jsonify(error="Solicitud no válida"), 400
    return None


# ============================================================
# DASHBOARD
# ============================================================


def agenda_dashboard(slug=None):
    """Panel principal "Mi agenda y avisos"."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    summary = get_dashboard_summary(business_id)
    google_connected = is_google_calendar_connected(business_id)
    google_connection = get_google_calendar_connection(business_id)
    google_sync_active = bool(
        google_connected
        and google_connection
        and google_connection["sync_enabled"]
        and google_connection["sync_error"] != "reconnect_required"
    )
    ai_config = get_ai_assistant_config(business_id)
    scheduled = get_scheduled_reports(business_id)
    queue_stats = get_queue_stats(business_id)

    return render_template(
        "admin_agenda.html",
        summary=summary,
        google_connected=google_connected,
        google_sync_active=google_sync_active,
        ai_config=ai_config or {"enabled": False},
        scheduled_reports=scheduled,
        queue_stats=queue_stats,
        google_oauth_configured=google_oauth_configured(),
    )


# ============================================================
# CONFIGURACIÓN DE CANALES
# ============================================================


def agenda_config(slug=None):
    """Renderiza la configuración del comercio."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied
    return render_template(
        "admin_agenda_config.html",
        hybrid_calendar=calendar_mode_status(business_id),
        calendar_resources=get_resources_scoped(business_id, only_active=True),
        channels=get_channel_statuses(business_id),
        google_connected=is_google_calendar_connected(business_id),
        google_connection=get_google_calendar_connection(business_id),
        google_oauth_configured=google_oauth_configured(),
        scheduled_reports=get_scheduled_reports(business_id),
        ai_config=get_ai_assistant_config(business_id) or {"enabled": False},
    )


def _calendar_panel(message, slug):
    flash(message, "google-calendar")
    if slug:
        return redirect(url_for("agenda_config_slug", slug=slug), code=303)
    return redirect(url_for("agenda_config"), code=303)


def agenda_channels(slug=None):
    """Devuelve el estado de todos los canales de notificación."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    channels = get_channel_statuses(business_id)
    return jsonify({"business_id": business_id, "channels": channels})


def agenda_toggle_channel(slug=None):
    """Habilita/deshabilita un canal de notificación."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    err = _csrf_ok()
    if err:
        return err

    browser = request.form.get("calendar_panel") == "1"
    data = request.form if browser else request.get_json(silent=True) or {}
    channel = data.get("channel")
    enabled = data.get("enabled")

    if channel not in ("email", "whatsapp", "google_calendar", "ai_assistant"):
        return jsonify(error="Canal inválido"), 400
    if enabled not in (True, False, "true", "false", "1", "0"):
        return jsonify(error="Estado inválido"), 400

    enabled_bool = enabled in (True, "true", "1")
    connection = None
    try:
        from database.database import get_connection

        connection = get_connection()
        existing = connection.execute(
            """
            SELECT id FROM notification_channels
            WHERE business_id = ? AND channel = ?
            """,
            (business_id, channel),
        ).fetchone()
        now = __import__("datetime").datetime.now().isoformat()
        if existing:
            connection.execute(
                """
                UPDATE notification_channels
                SET enabled = ?, updated_at = ?
                WHERE business_id = ? AND channel = ?
                """,
                (1 if enabled_bool else 0, now, business_id, channel),
            )
        else:
            connection.execute(
                """
                INSERT INTO notification_channels
                    (business_id, channel, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (business_id, channel, 1 if enabled_bool else 0, now, now),
            )
        connection.commit()
    except Exception:
        return jsonify(error="Error actualizando canal"), 500
    finally:
        if connection:
            connection.close()

    if browser:
        return _calendar_panel("Preferencias guardadas.", slug)
    return jsonify({"channel": channel, "enabled": enabled_bool})


# ============================================================
# REPORTES PROGRAMADOS
# ============================================================


def agenda_reports_config(slug=None):
    """Devuelve la configuración de reportes programados."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    scheduled = get_scheduled_reports(business_id)
    return jsonify(scheduled or {"enabled": False})


def agenda_save_reports_config(slug=None):
    """Guarda la configuración de reportes programados."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    err = _csrf_ok()
    if err:
        return err

    browser = request.form.get("calendar_panel") == "1"
    data = request.form if browser else request.get_json(silent=True) or {}
    report_type = data.get("report_type", "pdf")
    frequency = data.get("frequency", "daily")
    delivery_time = data.get("delivery_time", "09:00")
    timezone = data.get("timezone", "America/Argentina/Buenos_Aires")
    recipient_email = data.get("recipient_email")
    recipient_whatsapp = data.get("recipient_whatsapp")
    enabled = data.get("enabled", False)

    if report_type not in ("pdf", "excel", "both"):
        return jsonify(error="Tipo de reporte inválido"), 400
    if frequency not in ("daily", "weekly"):
        return jsonify(error="Frecuencia inválida"), 400

    try:
        result = upsert_scheduled_reports(
            business_id,
            report_type=report_type,
            frequency=frequency,
            delivery_time=delivery_time,
            timezone=timezone,
            recipient_email=recipient_email,
            recipient_whatsapp=recipient_whatsapp,
            enabled=enabled in (True, "true", "1"),
        )
        if browser:
            return _calendar_panel("Preferencias de reportes guardadas.", slug)
        return jsonify(result)
    except Exception:
        if browser:
            return _calendar_panel("No se pudieron guardar las preferencias de reportes.", slug)
        return jsonify(error="Error guardando configuración"), 500


# ============================================================
# DESCARGA DE REPORTES
# ============================================================


def agenda_download_report(slug=None):
    """Genera y devuelve un reporte PDF o Excel para descarga."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    report_type = request.args.get("type", "pdf")
    report_date = request.args.get("date")

    if report_type not in ("pdf", "excel"):
        return jsonify(error="Tipo inválido"), 400

    from flask import make_response

    from services.agenda import get_dashboard_summary

    summary = get_dashboard_summary(business_id)
    business_name = summary.get("business_name", "Mi negocio")

    if report_type == "pdf":
        content = generate_appointment_report_pdf(
            business_id, report_date=report_date, business_name=business_name
        )
        mime = "application/pdf"
    else:
        content = generate_appointment_report_excel(
            business_id, report_date=report_date, business_name=business_name
        )
        mime = "text/csv"
    filename = generate_report_filename(business_id, report_type, report_date)
    response = make_response(content)
    response.headers["Content-Type"] = mime
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# ============================================================
# HISTORIAL DE NOTIFICACIONES
# ============================================================


def agenda_notification_history(slug=None):
    """Devuelve el historial de notificaciones con paginación."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    limit = int(request.args.get("limit", 50))
    offset = int(request.args.get("offset", 0))
    history = get_notification_history(business_id, limit=limit, offset=offset)
    return jsonify(history)


# ============================================================
# COLA DE NOTIFICACIONES (admin)
# ============================================================


def agenda_queue_stats(slug=None):
    """Devuelve estadísticas de la cola de notificaciones."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    return jsonify(get_queue_stats(business_id))


def agenda_requeue_errors(slug=None):
    """Reencola tareas en estado error cuyo retry venció."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    err = _csrf_ok()
    if err:
        return err

    count = requeue_errored_tasks(business_id)
    return jsonify({"requeued": count})


# ============================================================
# GOOGLE CALENDAR OAUTH
# ============================================================


def agenda_google_calendar_connect(slug=None):
    """Inicia el flujo de conexión OAuth con Google Calendar."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return make_response(denied)

    err = _csrf_ok()
    if err:
        return make_response(err)

    browser = request.form.get("calendar_panel") == "1"
    if not google_oauth_configured():
        if browser:
            return _calendar_panel("Google Calendar todavía no está disponible.", slug)
        return make_response(
            jsonify(error="Google Calendar no está configurado en este entorno"), 503
        )

    try:
        result = generate_google_oauth_url(business_id)
        if not save_google_oauth_state(
            session["user_id"], session["session_token"], result["state"]
        ):
            return make_response(jsonify(error="Sesión no válida"), 403)
        if browser:
            session["calendar_panel_return"] = [result["state"], slug]
            response = redirect(result["authorization_url"], code=303)
            response.headers["Cache-Control"] = "no-store"
            return response
        return make_response(jsonify(result), 200, {"Cache-Control": "no-store"})
    except Exception:
        if browser:
            return _calendar_panel("No pudimos iniciar la conexión. Volvé a intentarlo.", slug)
        return make_response(
            jsonify(error="No se pudo iniciar la conexión con Google Calendar"), 500
        )


def _google_calendar_landing():
    # SameSite=Strict omite la cookie al regresar de Google. No iniciar ni
    # modificar la sesión en esta respuesta, tampoco en el caso de HEAD.
    if not request.args.get("state") or not (request.args.get("code") or request.args.get("error")):
        return make_response(jsonify(error="Faltan parámetros de OAuth"), 400)
    return make_response(
        render_template("google_calendar_return.html"),
        200,
        {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"},
    )


def _finish_google_calendar_oauth(business_id, code, error, browser, return_slug):
    if error:
        if browser:
            return _calendar_panel("La autorización no se completó.", return_slug)
        return make_response(jsonify(error="Google OAuth denegado"), 400)

    try:
        result = exchange_google_oauth_code(business_id, code=code)
        if browser:
            return _calendar_panel("Google Calendar conectado.", return_slug)
        return make_response(jsonify(result), 200, {"Cache-Control": "no-store"})
    except Exception:
        if browser:
            return _calendar_panel(
                "No pudimos conectar Google Calendar. Volvé a intentarlo.", return_slug
            )
        return make_response(
            jsonify(error="No se pudo completar la conexión con Google Calendar"), 500
        )


def agenda_google_calendar_callback(slug=None):
    """El retorno externo solo entrega una página. El POST local valida y consume state."""
    _check_route_slug(slug)
    if request.method != "POST":
        return _google_calendar_landing()

    if not _is_authenticated():
        return make_response(jsonify(error="Sesión no válida"), 403)
    state = request.form.get("state")
    code = request.form.get("code")
    error = request.form.get("error")
    if not state or not (code or error):
        return make_response(jsonify(error="Faltan parámetros de OAuth"), 400)
    business_id = parse_google_oauth_state(state)
    if not business_id or (slug is not None and business_id != get_current_business_id()):
        return make_response(jsonify(error="State de OAuth inválido"), 403)
    membership = get_membership_scoped(session["user_id"], business_id)
    if not membership or membership["role_name"] not in {"admin", "owner"}:
        abort(403)
    if not consume_google_oauth_state(
        business_id, session["user_id"], session["session_token"], state
    ):
        return make_response(jsonify(error="State de OAuth inválido"), 403)
    panel = session.get("calendar_panel_return")
    browser = bool(panel and panel[0] == state)
    return_slug = panel[1] if browser else slug
    if browser:
        session.pop("calendar_panel_return", None)
    return _finish_google_calendar_oauth(business_id, code, error, browser, return_slug)


def agenda_google_calendar_status(slug=None):
    """Devuelve el estado de la conexión Google Calendar."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    connected = is_google_calendar_connected(business_id)
    conn = get_google_calendar_connection(business_id)
    return jsonify(
        {
            "connected": connected,
            "google_calendar_id": conn["google_calendar_id"] if conn else None,
            "configured": google_oauth_configured(),
        }
    )


def agenda_google_calendar_hybrid(slug=None):
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied
    err = _csrf_ok()
    if err:
        return err
    mode = request.form.get("mode")
    if mode == "refresh":
        if schedule_calendar_refresh(business_id):
            return _calendar_panel("Actualización de disponibilidad programada.", slug)
        return _calendar_panel(
            "La actualización todavía no está disponible. Revisá el estado del calendario.", slug
        )
    if mode not in ("basic", "hybrid"):
        abort(400)
    resource_id = request.form.get("resource_id", type=int)
    if not configure_calendar_mode(business_id, mode, resource_id):
        return _calendar_panel("Conectá Google Calendar y elegí un recurso activo.", slug)
    return _calendar_panel("Modalidad de calendario guardada.", slug)


def agenda_google_calendar_sync(slug=None):
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied
    err = _csrf_ok()
    if err:
        return err
    from database.database import get_connection

    connection = get_connection()
    try:
        enabled = request.form.get("enabled") == "1"
        updated = connection.execute(
            "UPDATE google_calendar_connections SET sync_enabled = ? WHERE business_id = ? AND generation <> ''",
            (int(enabled), business_id),
        ).rowcount
        if updated:
            connection.execute(
                """UPDATE google_calendar_hybrid
                   SET fresh_until = 0, due_at = 0, revision = revision + 1
                   WHERE business_id = ?""",
                (business_id,),
            )
        connection.commit()
    finally:
        connection.close()
    if not updated:
        return _calendar_panel("Conectá Google Calendar antes de activar la sincronización.", slug)
    message = "Sincronización activada." if enabled else "Sincronización pausada."
    return _calendar_panel(message, slug)


def agenda_google_calendar_disconnect(slug=None):
    """Desconecta Google Calendar del comercio."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    err = _csrf_ok()
    if err:
        return err

    try:
        from services.google_calendar import disconnect_google_calendar

        ok = disconnect_google_calendar(business_id)
        if request.form.get("calendar_panel") == "1":
            return _calendar_panel("Google Calendar desconectado.", slug)
        return jsonify({"disconnected": ok})
    except Exception:
        if request.form.get("calendar_panel") == "1":
            return _calendar_panel("No se pudo desconectar Google Calendar.", slug)
        return jsonify(error="Error desconectando"), 500


# ============================================================
# ASISTENTE IA
# ============================================================


def agenda_ai_config(slug=None):
    """Devuelve la configuración del asistente IA."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    config = get_ai_assistant_config(business_id)
    return jsonify(config or {"enabled": False, "read_only_mode": True})


def agenda_ai_tools(slug=None):
    """Devuelve las declaraciones de herramientas disponibles para el asistente IA."""
    _check_route_slug(slug)
    return jsonify(
        {
            "tools": [
                {"name": "get_appointment_summary", "description": "Resumen de citas por período"},
                {"name": "get_client_statistics", "description": "Estadísticas de clientes"},
                {"name": "get_professional_occupancy", "description": "Ocupación por profesional"},
                {"name": "get_service_popularity", "description": "Popularidad de servicios"},
            ],
            "read_only": True,
        }
    )


# ============================================================
# WHATSAPP CONSULTAS DE ADMINISTRADOR
# ============================================================


def _format_appointments(title: str, rows) -> str:
    if not rows:
        return f"No hay citas programadas para {title.lower()}."
    lines = [f"Citas de {title.lower()} ({len(rows)}):"]
    for row in rows:
        lines.append(
            f"- {row['appointment_time']}: {row['customer_name']} - {row['service']} ({row['status']})"
        )
    return "\n".join(lines)


def _tomorrow_appointments(business_id: int):
    from datetime import date, timedelta

    from database.database import get_connection

    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    connection = get_connection()
    try:
        return connection.execute(
            """
            SELECT id, customer_name, service, appointment_time, status
            FROM appointments
            WHERE business_id = ? AND appointment_date = ?
            ORDER BY appointment_time ASC
            """,
            (business_id, tomorrow),
        ).fetchall()
    finally:
        connection.close()


def _agenda_query_response(business_id: int, query: str) -> str:
    from services.agenda import get_today_appointments

    q_lower = query.lower()
    appointments = get_today_appointments(business_id)

    if "hoy" in q_lower or "today" in q_lower:
        return _format_appointments("hoy", appointments)
    if "mañana" in q_lower or "tomorrow" in q_lower:
        try:
            return _format_appointments("mañana", _tomorrow_appointments(business_id))
        except Exception:
            return "Error consultando la agenda de mañana."
    if "3 pm" in q_lower or "15:00" in q_lower or "tres" in q_lower:
        matches = [a for a in appointments if a["appointment_time"] in ("15:00", "3:00 PM")]
        if not matches:
            return "No hay citas a las 3 PM hoy."
        names = ", ".join(a["customer_name"] or "Cliente" for a in matches)
        return f"A las 3 PM hoy: {names}."

    summary = get_dashboard_summary(business_id)
    return (
        f"Resumen de hoy ({summary['date']}): "
        f"{summary['total_appointments_today']} citas, "
        f"{summary['confirmed_today']} confirmadas, "
        f"{summary['pending_today']} pendientes, "
        f"{summary['cancelled_today']} canceladas."
    )


def agenda_whatsapp_query(slug=None):
    """Consulta de agenda mediante WhatsApp para administradores autorizados.

    Acepta preguntas como:
    - "¿Qué citas tengo hoy?"
    - "¿Quién viene a las 3 PM?"
    - "Envíame la agenda de mañana"

    Responde con un resumen de texto plano apto para reenviar por WhatsApp.
    """
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    err = _csrf_ok()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    query = data.get("query", "").strip()
    if not query:
        return jsonify(error="Query vacío"), 400

    return jsonify({"query": query, "response": _agenda_query_response(business_id, query)})


def agenda_whatsapp_status(slug=None):
    """Devuelve el estado de configuración de WhatsApp para el negocio."""
    _check_route_slug(slug)
    business_id, denied = _admin_business()
    if denied:
        return denied

    configured = is_whatsapp_configured(business_id)
    return jsonify({"configured": configured, "business_id": business_id})
