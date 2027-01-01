"""
Módulo de rutas de SUPERADMIN (plataforma).

Contiene las view functions para la administración de la plataforma:
- /superadmin/login           -> endpoint: superadmin_login
- /superadmin/logout          -> endpoint: superadmin_logout
- /superadmin                 -> endpoint: superadmin_panel
- /superadmin/auditoria       -> endpoint: superadmin_audit
- /superadmin/negocios/crear  -> endpoint: superadmin_negocios_crear
- /superadmin/negocios/<id>   -> endpoint: superadmin_negocios_detalle
- /superadmin/negocios/<id>/aprobar     -> endpoint: superadmin_negocios_aprobar
- /superadmin/negocios/<id>/desactivar  -> endpoint: superadmin_negocios_desactivar
- /superadmin/negocios/<id>/activar     -> endpoint: superadmin_negocios_activar
- /superadmin/negocios/<id>/reinviar    -> endpoint: superadmin_negocios_reinviar
- /superadmin/identidad                 -> endpoint: superadmin_visual_identity
- /superadmin/identidad/<id>            -> endpoint: superadmin_visual_identity_detail
- /superadmin/identidad/<id>/guardar    -> endpoint: superadmin_visual_identity_save
- /superadmin/identidad/<id>/bloqueos   -> endpoint: superadmin_visual_identity_locks
- /superadmin/identidad/<id>/preset     -> endpoint: superadmin_visual_identity_preset
- /superadmin/ia                        -> endpoint: superadmin_ia
- /superadmin/ia/guardar                -> endpoint: superadmin_ia_guardar
- /superadmin/ia/<id>/activar           -> endpoint: superadmin_ia_activar
- /superadmin/ia/<id>/desactivar        -> endpoint: superadmin_ia_desactivar
- /superadmin/ia/<id>/prioridad         -> endpoint: superadmin_ia_prioridad
- /superadmin/ia/<id>/eliminar          -> endpoint: superadmin_ia_eliminar
- /superadmin/ia/<id>/probar            -> endpoint: superadmin_ia_probar

Estas rutas operan a nivel de PLATAFORMA (superadmin), no son tenant-scoped.
"""


# ============================================================
# VISTA: Panel superadmin

import datetime as dt
import logging
import secrets
import uuid
from urllib.parse import quote

from flask import abort, jsonify, redirect, render_template, request, session

from application.platform import (
    _clear_platform_session,
    _is_platform_authenticated,
    _platform_current_user,
    _platform_session_expires_at,
)
from application.public_urls import public_url
from application.qr_code import generate_qr_code
from application.rate_limit import is_api_request_allowed, is_login_request_allowed
from application.requests import get_client_ip
from application.theme_colors import contrast_pairs, palette_summary
from application.themes import (
    ALLOWED_FONTS,
    COLOR_KEYS,
    CONFIG_KEYS,
    DEFAULT_PRESET,
    LOCKABLE_OPTIONS,
    MEDIA_KEYS,
    preset_catalog,
    preset_names,
)
from database.database import (
    get_all_services_scoped,
    get_all_weekly_schedules_scoped,
    get_business_settings_scoped,
    get_resources_scoped,
    list_members_scoped,
    revoke_all_platform_sessions,
)
from database.pg_pool import init_metrics_admin_pg_pool
from extensions import valid_csrf_token
from services import billing as billing_service
from services import commercial_plans as plans_service
from services import platform as platform_service
from services import platform_management
from services import subscriptions as subscriptions_service
from services import visual_identity as visual_identity_service
from services.ai_config import (
    AIConfigError,
    create_ai_provider,
    delete_ai_provider,
    get_ai_provider,
    get_decrypted_api_key,
    list_ai_providers,
    set_ai_provider_active,
    set_ai_provider_priority,
    update_ai_provider,
)
from services.ai_encryption import AIEncryptionError
from services.ai_encryption import is_configured as encryption_is_configured
from services.ai_providers.gemini import GeminiProvider
from services.ai_providers.groq import CerebrasProvider, GroqProvider, OpenRouterProvider
from services.notifications import send_apply_confirmation_email, send_apply_notice_to_superadmin

