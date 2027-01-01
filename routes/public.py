"""
Módulo de rutas públicas: landing page, wizard de reserva y contexto de negocio.

Contiene las view functions para:
- /                    → endpoint: index
- /b/<slug>            → endpoint: business_index
- /b/<slug>/reservar   → endpoint: business_reservar_wizard (paso 1: servicio)
- /b/<slug>/reservar/fecha  → endpoint: business_reservar_wizard_fecha (paso 2: calendario)
- /b/<slug>/reservar/datos  → endpoint: business_reservar_wizard_datos (paso 3: formulario)
- /b/<slug>/reservar/confirmar → endpoint: business_reservar_wizard_confirmar (paso 4: confirmación)

Estas rutas NO usan Blueprint registrado (para preservar endpoint names
globales sin prefijo) y NO consumen el mecanismo de name='' que está
reservado para auth_bp.

La resolución de tenant (load_current_business) se mantiene en app.py
como before_request hook.
"""

import secrets

from flask import abort, g, jsonify, render_template, request, session

from application.requests import contact_limit_response, register_form_render
from routes.booking_abuse import enforce_public_booking_abuse_checks

_RESERVAR_WIZARD_TEMPLATE = "reservar_wizard.html"


def _domicilio_public_config(business_id):
    from database.database import get_connection
    from services.domicilio_booking import public_config

    if not business_id:
        return {"enabled": False, "services": [], "zones": [], "resources": []}
    conn = get_connection()
    try:
        return public_config(conn, business_id)
    finally:
        conn.close()


_INVALID_REQUEST = "Solicitud inválida"


def _public_frontend_config_for(business_id):
    """Config pǧblica del negocio combinando settings legacy + identidad visual."""
    import app as application
    from services import visual_identity

    settings = (
        application.get_business_settings_scoped(business_id)
        if business_id is not None
        else application.get_business_settings()
    )
    return application.build_public_frontend_config(
        visual_identity.effective_public_settings(business_id, settings)
    )


def _identity_verification_enabled(business_id):
    """Indica si la verificación de identidad está habilitada para el comercio."""
    if business_id is None:
        return False
    from database.customer_identity import is_identity_enabled
    from database.database import get_connection

    conn = get_connection()
    try:
        return bool(is_identity_enabled(conn, business_id))
    finally:
        conn.close()


def privacy():
    """Política de privacidad pública, sin autenticación."""
    from services.legal_acceptance import PRIVACY_EFFECTIVE_DATE, PRIVACY_VERSION

    return render_template(
        "privacidad.html",
        privacy_effective_date=PRIVACY_EFFECTIVE_DATE,
        privacy_version=PRIVACY_VERSION,
    )


def terms():
    """Términos y condiciones públicos, sin autenticación."""
    from services.legal_acceptance import TERMS_EFFECTIVE_DATE, TERMS_VERSION

    return render_template(
        "terminos.html", terms_effective_date=TERMS_EFFECTIVE_DATE, terms_version=TERMS_VERSION
    )


def index():
    """Landing comercial de TurnoBot.

    Si el request fue resuelto a un negocio vía dominio personalizado
    (g.custom_domain_resolved), se muestra la landing de ese negocio.
    De lo contrario, se muestra la página de marketing de la plataforma.
    """
    business = g.current_business
    if business is not None and getattr(g, "custom_domain_resolved", False):
        import app as application

        business_id = g.business_id
        services = application.get_active_services_scoped(business_id) if business_id else []
        return render_template(
            "landing.html",
            business=business,
            services=services,
            api_prefix=f"/b/{business['slug']}",
            public_frontend_config=_public_frontend_config_for(business_id),
        )
    return render_template("marketing_home.html")


