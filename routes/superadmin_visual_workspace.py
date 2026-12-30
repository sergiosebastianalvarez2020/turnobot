"""Platform editor and template library using the existing tenant visual model."""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from flask import abort, g, redirect, render_template, request, url_for

from application.platform import _platform_current_user
from application.themes import CONFIG_KEYS, preset_catalog
from extensions import valid_csrf_token
from routes.superadmin import _superadmin_gate
from services import business_templates, visual_editor
from services import platform as platform_service


def _actor():
    user, _ = _platform_current_user()
    if user is None:
        abort(403)
    return user


def _csrf():
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        abort(403)
    if not valid_csrf_token(request.form.get("csrf_token")):
        abort(400)


def _context(business_id=None, slug=None):
    denied = _superadmin_gate()
    if denied:
        return None, None, denied
    if slug is not None:
        delegated = getattr(g, "delegated_management", None)
        business = getattr(g, "current_business", None)
        if delegated is None or business is None or business["slug"] != slug:
            abort(403)
        return business["id"], business, None
    business = platform_service.get_business_by_id_platform(business_id)
    if business is None:
        abort(404)
    return business_id, business, None


def _editor_url(business_id, slug=None, **params):
    endpoint = "delegated_visual_workspace" if slug else "superadmin_visual_workspace"
    return url_for(endpoint, slug=slug, business_id=business_id, **params)


def _error_url(business_id, slug, message):
    return _editor_url(business_id, slug) + "?error=" + quote(message)


def editor(business_id=None, slug=None):
    business_id, business, denied = _context(business_id, slug)
    if denied:
        return denied
    state = visual_editor.load(business_id)
    return render_template(
        "superadmin_visual_workspace.html",
        business=business,
        state=state,
        visual=(state["draft"] or {}).get("visual", state["visual"]),
        presentation=(state["draft"] or {}).get("presentation", state["presentation"]),
        visual_keys=CONFIG_KEYS,
        presentation_keys=visual_editor.PRESENTATION_LIMITS,
        presets=preset_catalog(),
        delegated=slug is not None,
        slug=slug,
        error=request.args.get("error", ""),
        message=request.args.get("message", ""),
    )


def save_draft(business_id=None, slug=None):
    business_id, _, denied = _context(business_id, slug)
    if denied:
        return denied
    _csrf()
    try:
        visual_editor.save_draft(
            business_id,
            {key: request.form.get(key, "") for key in CONFIG_KEYS},
            {key: request.form.get(key, "") for key in visual_editor.PRESENTATION_LIMITS},
            _actor(),
        )
    except visual_editor.VisualEditorError as exc:
        return redirect(_error_url(business_id, slug, str(exc)))
    return redirect(
        _editor_url(business_id, slug, message="Borrador guardado. La página pública no cambió.")
    )


def publish(business_id=None, slug=None):
    business_id, _, denied = _context(business_id, slug)
    if denied:
        return denied
    _csrf()
    if request.form.get("confirm") != "on":
        abort(400)
    try:
        version = visual_editor.publish(
            business_id, _actor(), override_locked=request.form.get("override_locked") == "on"
        )
    except visual_editor.VisualEditorError as exc:
        return redirect(_error_url(business_id, slug, str(exc)))
    return redirect(_editor_url(business_id, slug, message=f"Versión {version} publicada."))


def discard(business_id=None, slug=None):
    business_id, _, denied = _context(business_id, slug)
    if denied:
        return denied
    _csrf()
    visual_editor.discard(business_id, _actor())
    return redirect(_editor_url(business_id, slug, message="Borrador descartado."))


def restore(business_id=None, version=None, slug=None):
    business_id, _, denied = _context(business_id, slug)
    if denied:
        return denied
    _csrf()
    try:
        visual_editor.restore_to_draft(business_id, version, _actor())
    except visual_editor.VisualEditorError as exc:
        return redirect(_error_url(business_id, slug, str(exc)))
    return redirect(
        _editor_url(
            business_id, slug, message="Versión restaurada como borrador. Revisá y publicá."
        )
    )


def preview(business_id=None, slug=None):
    business_id, business, denied = _context(business_id, slug)
    if denied:
        return denied
    state = visual_editor.load(business_id)
    draft = state["draft"]
    if draft is None:
        abort(404)
    from application.frontend import build_public_frontend_config
    from database.database import get_active_services_scoped, get_business_settings_scoped

    settings = dict(get_business_settings_scoped(business_id))
    visual = draft["visual"]
    settings.update(
        {key: visual.get(key, "") for key in ("primary_color", "secondary_color", "logo_url")}
    )
    settings.update(
        {
            "visual_identity": visual,
            "public_presentation": draft["presentation"],
            "page_background_color": visual.get("page_background_color"),
            "page_text_color": visual.get("page_text_color"),
            "font_family": visual.get("font_family"),
        }
    )
    response = render_template(
        "landing.html",
        business=business,
        services=get_active_services_scoped(business_id),
        api_prefix=f"/b/{business['slug']}",
        public_frontend_config=build_public_frontend_config(settings),
    )
    return response, 200, {"Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN"}