# Mensajes de error reutilizados por las vistas de IA del superadmin.
ERROR_RATE_LIMIT = "Demasiadas solicitudes. Esperá unos minutos."
ERROR_PROVIDER_NOT_FOUND = "Proveedor no encontrado."

_SUPERADMIN_LOGIN_PATH = "/superadmin/login"
_SUPERADMIN_LOGIN_TEMPLATE = "superadmin_login.html"
_SUPERADMIN_TEMPLATE = "superadmin.html"
_INVALID_REQUEST = "Solicitud no válida"

logger = logging.getLogger(__name__)


def _superadmin_gate():
    """Gate de autenticación SUPERADMIN: redirige a login si no hay sesión de plataforma."""
    if not _is_platform_authenticated():
        return redirect(_SUPERADMIN_LOGIN_PATH)
    return None


def _check_ia_rate_limit(client_ip: str, endpoint: str) -> bool:
    """Verifica el rate limiting para rutas administrativas de IA.

    Usa un límite separado del login para evitar acoplamiento innecesario.
    """
    return is_api_request_allowed(client_ip, endpoint=endpoint)


def superadmin_login():
    if request.method == "POST":
        if not valid_csrf_token(request.form.get("csrf_token")):
            return render_template(
                _SUPERADMIN_LOGIN_TEMPLATE, error=True, error_message=_INVALID_REQUEST
            ), 400
        if not is_login_request_allowed(get_client_ip()):
            return render_template(
                _SUPERADMIN_LOGIN_TEMPLATE,
                error=True,
                error_message="Demasiados intentos. Esperá unos minutos.",
            ), 429
        email = (request.form.get("email", "") or "").strip().lower()
        password = request.form.get("password", "") or ""
        platform_user, error = platform_service.authenticate_superadmin(email, password)
        if platform_user is None:
            return render_template(
                _SUPERADMIN_LOGIN_TEMPLATE,
                error=True,
                error_message=error or "Credenciales inválidas.",
            ), 200
        token = secrets.token_urlsafe(48)
        expires_at = _platform_session_expires_at()
        platform_service.establish_platform_session(platform_user["id"], token, expires_at)
        session["platform_user_id"] = platform_user["id"]
        session["platform_session_token"] = token
        platform_service.log_platform_action(
            platform_user["id"],
            platform_user["email"],
            None,
            "superadmin_login",
            "",
            get_client_ip(),
        )
        return redirect("/superadmin")

    user, _ = _platform_current_user()
    if user:
        return redirect("/superadmin")
    return render_template(_SUPERADMIN_LOGIN_TEMPLATE, error=False)


def superadmin_logout():
    user, platform_token = _platform_current_user()
    if user is None:
        return redirect(_SUPERADMIN_LOGIN_PATH)
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    if session.get("delegated_token"):
        from services import platform_delegation

        delegated = platform_delegation.current(
            user, platform_token, session.get("delegated_token")
        )
        if delegated is not None:
            platform_delegation.end(user, delegated)
        session.pop("delegated_token", None)
    revoke_all_platform_sessions(user["id"])
    _clear_platform_session()
    platform_service.log_platform_action(
        user["id"], user["email"], None, "superadmin_logout", "", get_client_ip()
    )
    return redirect(_SUPERADMIN_LOGIN_PATH)


def superadmin_panel():
    denied = _superadmin_gate()
    if denied:
        return denied
    user, _ = _platform_current_user()
    message = request.args.get("message", "")
    error = request.args.get("error", "")
    directory = platform_management.directory(
        request.args.get("q", ""),
        request.args.get("status", ""),
        request.args.get("sort", "name"),
        request.args.get("page", 1, type=int),
    )
    return render_template(
        _SUPERADMIN_TEMPLATE,
        superadmin=user,
        **directory,
        section="businesses",
        message=message,
        error=error,
        platform_lifetime=platform_service.invitation_lifetime_hours(),
    )


def superadmin_audit():
    denied = _superadmin_gate()
    if denied:
        return denied
    user, _ = _platform_current_user()
    audit_rows = platform_service.list_audit_log()
    return render_template(
        _SUPERADMIN_TEMPLATE, superadmin=user, section="audit", audit_rows=audit_rows
    )


