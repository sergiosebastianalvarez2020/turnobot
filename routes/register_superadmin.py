"""
Registro de rutas de superadmin - nivel plataforma.
"""

from routes.superadmin import (
    superadmin_audit,
    superadmin_ia,
    superadmin_ia_activar_desactivar,
    superadmin_ia_eliminar,
    superadmin_ia_guardar,
    superadmin_ia_prioridad,
    superadmin_ia_probar,
    superadmin_login,
    superadmin_logout,
    superadmin_metrics,
    superadmin_negocios_activar,
    superadmin_negocios_aprobar,
    superadmin_negocios_crear,
    superadmin_negocios_desactivar,
    superadmin_negocios_detalle,
    superadmin_negocios_reinviar,
    superadmin_panel,
    superadmin_visual_identity,
    superadmin_visual_identity_detail,
    superadmin_visual_identity_locks,
    superadmin_visual_identity_preset,
    superadmin_visual_identity_save,
)


def register(app):
    """Registra las rutas de superadmin.

    Args:
        app: Instancia de Flask application.
    """
    from routes.domicilio import register_platform

    register_platform(app)
    from routes import superadmin_delegation, superadmin_onboarding, superadmin_visual_workspace
    from routes.ai_monitoring import monitoring
    from routes.customer_identity_admin import register as register_customer_identity
    from routes.superadmin_billing import register as register_billing
    from routes.superadmin_billing_notices import register as register_notices
    from routes.superadmin_plans import register as register_commercial_plans
    from routes.superadmin_subscriptions import register as register_subscriptions

    app.before_request(superadmin_delegation.enforce)
    app.after_request(superadmin_delegation.audit_response)
    superadmin_visual_workspace.register(app)
    app.add_url_rule(
        "/superadmin/negocios/<int:business_id>/gestionar",
        endpoint="superadmin_delegate_start",
        view_func=superadmin_delegation.start,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/gestionar/salir",
        endpoint="superadmin_delegate_stop",
        view_func=superadmin_delegation.stop,
        methods=["POST"],
    )

    register_customer_identity(app)
    register_commercial_plans(app)
    register_subscriptions(app)
    register_billing(app)
    register_notices(app)

    app.add_url_rule(
        "/superadmin/ia/monitoreo",
        endpoint="superadmin_ai_monitoring",
        view_func=monitoring,
        methods=["GET", "POST"],
    )
    # Superadmin routes - platform level
    app.add_url_rule(
        "/superadmin/login",
        endpoint="superadmin_login",
        view_func=superadmin_login,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/superadmin/logout",
        endpoint="superadmin_logout",
        view_func=superadmin_logout,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin", endpoint="superadmin_panel", view_func=superadmin_panel, methods=["GET"]
    )
    app.add_url_rule(
        "/superadmin/auditoria",
        endpoint="superadmin_audit",
        view_func=superadmin_audit,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/metricas",
        endpoint="superadmin_metrics",
        view_func=superadmin_metrics,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/negocios/crear",
        endpoint="superadmin_negocios_crear",
        view_func=superadmin_negocios_crear,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/negocios/nuevo",
        endpoint="superadmin_onboarding_new",
        view_func=superadmin_onboarding.new_business,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/superadmin/negocios/<int:business_id>/configurar",
        endpoint="superadmin_onboarding_detail",
        view_func=superadmin_onboarding.detail,
        methods=["GET"],
    )
    for suffix, endpoint, view in (
        ("guardar", "superadmin_onboarding_save", superadmin_onboarding.save),
        ("servicio", "superadmin_onboarding_service", superadmin_onboarding.service),
        ("recurso", "superadmin_onboarding_resource", superadmin_onboarding.resource),
        ("publicar", "superadmin_onboarding_publish", superadmin_onboarding.publish),
    ):
        app.add_url_rule(
            f"/superadmin/negocios/<int:business_id>/configurar/{suffix}",
            endpoint=endpoint,
            view_func=view,
            methods=["POST"],
        )
    app.add_url_rule(
        "/superadmin/negocios/<int:business_id>",
        endpoint="superadmin_negocios_detalle",
        view_func=superadmin_negocios_detalle,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/negocios/<int:business_id>/aprobar",
        endpoint="superadmin_negocios_aprobar",
        view_func=superadmin_negocios_aprobar,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/negocios/<int:business_id>/desactivar",
        endpoint="superadmin_negocios_desactivar",
        view_func=superadmin_negocios_desactivar,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/negocios/<int:business_id>/activar",
        endpoint="superadmin_negocios_activar",
        view_func=superadmin_negocios_activar,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/negocios/<int:business_id>/reinviar",
        endpoint="superadmin_negocios_reinviar",
        view_func=superadmin_negocios_reinviar,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/identidad",
        endpoint="superadmin_visual_identity",
        view_func=superadmin_visual_identity,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/identidad/<int:business_id>",
        endpoint="superadmin_visual_identity_detail",
        view_func=superadmin_visual_identity_detail,
        methods=["GET"],
    )
    app.add_url_rule(
        "/superadmin/identidad/<int:business_id>/guardar",
        endpoint="superadmin_visual_identity_save",
        view_func=superadmin_visual_identity_save,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/identidad/<int:business_id>/preset",
        endpoint="superadmin_visual_identity_preset",
        view_func=superadmin_visual_identity_preset,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/identidad/<int:business_id>/bloqueos",
        endpoint="superadmin_visual_identity_locks",
        view_func=superadmin_visual_identity_locks,
        methods=["POST"],
    )
    # Sección: Inteligencia Artificial (configuración global de proveedores)
    app.add_url_rule(
        "/superadmin/ia", endpoint="superadmin_ia", view_func=superadmin_ia, methods=["GET"]
    )
    app.add_url_rule(
        "/superadmin/ia/guardar",
        endpoint="superadmin_ia_guardar",
        view_func=superadmin_ia_guardar,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/ia/<int:provider_id>/activar",
        endpoint="superadmin_ia_activar",
        view_func=lambda provider_id: superadmin_ia_activar_desactivar(provider_id, True),
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/ia/<int:provider_id>/desactivar",
        endpoint="superadmin_ia_desactivar",
        view_func=lambda provider_id: superadmin_ia_activar_desactivar(provider_id, False),
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/ia/<int:provider_id>/prioridad",
        endpoint="superadmin_ia_prioridad",
        view_func=superadmin_ia_prioridad,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/ia/<int:provider_id>/eliminar",
        endpoint="superadmin_ia_eliminar",
        view_func=superadmin_ia_eliminar,
        methods=["POST"],
    )
    app.add_url_rule(
        "/superadmin/ia/<int:provider_id>/probar",
        endpoint="superadmin_ia_probar",
        view_func=superadmin_ia_probar,
        methods=["POST"],
    )
