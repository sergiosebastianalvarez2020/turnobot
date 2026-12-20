"""
Módulo de rutas de autenticación: login, logout y helpers de sesión.

Este módulo NO define un Blueprint registrado. En su lugar, expone las
view functions y helpers que se registran vía register_blueprints() en
routes/__init__.py usando add_url_rule(), preservando los endpoint names
globales (login, login_slug, logout, logout_slug).

Esto es consistente con el patrón ya establecido:
- routes/public.py: módulo de rutas (NOT a registered Blueprint)
- routes/health.py: Blueprint definido pero NO registrado; view registrada via add_url_rule()

NOTA SOBRE name='':
AGENTS.md indica que name='' está reservado para auth_bp. Sin embargo,
Flask 3.x rechaza Blueprint('') con ValueError. Por lo tanto, auth_bp
no se registra como Blueprint — en su lugar, las rutas se registran vía
add_url_rule() preservando los endpoint names, manteniendo la misma
arquitectura de routes/public.py y routes/health.py.

La migración es estructural: la lógica de negocio permanece idéntica;
únicamente cambia el ownership del código (app.py -> routes/auth.py).
"""

import datetime
import ipaddress
import os
import secrets
from functools import wraps
from urllib.parse import urlsplit

from flask import abort, current_app, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from application.rate_limit import is_login_request_allowed
from application.requests import get_client_ip
from application.session_crypto import _hash_session_token, _now_iso
from database.database import (
    create_session_scoped,
    get_membership_scoped,
    get_user_by_email_scoped,
    get_user_by_id_scoped,
    is_session_valid_scoped,
    revoke_all_sessions_scoped,
)
from extensions import csrf_token, valid_csrf_token

_TOO_MANY_LOGIN_ATTEMPTS = "Demasiados intentos. Esperá unos minutos."
_INVALID_CREDENTIALS = "Credenciales inválidas."
_LOGIN_TEMPLATE = "login.html"


def get_current_business_id():
    """Devuelve el negocio asociado al request actual, si existe."""
    business = getattr(g, "current_business", None)
    return business["id"] if business else None


def _login_frontend_config():
    """Config pública (branding + identidad visual) para la página de login."""
    from application.frontend import build_public_frontend_config
    from database.database import get_business_settings_scoped
    from services import visual_identity

    business_id = get_current_business_id()
    settings = get_business_settings_scoped(business_id) if business_id is not None else {}
    return build_public_frontend_config(
        visual_identity.effective_public_settings(business_id, settings)
    )


def _login_url():
    business_id = get_current_business_id()
    if business_id == 1:
        return url_for("login")
    return url_for("login_slug", slug=g.current_business["slug"])


def _clear_business_session():
    """Invalidate ONLY the business (tenant) session."""
    session.pop("user_id", None)
    session.pop("session_token", None)


def _establish_session(user_id, *, checked_hash=None):
    """Crea una sesión persistente tras un login exitoso.

    Previene session fixation: limpia completamente la sesión anterior
    y establece una nueva. Preserva únicamente el contexto legítimo
    de plataforma (superadmin).
    """
    token = secrets.token_urlsafe(48)
    lifetime = current_app.config["PERMANENT_SESSION_LIFETIME"]
    expires_at = (datetime.datetime.now(datetime.UTC) + lifetime).strftime("%Y-%m-%d %H:%M:%S")
    session_id = create_session_scoped(
        user_id, _hash_session_token(token), expires_at, checked_hash=checked_hash
    )
    if session_id is None:
        return False

    # Preservar solo datos legítimos de plataforma (superadmin)
    platform_user_id = session.get("platform_user_id")
    platform_token = session.get("platform_session_token")

    # Limpiar sesión completa e iniciar una nueva
    session.clear()

    # Restaurar solo datos legítimos de plataforma (superadmin)
    if platform_user_id is not None:
        session["platform_user_id"] = platform_user_id
    if platform_token is not None:
        session["platform_session_token"] = platform_token

    # Establecer nueva sesión de negocio con nuevo token
    session["user_id"] = user_id
    session["session_token"] = token
    session.permanent = True
    session["csrf_token"] = csrf_token()
    return True


_DUMMY_PASSWORD_HASH: str | None = None


def _dummy_password_hash() -> str:
    """Hash provisorio inutilizable para equalizar el timing del login.

    Se compara siempre un hash (el real del usuario si existe, o éste dummy si
    no) de modo que consultar un email inexistente no sea apreciablemente más
    rápido que probar un password incorrecto contra un usuario conocido,
    evitando la enumeración de usuarios vía diferencia de tiempos.
    """
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = generate_password_hash("timing-equalization-dummy")
    return _DUMMY_PASSWORD_HASH