def business_index(slug):
    """Landing page comercial para un negocio específico vía slug.

    Muestra la experiencia conversacional del negocio y limita sus APIs al slug.

    Args:
        slug: Slug del negocio desde request.view_args.

    Returns:
        Renderizado de landing.html con configuración del negocio.
    """
    import app as application

    business = g.current_business
    if business is None or business.get("slug") != slug:
        abort(404)

    business_id = _current_business_id(application)
    return render_template(
        "landing.html",
        business=business,
        public_frontend_config=_public_frontend_config_for(business_id),
        api_prefix=f"/b/{slug}",
        reservation_success=request.args.get("reserva") == "ok",
    )


def business_reservar_wizard(slug):
    """Paso 1 del wizard: selección de servicio.

    Args:
        slug: Slug del negocio desde request.view_args.

    Returns:
        Renderizado de reservar_wizard.html con step=1.
    """
    import app as application

    business = g.current_business
    if business is None or business.get("slug") != slug:
        abort(404)

    business_id = _current_business_id(application)
    services = application.get_active_services_scoped(business_id) if business_id else []

    return render_template(
        _RESERVAR_WIZARD_TEMPLATE,
        business=business,
        services=services,
        step=1,
        public_frontend_config=_public_frontend_config_for(business_id),
        identity_verification_enabled=_identity_verification_enabled(business_id),
        domicilio_public=_domicilio_public_config(business_id),
    )


def business_reservar_wizard_fecha(slug):
    """Paso 2 del wizard: selección de fecha y horario.

    Args:
        slug: Slug del negocio desde request.view_args.

    Returns:
        Renderizado de reservar_wizard.html con step=2.
    """
    import app as application

    business = g.current_business
    if business is None or business.get("slug") != slug:
        abort(404)

    business_id = _current_business_id(application)
    # Servicio seleccionado viene como query param
    servicio = request.args.get("servicio", "").strip()
    services = application.get_active_services_scoped(business_id) if business_id else []
    selected_service = next((s for s in services if s["name"] == servicio), None)

    if not selected_service:
        # Redirigir al paso 1 si no hay servicio válido
        return render_template(
            _RESERVAR_WIZARD_TEMPLATE,
            business=business,
            services=services,
            step=1,
            error="Seleccioná un servicio para continuar.",
            public_frontend_config=_public_frontend_config_for(business_id),
            identity_verification_enabled=_identity_verification_enabled(business_id),
            domicilio_public=_domicilio_public_config(business_id),
        )

    return render_template(
        _RESERVAR_WIZARD_TEMPLATE,
        business=business,
        services=services,
        selected_service=selected_service,
        step=2,
        public_frontend_config=_public_frontend_config_for(business_id),
        identity_verification_enabled=_identity_verification_enabled(business_id),
        domicilio_public=_domicilio_public_config(business_id),
    )


def business_reservar_wizard_datos(slug):
    """Paso 3 del wizard: formulario de datos del cliente.

    Args:
        slug: Slug del negocio desde request.view_args.

    Returns:
        Renderizado de reservar_wizard.html con step=3.
    """
    import app as application

    business = g.current_business
    if business is None or business.get("slug") != slug:
        abort(404)

    business_id = _current_business_id(application)
    # Parámetros del paso anterior
    servicio = request.args.get("servicio", "").strip()
    fecha = request.args.get("fecha", "").strip()
    hora = request.args.get("hora", "").strip()
    resource_id = request.args.get("resource_id", "").strip()

    services = application.get_active_services_scoped(business_id) if business_id else []
    selected_service = next((s for s in services if s["name"] == servicio), None)

    if not selected_service or not fecha or not hora:
        # Redirigir al paso anterior si faltan datos
        return render_template(
            _RESERVAR_WIZARD_TEMPLATE,
            business=business,
            services=services,
            step=2,
            error="Seleccioná fecha y horario para continuar.",
            public_frontend_config=_public_frontend_config_for(business_id),
            identity_verification_enabled=_identity_verification_enabled(business_id),
            domicilio_public=_domicilio_public_config(business_id),
        )

    # Honeypot: nombre de campo aleatorio por render para evitar detección fácil.
    # El nombre viaja al cliente; el servidor solo mira que venga vacío.
    honeypot_field = f"hp_{secrets.token_urlsafe(8)}"
    # Timestamp de render registrado EN LA SESIÓN del servidor. El valor que
    # reenvía el cliente se valida contra este registro (nunca se confía en el
    # timestamp del cuerpo sin esta comprobación).
    form_rendered_at = register_form_render()

    return render_template(
        _RESERVAR_WIZARD_TEMPLATE,
        business=business,
        services=services,
        selected_service=selected_service,
        selected_fecha=fecha,
        selected_hora=hora,
        selected_resource_id=resource_id or None,
        step=3,
        # Clave de idempotencia estable para TODO este render del wizard: el
        # campo hidden viaja con cada intento del mismo formulario, asi que un
        # double-click o un reintento del POST devuelven el turno original en
        # lugar de 'occupied'. Mismo patron que el canje de fidelizacion
        # (routes/public_api.py genera la suya al renderizar gestionar_turno).
        idempotency_key=secrets.token_urlsafe(24),
        honeypot_field=honeypot_field,
        form_rendered_at=form_rendered_at,
        public_frontend_config=_public_frontend_config_for(business_id),
        identity_verification_enabled=_identity_verification_enabled(business_id),
        domicilio_public=_domicilio_public_config(business_id),
    )


