"""
Registro de rutas del módulo "Mi agenda y avisos".
"""

from routes.agenda import (
    agenda_ai_config,
    agenda_ai_tools,
    agenda_channels,
    agenda_config,
    agenda_dashboard,
    agenda_download_report,
    agenda_google_calendar_callback,
    agenda_google_calendar_connect,
    agenda_google_calendar_disconnect,
    agenda_google_calendar_hybrid,
    agenda_google_calendar_status,
    agenda_google_calendar_sync,
    agenda_notification_history,
    agenda_queue_stats,
    agenda_reports_config,
    agenda_requeue_errors,
    agenda_save_reports_config,
    agenda_toggle_channel,
    agenda_whatsapp_query,
    agenda_whatsapp_status,
)


def register(app):
    """Registra las rutas del módulo agenda.

    Cada ruta se registra en dos formas:
    - /admin/agenda/... (sin slug, usa negocio de la sesión)
    - /b/<slug>/admin/agenda/... (con slug de negocio)
    """

    def _add(base_rule, endpoint, view_func, methods):
        app.add_url_rule(base_rule, endpoint=endpoint, view_func=view_func, methods=methods)
        app.add_url_rule(
            "/b/<slug>" + base_rule,
            endpoint=endpoint + "_slug",
            view_func=view_func,
            methods=methods,
        )

    # Dashboard
    _add("/admin/agenda", "agenda_dashboard", agenda_dashboard, ["GET"])

    _add("/admin/agenda/configuracion", "agenda_config", agenda_config, ["GET"])

    # Canales de notificación
    _add("/admin/agenda/canales", "agenda_channels", agenda_channels, ["GET"])
    _add("/admin/agenda/canales/toggle", "agenda_toggle_channel", agenda_toggle_channel, ["POST"])

    # Reportes programados
    _add("/admin/agenda/reportes/config", "agenda_reports_config", agenda_reports_config, ["GET"])
    _add(
        "/admin/agenda/reportes/guardar",
        "agenda_save_reports_config",
        agenda_save_reports_config,
        ["POST"],
    )
    _add(
        "/admin/agenda/reportes/descargar",
        "agenda_download_report",
        agenda_download_report,
        ["GET"],
    )

    # Historial de notificaciones
    _add(
        "/admin/agenda/notificaciones",
        "agenda_notification_history",
        agenda_notification_history,
        ["GET"],
    )

    # Cola de notificaciones (admin)
    _add("/admin/agenda/cola/estadisticas", "agenda_queue_stats", agenda_queue_stats, ["GET"])
    _add("/admin/agenda/cola/reencolar", "agenda_requeue_errors", agenda_requeue_errors, ["POST"])

    # Google Calendar OAuth
    _add(
        "/admin/agenda/google-calendar/conectar",
        "agenda_google_calendar_connect",
        agenda_google_calendar_connect,
        ["POST"],
    )
    _add(
        "/admin/agenda/google-calendar/callback",
        "agenda_google_calendar_callback",
        agenda_google_calendar_callback,
        ["GET", "POST"],
    )
    _add(
        "/admin/agenda/google-calendar/estado",
        "agenda_google_calendar_status",
        agenda_google_calendar_status,
        ["GET"],
    )
    _add(
        "/admin/agenda/google-calendar/desconectar",
        "agenda_google_calendar_disconnect",
        agenda_google_calendar_disconnect,
        ["POST"],
    )

    _add(
        "/admin/agenda/google-calendar/sincronizacion",
        "agenda_google_calendar_sync",
        agenda_google_calendar_sync,
        ["POST"],
    )

    _add(
        "/admin/agenda/google-calendar/modalidad",
        "agenda_google_calendar_hybrid",
        agenda_google_calendar_hybrid,
        ["POST"],
    )

    # Asistente IA
    _add("/admin/agenda/ia/config", "agenda_ai_config", agenda_ai_config, ["GET"])
    _add("/admin/agenda/ia/herramientas", "agenda_ai_tools", agenda_ai_tools, ["GET"])

    # WhatsApp consultas de administrador
    _add("/admin/agenda/whatsapp/query", "agenda_whatsapp_query", agenda_whatsapp_query, ["POST"])
    _add("/admin/agenda/whatsapp/estado", "agenda_whatsapp_status", agenda_whatsapp_status, ["GET"])