def _authenticate_login(business, email, password):
    """
    Autentica email+password contra users/business_users para el negocio dado.
    Retorna (user_id, None) o (None, mensaje_error).

    NOTA: La migración del hash de bootstrap (ADMIN_PASSWORD_HASH) a un owner
    real ya NO ocurre aquí. La migración debe ejecutarse explícitamente vía
    script CLI o durante el provisioning inicial. Esto evita que la credencial
    de bootstrap permita takeover del owner tras el provisioning inicial.
    """
    from services.memberships import ROLE_CUSTOMER, get_membership_scoped

    if not is_login_request_allowed(_get_client_ip(), business["id"] if business else None):
        return None, _TOO_MANY_LOGIN_ATTEMPTS

    if business is None:
        return None, _INVALID_CREDENTIALS

    email = (email or "").strip().lower()
    user = get_user_by_email_scoped(email) if email else None

    # Se ejecuta SIEMPRE un chequeo de hash (real si el usuario existe, de
    # marcador dummy si no) para que el timing de respuesta no revele si el
    # email está registrado ni el estado/membersía del usuario, evitando la
    # enumeración de usuarios vía diferencia de tiempos (login oracle).
    candidate_hash = user["password_hash"] if user is not None else _dummy_password_hash()
    password_ok = check_password_hash(candidate_hash, password or "")

    if user is None:
        return None, _INVALID_CREDENTIALS
    if not user["active"]:
        return None, _INVALID_CREDENTIALS
    membership = get_membership_scoped(user["id"], business["id"])
    if not membership or membership["role_name"] == ROLE_CUSTOMER:
        return None, _INVALID_CREDENTIALS
    if not password_ok:
        return None, _INVALID_CREDENTIALS
    if not _establish_session(user["id"], checked_hash=candidate_hash):
        return None, _INVALID_CREDENTIALS
    return user["id"], None


def _get_client_ip():
    return get_client_ip()


def _is_authenticated():
    """Valida una sesión activa (usuario y sesión persistente válida para el negocio actual)."""
    user_id = session.get("user_id")
    token = session.get("session_token")
    if not user_id or not token:
        return False

    user = get_user_by_id_scoped(user_id)
    if not user or not user["active"]:
        return False

    if not is_session_valid_scoped(user_id, _hash_session_token(token), _now_iso()):
        return False

    return True


def login_required(f):
    """Requiere una sesión activa (sin restringir el negocio objetivo)."""

    @wraps(f)
    def decorated(*args, **kwargs):
        if not _is_authenticated():
            _clear_business_session()
            return redirect(_login_url())
        return f(*args, **kwargs)

    return decorated


def login():
    if request.method == "POST":
        if not valid_csrf_token(request.form.get("csrf_token")):
            return render_template(
                _LOGIN_TEMPLATE,
                error=True,
                error_message="La sesión expiró. Intentá nuevamente.",
                public_frontend_config=_login_frontend_config(),
            ), 400
        user_id, error = _authenticate_login(
            g.current_business, request.form.get("email", ""), request.form.get("password", "")
        )
        if user_id is None:
            return render_template(
                _LOGIN_TEMPLATE,
                error=True,
                error_message=error,
                public_frontend_config=_login_frontend_config(),
            ), (429 if error == _TOO_MANY_LOGIN_ATTEMPTS else 200)
        return redirect(url_for("admin"))

    if session.get("user_id"):
        return redirect(url_for("admin"))
    return render_template(
        _LOGIN_TEMPLATE, error=False, public_frontend_config=_login_frontend_config()
    )


def login_slug(slug):
    business = g.current_business
    if business is None or business.get("slug") != slug:
        abort(404)

    if request.method == "POST":
        if not valid_csrf_token(request.form.get("csrf_token")):
            return render_template(
                _LOGIN_TEMPLATE,
                error=True,
                error_message="La sesión expiró. Intentá nuevamente.",
                public_frontend_config=_login_frontend_config(),
            ), 400
        user_id, error = _authenticate_login(
            business, request.form.get("email", ""), request.form.get("password", "")
        )
        if user_id is None:
            return render_template(
                _LOGIN_TEMPLATE,
                error=True,
                error_message=error,
                public_frontend_config=_login_frontend_config(),
            ), (429 if error == _TOO_MANY_LOGIN_ATTEMPTS else 200)
        return redirect(url_for("admin_slug", slug=business["slug"]))

    if session.get("user_id"):
        return redirect(url_for("admin_slug", slug=business["slug"]))
    return render_template(
        _LOGIN_TEMPLATE, error=False, public_frontend_config=_login_frontend_config()
    )