def business_reservar_wizard_confirmar(slug):
    """Paso 4 del wizard: confirmación y envío de reserva.

    POST: Crea la reserva vía API interna.
    GET: Muestra resumen final antes de confirmar.

    Args:
        slug: Slug del negocio desde request.view_args.

    Returns:
        GET: Renderizado de reservar_wizard.html con step=4 (resumen).
        POST: JSON response con resultado de la reserva.
    """
    import app as application
    from app import json_object

    business = g.current_business
    if business is None or business.get("slug") != slug:
        abort(404)

    business_id = _current_business_id(application)
    if request.method == "POST":
        data = json_object()
        if data is None:
            return jsonify({"success": False, "error": "El cuerpo JSON no es válido."}), 400
        return _handle_wizard_booking_post(data, business_id, application)

    return _render_wizard_summary(business, business_id, application)


_WIZARD_REASON_ERRORS = {
    "location_unavailable": (
        "location_unavailable",
        "La reserva a domicilio no está disponible en este momento.",
    ),
    "price_changed": ("price_changed", "La tarifa cambió. Revisá el total antes de confirmar."),
    "invalid_location_or_coverage": (
        "invalid_location_or_coverage",
        "La dirección o zona no tiene cobertura automática.",
    ),
    **{
        reason: (reason, "Verificá tu identidad y consentimiento para continuar.")
        for reason in [
            "verification_required",
            "identity_consent_required",
            "identity_mismatch",
            "identity_blocked",
            "csrf_required",
            "step_up_required",
            "invalid_verification",
        ]
    },
    "past_date": ("past_date", "No podés reservar una fecha que ya pasó."),
    "closed_day": ("closed_day", "Ese día estamos cerrados."),
    "invalid_date": ("invalid_date", "La fecha seleccionada no es válida."),
    "invalid_time": ("invalid_time", "El horario seleccionado no es válido."),
    "occupied": ("occupied", "Ese horario ya está ocupado."),
    "booking_unavailable": (
        "booking_unavailable",
        "No se pueden gestionar nuevas reservas en este momento.",
    ),
    "past_time": ("past_time", "Ese horario ya pasó."),
    "invalid_service": ("invalid_service", "El servicio seleccionado no está disponible."),
    "invalid_resource": (
        "invalid_resource",
        "El recurso seleccionado no es válido o no está disponible.",
    ),
    "invalid_name": ("invalid_name", "El nombre y apellido deben tener al menos 2 caracteres."),
    "invalid_phone": ("invalid_phone", "El teléfono debe tener al menos 7 dígitos."),
    "invalid_verification": (
        "invalid_verification",
        "La verificación del contacto no es válida o ya fue utilizada.",
    ),
}


