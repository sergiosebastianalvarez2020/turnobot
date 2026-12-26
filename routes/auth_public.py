"""
Módulo de rutas públicas de autenticación: forgot, reset, registro.

Contiene las view functions para:
- /forgot          -> endpoint: forgot_password
- /reset/<token>   -> endpoint: reset_password
- /registro        -> endpoint: registro

Estas rutas son públicas (no requieren autenticación ni tenant context).
"""

from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Lock

from flask import current_app, g, redirect, render_template, request, url_for

from application.public_urls import public_url
from application.rate_limit import FORGOT_REQUEST_LIMIT, REGISTRO_REQUEST_LIMIT
from application.requests import _rate_limit_key, get_client_ip
from database.database import get_business_settings, get_business_settings_scoped
from email_validation import is_valid_email
from extensions import _is_request_allowed, valid_csrf_token
from services import notifications
from services import platform as platform_service
from services.password_reset_queue import enqueue_password_reset

_INVALID_REQUEST = "Solicitud no válida"
_RESET_TEMPLATE = "reset.html"


# Cada solicitud admitida dispone de un hilo, sin una cola adicional detrás de SMTP.
_RESET_CAPACITY = 32
_reset_executor = ThreadPoolExecutor(
    max_workers=_RESET_CAPACITY, thread_name_prefix="password-reset"
)
_reset_slots = BoundedSemaphore(_RESET_CAPACITY)


def _submit_reset_task(task, *args):
    app = current_app._get_current_object()
    if not _reset_slots.acquire(blocking=False):
        app.logger.warning("Cola de recuperación de contraseña llena")
        return
    # submit puede fallar después de encolar. Solo quien obtiene el permiso
    # de ejecución puede procesar la solicitud o cancelarla y devolver el cupo.
    claimed = Lock()

    def run_once():
        if claimed.acquire(blocking=False):
            try:
                with app.app_context():
                    task(*args)
            except Exception:
                app.logger.error("No se pudo procesar la solicitud de recuperación")
            finally:
                _reset_slots.release()

    try:
        _reset_executor.submit(run_once)
    except RuntimeError:
        if claimed.acquire(blocking=False):
            _reset_slots.release()
        app.logger.error("No se pudo encolar la solicitud de recuperación")


def forgot_password():
    """Formulario público para solicitar recuperación de contraseña."""
    if request.method == "POST":
        if not valid_csrf_token(request.form.get("csrf_token")):
            return _INVALID_REQUEST, 400
        if not _is_request_allowed(
            _rate_limit_key("forgot", get_client_ip()), FORGOT_REQUEST_LIMIT
        ):
            return redirect(url_for("forgot_password", sent="1"))
        email = (request.form.get("email", "") or "").strip().lower()
        if email:
            prefix = public_url(url_for("reset_password", token=""))
            try:
                enqueue_password_reset(email, prefix)
            except Exception:
                current_app.logger.error("No se pudo guardar la solicitud de recuperación")
        return redirect(url_for("forgot_password", sent="1"))
    business = g.current_business
    business_settings = (
        get_business_settings_scoped(business["id"]) if business else get_business_settings()
    )
    business_name = (
        business_settings["business_name"]
        if business_settings and business_settings["business_name"]
        else "Mi negocio"
    )
    return render_template(
        "forgot.html", business_name=business_name, sent=request.args.get("sent") == "1"
    )


def _handle_registro_submission():
    from services.legal_acceptance import TERMS_VERSION, validate_terms_acceptance

    business_name = (request.form.get("business_name", "") or "").strip()
    slug = (request.form.get("slug", "") or "").strip().lower()
    owner_email = (request.form.get("owner_email", "") or "").strip().lower()

    if not business_name:
        return redirect(url_for("registro", error=" El nombre del negocio es obligatorio."))

    if not is_valid_email(owner_email):
        return redirect(url_for("registro", error=" Ingresá un email válido."))

    terms_ok, terms_error = validate_terms_acceptance(request.form)
    if not terms_ok:
        return redirect(url_for("registro", error=f" {terms_error}"))

    terms_acceptance = {
        "subject_type": "business_owner",
        "subject_id": owner_email,
        "channel": "registro",
        "terms_version": TERMS_VERSION,
        "ip_address": get_client_ip(),
        "user_agent": request.headers.get("User-Agent"),
    }
    try:
        result = platform_service.provision_business(
            business_name, slug or None, owner_email, terms_acceptance=terms_acceptance
        )
    except Exception:
        current_app.logger.error("No se pudo persistir el registro y su aceptación legal")
        return redirect(
            url_for(
                "registro",
                error=" No se pudo completar el registro. Intentá nuevamente en unos minutos.",
            )
        )

    if not result["success"]:
        return redirect(url_for("registro", sent="1"))

    business_id = result["business_id"]
    notifications.send_apply_confirmation_email(owner_email, business_name)
    notifications.send_apply_notice_to_superadmin(business_name, business_id)
    return redirect(url_for("registro", sent="1"))


def registro():
    """Formulario público para solicitar el alta de un nuevo negocio.

    Un usuario anónimo puede solicitar el alta sin ser superadmin.
    El negocio se crea en estado pending (active=0, pending=1) y requiere
    aprobación manual del superadmin antes de activarse.
    """
    if request.method == "POST":
        if not valid_csrf_token(request.form.get("csrf_token")):
            return _INVALID_REQUEST, 400
        if not _is_request_allowed(
            _rate_limit_key("registro", get_client_ip()), REGISTRO_REQUEST_LIMIT
        ):
            return redirect(
                url_for(
                    "registro", error=" Demasiadas solicitudes. Intentá nuevamente en unos minutos."
                )
            )
        return _handle_registro_submission()

    from services.legal_acceptance import TERMS_VERSION

    error = request.args.get("error")
    sent = request.args.get("sent") == "1"
    settings = get_business_settings()
    business_name = (
        settings["business_name"] if settings and settings["business_name"] else "TurnoBot"
    )
    return render_template(
        "registro.html",
        business_name=business_name,
        sent=sent,
        error=error,
        terms_version=TERMS_VERSION,
    )


def reset_password(token):
    """Establece una nueva contraseña usando el token de reset."""
    reset_token = platform_service.get_reset_token(token)
    if reset_token is None:
        return render_template(_RESET_TEMPLATE, invalid=True), 404

    if request.method == "GET":
        return render_template(_RESET_TEMPLATE, invalid=False, email=reset_token["user_email"])

    if not valid_csrf_token(request.form.get("csrf_token")):
        return _INVALID_REQUEST, 400

    password = request.form.get("password", "")
    password2 = request.form.get("password2", "")
    if password != password2:
        return render_template(
            _RESET_TEMPLATE,
            invalid=False,
            email=reset_token["user_email"],
            error="Las contraseñas no coinciden.",
        ), 200

    ip_address = get_client_ip()
    result = platform_service.reset_password(
        token, password, ip_address, dispatch=_submit_reset_task
    )
    if not result["success"]:
        if result["reason"] == "weak_password":
            error = "La contraseña debe tener al menos 12 caracteres."
        else:
            error = "Enlace no válido o vencido."
        return render_template(_RESET_TEMPLATE, invalid=False, email="", error=error), 200

    return redirect(url_for("login"))