def library(slug=None):
    denied = _superadmin_gate()
    if denied:
        return denied
    business = getattr(g, "current_business", None) if slug else None
    if slug and (getattr(g, "delegated_management", None) is None or business is None):
        abort(403)
    requested_business_id = request.args.get("business_id", "")
    if not slug and requested_business_id.isdecimal():
        business = platform_service.get_business_by_id_platform(int(requested_business_id))
        if business is None:
            abort(404)
    return render_template(
        "superadmin_templates.html",
        templates=business_templates.list_templates(),
        categories=business_templates.CATEGORIES,
        business=business,
        slug=slug,
        message=request.args.get("message", ""),
        error=request.args.get("error", ""),
    )


def template_detail(template_id):
    denied = _superadmin_gate()
    if denied:
        return denied
    try:
        template = business_templates.get_template(template_id, include_archived=True)
    except business_templates.TemplateError:
        abort(404)
    return render_template(
        "superadmin_template_detail.html",
        template=template,
        categories=business_templates.CATEGORIES,
        presets=preset_catalog(),
        error=request.args.get("error", ""),
    )


def _template_payload():
    services = []
    for line in request.form.get("services_text", "").splitlines():
        if line.strip():
            parts = [part.strip() for part in line.split("|", 2)]
            if len(parts) < 2:
                raise business_templates.TemplateError(
                    "Cada servicio requiere nombre | duración | descripción."
                )
            services.append(
                {
                    "name": parts[0],
                    "duration": parts[1],
                    "description": parts[2] if len(parts) > 2 else "",
                }
            )
    resources = [
        {"name": name.strip()}
        for name in request.form.get("resources_text", "").splitlines()
        if name.strip()
    ]
    try:
        hours = json.loads(request.form.get("hours_json", "[]"))
    except ValueError as exc:
        raise business_templates.TemplateError("Los horarios JSON no son válidos.") from exc
    preset = request.form.get("theme_preset", "moderno")
    visual = next((item for item in preset_catalog() if item["theme_preset"] == preset), None)
    if visual is None:
        raise business_templates.TemplateError("El estilo no es válido.")
    visual = dict(visual)
    for key in (
        "primary_color",
        "secondary_color",
        "page_background_color",
        "page_text_color",
        "button_bg_color",
        "button_text_color",
        "font_family",
        "header_overlay_opacity",
    ):
        if request.form.get(key):
            visual[key] = request.form[key]
    return {
        "visual": visual,
        "texts": {
            "welcome_title": request.form.get("welcome_title", ""),
            "welcome_description": request.form.get("welcome_description", ""),
            "cta_label": request.form.get("cta_label", ""),
        },
        "services": services,
        "resources": resources,
        "hours": hours,
        "rules": {
            "slot_duration": request.form.get("slot_duration", "60"),
            "break_between_slots": request.form.get("break_between_slots", "0"),
        },
    }


def template_save(template_id=None):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        saved_id = business_templates.save_template(
            request.form.get("name"),
            request.form.get("category"),
            _template_payload(),
            _actor(),
            template_id=template_id,
        )
    except business_templates.TemplateError as exc:
        target = (
            url_for("superadmin_template_detail", template_id=template_id)
            if template_id
            else url_for("superadmin_template_library")
        )
        return redirect(target + "?error=" + quote(str(exc)))
    return redirect(url_for("superadmin_template_detail", template_id=saved_id))


def template_starter():
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    category = request.form.get("category", "")
    try:
        payload = business_templates.starter_payload(category)
        saved_id = business_templates.save_template(category + " base", category, payload, _actor())
    except business_templates.TemplateError as exc:
        return redirect(url_for("superadmin_template_library", error=str(exc)))
    return redirect(url_for("superadmin_template_detail", template_id=saved_id))


def template_duplicate(template_id):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        new_id = business_templates.duplicate(template_id, request.form.get("name", ""), _actor())
    except business_templates.TemplateError as exc:
        return redirect(
            url_for("superadmin_template_detail", template_id=template_id, error=str(exc))
        )
    return redirect(url_for("superadmin_template_detail", template_id=new_id))


def template_archive(template_id):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        business_templates.archive(template_id, _actor())
    except business_templates.TemplateError:
        abort(404)
    return redirect(url_for("superadmin_template_library", message="Plantilla archivada."))