def _wizard_booking_field_error(nombre, telefono, email, servicio, fecha, hora):
    from services.appointments import validate_email

    if not nombre or len(nombre) < 2:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "El nombre y apellido son obligatorios (mínimo 2 caracteres).",
                }
            ),
            400,
        )
    if not telefono:
        return (jsonify({"success": False, "error": "El teléfono es obligatorio."}), 400)
    if not telefono.isdigit() or len(telefono) < 7:
        return (
            jsonify({"success": False, "error": "El teléfono debe tener al menos 7 dígitos."}),
            400,
        )
    if email and not validate_email(email):
        return (jsonify({"success": False, "error": "El email no es válido."}), 400)
    if not servicio:
        return (jsonify({"success": False, "error": "El servicio es obligatorio."}), 400)
    if not fecha:
        return (jsonify({"success": False, "error": "La fecha es obligatoria."}), 400)
    if not hora:
        return (jsonify({"success": False, "error": "La hora es obligatoria."}), 400)

    return None


def _wizard_booking_resource_id(resource_id_raw):
    resource_id = None
    if resource_id_raw is not None:
        try:
            resource_id = int(resource_id_raw)
            if resource_id <= 0:
                resource_id = None
        except (ValueError, TypeError):
            return None, (jsonify({"success": False, "error": "resource_id inválido."}), 400)

    return resource_id, None


def _validate_wizard_service_and_contact(service, email, business_id):
    from database.database import get_active_services_scoped
    from services.notifications import notifications_enabled

    allowed_services = (
        {row["name"] for row in get_active_services_scoped(business_id)} if business_id else set()
    )
    if service not in allowed_services:
        return jsonify({"success": False, "error": "El servicio seleccionado no es válido."}), 400
    if not email and notifications_enabled(business_id):
        return (
            jsonify(
                {
                    "success": False,
                    "code": "email_required",
                    "reason": "email_required",
                    "error": "El email es obligatorio para poder enviarte la confirmación del turno.",
                }
            ),
            400,
        )
    return None


def _validate_wizard_booking_payload(data, business_id):
    from services.legal_acceptance import validate_terms_acceptance

    nombre = (data.get("nombre") or "").strip()
    telefono = (data.get("telefono") or "").strip()
    email = (data.get("email") or "").strip()
    servicio = (data.get("servicio") or "").strip()
    fecha = (data.get("fecha") or "").strip()
    hora = (data.get("hora") or "").strip()
    resource_id_raw = data.get("resource_id")
    group_services = data.get("group_services")
    if group_services is not None and (
        not isinstance(group_services, list)
        or not 2 <= len(group_services) <= 10
        or any(not isinstance(item, str) or not item.strip() for item in group_services)
    ):
        return None, (
            jsonify({"success": False, "error": "Participantes grupales inválidos."}),
            400,
        )
    technical_visit_description = data.get("technical_visit_description")
    if technical_visit_description is not None and (
        not isinstance(technical_visit_description, str)
        or not 10 <= len(technical_visit_description.strip()) <= 3000
        or group_services is not None
    ):
        return None, (
            jsonify({"success": False, "error": "Solicitud de visita técnica inválida."}),
            400,
        )

    field_error = _wizard_booking_field_error(nombre, telefono, email, servicio, fecha, hora)
    if field_error is not None:
        return None, field_error

    terms_ok, terms_error = validate_terms_acceptance(data)
    if not terms_ok:
        return None, (
            jsonify({"success": False, "code": "terms_required", "error": terms_error}),
            400,
        )

    abuse_check = enforce_public_booking_abuse_checks(data, telefono, email, business_id)
    if abuse_check is not None:
        return None, abuse_check

    configuration_error = _validate_wizard_service_and_contact(servicio, email, business_id)
    if configuration_error is not None:
        return None, configuration_error

    resource_id, resource_error = _wizard_booking_resource_id(resource_id_raw)
    if resource_error is not None:
        return None, resource_error

    idempotency_key = (data.get("idempotency_key") or "").strip() or None

    return (
        {
            "nombre": nombre,
            "telefono": telefono,
            "email": email,
            "servicio": servicio,
            "fecha": fecha,
            "hora": hora,
            "resource_id": resource_id,
            "idempotency_key": idempotency_key,
            "terms_version": data.get("terms_version", "").strip(),
            "modality": data.get("modality", "local"),
            "domicilio_location": data.get("domicilio_location"),
            "accepted_total_cents": data.get("accepted_total_cents"),
            "group_services": group_services,
            "technical_visit_description": technical_visit_description,
        },
        None,
    )


