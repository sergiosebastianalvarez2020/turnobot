"""Exercise password recovery entry and return links with the real local app."""

from collections.abc import Iterator
from subprocess import TimeoutExpired

import pytest
from playwright.sync_api import expect, sync_playwright

from tests.visual.test_admin_responsive import _start_flask_app

pytestmark = pytest.mark.no_pg


@pytest.fixture(scope="module")
def recovery_server() -> Iterator[str]:
    process, temporary_directory, base_url = _start_flask_app()
    try:
        yield base_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        temporary_directory.cleanup()


@pytest.mark.parametrize("width,height", [(320, 568), (390, 844), (1366, 900)])
@pytest.mark.parametrize("login_path", ["/login", "/b/el-corte/login", "/superadmin/login"])
def test_recovery_entry_and_explicit_login_returns(
    recovery_server: str, width: int, height: int, login_path: str
) -> None:
    """Real clicks reach /forgot and the appropriate explicit return, including mobile."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(
            viewport={"width": width, "height": height},
            is_mobile=width < 600,
            has_touch=width < 600,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(type(error).__name__))
        response = page.goto(recovery_server + login_path)
        assert response is not None
        assert response.status == 200
        recovery = page.get_by_role("link", name="¿Olvidaste tu contraseña?", exact=True)
        expect(recovery).to_have_attribute("href", "/forgot")
        assert recovery.evaluate("link => link.previousElementSibling.tagName") == "FORM"
        expect(page.locator('form input[name="csrf_token"]')).to_have_count(1)
        recovery.scroll_into_view_if_needed()
        box = recovery.bounding_box()
        assert box is not None
        assert box["height"] >= 44
        assert recovery.evaluate(
            "link => {const r=link.getBoundingClientRect(); return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2) === link}"
        )
        recovery.focus()
        expect(recovery).to_be_focused()
        recovery.click()
        expect(page).to_have_url(recovery_server + "/forgot")
        expect(page.get_by_role("heading", name="Recuperar contraseña")).to_be_visible()
        expect(page.locator('form[method="POST"] input[name="csrf_token"]')).to_have_count(1)
        expect(page.locator('input[name="email"]')).to_be_editable()

        is_superadmin = login_path == "/superadmin/login"
        return_name = (
            "Volver al acceso de superadministrador"
            if is_superadmin
            else "Volver al inicio de sesión"
        )
        destination = "/superadmin/login" if is_superadmin else "/login"
        back = page.get_by_role("link", name=return_name, exact=True)
        expect(back).to_have_attribute("href", destination)
        back.click()
        expect(page).to_have_url(recovery_server + destination)
        expect(page.locator('input[autocomplete="current-password"]')).to_be_visible()

        # The existing generic confirmation page must retain both return options.
        page.goto(recovery_server + "/forgot?sent=1")
        expect(page.locator('form input[name="email"]')).to_have_count(0)
        page.get_by_role("link", name=return_name, exact=True).click()
        expect(page).to_have_url(recovery_server + destination)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert not errors
        browser.close()