def template_from_business(business_id):
    denied = _superadmin_gate()
    if denied:
        return denied
    _csrf()
    try:
        template_id = business_templates.from_business(
            business_id, request.form.get("name", ""), request.form.get("category", ""), _actor()
        )
    except business_templates.TemplateError as exc:
        return redirect(
            url_for("superadmin_negocios_detalle", business_id=business_id, error=str(exc))
        )
    return redirect(url_for("superadmin_template_detail", template_id=template_id))


def template_compare(business_id=None, template_id=None, slug=None):
    business_id, business, denied = _context(business_id, slug)
    if denied:
        return denied
    try:
        comparison = business_templates.compare(business_id, template_id)
    except business_templates.TemplateError:
        abort(404)
    key = secrets.token_urlsafe(24)
    return render_template(
        "superadmin_template_compare.html",
        business=business,
        comparison=comparison,
        request_key=key,
        slug=slug,
        error=request.args.get("error", ""),
    )


def template_apply(business_id=None, template_id=None, slug=None):
    business_id, _, denied = _context(business_id, slug)
    if denied:
        return denied
    _csrf()
    key = request.form.get("request_key", "")
    if request.form.get("confirm") != "on":
        abort(400)
    try:
        business_templates.apply(
            business_id,
            template_id,
            _actor(),
            request.form.getlist("components"),
            key,
            replace_existing=request.form.get("replace_existing") == "on",
        )
    except business_templates.TemplateError as exc:
        endpoint = "delegated_template_compare" if slug else "superadmin_template_compare"
        return redirect(
            url_for(
                endpoint,
                slug=slug,
                business_id=business_id,
                template_id=template_id,
                error=str(exc),
            )
        )
    return redirect(
        _editor_url(
            business_id, slug, message="Plantilla aplicada. Revisá el borrador antes de publicar."
        )
    )


def register(app):
    platform_base = "/superadmin/negocios/<int:business_id>/visual"
    delegated_base = "/b/<slug>/admin/visual"
    editor_routes = (
        ("", "visual_workspace", editor, ["GET"]),
        ("/borrador", "visual_draft_save", save_draft, ["POST"]),
        ("/publicar", "visual_publish", publish, ["POST"]),
        ("/descartar", "visual_draft_discard", discard, ["POST"]),
        ("/restaurar/<int:version>", "visual_restore", restore, ["POST"]),
        ("/vista-previa", "visual_preview", preview, ["GET"]),
    )
    for base, prefix in ((platform_base, "superadmin_"), (delegated_base, "delegated_")):
        for suffix, name, view, methods in editor_routes:
            app.add_url_rule(base + suffix, endpoint=prefix + name, view_func=view, methods=methods)

    global_routes: tuple[tuple[str, str, Callable[..., Any], list[str]], ...] = (
        ("/superadmin/plantillas", "superadmin_template_library", library, ["GET"]),
        ("/superadmin/plantillas/base", "superadmin_template_starter", template_starter, ["POST"]),
        ("/superadmin/plantillas/guardar", "superadmin_template_save", template_save, ["POST"]),
        (
            "/superadmin/plantillas/<int:template_id>",
            "superadmin_template_detail",
            template_detail,
            ["GET"],
        ),
        (
            "/superadmin/plantillas/<int:template_id>/guardar",
            "superadmin_template_update",
            template_save,
            ["POST"],
        ),
        (
            "/superadmin/plantillas/<int:template_id>/duplicar",
            "superadmin_template_duplicate",
            template_duplicate,
            ["POST"],
        ),
        (
            "/superadmin/plantillas/<int:template_id>/archivar",
            "superadmin_template_archive",
            template_archive,
            ["POST"],
        ),
        (
            "/superadmin/negocios/<int:business_id>/plantilla/crear",
            "superadmin_template_from_business",
            template_from_business,
            ["POST"],
        ),
        ("/b/<slug>/admin/plantillas", "delegated_template_library", library, ["GET"]),
        (
            "/superadmin/negocios/<int:business_id>/plantillas/<int:template_id>",
            "superadmin_template_compare",
            template_compare,
            ["GET"],
        ),
        (
            "/superadmin/negocios/<int:business_id>/plantillas/<int:template_id>/aplicar",
            "superadmin_template_apply",
            template_apply,
            ["POST"],
        ),
        (
            "/b/<slug>/admin/plantillas/<int:template_id>",
            "delegated_template_compare",
            template_compare,
            ["GET"],
        ),
        (
            "/b/<slug>/admin/plantillas/<int:template_id>/aplicar",
            "delegated_template_apply",
            template_apply,
            ["POST"],
        ),
    )
    for path, name, view, methods in global_routes:
        app.add_url_rule(path, endpoint=name, view_func=view, methods=methods)