def _current_verification_id(business_id):
    verified_ctx = session.get("verified_identity")
    if (
        isinstance(verified_ctx, dict)
        and verified_ctx.get("verification_id") is not None
        and verified_ctx.get("business_id") == business_id
    ):
        return verified_ctx["verification_id"]
    return None


def _send_wizard_confirmation_emails(resultado, business_id, application):
    try:
        current = getattr(g, "current_business", None) or {}
        slug_val = current.get("slug")
        from application.public_urls import public_url
        from services.notifications import send_business_confirmation_email, send_confirmation_email

        base_url = public_url("").rstrip("/")
        appointment_data = {
            "id": resultado.get("appointment_id"),
            "customer_name": resultado.get("customer_name"),
            "customer_email": resultado.get("customer_email"),
            "service": resultado.get("service"),
            "appointment_date": resultado.get("appointment_date"),
            "appointment_time": resultado.get("appointment_time"),
            "appointment_end": resultado.get("appointment_end"),
        }
        send_confirmation_email(
            business_id,
            appointment_data,
            management_token=resultado.get("management_token"),
            slug=slug_val,
            public_base_url=base_url,
        )
        send_business_confirmation_email(business_id, appointment_data)
    except Exception:
        application.logger.exception("Error enviando confirmación de turno")


def _wizard_booking_response(resultado, business_id, application):
    from database.customer_identity import is_identity_enabled
    from database.database import get_connection

    conn = get_connection()
    try:
        enabled = is_identity_enabled(conn, business_id)
    finally:
        conn.close()
    if enabled:
        from services.identity.authorization import record_booking_receipt

        record_booking_receipt(business_id, resultado["appointment_id"])
    from routes.public_api import _complete_local_scheduling

    _complete_local_scheduling(business_id, "book")
    if resultado.get("idempotent_replay"):
        return (
            jsonify(
                {
                    "success": True,
                    "appointment_id": resultado.get("appointment_id"),
                    "idempotent_replay": True,
                    "message": "Este turno ya estaba reservado.",
                }
            ),
            200,
        )

    _send_wizard_confirmation_emails(resultado, business_id, application)

    response_data = {
        "success": True,
        "appointment_id": resultado.get("appointment_id"),
        "management_token": resultado.get("management_token"),
        "message": (
            f"La reserva grupal para {resultado['group_participant_count']} participantes fue confirmada."
            if resultado.get("group_participant_count")
            else "El turno fue reservado correctamente."
        ),
    }
    if resultado.get("resource_id"):
        from database.database import get_resource_scoped

        response_data["resource_id"] = resultado["resource_id"]
        resource = get_resource_scoped(resultado["resource_id"], business_id)
        if resource:
            response_data["resource_nombre"] = resource["name"]

    return jsonify(response_data), 201