def logout():
    if not valid_csrf_token(request.form.get("csrf_token")):
        return "Solicitud no válida", 400
    user_id = session.get("user_id")
    if user_id:
        revoke_all_sessions_scoped(user_id)
    _clear_business_session()
    return redirect(url_for("login"))


def logout_slug(slug):
    business = g.current_business
    business_slug = business.get("slug") if business else None
    if business_slug != slug:
        abort(404)
    if not valid_csrf_token(request.form.get("csrf_token")):
        return "Solicitud no válida", 400
    user_id = session.get("user_id")
    if user_id:
        revoke_all_sessions_scoped(user_id)
    _clear_business_session()
    return redirect(url_for("login_slug", slug=business_slug))


MANUAL_CAPTURE_ENV_VAR = "TURNOBOT_MANUAL_CAPTURE_LOGIN"
MANUAL_CAPTURE_SLUG = "peluqueria-demo"
MANUAL_CAPTURE_EMAIL = "demo@turnobot.local"
_MANUAL_CAPTURE_DB_HOST = "127.0.0.1"
_MANUAL_CAPTURE_DB_PORT = 55432
_MANUAL_CAPTURE_DB_NAME = "turnobot_manual_test"


def _is_loopback_address(value):
    """Indica si ``value`` es una IP de loopback (IPv4 o IPv6)."""
    try:
        address = ipaddress.ip_address((value or "").strip())
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return address.is_loopback


def _is_loopback_hostname(value):
    """Acepta localhost o una IP de loopback como nombre de host."""
    if not value:
        return False
    hostname = value.strip().lower()
    if hostname.startswith("[") and hostname.endswith("]"):
        hostname = hostname[1:-1]
    if hostname == "localhost":
        return True
    return _is_loopback_address(hostname)


def _manual_capture_database_is_authorized():
    """Exige la base manual, su host/puerto y un origen público de loopback."""
    try:
        database_url = urlsplit(current_app.config.get("DATABASE_URL") or "")
        if (
            database_url.hostname != _MANUAL_CAPTURE_DB_HOST
            or database_url.port != _MANUAL_CAPTURE_DB_PORT
            or database_url.path.strip("/") != _MANUAL_CAPTURE_DB_NAME
        ):
            return False
        public_base_url = urlsplit(current_app.config.get("PUBLIC_BASE_URL") or "")
    except ValueError:
        return False
    return _is_loopback_hostname(public_base_url.hostname)


def _manual_capture_access_allowed():
    """Habilita el acceso solo en el entorno local autorizado del manual.

    Requiere activación explícita por entorno, modo desarrollo, PostgreSQL en
    la base ``turnobot_manual_test`` de ``127.0.0.1:55432``, un origen público
    de loopback y que la conexión entrante provenga de loopback. Cualquier
    condición faltante deniega el acceso. En producción ``FLASK_ENV`` es
    ``production`` y ``PUBLIC_BASE_URL`` no es loopback, por lo que la variable
    de entorno por sí sola no habilita el mecanismo.
    """
    if os.getenv(MANUAL_CAPTURE_ENV_VAR) != MANUAL_CAPTURE_SLUG:
        return False
    if os.getenv("FLASK_ENV") != "development":
        return False
    if current_app.config.get("DB_BACKEND") != "postgresql":
        return False
    if not _manual_capture_database_is_authorized():
        return False
    if not _is_loopback_address(request.remote_addr):
        return False
    try:
        request_hostname = urlsplit(request.host_url).hostname
    except ValueError:
        return False
    return _is_loopback_hostname(request_hostname)


def manual_capture_access(slug):
    """Acceso temporal sin contraseña para capturas del manual local.

    Solo funciona para el comercio y el owner exactos, y usa el mecanismo normal
    de sesión (``_establish_session``). La ruta responde 404 si el entorno no
    está autorizado, sin revelar si el comercio o el usuario existen.
    """
    if slug != MANUAL_CAPTURE_SLUG or not _manual_capture_access_allowed():
        abort(404)
    business = getattr(g, "current_business", None)
    if not business or business.get("slug") != MANUAL_CAPTURE_SLUG:
        abort(404)
    user = get_user_by_email_scoped(MANUAL_CAPTURE_EMAIL)
    if not user or not user["active"]:
        abort(404)
    membership = get_membership_scoped(user["id"], business["id"])
    if not membership or membership["role_name"] != "owner":
        abort(404)
    _establish_session(user["id"])
    return redirect(url_for("admin_slug", slug=business["slug"]))
