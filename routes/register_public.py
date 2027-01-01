"""
Registro de rutas públicas - landing page, wizard de reserva y contexto de negocio.
"""

from routes.public import (
    business_index,
    business_reservar_wizard,
    business_reservar_wizard_confirmar,
    business_reservar_wizard_datos,
    business_reservar_wizard_fecha,
    index,
    privacy,
    terms,
)


def register(app):
    """Registra las rutas públicas.

    Args:
        app: Instancia de Flask application.
    """
    from routes.customer_identity import register as register_identity

    register_identity(app)
    from routes.domicilio_saved_addresses import collection as saved_address_collection
    from routes.domicilio_saved_addresses import item as saved_address_item

    app.add_url_rule(
        "/b/<slug>/cliente/domicilios",
        endpoint="customer_saved_addresses",
        view_func=saved_address_collection,
        methods=["GET", "POST"],
    )
    app.add_url_rule(
        "/b/<slug>/cliente/domicilios/<int:address_id>",
        endpoint="customer_saved_address_item",
        view_func=saved_address_item,
        methods=["PUT", "DELETE"],
    )
    app.add_url_rule("/privacidad", endpoint="privacy", view_func=privacy, methods=["GET"])
    app.add_url_rule("/terminos", endpoint="terms", view_func=terms, methods=["GET"])
    # Public routes - landing page y contexto de negocio
    app.add_url_rule("/", endpoint="index", view_func=index, methods=["GET"])
    app.add_url_rule(
        "/b/<slug>", endpoint="business_index", view_func=business_index, methods=["GET"]
    )
    # Wizard de reserva visual
    app.add_url_rule(
        "/b/<slug>/reservar",
        endpoint="business_reservar_wizard",
        view_func=business_reservar_wizard,
        methods=["GET"],
    )
    app.add_url_rule(
        "/b/<slug>/reservar/fecha",
        endpoint="business_reservar_wizard_fecha",
        view_func=business_reservar_wizard_fecha,
        methods=["GET"],
    )
    app.add_url_rule(
        "/b/<slug>/reservar/datos",
        endpoint="business_reservar_wizard_datos",
        view_func=business_reservar_wizard_datos,
        methods=["GET"],
    )
    app.add_url_rule(
        "/b/<slug>/reservar/confirmar",
        endpoint="business_reservar_wizard_confirmar",
        view_func=business_reservar_wizard_confirmar,
        methods=["GET", "POST"],
    )