def _handle_wizard_booking_post(data, business_id, application):
    from app import get_client_ip, is_api_request_allowed
    from extensions import RATE_LIMIT_WINDOW_SECONDS, valid_csrf_token
    from services.appointments import create_appointment

    if not is_api_request_allowed(get_client_ip(), "api:reservar", business_id):
        response = jsonify(
            {
                "success": False,
                "code": "RATE_LIMITED",
                "error": "rate_limit_exceeded",
                "message": "Demasiadas solicitudes. Esperá un momento.",
            }
        )
        response.status_code = 429
        response.headers["Retry-After"] = str(RATE_LIMIT_WINDOW_SECONDS)
        return response

    if not valid_csrf_token(data.get("csrf_token")):
        return jsonify({"success": False, "error": "Solicitud no válida"}), 400

    values, error = _validate_wizard_booking_payload(data, business_id)
    if error:
        return error

    terms_acceptance = {
        "subject_type": "customer",
        "subject_id": values["telefono"],
        "channel": "wizard",
        "terms_version": values["terms_version"],
        "ip_address": get_client_ip(),
        "user_agent": request.headers.get("User-Agent"),
    }
    resultado = create_appointment(
        customer_name=values["nombre"],
        phone=values["telefono"],
        service=values["servicio"],
        appointment_date=values["fecha"],
        appointment_time=values["hora"],
        business_id=business_id,
        email=values["email"] or None,
        resource_id=values["resource_id"],
        idempotency_key=values["idempotency_key"],
        verification_id=_current_verification_id(business_id),
        terms_acceptance=terms_acceptance,
        modality=values["modality"],
        domicilio_location=values["domicilio_location"],
        accepted_total_cents=values["accepted_total_cents"],
        group_services=values["group_services"],
        technical_visit_description=values["technical_visit_description"],
    )

    if not resultado.get("success"):
        if resultado.get("reason") == "contact_limit":
            return contact_limit_response(resultado.get("contact_limit_kind"))
        code, msg = _WIZARD_REASON_ERRORS.get(
            resultado.get("reason"), ("INTERNAL_ERROR", "No se pudo realizar la reserva.")
        )
        return jsonify(
            {"success": False, "code": code, "reason": resultado.get("reason"), "error": msg}
        ), 400

    session.pop("verified_identity", None)
    return _wizard_booking_response(resultado, business_id, application)


def _render_wizard_summary(business, business_id, application):
    servicio = request.args.get("servicio", "").strip()
    fecha = request.args.get("fecha", "").strip()
    hora = request.args.get("hora", "").strip()
    resource_id = request.args.get("resource_id", "").strip()

    services = application.get_active_services_scoped(business_id) if business_id else []
    selected_service = next((s for s in services if s["name"] == servicio), None)

    return render_template(
        _RESERVAR_WIZARD_TEMPLATE,
        business=business,
        services=services,
        selected_service=selected_service,
        selected_fecha=fecha,
        selected_hora=hora,
        selected_resource_id=resource_id or None,
        step=4,
        honeypot_field=f"hp_{secrets.token_urlsafe(8)}",
        form_rendered_at=register_form_render(),
        public_frontend_config=_public_frontend_config_for(business_id),
        identity_verification_enabled=_identity_verification_enabled(business_id),
        domicilio_public=_domicilio_public_config(business_id),
    )


def _current_business_id(application):
    getter = getattr(application, "get_current_business_id", None)
    if callable(getter):
        return getter()
    from application.tenant import get_current_business_id

    return get_current_business_id()


def _otp_request_context(application):
    from application.rate_limit import is_api_request_allowed
    from application.requests import get_client_ip
    from extensions import valid_csrf_token

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, None, (jsonify({"ok": False, "error": _INVALID_REQUEST}), 400)
    csrf = data.get("csrf_token")
    if not isinstance(csrf, str) or not valid_csrf_token(csrf):
        return None, None, (jsonify({"ok": False, "error": "Token CSRF inválido"}), 403)
    if not is_api_request_allowed(get_client_ip(), "identity_otp", None):
        return (
            None,
            None,
            (jsonify({"ok": False, "error": "Esperá antes de volver a intentar."}), 429),
        )
    business_id = _current_business_id(application)
    if not business_id:
        return None, None, (jsonify({"ok": False, "error": "Comercio no identificado"}), 404)
    return data, business_id, None