def superadmin_metrics():
    """Métricas globales agregadas, solo superadmin autenticado."""
    denied = _superadmin_gate()
    if denied:
        return denied
    user, _ = _platform_current_user()
    if user is None:
        return redirect(_SUPERADMIN_LOGIN_PATH)

    try:
        from database.metrics_admin import run_admin_metrics
        from database.pg_pool import MetricsAdminPoolConfigError

        pool = init_metrics_admin_pg_pool()
    except MetricsAdminPoolConfigError:
        response = jsonify({"status": "unavailable", "error": "Métricas globales no disponibles."})
        response.status_code = 503
        response.headers["Cache-Control"] = "no-store"
        return response
    except Exception:
        logger.exception("Error inicializando pool administrativo de métricas")
        response = jsonify(
            {"status": "error", "error": "No se pudo inicializar métricas administrativas."}
        )
        response.status_code = 503
        response.headers["Cache-Control"] = "no-store"
        return response

    try:
        with pool.connection() as connection:
            payload = run_admin_metrics(connection)
    except Exception:
        logger.exception("Error ejecutando métricas administrativas")
        response = jsonify(
            {"status": "error", "error": "No se pudieron obtener métricas administrativas."}
        )
        response.status_code = 500
        response.headers["Cache-Control"] = "no-store"
        return response

    response = jsonify(payload)
    response.status_code = 200 if payload.get("status") == "ok" else 207
    response.headers["Cache-Control"] = "no-store"
    return response


def superadmin_negocios_crear():
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    name = (request.form.get("nombre", "") or "").strip()
    slug = (request.form.get("slug", "") or "").strip().lower()
    owner_email = (request.form.get("owner_email", "") or "").strip().lower()
    user, _ = _platform_current_user()
    result = platform_service.provision_business(name, slug, owner_email)
    if not result["success"]:
        return redirect(f"/superadmin?error={result['reason']}")
    platform_service.log_platform_action(
        user["id"],
        user["email"],
        result["business_id"],
        "business_created",
        f"Negocio creado: {name} (slug: {result['slug']})",
        get_client_ip(),
    )
    # EMAIL 1: confirmación al solicitante + aviso al superadmin
    send_apply_confirmation_email(owner_email, name)
    send_apply_notice_to_superadmin(name, result["business_id"])
    return redirect("/superadmin?message=Solicitud de alta registrada correctamente.")


def superadmin_negocios_detalle(business_id):
    denied = _superadmin_gate()
    if denied:
        return denied
    user, _ = _platform_current_user()
    business = platform_service.get_business_by_id_platform(business_id)
    if business is None:
        abort(404)
    business_settings = get_business_settings_scoped(business_id)
    if business_settings:
        business_settings = dict(business_settings)
    members = [dict(m) for m in list_members_scoped(business_id)]
    details = platform_management.detail(business_id)
    visual, locked = visual_identity_service.load_identity(business_id)
    message = request.args.get("message", "")
    error = request.args.get("error", "")
    public_business_url = public_url(f"/b/{business['slug']}")
    billing_ctx = _business_billing_context(business_id)
    return render_template(
        _SUPERADMIN_TEMPLATE,
        superadmin=user,
        section="business_detail",
        business=business,
        business_settings=business_settings,
        members=members,
        **details,
        services=get_all_services_scoped(business_id),
        schedules=get_all_weekly_schedules_scoped(business_id),
        resources=get_resources_scoped(business_id),
        visual_preset=visual.get("theme_preset"),
        lock_count=len(locked),
        qr_code=generate_qr_code(public_business_url) if public_business_url else None,
        message=message,
        error=error,
        public_business_url=public_business_url,
        **billing_ctx,
    )


def _format_summary_amounts(summary):
    keys = (
        "total_charged_cents",
        "money_received_cents",
        "applied_to_charges_cents",
        "written_off_cents",
        "outstanding_cents",
        "overdue_cents",
        "not_due_cents",
        "credit_cents",
        "voided_charges_cents",
        "voided_payments_cents",
    )
    enriched = dict(summary)
    for key in keys:
        enriched[f"{key.replace('_cents', '')}_formatted"] = plans_service.format_cents_ars(
            int(summary.get(key) or 0)
        )
    return enriched


