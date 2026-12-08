"""Fase 4 — Editor de identidad visual en el panel admin + vista previa.

Cubre:
- Sección editor en /b/<slug>/admin (colores, font, media, preset, locks).
- Guardar (enforce_locks=True), preset, y rechazos (config inválida, contraste).
- Vista previa: draft en sesión (nunca persistido), página shell con iframes,
  frame que renderiza landing.html con la config del draft, 404 sin draft,
  aislamiento por tenant y CSRF obligatorio.
"""

import re
import unittest
from pathlib import Path

import pytest

import app as application
from database.database import get_connection
from services import platform as platform_service
from services import visual_identity as vi

pytestmark = pytest.mark.no_pg

OWNER_EMAIL = "owner@test-av.com"
OWNER_PASSWORD = "clave-segura-123"
SLUG = "test-av-biz"


def _csrf_from(page):
    match = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    return match.group(1) if match else None


def _provision(slug=SLUG, email=OWNER_EMAIL):
    result = platform_service.provision_business("AV Biz", slug, email)
    approved = platform_service.approve_business(result["business_id"])
    token = approved["invitation_url"].rsplit("/", 1)[-1]
    platform_service.accept_invitation(result["business_id"], token, OWNER_PASSWORD)
    return result["business_id"]


@pytest.mark.usefixtures("sqlite_temp_db")
class TestAdminVisualIdentity(unittest.TestCase):
    def setUp(self):
        application.rate_limit_state.clear()
        self.client = application.app.test_client()
        self.business_id = _provision()
        page = self.client.get(f"/b/{SLUG}/login")
        csrf = _csrf_from(page)
        self.client.post(
            f"/b/{SLUG}/login",
            data={"email": OWNER_EMAIL, "password": OWNER_PASSWORD, "csrf_token": csrf},
        )

    def _admin_page(self):
        return self.client.get(f"/b/{SLUG}/admin")

    def _post(self, path, extra=None):
        page = self._admin_page()
        data = {"csrf_token": _csrf_from(page)}
        data.update(extra or {})
        return self.client.post(f"/b/{SLUG}/{path}", data=data)

    def _post_general_config(self, extra=None):
        page = self._admin_page()
        data = {
            "csrf_token": _csrf_from(page),
            "business_name": "AV Biz",
            "business_type": "Barbería",
            "business_initials": "AV",
            "business_description": "Test",
            "timezone": "UTC",
            "slot_duration": "60",
            "break_between_slots": "0",
            "notifications_enabled": "1",
            "notification_email": "",
            "primary_color": "",
            "secondary_color": "",
        }
        data.update(extra or {})
        return self.client.post(f"/b/{SLUG}/admin/configuracion", data=data)

    # ---- editor ------------------------------------------------------------

    def test_editor_section_visible(self):
        page = self._admin_page()
        self.assertEqual(page.status_code, 200)
        self.assertIn("Identidad visual", page.text)
        self.assertIn('name="page_background_color"', page.text)
        self.assertIn('name="font_family"', page.text)
        self.assertIn('name="cover_image_url"', page.text)
        self.assertIn("/admin/identidad/guardar", page.text)
        self.assertIn("/admin/identidad/preset", page.text)
        self.assertIn("/admin/identidad/preview", page.text)

    def test_editor_muestra_campo_bloqueado_deshabilitado(self):
        vi.save_locked_options(self.business_id, ["primary_color"])
        page = self._admin_page()
        matches = re.findall(r'name="primary_color"([^>]*)>', page.text)
        self.assertTrue(matches)
        self.assertTrue(
            any("disabled" in attrs for attrs in matches),
            f"ningún input primary_color está disabled: {matches}",
        )

    def test_editor_muestra_muestras_grandes_y_hex(self):
        page = self._admin_page()
        for key in (
            "primary_color",
            "secondary_color",
            "page_background_color",
            "page_text_color",
            "button_bg_color",
            "button_text_color",
        ):
            self.assertIn(f'data-vi-color-field data-key="{key}"', page.text)
        self.assertEqual(page.text.count("data-vi-color-field"), 6)
        self.assertEqual(page.text.count('class="vi-color-hex"'), 6)
        self.assertIn("vi-color-hex", page.text)
        self.assertIn("vi-swatch", page.text)

    def test_editor_muestra_paleta_completa_y_superficie_derivada(self):
        page = self._admin_page()
        for key in (
            "primary_color",
            "secondary_color",
            "page_background_color",
            "surface",
            "page_text_color",
        ):
            self.assertIn(f'data-vi-palette-item="{key}"', page.text)
        self.assertIn("Superficie", page.text)
        self.assertIn("Derivado", page.text)

    def test_presets_muestran_paleta_antes_de_aplicar(self):
        page = self._admin_page()
        self.assertEqual(len(re.findall(r'class="vi-preset-card"', page.text)), 8)
        self.assertIn('data-preset-name="premium"', page.text)
        self.assertIn('data-primary-color="#4C1D95"', page.text)
        self.assertIn('data-font-family="Poppins"', page.text)
        self.assertIn("Aplicar preset", page.text)

    def test_vista_previa_en_vivo_presente_y_sin_autoguardado(self):
        page = self._admin_page()
        self.assertIn("data-vi-preview", page.text)
        self.assertIn("vi-preview-button", page.text)
        self.assertIn("vi-preview-card", page.text)
        self.assertIn("vi-preview-highlight", page.text)
        self.assertIn("Se actualiza en vivo y nunca guarda cambios", page.text)

    def test_responsive_css_y_bottom_nav_no_tapan_acciones(self):
        root = Path(__file__).resolve().parent.parent
        identity_css = (root / "static" / "visual_identity.css").read_text(encoding="utf-8")
        admin_css = (root / "static" / "admin.css").read_text(encoding="utf-8")
        self.assertIn("flex: 0 0 72px", identity_css)
        self.assertIn("@media (min-width: 600px)", identity_css)
        self.assertIn("@media (max-width: 420px)", identity_css)
        self.assertIn(
            "padding-bottom: calc(var(--bottom-nav-height) + 16px + env(safe-area-inset-bottom))",
            admin_css,
        )
        page = self._admin_page()
        self.assertIn('name="viewport"', page.text)

    def test_configuracion_general_no_duplica_controles_de_color(self):
        page = self._admin_page()
        config_section = page.text.split('id="configuracion"', 1)[1].split('id="identidad"', 1)[0]
        self.assertIn('type="hidden" name="primary_color"', config_section)
        self.assertIn('type="hidden" name="secondary_color"', config_section)
        self.assertNotIn('type="color" name="primary_color"', config_section)
        self.assertNotIn('name="logo_url"', config_section)
        self.assertIn('href="#identidad"', config_section)

    def test_configuracion_general_conserva_logo_de_identidad(self):
        self._post("admin/identidad/guardar", {"logo_url": "/media/x/logo.png"})

        resp = self._post_general_config({"slot_duration": "30"})

        self.assertEqual(resp.status_code, 302)
        location = resp.headers["Location"]
        self.assertIn("config_message=", location)
        self.assertNotIn("config_error=", location)
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["logo_url"], "/media/x/logo.png")
        c = get_connection()
        try:
            row = c.execute(
                "SELECT logo_url, slot_duration FROM business_settings WHERE business_id = ?",
                (self.business_id,),
            ).fetchone()
        finally:
            c.close()
        self.assertEqual(row["logo_url"], "/media/x/logo.png")
        self.assertEqual(row["slot_duration"], 30)

    def test_guardar_identidad_no_cambia_slot_duration(self):
        before = get_connection()
        try:
            slot_before = before.execute(
                "SELECT slot_duration FROM business_settings WHERE business_id = ?",
                (self.business_id,),
            ).fetchone()["slot_duration"]
        finally:
            before.close()

        self._post("admin/identidad/guardar", {"logo_url": "/media/x/logo.png"})

        after = get_connection()
        try:
            slot_after = after.execute(
                "SELECT slot_duration FROM business_settings WHERE business_id = ?",
                (self.business_id,),
            ).fetchone()["slot_duration"]
        finally:
            after.close()
        self.assertEqual(slot_after, slot_before)

    def test_guardar_identidad_acepta_url_https(self):
        resp = self._post("admin/identidad/guardar", {"logo_url": "https://example.com/logo.png"})

        self.assertEqual(resp.status_code, 302)
        self.assertIn("identidad_message=", resp.headers["Location"])
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["logo_url"], "https://example.com/logo.png")

    def test_guardar_identidad_rechaza_esquema_invalido(self):
        resp = self._post("admin/identidad/guardar", {"logo_url": "ftp://example.com/logo.png"})

        self.assertEqual(resp.status_code, 302)
        self.assertIn("identidad_error=", resp.headers["Location"])
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["logo_url"], "")

    def test_configuracion_general_no_pisa_colores_de_identidad(self):
        vi.save_identity(
            self.business_id, {"primary_color": "#0F766E", "secondary_color": "#134E4A"}
        )
        resp = self._post_general_config({"primary_color": "#AA0000", "secondary_color": "#111111"})
        self.assertEqual(resp.status_code, 302)
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["primary_color"], "#0F766E")
        self.assertEqual(config["secondary_color"], "#134E4A")
        c = get_connection()
        try:
            row = c.execute(
                "SELECT primary_color, secondary_color FROM business_settings WHERE business_id = ?",
                (self.business_id,),
            ).fetchone()
        finally:
            c.close()
        self.assertEqual(row["primary_color"], "#0F766E")
        self.assertEqual(row["secondary_color"], "#134E4A")

    # ---- guardar -----------------------------------------------------------

    def test_guardar_persiste(self):
        resp = self._post(
            "admin/identidad/guardar",
            {
                "primary_color": "#0F766E",
                "page_background_color": "#F0FDFA",
                "page_text_color": "#134E4A",
                "font_family": "Work Sans",
                "logo_url": "/media/x/logo.png",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("identidad_message=", resp.headers["Location"])
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["primary_color"], "#0F766E")
        self.assertEqual(config["logo_url"], "/media/x/logo.png")

    def test_guardar_espeja_a_business_settings(self):
        self._post("admin/identidad/guardar", {"primary_color": "#0F766E"})
        c = get_connection()
        try:
            row = c.execute(
                "SELECT primary_color FROM business_settings WHERE business_id = ?",
                (self.business_id,),
            ).fetchone()
        finally:
            c.close()
        self.assertEqual(row["primary_color"], "#0F766E")

    def test_guardar_respeta_locks(self):
        vi.save_locked_options(self.business_id, ["primary_color"])
        resp = self._post("admin/identidad/guardar", {"primary_color": "#AA0000"})
        self.assertEqual(resp.status_code, 302)
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["primary_color"], "#1463FF")

    def test_guardar_contraste_rechazado(self):
        resp = self._post(
            "admin/identidad/guardar",
            {"page_text_color": "#777777", "page_background_color": "#888888"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("identidad_error=", resp.headers["Location"])
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["page_text_color"], "#102A56")

    # ---- preset ------------------------------------------------------------

    def test_preset_aplica_y_conserva_logo(self):
        self._post("admin/identidad/guardar", {"logo_url": "/media/x/logo.png"})
        resp = self._post("admin/identidad/preset", {"theme_preset": "premium"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("identidad_message=", resp.headers["Location"])
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["theme_preset"], "premium")
        self.assertEqual(config["primary_color"], "#4C1D95")
        self.assertEqual(config["logo_url"], "/media/x/logo.png")

    def test_preset_respeta_locks(self):
        vi.save_locked_options(self.business_id, ["primary_color"])
        resp = self._post("admin/identidad/preset", {"theme_preset": "premium"})
        self.assertEqual(resp.status_code, 302)
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["theme_preset"], "premium")
        self.assertEqual(config["primary_color"], "#1463FF")

    # ---- vista previa ------------------------------------------------------

    def _preview_post(self, extra=None):
        return self._post("admin/identidad/preview", extra or {})

    def test_preview_crea_draft_y_frame_renderiza_landing(self):
        resp = self._preview_post({"primary_color": "#0F766E", "font_family": "Work Sans"})
        self.assertEqual(resp.status_code, 302)
        location = resp.headers["Location"]
        self.assertIn("/admin/identidad/preview", location)
        self.assertNotIn("guardar", location)

        # El draft no se persiste.
        config, _locked = vi.load_identity(self.business_id)
        self.assertEqual(config["primary_color"], "#1463FF")

        shell = self.client.get(location)
        self.assertEqual(shell.status_code, 200)
        self.assertIn("Vista previa", shell.text)
        self.assertIn("/admin/identidad/preview-frame", shell.text)

        frame = self.client.get(f"/b/{SLUG}/admin/identidad/preview-frame")
        self.assertEqual(frame.status_code, 200)
        # La landing renderizada usa el color del draft.
        self.assertIn("--primary: #0F766E".lower(), frame.text.lower())

    def test_preview_config_invalida_no_crea_draft(self):
        resp = self._preview_post({"logo_url": "no-es-url"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("identidad_error=", resp.headers["Location"])
        frame = self.client.get(f"/b/{SLUG}/admin/identidad/preview-frame")
        self.assertEqual(frame.status_code, 404)

    def test_preview_sin_draft_frame_404_y_pagina_redirige(self):
        frame = self.client.get(f"/b/{SLUG}/admin/identidad/preview-frame")
        self.assertEqual(frame.status_code, 404)
        page = self.client.get(f"/b/{SLUG}/admin/identidad/preview")
        self.assertEqual(page.status_code, 302)
        self.assertIn("/admin", page.headers["Location"])

    def test_draft_aislado_por_tenant(self):
        other_id = _provision(slug="test-av-other", email="owner2@test-av.com")
        with self.client.session_transaction() as sess:
            sess["visual_draft"] = {"business_id": other_id, "config": {"primary_color": "#123456"}}
        frame = self.client.get(f"/b/{SLUG}/admin/identidad/preview-frame")
        self.assertEqual(frame.status_code, 404)

    def test_colores_aislados_por_negocio(self):
        vi.save_identity(self.business_id, {"primary_color": "#0F766E"})
        other_id = _provision(slug="test-av-colors", email="owner3@test-av.com")
        own, _ = vi.load_identity(self.business_id)
        other, _ = vi.load_identity(other_id)
        self.assertEqual(own["primary_color"], "#0F766E")
        self.assertEqual(other["primary_color"], "#1463FF")

    # ---- seguridad ---------------------------------------------------------

    def test_posts_requieren_csrf(self):
        for path in (
            "admin/identidad/guardar",
            "admin/identidad/preset",
            "admin/identidad/preview",
        ):
            resp = self.client.post(f"/b/{SLUG}/{path}", data={"primary_color": "#1463FF"})
            self.assertEqual(resp.status_code, 400, path)

    def test_anonimo_redirige_a_login(self):
        with self.client.session_transaction() as sess:
            sess.clear()
        for path in ("admin/identidad/preview", "admin/identidad/preview-frame"):
            resp = self.client.get(f"/b/{SLUG}/{path}")
            self.assertEqual(resp.status_code, 302)
            self.assertIn("/login", resp.headers.get("Location", ""))
