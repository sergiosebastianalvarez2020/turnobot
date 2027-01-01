"""Private address book endpoints; identity comes only from the verified cookie."""

from flask import jsonify, request

from database.database import get_connection
from services import domicilio_saved_addresses as addresses
from services.domicilio_booking import DomicilioBookingError
from services.identity.authorization import AuthorizationError, customer


def collection(slug: str):
    from routes.customer_identity import business_id

    bid = business_id()
    if bid is None:
        return jsonify({"success": False}), 404
    conn = get_connection()
    try:
        principal = customer(conn, bid, write=request.method == "POST")
        if principal is None:
            return jsonify({"success": False, "error": "Verificá tu identidad."}), 401
        if not addresses.enabled(conn, bid):
            return jsonify({"success": False, "error": "Función no disponible."}), 403
        if request.method == "GET":
            return jsonify(
                {
                    "success": True,
                    "addresses": addresses.list_addresses(conn, bid, principal.customer_id),
                }
            )
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("consent_to_save") is not True:
            return jsonify(
                {"success": False, "error": "Confirmá que querés guardar el domicilio."}
            ), 400
        location = data.get("location")
        if not isinstance(location, dict):
            return jsonify({"success": False, "error": "Domicilio inválido."}), 400
        addresses.save_address(conn, bid, principal.customer_id, data.get("label", ""), location)
        conn.commit()
        return jsonify({"success": True})
    except (AuthorizationError, DomicilioBookingError) as exc:
        conn.rollback()
        return jsonify({"success": False, "error": str(exc)}), 403
    finally:
        conn.close()


def item(slug: str, address_id: int):
    from routes.customer_identity import business_id

    bid = business_id()
    if bid is None:
        return jsonify({"success": False}), 404
    conn = get_connection()
    try:
        principal = customer(conn, bid, write=True)
        if principal is None:
            return jsonify({"success": False}), 401
        if not addresses.enabled(conn, bid):
            return jsonify({"success": False}), 403
        if request.method == "DELETE":
            success = addresses.delete_address(conn, bid, principal.customer_id, address_id)
        else:
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return jsonify({"success": False}), 400
            if data.get("make_default") is True:
                success = addresses.set_default(conn, bid, principal.customer_id, address_id)
            else:
                if data.get("consent_to_save") is not True:
                    return jsonify({"success": False}), 400
                location = data.get("location")
                if not isinstance(location, dict):
                    return jsonify({"success": False, "error": "Domicilio inválido."}), 400
                addresses.save_address(
                    conn,
                    bid,
                    principal.customer_id,
                    data.get("label", ""),
                    location,
                    address_id=address_id,
                )
                success = True
        if not success:
            return jsonify({"success": False}), 404
        conn.commit()
        return jsonify({"success": True})
    except (AuthorizationError, DomicilioBookingError) as exc:
        conn.rollback()
        return jsonify({"success": False, "error": str(exc)}), 403
    finally:
        conn.close()