def public_verify_request(application):
    """Solicita un código OTP para verificar un canal en el comercio actual."""
    from database.customer_identity import is_identity_enabled
    from database.database import get_connection
    from services.identity.business_customers import IdentityNotEnabledError
    from services.identity.delivery import DeliveryError, deliver_otp
    from services.identity.verification import VerificationError, create_verification_challenge

    data, business_id, context_error = _otp_request_context(application)
    if context_error is not None:
        return context_error

    if any(not isinstance(data.get(k, ""), str) for k in ["channel", "destination", "purpose"]):
        return jsonify({"ok": False, "error": _INVALID_REQUEST}), 400
    channel = (data.get("channel") or "phone").strip()
    destination = (data.get("destination") or "").strip()
    purpose = (data.get("purpose") or "booking").strip()
    if purpose not in ("booking", "manage"):
        return jsonify({"ok": False, "error": "Finalidad inválida"}), 400

    conn = get_connection()
    try:
        if not is_identity_enabled(conn, business_id):
            return jsonify({"ok": False, "error": "Verificación no habilitada"}), 400
        try:
            vid, code = create_verification_challenge(
                conn, business_id, channel, destination, purpose=purpose
            )
            conn.commit()
            if deliver_otp(business_id, channel, destination, code).get("ok") is not True:
                raise DeliveryError("No se pudo entregar el código")
            pending = dict(session.get("customer_otp_challenges", {}))
            pending[str(business_id)] = vid
            session["customer_otp_challenges"] = pending
        except (IdentityNotEnabledError, VerificationError, DeliveryError) as exc:
            conn.rollback()
            if "vid" in locals():
                conn.execute(
                    "UPDATE contact_verifications SET status='revoked' WHERE id=? AND status='pending'",
                    (vid,),
                )
                conn.commit()
            return jsonify({"ok": False, "error": str(exc)}), 400
    finally:
        conn.close()

    return jsonify({"ok": True, "verification_id": vid}), 200


def _otp_confirmation_payload(data, business_id):
    try:
        verification_id = int(data.get("verification_id"))
    except (TypeError, ValueError):
        return None, None, None, (jsonify({"ok": False, "error": "Desafío inválido"}), 400)
    if not isinstance(data.get("code"), str):
        return None, None, None, (jsonify({"ok": False, "error": "Código inválido"}), 400)
    if session.get("customer_otp_challenges", {}).get(str(business_id)) != verification_id:
        return (
            None,
            None,
            None,
            (jsonify({"ok": False, "error": "Desafío no solicitado en este navegador"}), 400),
        )
    raw_purpose = data.get("purpose", "booking")
    if not isinstance(raw_purpose, str):
        return None, None, None, (jsonify({"ok": False, "error": "Finalidad inválida"}), 400)
    return verification_id, data["code"].strip(), (raw_purpose or "booking").strip(), None


def _validate_otp_challenge(conn, verification_id, code, business_id, purpose):
    from services.identity.business_customers import IdentityNotEnabledError
    from services.identity.verification import VerificationError, validate_challenge_code

    try:
        return validate_challenge_code(
            conn, verification_id, code, business_id=business_id, purpose=purpose
        ), None
    except IdentityNotEnabledError as exc:
        conn.rollback()
        return None, (jsonify({"ok": False, "error": str(exc)}), 400)
    except VerificationError as exc:
        # Keep the failed-attempt counter even when the code cannot be accepted.
        conn.commit()
        return None, (jsonify({"ok": False, "error": str(exc)}), 400)


def _lock_otp_channel(conn, channel, destination):
    from database.pg_pool import PgConnectionProxy

    if isinstance(conn, PgConnectionProxy):
        conn.execute("SET LOCAL lock_timeout = '2s'")
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(?,16))", (channel + ":" + destination,)
        )


