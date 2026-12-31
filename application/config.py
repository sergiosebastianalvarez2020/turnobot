"""Configuración consolidada del core de la aplicación (Bloque 5B).

build_config(app) aplica toda la configuración que vivía en app.py y devuelve
un dict con los valores clave para su re-export por parte de la fachada.
"""

import datetime
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from werkzeug.middleware.proxy_fix import ProxyFix

from database.pg_pool import resolve_database_backend, sanitize_database_url


def _check_admin_credentials(logger, admin_password_hash, admin_password):
    production = os.getenv("FLASK_ENV") == "production"
    if production and admin_password:
        raise RuntimeError("ADMIN_PASSWORD fue eliminado; use ADMIN_PASSWORD_HASH")
    if not admin_password_hash and logger is not None:
        logger.warning(
            "ADMIN_PASSWORD_HASH no está configurada: acceso administrativo deshabilitado"
        )
    if production and (not admin_password_hash or os.getenv("COOKIE_SECURE") != "1"):
        raise RuntimeError("ADMIN_PASSWORD_HASH es obligatoria en producción")
    if production and not os.getenv("SMTP_HOST") and logger is not None:
        logger.warning(
            "SMTP_HOST no está configurada: las notificaciones de turnos no se enviarán por email. "
            "Configure SMTP_HOST/SMTP_USER/SMTP_PASSWORD e incree el servidor."
        )


def _public_base_url(production: bool) -> str:
    public_base_url = (os.getenv("PUBLIC_BASE_URL") or "").strip()
    if production and not public_base_url:
        raise RuntimeError("PUBLIC_BASE_URL es obligatoria en producción")
    if not public_base_url:
        public_base_url = "http://localhost"
    parsed = urlsplit(public_base_url)
    try:
        invalid_port = parsed.port == 0
    except ValueError:
        invalid_port = True
    if invalid_port:
        raise RuntimeError("PUBLIC_BASE_URL debe ser un origen HTTP(S) válido")
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or any(char.isspace() for char in public_base_url)
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or (production and parsed.scheme != "https")
    ):
        raise RuntimeError("PUBLIC_BASE_URL debe ser un origen HTTP(S) válido; HTTPS en producción")
    return public_base_url.rstrip("/")


def _trusted_proxy_count() -> int:
    try:
        count = int(os.getenv("TRUSTED_PROXY_COUNT", "0"))
    except ValueError as error:
        raise RuntimeError("TRUSTED_PROXY_COUNT debe ser un entero >= 0") from error
    if count < 0:
        raise RuntimeError("TRUSTED_PROXY_COUNT debe ser un entero >= 0")
    return count


def build_config(app, logger=None):
    """Configura la instancia Flask: secret, política de cookies, límites,
    ProxyFix, lifetime de sesión y configuración de base de datos. Devuelve los
    valores re-exportados por app."""
    production = os.getenv("FLASK_ENV") == "production"
    if production and not os.getenv("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY es obligatoria en producción")

    app.secret_key = os.getenv("SECRET_KEY") or secrets.token_urlsafe(32)
    admin_password_hash = os.getenv("ADMIN_PASSWORD_HASH")
    admin_password = os.getenv("ADMIN_PASSWORD")
    _check_admin_credentials(logger, admin_password_hash, admin_password)

    # Configuración del backend de Base de Datos (Fase 4C)
    raw_db_url = os.getenv("DATABASE_URL")
    db_backend, normalized_db_url = resolve_database_backend(raw_db_url)
    sanitized_db_url = sanitize_database_url(normalized_db_url)

    app.config["DATABASE_URL"] = normalized_db_url
    app.config["DATABASE_URL_SANITIZED"] = sanitized_db_url
    app.config["DB_BACKEND"] = db_backend

    demo_mode = os.getenv("DEMO_MODE") == "1"
    if demo_mode and db_backend != "sqlite":
        raise RuntimeError("El modo demo solo admite una base SQLite local aislada")
    app.config["DEMO_MODE"] = demo_mode
    if demo_mode:
        demo_root = Path(__file__).resolve().parent.parent / "var" / "demo"
        configured_demo_path = Path(
            os.getenv("DEMO_DATABASE_PATH") or demo_root / "turnobot-demo.sqlite3"
        ).resolve()
        if not configured_demo_path.is_relative_to(demo_root.resolve()):
            raise RuntimeError("DEMO_DATABASE_PATH debe permanecer dentro de var/demo")
        app.config["SQLITE_DATABASE_PATH"] = str(configured_demo_path)
    else:
        app.config["SQLITE_DATABASE_PATH"] = None

    app.config["PUBLIC_BASE_URL"] = _public_base_url(production)

    if db_backend == "postgresql" and logger is not None:
        logger.info("Configurado backend PostgreSQL con URL %s", sanitized_db_url)

    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "0") == "1",
    )
    if demo_mode:
        app.config["SESSION_COOKIE_NAME"] = "turnobot_demo_session"
    app.config["MAX_CONTENT_LENGTH"] = 512 * 1024

    # X-Forwarded-* is trusted only when an explicitly configured reverse proxy is
    # in front of the application.  With the default of zero, request.remote_addr
    # remains the peer address and client-supplied forwarding headers are ignored.
    trusted_proxy_count = _trusted_proxy_count()
    if trusted_proxy_count:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=trusted_proxy_count,
            x_proto=trusted_proxy_count,
            x_host=trusted_proxy_count,
            x_port=trusted_proxy_count,
            x_prefix=trusted_proxy_count,
        )

    default_lifetime = int(os.getenv("SESSION_LIFETIME_SECONDS", "86400"))
    app.config["PERMANENT_SESSION_LIFETIME"] = datetime.timedelta(seconds=default_lifetime)

    return {
        "SECRET_KEY": app.secret_key,
        "ADMIN_PASSWORD_HASH": admin_password_hash,
        "ADMIN_PASSWORD": admin_password,
        "TRUSTED_PROXY_COUNT": trusted_proxy_count,
        "DATABASE_URL_SANITIZED": sanitized_db_url,
        "DB_BACKEND": db_backend,
        "PUBLIC_BASE_URL": app.config["PUBLIC_BASE_URL"],
    }
