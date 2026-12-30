"""Authenticated visual and navigation regression coverage for admin agenda."""

import re
import sqlite3
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect, sync_playwright

from services.whatsapp.crypto import encrypt_secret
from tests.visual.test_admin_responsive import (
    _has_horizontal_overflow,
    _login_if_needed,
    _start_flask_app,
)

TEST_ENCRYPTION_KEY = "visual-test-key-that-is-never-used-outside-tests"
VIEWPORTS = (320, 360, 390, 412, 768, 1366)
SCREENSHOT_DIR = Path(__file__).parent / "results"


def _contrast_ratio(foreground: str, background: str) -> float:
    """Calculate WCAG 2.x contrast ratio for computed RGB colors."""

    def luminance(color: str) -> float:
        components = [float(part) for part in re.findall(r"\d+(?:\.\d+)?", color)]
        if max(components) <= 1:
            components = [component * 255 for component in components]
        values = [component / 255 for component in components[:3]]
        channels = [
            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
            for value in values
        ]
        return sum(channel * weight for channel, weight in zip(channels, (0.2126, 0.7152, 0.0722)))

    light, dark = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _clear_test_appointments(temp_dir: str | Path) -> Path:
    database_path = Path(temp_dir) / "appointments.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute("DELETE FROM appointments")
    return database_path


def _assert_nav_geometry(page: Page, width: int) -> None:
    nav = page.locator(".bottom-nav")
    if width > 768:
        expect(nav).to_be_hidden()
        assert _has_horizontal_overflow(page) is False
        return

    expect(nav).to_be_visible()
    boxes = [item.bounding_box() for item in nav.locator(".bottom-nav-item").all()]
    assert len(boxes) == 6, nav.locator(".bottom-nav-item").evaluate_all(
        "items => items.map(item => item.getAttribute('data-nav-item') || item.id)"
    )
    for box in boxes:
        assert box is not None
        assert box["height"] >= 44
        assert box["x"] >= 0
        assert box["x"] + box["width"] <= width + 1
    for current, next_item in zip(boxes, boxes[1:]):
        assert current is not None
        assert next_item is not None
        assert current["x"] + current["width"] <= next_item["x"] + 1
    assert _has_horizontal_overflow(page) is False