def _identity_from_verified_challenge(conn, row):
    from services.identity.channels import (
        add_channel,
        get_shared_channels_for_value,
        verify_channel,
    )
    from services.identity.registry import create_customer, find_customer_by_verified_channel
    from services.identity.verification import VerificationError

    channel = row["channel"]
    destination = row["destination_normalized"]
    _lock_otp_channel(conn, channel, destination)
    if get_shared_channels_for_value(conn, channel, destination):
        raise VerificationError("Este canal requiere verificar otra dirección personal.")
    blocked = conn.execute(
        "SELECT 1 FROM customer_channels ch JOIN customers c ON c.id=ch.customer_id "
        "WHERE ch.channel=? AND ch.normalized_value=? AND ch.status='active' "
        "AND (c.status IN ('blocked','merged') OR c.anonymized_at IS NOT NULL)",
        (channel, destination),
    ).fetchone()
    if blocked:
        raise VerificationError("No pudimos completar la verificación de esta identidad.")
    customer_id = row.get("customer_id")
    if customer_id is None:
        customer_id = find_customer_by_verified_channel(conn, channel, destination)
    if customer_id is None:
        customer_id = create_customer(conn)
        channel_id = add_channel(conn, customer_id, channel, destination)
        verify_channel(
            conn, channel_id, verification_method="whatsapp" if channel == "phone" else "email"
        )
    return customer_id


def _issue_customer_credentials(conn, customer_id, data):
    from services.identity import config as identity_config
    from services.identity import sessions as customer_sessions
    from services.identity.consent import grant_consent
    from services.legal_acceptance import PRIVACY_VERSION

    if not identity_config.load(conn)["enabled"]:
        return None
    remember = data.get("remember_device") is True
    if remember:
        grant_consent(conn, customer_id, "remember_device", PRIVACY_VERSION, source="web_otp")
    credentials = customer_sessions.issue(
        conn,
        customer_id,
        remember=remember,
        old_token=request.cookies.get(customer_sessions.SESSION_COOKIE, ""),
        old_device=request.cookies.get(customer_sessions.DEVICE_COOKIE, ""),
    )
    session.pop("anonymous_chat_tokens", None)
    session.pop("customer_chat_operation", None)
    return credentials


def _complete_otp_confirmation(conn, business_id, verification_id, purpose, data, row):
    from services.identity.consent import grant_consent, has_consent
    from services.identity.registry import set_customer_status
    from services.identity.verification import mark_challenge_confirmed
    from services.legal_acceptance import PRIVACY_VERSION

    customer_id = _identity_from_verified_challenge(conn, row)
    if data.get("consent_granted") is True and not has_consent(
        conn, customer_id, "identity_link", business_id
    ):
        grant_consent(
            conn,
            customer_id,
            "identity_link",
            PRIVACY_VERSION,
            business_id=business_id,
            source="web_otp",
        )
    mark_challenge_confirmed(
        conn, verification_id, business_id=business_id, customer_id=customer_id, purpose=purpose
    )
    conn.execute(
        "UPDATE customers SET display_name=? WHERE id=? AND display_name=''",
        (str(data.get("display_name", ""))[:100], customer_id),
    )
    set_customer_status(conn, customer_id, "verified")
    credentials = _issue_customer_credentials(conn, customer_id, data)
    return customer_id, credentials


def public_verify_confirm(application):
    """Validate an OTP and establish the server-side customer session."""
    from database.database import get_connection
    from services.identity import config as identity_config
    from services.identity.business_customers import IdentityNotEnabledError
    from services.identity.verification import VerificationError

    data, business_id, context_error = _otp_request_context(application)
    if context_error is not None:
        return context_error
    verification_id, code, purpose, payload_error = _otp_confirmation_payload(data, business_id)
    if payload_error is not None:
        return payload_error

    credentials = None
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        identity_config.lock(conn)
        row, challenge_error = _validate_otp_challenge(
            conn, verification_id, code, business_id, purpose
        )
        if challenge_error is not None:
            return challenge_error
        try:
            _customer_id, credentials = _complete_otp_confirmation(
                conn, business_id, verification_id, purpose, data, row
            )
            conn.commit()
        except (IdentityNotEnabledError, VerificationError) as exc:
            conn.rollback()
            return jsonify({"ok": False, "error": str(exc)}), 400
    finally:
        conn.close()

    session["verified_identity"] = {"business_id": business_id, "verification_id": verification_id}
    response = jsonify({"ok": True, "verified": True})
    if credentials:
        from routes.customer_identity import set_cookies

        set_cookies(response, credentials)
    return response, 200
