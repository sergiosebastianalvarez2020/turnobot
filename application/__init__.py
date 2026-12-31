"""Paquete `application` — core de la aplicación (Bloque 5B).

create_app() es la factory que construye la instancia Flask: configuración,
contexto tenant, seguridad HTTP, error handlers y registro de blueprints.

create_app() es standalone-safe (Bloque 7A): puede importarse y ejecutarse en un
proceso limpio, sin que el módulo de fachada `app` haya sido importado antes.
Por eso este módulo NO importa routes en el top-level (evita ciclos y mantiene
el import de la factory barato): las rutas se importan dentro de create_app().
"""

import os
from datetime import date, datetime

from flask import Flask, send_from_directory

from application.config import build_config
from application.json_provider import PgAwareJSONProvider
from application.logging_config import (
    USE_JSON_LOGS,
    RequestContextFilter,
    RequestIdFilter,
    StructuredFormatter,
    configure_logging,
    logger,
)

_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_PACKAGE_DIR)


def fmt_datetime(value):
    """Formatea una columna de fecha/hora para las plantillas.

    PostgreSQL devuelve `datetime`/`date` en las columnas TIMESTAMP y DATE,
    mientras que SQLite las devuelve como texto. Las plantillas asumían texto y
    concatenaban por slicing (`valor[:16]`), lo que con PostgreSQL revienta con
    `TypeError: 'datetime.datetime' object is not subscriptable`.

    Devuelve siempre 'YYYY-MM-DD HH:MM' (o '—' si no hay valor), sea cual sea
    el backend activo.
    """
    if value is None:
        return "—"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")[:16]
    if isinstance(value, date):
        return value.isoformat()[:16]
    return str(value)[:16].replace("T", " ")


def _init_metrics_business_pool_if_configured(app):
    """Inicializa el pool opcional de métricas comerciales sin bloquear el arranque.

    El pool es independiente del pool principal y de los pools de métricas
    globales/administrativas. Si el DSN no está configurado, las métricas quedan
    deshabilitadas. Si la configuración o la conexión fallan, se registra el
    error sin incluir credenciales y no se conserva un pool parcialmente usable.
    El cierre se delega al mecanismo existente basado en atexit.
    """
    from database.pg_pool import (
        METRICS_BUSINESS_PG_URL_ENV,
        MetricsBusinessPoolConfigError,
        close_metrics_business_pg_pool,
        init_metrics_business_pg_pool,
        register_metrics_business_pg_pool_teardown,
        sanitize_database_url,
    )

    if not os.getenv(METRICS_BUSINESS_PG_URL_ENV):
        return None

    pool = None
    try:
        pool = init_metrics_business_pg_pool(app_url=app.config.get("DATABASE_URL"))
        # Falla cerrada si el DSN es estructuralmente válido pero inutilizable.
        with pool.connection() as connection:
            connection.execute("SELECT 1")
    except MetricsBusinessPoolConfigError as error:
        if pool is not None:
            close_metrics_business_pg_pool(pool)
        logger.error(
            "Métricas comerciales deshabilitadas por configuración: %s",
            sanitize_database_url(str(error)),
        )
        return None
    except Exception as error:
        close_metrics_business_pg_pool(pool)
        logger.error(
            "No se pudo inicializar el pool de métricas comerciales (%s)", type(error).__name__
        )
        return None

    register_metrics_business_pg_pool_teardown()
    return pool


def create_app():
    """Crea y configura la instancia Flask de la aplicación."""
    app = Flask(
        __name__,
        root_path=_PROJECT_ROOT,
        template_folder="templates",
        static_folder="static",
        static_url_path="/static",
    )
    app.json = PgAwareJSONProvider(app)

    config = build_config(app, logger=logger)
    app.ADMIN_PASSWORD_HASH = config["ADMIN_PASSWORD_HASH"]
    app.ADMIN_PASSWORD = config["ADMIN_PASSWORD"]
    app.TRUSTED_PROXY_COUNT = config["TRUSTED_PROXY_COUNT"]

    # Inicialización del pool PostgreSQL: únicamente cuando DB_BACKEND lo requiere.
    # SQLite solo se activa mediante DB_BACKEND=sqlite explícito.
    if config["DB_BACKEND"] == "postgresql":
        from database.pg_pool import init_pg_pool, register_pg_pool_teardown

        pool = init_pg_pool(app)
        if pool is None:
            raise RuntimeError(
                "DB_BACKEND=postgresql pero no se pudo inicializar el pool de conexiones"
            )
        # Cierre del pool al terminar el proceso (waitress + systemd/SIGTERM).
        register_pg_pool_teardown(app)
        _init_metrics_business_pool_if_configured(app)

    from database.database import init_database

    # SQLite path selection is app-scoped so a demo factory cannot accidentally
    # bootstrap the regular local database before the first request exists.
    with app.app_context():
        init_database(config["DB_BACKEND"])

    # Contexto tenant y de negocio
    from application.tenant import (
        inject_admin_prefix,
        inject_business_settings,
        load_current_business,
    )

    app.before_request(load_current_business)
    app.context_processor(inject_admin_prefix)
    app.context_processor(inject_business_settings)

    # Seguridad HTTP global (orden preservado: after_request, handlers, before_request)
    from application.security import (
        _reject_oversized_requests,
        add_security_headers,
        handle_400,
        handle_403,
        handle_404,
        handle_405,
        handle_413,
        handle_429,
        handle_500,
        handle_unhandled_exception,
    )

    app.after_request(add_security_headers)
    app.errorhandler(400)(handle_400)
    app.errorhandler(403)(handle_403)
    app.errorhandler(404)(handle_404)
    app.errorhandler(405)(handle_405)
    app.errorhandler(429)(handle_429)
    app.errorhandler(413)(handle_413)
    app.errorhandler(500)(handle_500)
    app.errorhandler(Exception)(handle_unhandled_exception)
    app.before_request(_reject_oversized_requests)

    # CSRF is enforced by the route boundary: admin/auth forms use the signed
    # session token, customer writes require the server-validated identity CSRF
    # cookie/header and Origin, and provider webhooks verify their signatures.
    # A global middleware would also reject legitimate signed webhooks and the
    # public API contracts, so keep the explicit checks at their boundaries.
    from extensions import csrf_token

    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["fmt_datetime"] = fmt_datetime
    app.jinja_env.globals["demo_mode"] = bool(app.config.get("DEMO_MODE"))

    def _favicon():
        return send_from_directory(app.static_folder, "favicon.svg", mimetype="image/svg+xml")

    app.add_url_rule("/favicon.ico", endpoint="favicon", view_func=_favicon, methods=["GET"])

    # Registro de blueprints/rutas (import lazy para evitar ciclos)
    from routes import register_blueprints

    register_blueprints(app)

    return app