@pytest.mark.no_pg
def test_admin_bottom_navigation_clicks_and_agenda_layouts() -> None:
    """Each mobile item is actionable and agenda pages remain readable at target widths."""
    flask_proc, app_temp_dir, base_url = _start_flask_app()
    _clear_test_appointments(app_temp_dir.name)

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(
                viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
            )
            page_errors: list[str] = []
            console_errors: list[str] = []
            http_errors: list[str] = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.on(
                "console",
                lambda message: (
                    console_errors.append(message.text) if message.type == "error" else None
                ),
            )
            page.on(
                "response",
                lambda response: (
                    http_errors.append(f"{response.status} {response.url}")
                    if response.status >= 400
                    else None
                ),
            )
            _login_if_needed(page, base_url)

            destinations = (
                ("agenda", "/admin/agenda#citas-hoy", "Citas de hoy"),
                ("turnos", "/admin#turnos", "Próximos turnos"),
                ("clients", "/admin/metricas#clientes", "Clientes y recurrencia"),
                ("agenda-settings", "/admin/agenda", "Mi agenda y avisos"),
                ("home", "/admin", "Turnos"),
            )
            for width in VIEWPORTS:
                page.set_viewport_size({"width": width, "height": 850 if width <= 768 else 900})
                page.goto(f"{base_url}/admin")
                _assert_nav_geometry(page, width)

                if width <= 768:
                    for item, path, heading in destinations:
                        nav_link = page.locator(f'.bottom-nav [data-nav-item="{item}"]')
                        expect(nav_link).to_be_visible()
                        awaitable = page.expect_navigation(wait_until="domcontentloaded")
                        with awaitable:
                            nav_link.click()
                        assert page.url.removeprefix(base_url) == path
                        expect(
                            page.get_by_role("heading", name=heading, exact=False).first
                        ).to_be_visible()
                        assert (
                            page.locator(f'.bottom-nav [data-nav-item="{item}"]').get_attribute(
                                "aria-current"
                            )
                            == "page"
                        )
                        _assert_nav_geometry(page, width)

                    page.locator('.bottom-nav [data-nav-item="turnos"]').click()
                    expect(page.locator('.bottom-nav [data-nav-item="turnos"]')).to_have_attribute(
                        "aria-current", "page"
                    )
                    page.locator('.bottom-nav [data-nav-item="home"]').click()
                    expect(page.locator('.bottom-nav [data-nav-item="home"]')).to_have_attribute(
                        "aria-current", "page"
                    )
                    page.goto(f"{base_url}/admin/agenda")
                    page.locator('.bottom-nav [data-nav-item="agenda"]').click()
                    expect(page.locator('.bottom-nav [data-nav-item="agenda"]')).to_have_attribute(
                        "aria-current", "page"
                    )

                    more = page.locator("#bottom-nav-more")
                    more.click()
                    expect(page.locator("#sidebar")).to_have_class(re.compile(r"sidebar-open"))
                    expect(page.locator("#bottom-nav-more")).to_have_attribute(
                        "aria-expanded", "true"
                    )
                    page.keyboard.press("Escape")
                    expect(page.locator("#sidebar")).not_to_have_class(re.compile(r"sidebar-open"))
                    expect(more).to_have_attribute("aria-expanded", "false")
                    more.click()
                    page.keyboard.press("Escape")
                    expect(page.locator("#sidebar-toggle")).to_have_attribute(
                        "aria-expanded", "false"
                    )

                for route, screenshot_name in (
                    ("/admin", "admin-home"),
                    ("/admin/agenda", "admin-agenda"),
                    ("/admin/agenda/configuracion", "admin-agenda-config"),
                ):
                    page.goto(f"{base_url}{route}")
                    _assert_nav_geometry(page, width)
                    if route != "/admin":
                        expect(page.locator(".topbar h2")).to_be_visible()
                        color_data = page.locator(
                            ".settings-card .section-header h3"
                        ).first.evaluate(
                            "element => ({color:getComputedStyle(element).color, background:getComputedStyle(element.closest('.settings-card')).backgroundColor})"
                        )
                        assert _contrast_ratio(color_data["color"], color_data["background"]) >= 4.5
                        paragraph_colors = page.locator(".settings-card p").first.evaluate(
                            "element => ({color:getComputedStyle(element).color, background:getComputedStyle(element.closest('.settings-card')).backgroundColor})"
                        )
                        assert (
                            _contrast_ratio(
                                paragraph_colors["color"], paragraph_colors["background"]
                            )
                            >= 4.5
                        )
                        if route.endswith("/configuracion"):
                            columns = page.locator(".agenda-report-grid").evaluate(
                                "element => getComputedStyle(element).gridTemplateColumns.split(' ').length"
                            )
                            assert columns == (1 if width <= 600 else 2)
                    if width <= 768:
                        nav_colors = page.locator(".bottom-nav").evaluate(
                            "nav => ({background:getComputedStyle(nav).backgroundColor, colors:[...nav.querySelectorAll('.bottom-nav-item')].map(item=>getComputedStyle(item).color)})"
                        )
                        assert all(
                            _contrast_ratio(color, nav_colors["background"]) >= 4.5
                            for color in nav_colors["colors"]
                        )
                    if width in (360, 390):
                        SCREENSHOT_DIR.mkdir(exist_ok=True)
                        page.screenshot(
                            path=SCREENSHOT_DIR / f"after-{width}-{screenshot_name}.png"
                        )
                if width == 1366:
                    page.locator(".sidebar .nav-item", has_text="Mi agenda y avisos").click()
                    assert page.url.removeprefix(base_url) == "/admin/agenda"
                    expect(page.locator(".bottom-nav")).to_be_hidden()

            assert not page_errors, f"JavaScript errors: {page_errors}"
            assert not http_errors, f"HTTP errors: {http_errors}"
            assert not console_errors, f"Console errors: {console_errors}"
            browser.close()
    finally:
        if flask_proc.poll() is None:
            flask_proc.terminate()
        try:
            flask_proc.wait(timeout=5)
        except Exception:
            flask_proc.kill()
            flask_proc.wait(timeout=5)
        app_temp_dir.cleanup()


