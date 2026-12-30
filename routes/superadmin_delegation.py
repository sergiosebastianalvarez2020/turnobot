"""Entry, exit, and default-deny request policy for assisted management."""

from flask import abort, g, redirect, request, session, url_for

from application.platform import _platform_current_user
from extensions import valid_csrf_token
from routes.superadmin import _superadmin_gate
from services import platform_delegation

ALLOWED_ENDPOINTS = {
    "delegated_visual_workspace": frozenset({"GET"}),
    "delegated_visual_draft_save": frozenset({"POST"}),
    "delegated_visual_publish": frozenset({"POST"}),
    "delegated_visual_draft_discard": frozenset({"POST"}),
    "delegated_visual_restore": frozenset({"POST"}),
    "delegated_visual_preview": frozenset({"GET"}),
    "delegated_template_library": frozenset({"GET"}),
    "delegated_template_compare": frozenset({"GET"}),
    "delegated_template_apply": frozenset({"POST"}),
    "admin_slug": frozenset({"GET"}),
    "admin_save_service": frozenset({"POST"}),
    "admin_toggle_service": frozenset({"POST"}),
    "admin_update_business_settings": frozenset({"POST"}),
    "admin_visual_identity_save": frozenset({"POST"}),
    "admin_visual_identity_media": frozenset({"POST"}),
    "admin_visual_identity_preset": frozenset({"POST"}),
    "admin_visual_identity_preview": frozenset({"POST"}),
    "admin_visual_identity_preview_page": frozenset({"GET"}),
    "admin_visual_identity_preview_frame": frozenset({"GET"}),
    "admin_save_weekly_schedule": frozenset({"POST"}),
    "admin_recursos": frozenset({"GET"}),
    "admin_create_resource": frozenset({"POST"}),
    "admin_toggle_resource": frozenset({"POST"}),
}


def _csrf() -> None:
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        abort(403)
    if not valid_csrf_token(request.form.get("csrf_token")):
        abort(400)


def start(business_id: int):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    if session.get("delegated_token"):
        abort(409)
    user, platform_token = _platform_current_user()
    if user is None or platform_token is None:
        abort(403)
    try:
        token, slug = platform_delegation.begin(user, platform_token, business_id)
    except ValueError:
        abort(404)
    session["delegated_token"] = token
    return redirect(url_for("admin_slug", slug=slug))


def stop():
    _csrf()
    user, platform_token = _platform_current_user()
    delegation = platform_delegation.current(user, platform_token, session.get("delegated_token"))
    if delegation is None or user is None:
        session.pop("delegated_token", None)
        abort(403)
    platform_delegation.end(user, delegation)
    session.pop("delegated_token", None)
    return redirect(url_for("superadmin_negocios_detalle", business_id=delegation["business_id"]))


def _current_delegation():
    user, platform_token = _platform_current_user()
    delegation = platform_delegation.current(user, platform_token, session.get("delegated_token"))
    if delegation is None:
        session.pop("delegated_token", None)
        abort(403)
    return user, delegation


def _deny_platform_admin_access() -> None:
    user, delegation = _current_delegation()
    if user is not None:
        platform_delegation.record(
            user, delegation["business_id"], "delegation_denied", request.endpoint or ""
        )
    abort(403)


def _delegated_business_matches(delegation: dict) -> bool:
    business = getattr(g, "current_business", None)
    if business is None or business["id"] != delegation["business_id"]:
        return False
    view_args = request.view_args
    return view_args is not None and view_args.get("slug") == delegation["slug"]


def enforce():
    if not session.get("delegated_token"):
        return None
    if request.endpoint == "superadmin_delegate_start":
        abort(409)
    if request.path == "/superadmin" or request.path.startswith("/superadmin/"):
        if request.endpoint in {"superadmin_delegate_stop", "superadmin_logout"}:
            return None
        _deny_platform_admin_access()
    if request.path == "/admin" or request.path.startswith("/admin/"):
        abort(403)
    if not request.path.startswith("/b/") or "/admin" not in request.path:
        return None
    user, delegation = _current_delegation()
    g.delegated_management = delegation
    g.delegated_platform_user = user
    endpoint = request.endpoint or ""
    allowed = request.method in ALLOWED_ENDPOINTS.get(endpoint, ())
    if not _delegated_business_matches(delegation) or not allowed:
        platform_delegation.record(user, delegation["business_id"], "delegation_denied", endpoint)
        abort(403)
    if request.method == "POST":
        _csrf()
    return None


def audit_response(response):
    delegation = getattr(g, "delegated_management", None)
    user = getattr(g, "delegated_platform_user", None)
    if delegation and user and request.method == "POST":
        platform_delegation.record(
            user,
            delegation["business_id"],
            "delegation_operation",
            request.endpoint or "",
            response.status_code,
        )
    return response