def _business_billing_context(business_id):
    summary = _format_summary_amounts(billing_service.get_business_billing_summary(business_id))
    active_subscription = subscriptions_service.get_active_subscription(business_id)
    eligibility = (
        billing_service.get_charge_eligibility(active_subscription["id"])
        if active_subscription
        else None
    )
    charges = billing_service.list_charges({"business_id": business_id})
    open_charges = [
        charge
        for charge in charges
        if charge["outstanding_cents"] > 0 and charge["status"] != "void"
    ]
    payments = billing_service.list_payments({"business_id": business_id, "limit": 1})
    default_due_at = (dt.datetime.now(dt.UTC) + dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M")
    return {
        "billing_summary": summary,
        "billing_subscription": active_subscription,
        "billing_eligibility": eligibility,
        "billing_charges": charges,
        "billing_open_charges": open_charges,
        "billing_last_payment": payments[0] if payments else None,
        "billing_payment_methods": billing_service.PAYMENT_METHOD_LABELS,
        "waived_reason_labels": billing_service.WAIVED_REASON_LABELS,
        "billing_form_idempotency_key": uuid.uuid4().hex,
        "billing_default_due_at": default_due_at,
        "format_cents": plans_service.format_cents_ars,
    }


def superadmin_negocios_aprobar(business_id):
    from app import send_approved_invitation_email

    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    if platform_service.get_business_by_id_platform(business_id) is None:
        abort(404)
    user, _ = _platform_current_user()
    result = platform_service.approve_business(business_id)
    if not result["success"]:
        return redirect(f"/superadmin/negocios/{business_id}?error={result['reason']}")
    platform_service.log_platform_action(
        user["id"],
        user["email"],
        business_id,
        "business_approved",
        f"Negocio aprobado: {result['slug']} (slug: {result['slug']})",
        get_client_ip(),
    )
    # EMAIL 2: invitación al owner para definir contraseña
    send_approved_invitation_email(
        result["owner_email"],
        result["slug"],
        public_url(result["invitation_url"]),
        result.get("expires_at", ""),
        platform_service.invitation_lifetime_hours(),
    )
    return redirect(
        f"/superadmin/negocios/{business_id}?message=Negocio aprobado e invitación generada."
    )


def superadmin_negocios_desactivar(business_id):
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    if platform_service.get_business_by_id_platform(business_id) is None:
        abort(404)
    user, _ = _platform_current_user()
    ok = platform_service.set_business_active(business_id, False)
    if not ok:
        return redirect(
            f"/superadmin/negocios/{business_id}?error=No se pudo suspender el negocio."
        )
    platform_service.log_platform_action(
        user["id"],
        user["email"],
        business_id,
        "business_disabled",
        "Negocio suspendido",
        get_client_ip(),
    )
    return redirect(f"/superadmin/negocios/{business_id}?message=Negocio suspendido correctamente.")


def superadmin_negocios_activar(business_id):
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    business = platform_service.get_business_by_id_platform(business_id)
    if business is None:
        abort(404)
    if business["pending"]:
        return redirect(
            f"/superadmin/negocios/{business_id}?error=La solicitud requiere aprobación."
        )
    user, _ = _platform_current_user()
    ok = platform_service.set_business_active(business_id, True)
    if not ok:
        return redirect(f"/superadmin/negocios/{business_id}?error=No se pudo activar el negocio.")
    platform_service.log_platform_action(
        user["id"],
        user["email"],
        business_id,
        "business_enabled",
        "Negocio reactivado",
        get_client_ip(),
    )
    return redirect(f"/superadmin/negocios/{business_id}?message=Negocio activado correctamente.")


def superadmin_negocios_reinviar(business_id):
    from app import send_approved_invitation_email

    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    business = platform_service.get_business_by_id_platform(business_id)
    if business is None:
        abort(404)
    if business["pending"]:
        return redirect(
            f"/superadmin/negocios/{business_id}?error=La solicitud requiere aprobación."
        )
    user, _ = _platform_current_user()
    # buscar owner del negocio
    owner = None
    for m in [dict(m) for m in list_members_scoped(business_id)]:
        if m.get("role_name") == "owner":
            owner = m
            break
    if owner is None:
        return redirect(
            f"/superadmin/negocios/{business_id}?error=No se encontró el owner del negocio."
        )
    token, expires_at = platform_service.resend_invitation(
        business_id, owner["user_id"], owner["email"]
    )
    platform_service.log_platform_action(
        user["id"],
        user["email"],
        business_id,
        "invitation_resent",
        "Nueva invitación generada para el responsable",
        get_client_ip(),
    )
    send_approved_invitation_email(
        owner["email"],
        business["name"],
        public_url(f"/b/{business['slug']}/invitacion/{token}"),
        expires_at,
        platform_service.invitation_lifetime_hours(),
    )
    return redirect(f"/superadmin/negocios/{business_id}?message=Nueva invitación generada.")


def _visual_identity_form_context(business_id, *, message="", error=""):
    """Contexto común de la vista de identidad visual de un negocio."""
    business = platform_service.get_business_by_id_platform(business_id)
    if business is None:
        abort(404)
    config, locked = visual_identity_service.load_identity(business_id)
    return {
        "business": business,
        "config": config,
        "locked_options": locked,
        "presets": preset_names(),
        "presets_catalog": preset_catalog(),
        "palette": palette_summary(config),
        "contrast_pairs": contrast_pairs(config),
        "fonts": list(ALLOWED_FONTS),
        "color_keys": list(COLOR_KEYS),
        "media_keys": list(MEDIA_KEYS),
        "lockable_options": list(LOCKABLE_OPTIONS),
        "default_preset": DEFAULT_PRESET,
        "preview_url": f"/b/{business['slug']}",
        "message": message,
        "error": error,
    }


def superadmin_visual_identity():
    """Lista los negocios con su preset y color primario vigente."""
    denied = _superadmin_gate()
    if denied:
        return denied
    user, _ = _platform_current_user()
    rows = []
    for business in platform_service.list_businesses_for_platform():
        config, locked = visual_identity_service.load_identity(business["id"])
        rows.append(
            {
                "id": business["id"],
                "name": business["name"],
                "slug": business["slug"],
                "preset": config.get("theme_preset", DEFAULT_PRESET),
                "primary_color": config.get("primary_color", ""),
                "locked_count": len(locked),
            }
        )
    return render_template(
        _SUPERADMIN_TEMPLATE,
        superadmin=user,
        section="visual_identity",
        identity_rows=rows,
        message=request.args.get("message", ""),
        error=request.args.get("error", ""),
    )


def superadmin_visual_identity_detail(business_id):
    """Formulario de edición de identidad visual de un negocio."""
    denied = _superadmin_gate()
    if denied:
        return denied
    user, _ = _platform_current_user()
    context = _visual_identity_form_context(
        business_id, message=request.args.get("message", ""), error=request.args.get("error", "")
    )
    return render_template(
        _SUPERADMIN_TEMPLATE, superadmin=user, section="visual_identity_detail", **context
    )


def _visual_audit_detail(detail, result):
    overridden = result.get("overridden_locks", ())
    if overridden:
        return detail + ". Opciones bloqueadas modificadas: " + ", ".join(overridden)
    return detail


def superadmin_visual_identity_save(business_id):
    """Guarda la config visual completa (el Super Admin no está limitado por locks)."""
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    if platform_service.get_business_by_id_platform(business_id) is None:
        abort(404)
    user, _ = _platform_current_user()
    config = {key: request.form.get(key, "") for key in CONFIG_KEYS}
    result = visual_identity_service.save_identity(
        business_id, config, actor=user["email"], enforce_locks=False
    )
    if not result["success"]:
        detail = result.get("violations") or result.get("errors") or []
        reason = result["reason"]
        if detail:
            reason = f"{reason}: " + "; ".join(detail)
        return redirect(f"/superadmin/identidad/{business_id}?error={reason}")
    platform_service.log_platform_action(
        user["id"],
        user["email"],
        business_id,
        "visual_identity_updated",
        _visual_audit_detail(
            f"Identidad visual guardada (preset: {result['config'].get('theme_preset')})", result
        ),
        get_client_ip(),
    )
    return redirect(f"/superadmin/identidad/{business_id}?message=Identidad visual guardada.")


def superadmin_visual_identity_preset(business_id):
    """Aplica un preset completo conservando la media cargada."""
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    if platform_service.get_business_by_id_platform(business_id) is None:
        abort(404)
    user, _ = _platform_current_user()
    preset = (request.form.get("theme_preset", "") or "").strip().lower()
    result = visual_identity_service.apply_preset(
        business_id, preset, actor=user["email"], enforce_locks=False
    )
    if not result["success"]:
        return redirect(
            f"/superadmin/identidad/{business_id}?error=No se pudo aplicar el preset ({preset})."
        )
    platform_service.log_platform_action(
        user["id"],
        user["email"],
        business_id,
        "visual_identity_preset",
        _visual_audit_detail(f"Preset visual aplicado: {preset}", result),
        get_client_ip(),
    )
    return redirect(f"/superadmin/identidad/{business_id}?message=Preset aplicado correctamente.")


def superadmin_visual_identity_locks(business_id):
    """Define las opciones que el tenant no podrá editar (locked_options)."""
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    if platform_service.get_business_by_id_platform(business_id) is None:
        abort(404)
    user, _ = _platform_current_user()
    locked = request.form.getlist("locked_options")
    result = visual_identity_service.save_locked_options(business_id, locked)
    if not result["success"]:
        return redirect(
            f"/superadmin/identidad/{business_id}?error=No se pudieron guardar los bloqueos."
        )
    platform_service.log_platform_action(
        user["id"],
        user["email"],
        business_id,
        "visual_identity_locks_updated",
        f"Bloqueos actualizados ({len(result['locked_options'])} opciones)",
        get_client_ip(),
    )
    return redirect(f"/superadmin/identidad/{business_id}?message=Bloqueos actualizados.")


# ============================================================
# SECCIÓN: INTELIGENCIA ARTIFICIAL (configuración global de proveedores)
# ============================================================

_PROVIDER_LABELS = {
    "gemini": "Google Gemini",
    "groq": "Groq",
    "openrouter": "OpenRouter",
    "cerebras": "Cerebras",
}

_TEST_PROVIDER_CLASSES = {
    "gemini": GeminiProvider,
    "groq": GroqProvider,
    "openrouter": OpenRouterProvider,
    "cerebras": CerebrasProvider,
}


def _ia_redirect(*, message: str | None = None, error: str | None = None):
    """Construye un redirect IA codificando de forma segura mensajes y errores."""
    params = []
    if message:
        params.append(f"message={quote(message, safe='')}")
    if error:
        params.append(f"error={quote(error, safe='')}")
    query = f"?{'&'.join(params)}" if params else ""
    return redirect(f"/superadmin/ia{query}")


def _ia_context(*, message="", error=""):
    """Contexto común de la vista de proveedores de IA."""
    user, _ = _platform_current_user()
    providers = list_ai_providers()
    encryption_ready = encryption_is_configured()
    editing_provider = None
    edit_raw = (request.args.get("edit", "") or "").strip()
    if edit_raw.isdigit():
        editing_provider = get_ai_provider(int(edit_raw))
    return {
        "superadmin": user,
        "section": "ia",
        "providers": providers,
        "provider_labels": _PROVIDER_LABELS,
        "encryption_ready": encryption_ready,
        "editing_provider": editing_provider,
        "message": message,
        "error": error,
    }


def superadmin_ia():
    """Lista los proveedores de IA configurados (sección INTELIGENCIA ARTIFICIAL)."""
    denied = _superadmin_gate()
    if denied:
        return denied
    return render_template(
        _SUPERADMIN_TEMPLATE,
        **_ia_context(message=request.args.get("message", ""), error=request.args.get("error", "")),
    )


def _validate_superadmin_ia_save_form(
    provider: str,
    model: str,
    priority_raw: str,
    active_raw: str | None,
    provider_id_raw: str,
    active_present: bool,
) -> tuple[bool, str | None, int | None, int | None, bool | None]:
    """Valida el formulario de superadmin_ia_guardar y devuelve los par?metros procesados.



    Returns:

        Tuple de (exito, mensaje_error, provider_id, priority, active).

        Si exito es False, mensaje_error contiene la raz?n y los dem?s son None.

    """

    if provider not in _PROVIDER_LABELS:
        return False, "Proveedor no válido.", None, None, None
    if not model:
        return False, "El modelo es obligatorio.", None, None, None

    # Resolver prioridad
    try:
        priority = int(priority_raw) if priority_raw else None
    except (TypeError, ValueError):
        return False, "La prioridad debe ser un número entero.", None, None, None

    # Resolver provider_id y active
    provider_id = None
    if provider_id_raw:
        try:
            provider_id = int(provider_id_raw)
        except (TypeError, ValueError):
            provider_id = None

    if not active_present:
        active: bool | None = None

    elif active_raw in {"0", "1"}:
        active = active_raw == "1"

    else:
        return False, "El valor de activo no es v?lido.", None, None, None

    return True, None, provider_id, priority, active


def _parse_ia_save_form() -> tuple:
    """Extrae y normaliza los campos del formulario de guardado de IA."""
    active_present = "active" in request.form
    active_raw = request.form.get("active")
    return (
        (request.form.get("provider", "") or "").strip().lower(),
        (request.form.get("model", "") or "").strip(),
        (request.form.get("priority", "") or "").strip(),
        active_raw.strip() if isinstance(active_raw, str) else None,
        request.form.get("api_key", "") or "",
        (request.form.get("provider_id", "") or "").strip(),
        active_present,
    )


def _save_ia_provider(
    provider: str,
    model: str,
    priority: int | None,
    active: bool | None,
    api_key: str,
    provider_id: int | None,
    user: dict,
    ip: str,
) -> str | None:
    """Crea o actualiza el proveedor de IA.

    Returns:
        Mensaje de error o None si la operación fue exitosa.
    """
    try:
        if provider_id is not None:
            ok = update_ai_provider(
                provider_id,
                model=model or None,
                priority=priority or None,
                active=active,
                api_key=api_key.strip() or None,
                platform_user_id=user["id"],
                actor_email=user["email"],
                ip_address=ip,
            )
            if not ok:
                return ERROR_PROVIDER_NOT_FOUND
        else:
            create_ai_provider(
                provider=provider,
                api_key=api_key.strip(),
                model=model,
                priority=priority if priority is not None else 0,
                active=True if active is None else active,
                platform_user_id=user["id"],
                actor_email=user["email"],
                ip_address=ip,
            )
        return None
    except AIConfigError as exc:
        return str(exc)


def superadmin_ia_guardar():
    """Crea o actualiza un proveedor de IA (credencial cifrada)."""
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    user, _ = _platform_current_user()
    ip = get_client_ip()
    if not _check_ia_rate_limit(ip, "ia_save"):
        return _ia_redirect(error=ERROR_RATE_LIMIT)

    # 1. Validación de parámetros
    provider, model, priority_raw, active_raw, api_key, provider_id_raw, active_present = (
        _parse_ia_save_form()
    )

    success, error_msg, provider_id, priority, active = _validate_superadmin_ia_save_form(
        provider, model, priority_raw, active_raw, provider_id_raw, active_present
    )
    if not success:
        return _ia_redirect(error=error_msg)

    # 2. Validación de prioridad y lista existente
    existing = list_ai_providers()
    is_update = provider_id is not None
    if priority is None and not is_update:
        priority = max((p.get("priority", 0) for p in existing), default=0) + 1

    # 3. Resolución de creación o actualización
    save_error = _save_ia_provider(
        provider, model, priority, active, api_key, provider_id, user, ip
    )
    if save_error is not None:
        return _ia_redirect(error=save_error)
    return _ia_redirect(message="Proveedor guardado correctamente.")


def superadmin_ia_activar_desactivar(provider_id, active):
    """Activa o desactiva un proveedor de IA."""
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    user, _ = _platform_current_user()
    ip = get_client_ip()
    if not _check_ia_rate_limit(ip, "ia_toggle"):
        return _ia_redirect(error=ERROR_RATE_LIMIT)

    ok = set_ai_provider_active(
        provider_id, active, platform_user_id=user["id"], actor_email=user["email"], ip_address=ip
    )
    if not ok:
        return _ia_redirect(error=ERROR_PROVIDER_NOT_FOUND)
    estado = "activado" if active else "desactivado"
    return _ia_redirect(message=f"Proveedor {estado} correctamente.")


def superadmin_ia_prioridad(provider_id):
    """Cambia la prioridad de un proveedor de IA."""
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    user, _ = _platform_current_user()
    ip = get_client_ip()
    if not _check_ia_rate_limit(ip, "ia_priority"):
        return _ia_redirect(error=ERROR_RATE_LIMIT)

    priority_raw = (request.form.get("priority", "") or "").strip()
    try:
        priority = int(priority_raw)
    except (TypeError, ValueError):
        return _ia_redirect(error="La prioridad debe ser un número entero.")

    try:
        ok = set_ai_provider_priority(
            provider_id,
            priority,
            platform_user_id=user["id"],
            actor_email=user["email"],
            ip_address=ip,
        )
    except AIConfigError as exc:
        return _ia_redirect(error=str(exc))
    if not ok:
        return _ia_redirect(error=ERROR_PROVIDER_NOT_FOUND)
    return _ia_redirect(message="Prioridad actualizada correctamente.")


def superadmin_ia_eliminar(provider_id):
    """Elimina un proveedor de IA."""
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    user, _ = _platform_current_user()
    ip = get_client_ip()
    if not _check_ia_rate_limit(ip, "ia_delete"):
        return _ia_redirect(error=ERROR_RATE_LIMIT)

    ok = delete_ai_provider(
        provider_id, platform_user_id=user["id"], actor_email=user["email"], ip_address=ip
    )
    if not ok:
        return _ia_redirect(error=ERROR_PROVIDER_NOT_FOUND)
    return _ia_redirect(message="Proveedor eliminado correctamente.")


def superadmin_ia_probar(provider_id):
    """Prueba la conexión con un proveedor de IA (sin ejecutar herramientas de reserva)."""
    denied = _superadmin_gate()
    if denied:
        return denied
    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400
    user, _ = _platform_current_user()
    ip = get_client_ip()
    if not _check_ia_rate_limit(ip, "ia_test"):
        return _ia_redirect(error=ERROR_RATE_LIMIT)

    provider = get_ai_provider(provider_id)
    if provider is None:
        return _ia_redirect(error=ERROR_PROVIDER_NOT_FOUND)

    provider_name = provider["provider"]
    label = _PROVIDER_LABELS.get(provider_name, provider_name)
    provider_cls = _TEST_PROVIDER_CLASSES.get(provider_name)
    if provider_cls is None:
        return _ia_redirect(error=f"Proveedor no soportado: {label}.")

    if not provider["has_credentials"]:
        return _ia_redirect(error="El proveedor no tiene credenciales configuradas.")

    try:
        api_key = get_decrypted_api_key(provider_id)
        if not api_key:
            return _ia_redirect(error="No se pudo descifrar la credencial del proveedor.")

        instance = provider_cls()
        from services.ai_data_boundary import SAFE_PROVIDER_PROBE, is_safe_provider_request

        contents = [{"role": "user", "parts": [{"text": SAFE_PROVIDER_PROBE}]}]
        if not is_safe_provider_request(contents, None):
            return _ia_redirect(error="La solicitud de prueba no cumple la política de datos.")
        response, _attempt, error_info = instance.generate(
            contents, None, api_key=api_key, model=provider.get("model") or None, timeout_s=10.0
        )
        if response is None:
            category, error_type = error_info or ("unknown", "UnknownError")
            return _ia_redirect(error=f"{label} no respondió: {category} ({error_type})")

        platform_service.log_platform_action(
            user["id"],
            user["email"],
            None,
            "ai_provider_test",
            f"provider={provider_name}, resultado=exitoso",
            ip,
        )
        return _ia_redirect(message=f"Prueba de conexión exitosa: {label} respondió correctamente.")
    except AIEncryptionError:
        return _ia_redirect(
            error="No se pudo descifrar la credencial (AI_ENCRYPTION_KEY ausente o inválida)."
        )
    except Exception:  # pragma: no cover - errores de red/proveedor externo
        logging.getLogger("turnobot.superadmin.ia").exception(
            "Prueba de conexión falló para %s", provider_name
        )
        return _ia_redirect(error="Prueba de conexión falló. Revisá los registros del servidor.")
