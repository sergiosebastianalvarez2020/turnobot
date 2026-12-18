"""Admin onboarding and public webhook routes for WhatsApp."""

from __future__ import annotations

import hmac
import json

from flask import abort, jsonify, request, session

from extensions import valid_csrf_token
from routes.admin import _check_route_slug, _require_admin_membership
from routes.auth import get_current_business_id
from services.whatsapp.accounts import get_business_whatsapp_settings, set_business_whatsapp_enabled
from services.whatsapp.crypto import decrypt_secret
from services.whatsapp.embedded_signup import (
    EmbeddedSignupError,
    cancel_onboarding,
    complete_onboarding,
    create_onboarding_attempt,
    disconnect_meta_account,
    fail_onboarding,
    is_meta_configured,
    meta_configuration,
)
from services.whatsapp.flows import (
    FlowDecryptionError,
    FlowTokenError,
    decrypt_flow_request,
    encrypt_flow_response,
    get_flow_key_by_endpoint_token,
    handle_flow_action,
)
from services.whatsapp.webhooks import process_whatsapp_webhook, valid_meta_signature

_INVALID_REQUEST = "Solicitud no válida"
_BAD_REQUEST = "Bad Request"


def _admin_business(slug=None):
    _check_route_slug(slug)
    denied = _require_admin_membership()
    if denied:
        return None, denied
    business_id = get_current_business_id()
    if not business_id:
        abort(404)
    return business_id, None


def onboarding_start(slug=None):
    business_id, denied = _admin_business(slug)
    if denied:
        return denied
    if not valid_csrf_token(request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")):
        return jsonify(error=_INVALID_REQUEST), 400
    if not is_meta_configured():
        return jsonify(error="La conexión WhatsApp no está configurada en este entorno"), 503
    settings = get_business_whatsapp_settings(business_id)
    if settings.get("account") and settings["account"].get("status") == "connected":
        return jsonify(error="Este comercio ya tiene una cuenta conectada"), 409
    state = create_onboarding_attempt(
        business_id, int(session["user_id"]), str(session.get("csrf_token", ""))
    )
    config = meta_configuration()
    return jsonify(
        state=state,
        app_id=config["app_id"],
        config_id=config["config_id"],
        graph_version=config["graph_version"],
        signup_version="v5",
    )


def onboarding_complete(slug=None):
    business_id, denied = _admin_business(slug)
    if denied:
        return denied
    if not valid_csrf_token(request.headers.get("X-CSRF-Token")):
        return jsonify(error=_INVALID_REQUEST), 400
    if not request.is_json:
        return jsonify(error="Solicitud inválida"), 400
    data = request.get_json(silent=True) or {}
    try:
        messaging_ids = data.get("messaging_account_ids")
        waac_ids = data.get("primary_waac_ids")
        if not isinstance(messaging_ids, list) or len(messaging_ids) != 1:
            raise EmbeddedSignupError("Meta no devolvió una Messaging Account única")
        if not isinstance(waac_ids, list) or len(waac_ids) > 1:
            raise EmbeddedSignupError("Meta devolvió identificadores WAAC inválidos")
        result = complete_onboarding(
            state=data.get("state"),
            business_id=business_id,
            user_id=int(session["user_id"]),
            session_binding=str(session.get("csrf_token", "")),
            code=data.get("code"),
            event=data.get("event"),
            phone_number_id=data.get("phone_number_id"),
            messaging_account_id=messaging_ids[0],
            primary_waac_id=waac_ids[0] if waac_ids else None,
            is_on_biz_app=data.get("is_on_biz_app"),
            registration_pin=data.get("registration_pin"),
        )
        return jsonify(status=result["status"], account=result["account"])
    except EmbeddedSignupError as exc:
        return jsonify(error=str(exc)), 400


def onboarding_cancel(slug=None):
    business_id, denied = _admin_business(slug)
    if denied:
        return denied
    if not valid_csrf_token(request.headers.get("X-CSRF-Token")):
        return jsonify(error=_INVALID_REQUEST), 400
    data = request.get_json(silent=True) or {}
    ok = cancel_onboarding(
        data.get("state"), business_id, int(session["user_id"]), str(session.get("csrf_token", ""))
    )
    return jsonify(status="cancelled" if ok else "expired"), 200 if ok else 409


def onboarding_fail(slug=None):
    business_id, denied = _admin_business(slug)
    if denied:
        return denied
    if not valid_csrf_token(request.headers.get("X-CSRF-Token")):
        return jsonify(error=_INVALID_REQUEST), 400
    data = request.get_json(silent=True) or {}
    ok = fail_onboarding(
        data.get("state"), business_id, int(session["user_id"]), str(session.get("csrf_token", ""))
    )
    return jsonify(status="failed" if ok else "expired"), 200 if ok else 409


def toggle_channel(slug=None):
    business_id, denied = _admin_business(slug)
    if denied:
        return denied
    if not valid_csrf_token(request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")):
        return jsonify(error=_INVALID_REQUEST), 400
    value = request.get_json(silent=True) if request.is_json else request.form
    enabled = value.get("enabled") if value else None
    if enabled not in (True, False, "true", "false", "1", "0"):
        return jsonify(error="Estado de canal inválido"), 400
    try:
        set_business_whatsapp_enabled(business_id, enabled in (True, "true", "1"))
    except ValueError as exc:
        return jsonify(error=str(exc)), 409
    return jsonify(enabled=enabled in (True, "true", "1"))


def disconnect_channel(slug=None):
    business_id, denied = _admin_business(slug)
    if denied:
        return denied
    if not valid_csrf_token(request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")):
        return jsonify(error=_INVALID_REQUEST), 400
    unsubscribed = disconnect_meta_account(business_id)
    return jsonify(status="disconnected", remote_unsubscribed=unsubscribed)


def webhook():
    if request.method == "GET":
        config = meta_configuration()
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        if (
            mode == "subscribe"
            and config["verify_token"]
            and hmac.compare_digest(token, config["verify_token"])
        ):
            return challenge, 200, {"Content-Type": "text/plain"}
        return "Forbidden", 403, {}
    raw_body = request.get_data(cache=False, as_text=False)
    if not valid_meta_signature(raw_body, request.headers.get("X-Hub-Signature-256")):
        return "Forbidden", 403, {}
    try:
        payload = json.loads(raw_body)
        if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
            return _BAD_REQUEST, 400, {}
        process_whatsapp_webhook(payload, raw_body)
    except ValueError:
        return _BAD_REQUEST, 400, {}
    return "", 200, {}


def flow_endpoint(endpoint_token: str):
    raw_body = request.get_data(cache=False, as_text=False)
    if not valid_meta_signature(raw_body, request.headers.get("X-Hub-Signature-256")):
        return "Forbidden", 403, {}
    key_record = get_flow_key_by_endpoint_token(endpoint_token)
    if key_record is None:
        return "Not Found", 404, {}
    try:
        body = json.loads(raw_body)
        if not isinstance(body, dict):
            return _BAD_REQUEST, 400, {}
    except ValueError:
        return _BAD_REQUEST, 400, {}
    try:
        private_pem = decrypt_secret(key_record["private_key_encrypted"])
        aes_key, iv, decrypted = decrypt_flow_request(private_pem, body)
    except FlowDecryptionError:
        return "Decryption Failed", 421, {}
    try:
        response_obj = handle_flow_action(int(key_record["business_id"]), decrypted)
    except FlowTokenError:
        return "Unauthorized", 401, {}
    encrypted_b64 = encrypt_flow_response(aes_key, iv, response_obj)
    return encrypted_b64, 200, {"Content-Type": "text/plain"}
