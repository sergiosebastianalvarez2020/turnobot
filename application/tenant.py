"""Contexto tenant y de negocio (Bloque 5B, Paso 5).

resolve_business, get_current_business_id, load_current_business y los
context processors de negocio extraídos de app.py, manteniendo lógica idéntica.

Sin dependencia top-level de la fachada `app.py` (Bloque 7A): create_app() puede
importarse y ejecutarse standalone. Para preservar la compatibilidad histórica,
_load_seam() resuelve los símbolos que la fachada `app` re-exporta y que los
tests parchean (app.resolve_business, app.get_business_settings_scoped); si la
fachada no está importada (uso standalone), cae a las implementaciones locales.
"""

import sys
import uuid
from time import monotonic
from urllib.parse import urlsplit

from flask import abort, current_app, g, request, session

from application.logging_config import logger
from database.business_domains import resolve_business_domain
from database.database import (  # noqa: F401 (seam standalone: consumidos vía globals() en _load_seam)
    get_active_services_scoped,
    get_business_settings,
    get_business_settings_scoped,
    get_connection,
)
from database.pg_pool import PgConnectionProxy, get_pg_pool


def _load_seam(name):
    """Resuelve un símbolo del seam de compatibilidad con la fachada `app`.

    Devuelve el atributo de la fachada si el módulo `app` ya está importado
    (preservando monkeypatches históricos sobre `app.<name>`, incluido el
    fallback defensivo de sys.modules para el import circular durante la carga
    de app.py). Si no lo está, devuelve la implementación local del módulo.

    No importa `app`: en un proceso standalone, `app` nunca está en
    sys.modules y el acceso no provoca su carga.
    """
    facade = sys.modules.get("app")
    if facade is None:
        return globals()[name]
    return getattr(facade, name)