@pytest.mark.no_pg
def test_google_calendar_mode_resource_states_and_report_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mode selection, resource visibility, and report inputs stay usable on mobile."""
    flask_proc, app_temp_dir, base_url = _start_flask_app(test_encryption_key=TEST_ENCRYPTION_KEY)
    database_path = _clear_test_appointments(app_temp_dir.name)
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", TEST_ENCRYPTION_KEY)
    token_ciphertext = encrypt_secret("test-only-calendar-access-token")

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(
                viewport={"width": 360, "height": 800}, is_mobile=True, has_touch=True
            )
            _login_if_needed(page, base_url)
            page.goto(f"{base_url}/admin/agenda/configuracion")
            expect(page.locator(".channels-list .agenda-channel-row")).to_have_count(3)
            expect(page.locator(".channels-list")).to_contain_text("Inactivo")
            expect(page.locator(".channels-list")).to_contain_text("Correo electrónico")
            expect(page.locator(".google-calendar-card [role='alert']")).to_be_visible()
            expect(
                page.locator(".google-calendar-card").get_by_role(
                    "button", name="Guardar modalidad"
                )
            ).to_have_count(0)

            connection = sqlite3.connect(database_path)
            try:
                connection.execute(
                    """INSERT INTO google_calendar_connections
                       (business_id, google_calendar_id, access_token_encrypted, generation, sync_enabled)
                       VALUES (1, 'primary', ?, 'visual-test-generation', 1)""",
                    (token_ciphertext,),
                )
                connection.commit()
            finally:
                connection.close()
            page.goto(f"{base_url}/admin/agenda/configuracion")
            expect(page.locator(".google-calendar-card")).to_contain_text("Sincronización activa")

            hybrid = page.locator('input[name="mode"][value="hybrid"]')
            expect(hybrid).to_be_disabled()
            resources_link = page.get_by_role("link", name="Configuración de recursos")
            expect(resources_link).to_be_visible()
            resources_link.click()
            assert page.url.removeprefix(base_url) == "/admin#recursos"
            expect(page.locator("#recursos h3")).to_contain_text("Recursos")

            connection = sqlite3.connect(database_path)
            try:
                connection.execute(
                    "INSERT INTO resources (business_id, name, active) VALUES (1, 'Recurso de prueba', 1)"
                )
                connection.commit()
            finally:
                connection.close()
            page.goto(f"{base_url}/admin/agenda/configuracion")
            hybrid = page.locator('input[name="mode"][value="hybrid"]')
            expect(hybrid).to_be_enabled()
            resource_field = page.locator("#calendar-resource-field")
            expect(resource_field).to_be_hidden()
            page.locator('input[name="mode"][value="hybrid"]').check()
            expect(resource_field).to_be_visible()
            expect(
                page.locator("#calendar-resource option").filter(has_text="Recurso de prueba")
            ).to_have_count(1)
            page.locator('input[name="mode"][value="basic"]').check()
            expect(resource_field).to_be_hidden()
            page.locator('input[name="mode"][value="hybrid"]').check()
            expect(resource_field).to_be_visible()
            resource_id = page.locator(
                "#calendar-resource option", has_text="Recurso de prueba"
            ).get_attribute("value")
            page.locator("#calendar-resource").select_option(resource_id)
            page.get_by_role("button", name="Guardar modalidad").click()
            expect(page.locator(".agenda-flash-message")).to_contain_text(
                "Modalidad de calendario guardada."
            )
            expect(page.locator(".google-calendar-card")).to_contain_text(
                "Recurso asociado: Recurso de prueba"
            )

            report_form = page.locator("#reports-form")
            for field in (
                "report-type",
                "report-frequency",
                "report-delivery-time",
                "report-timezone",
                "report-email",
                "report-whatsapp",
            ):
                control = page.locator(f"#{field}")
                expect(control).to_be_visible()
                label = page.locator(f"label[for='{field}']")
                expect(label).to_be_visible()
                box = control.bounding_box()
                assert box is not None
                assert box["width"] > 0
                assert box["x"] + box["width"] <= 360
            expect(report_form.get_by_role("button", name="Guardar reportes")).to_be_visible()
            switch_style = report_form.locator("#report-enabled").evaluate(
                "element => ({width:parseFloat(getComputedStyle(element).width), radius:getComputedStyle(element).borderRadius})"
            )
            assert switch_style["width"] >= 44
            assert switch_style["radius"] == "999px"
            report_form.locator("[name='frequency']").select_option("weekly")
            report_form.locator("[name='delivery_time']").fill("10:15")
            report_form.locator("[name='timezone']").fill("America/Argentina/Buenos_Aires")
            report_form.locator("[name='recipient_email']").fill("owner@test.local")
            report_form.locator("[name='enabled']").check()
            report_form.get_by_role("button", name="Guardar reportes").click()
            expect(page.locator(".agenda-flash-message")).to_contain_text(
                "Preferencias de reportes guardadas."
            )
            connection = sqlite3.connect(database_path)
            try:
                connection.execute(
                    "UPDATE business_settings SET primary_color = ? WHERE business_id = 1",
                    ("#4F46E5",),
                )
                connection.commit()
            finally:
                connection.close()
            page.goto(f"{base_url}/admin/agenda/configuracion")
            custom_primary = page.locator("body").evaluate(
                "element => getComputedStyle(element).getPropertyValue('--tb-primary').trim()"
            )
            assert custom_primary == "#4F46E5"
            selected_mode_border = (
                page.locator(".calendar-mode-option")
                .filter(has=page.locator('input[name="mode"][value="hybrid"]:checked'))
                .evaluate("element => getComputedStyle(element).borderTopColor")
            )
            assert _contrast_ratio(selected_mode_border, "rgb(255, 255, 255)") >= 3
            assert _has_horizontal_overflow(page) is False
            browser.close()
    finally:
        if flask_proc.poll() is None:
            flask_proc.terminate()
        try:
            flask_proc.wait(timeout=5)
        except Exception:
            flask_proc.kill()
            flask_proc.wait(timeout=5)
        app_temp_dir.cleanup()