def resolve_business(slug=None):
    """Resuelve un negocio existente sin aceptar un identificador del cliente."""
    connection = get_connection()
    try:
        if slug is None:
            row = connection.execute(
                "SELECT id, name, slug FROM businesses WHERE id = 1 AND active"
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT id, name, slug FROM businesses WHERE slug = ? AND active", (slug,)
            ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def get_current_business_id():
    """Devuelve el negocio asociado al request actual, si existe."""
    business = getattr(g, "current_business", None)
    return business["id"] if business else None


def get_active_services():
    """
    Obtiene los servicios activos del negocio actual.
    Si business_id no está disponible, retorna vacío (fallback seguro).
    """
    business_id = get_current_business_id()
    if not business_id:
        return {}

    try:
        rows = get_active_services_scoped(business_id)
        if not rows:
            return {}

        services = {}
        for row in rows:
            services[row["name"]] = {"price": row["price"], "duration": row["duration"]}
        return services
    except Exception:
        logger.exception("Error obteniendo servicios activos")
        return {}


def _init_request_context():
    request_id = request.headers.get("X-Request-ID", "").strip()
    if request_id:
        request_id = request_id[:64]
    else:
        request_id = uuid.uuid4().hex
    g.request_id = request_id
    g.endpoint = request.endpoint or "-"
    g.method = request.method
    g.path = request.path
    g.start_time = monotonic()


def _business_id_from(business):
    if isinstance(business, dict):
        return business.get("id")
    if business:
        return business["id"]
    return None


def _load_slug_business(slug):
    g.current_business = _load_seam("resolve_business")(slug)
    if (
        g.current_business is None
        and request.path.startswith(f"/b/{slug}/admin")
        and session.get("delegated_token")
    ):
        from application.platform import _platform_current_user
        from services.platform_delegation import current

        user, platform_token = _platform_current_user()
        delegation = current(user, platform_token, session.get("delegated_token"))
        if delegation is None:
            session.pop("delegated_token", None)
        if delegation is not None and delegation["slug"] == slug:
            g.current_business = {
                "id": delegation["business_id"],
                "name": delegation["name"],
                "slug": delegation["slug"],
            }
    if g.current_business is None:
        if hasattr(g, "current_business"):
            delattr(g, "current_business")
        g.business_id = None
        abort(404)
        return
    g.business_id = _business_id_from(g.current_business)


def _platform_hosts():
    hosts = {"localhost", "127.0.0.1"}
    public_base_url = current_app.config.get("PUBLIC_BASE_URL", "http://localhost")
    try:
        public_hostname = urlsplit(public_base_url).hostname
    except ValueError:
        public_hostname = None
    if public_hostname:
        hosts.add(public_hostname.lower())
    return hosts


def _load_platform_business():
    g.current_business = _load_seam("resolve_business")()
    g.business_id = _business_id_from(g.current_business)


def _load_custom_domain_business(hostname):
    pool = get_pg_pool(None)
    if pool is not None:
        conn_proxy = PgConnectionProxy(pool.getconn(), pool)
        try:
            domain_business = resolve_business_domain(hostname, connection=conn_proxy)
        finally:
            conn_proxy.close()
    else:
        connection = get_connection()
        try:
            domain_business = resolve_business_domain(hostname, connection=connection)
        finally:
            connection.close()
    if not domain_business:
        return False
    g.current_business = domain_business
    g.business_id = domain_business["id"]
    g.custom_domain_resolved = True
    return True


def load_current_business():
    """Carga el contexto request-scoped en función del slug de la URL o del fallback por defecto."""
    view_args = request.view_args or {}
    slug = view_args.get("slug")

    _init_request_context()

    if request.path.startswith("/b/"):
        if slug is None:
            g.current_business = None
            g.business_id = None
            return abort(404)
        _load_slug_business(slug)
        return None

    # Rutas públicas de autenticación y rutas de plataforma no tienen tenant
    # asociado. No deben depender del Host presentado por el cliente.
    endpoint = request.endpoint or ""
    if endpoint in {"forgot_password", "reset_password", "registro"} or endpoint.startswith(
        "superadmin_"
    ):
        g.current_business = None
        g.business_id = None
        return None

    # Primero verificamos si es un host de plataforma para evitar consultas
    # innecesarias a la base de datos y errores cuando el servicio de base de
    # datos no está disponible.
    hostname = request.host.split(":")[0]

    # Hosts de plataforma: localhost, 127.0.0.1 y el dominio canónico de la
    # plataforma (extraído de PUBLIC_BASE_URL). Cualquier otro host sobre HTTPS
    # sin dominio custom verificado devuelve 404.
    if hostname.lower() in _platform_hosts():
        _load_platform_business()
        return None

    # Dominios personalizados: resolver por Host header solo sobre HTTPS.
    # Sobre HTTP nunca se resuelve un dominio custom (previene accesos inseguros).
    if request.scheme == "https" and _load_custom_domain_business(hostname):
        return None

    # Host desconocido sin dominio custom verificado: 404.
    abort(404)


def _settings_value(settings, key, default=""):
    """Acceso seguro a una clave de settings (dict o sqlite3.Row).

    sqlite3.Row no soporta .get(); usa [] con try/except KeyError.
    """
    if not settings:
        return default
    try:
        return settings[key] or default
    except (KeyError, IndexError, TypeError):
        return default


def inject_admin_prefix():
    business = getattr(g, "current_business", None)
    if (
        business is not None
        and business.get("slug")
        and (business.get("id") != 1 or getattr(g, "delegated_management", None) is not None)
    ):
        admin_prefix = f"/b/{business['slug']}"
    else:
        admin_prefix = ""
    return {"admin_prefix": admin_prefix}


def _first_business_id():
    """Id del primer negocio de la base, o None si todavía no hay ninguno.

    Usa el mismo criterio de selección que el fallback de
    ``get_business_settings()`` ("primer business de la tabla") para no cambiar
    qué configuración se resuelve cuando existe al menos un negocio.
    """
    connection = get_connection()
    try:
        row = connection.execute("SELECT id FROM businesses LIMIT 1").fetchone()
        return row[0] if row else None
    finally:
        connection.close()


def inject_business_settings():
    business_id = get_current_business_id()
    if business_id is None:
        # Sin tenant en contexto se resuelve el "primer business de la base".
        # Este context processor corre en cada render (incluido /login y las
        # páginas de error), así que una base todavía sin negocios no puede
        # abortar el render: se resuelve None y la plantilla usa sus defaults.
        # Antes se delegaba el fallback a get_business_settings(), que en una
        # base vacía levanta ValueError y convertía /login en un 500.
        business_id = _first_business_id()
    settings = (
        _load_seam("get_business_settings_scoped")(business_id) if business_id is not None else None
    )
    from application.media import rewrite_external_logo_url

    raw_logo = _settings_value(settings, "logo_url", "")
    return {
        "business_settings": settings,
        "business_name": _settings_value(settings, "business_name", "Mi negocio"),
        "business_type": _settings_value(settings, "business_type", "Negocio"),
        "business_initials": _settings_value(settings, "business_initials", ""),
        "business_description": _settings_value(settings, "business_description", ""),
        "timezone": _settings_value(settings, "timezone", "UTC"),
        "logo_url": raw_logo,
        # Variante apta para CSP: URLs externas heredadas pasan por el proxy.
        "logo_url_display": rewrite_external_logo_url(raw_logo) or "",
        "primary_color": _settings_value(settings, "primary_color", ""),
        "secondary_color": _settings_value(settings, "secondary_color", ""),
    }
