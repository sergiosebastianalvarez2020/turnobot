"""Real HTTPS browser authentication, persistence and private management (synthetic DB)."""

from contextlib import contextmanager
from pathlib import Path
from threading import Thread

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

import app as application
from tests.test_persistent_identity import db_connect, identity_env  # noqa: F401

pytestmark = pytest.mark.no_pg


@contextmanager
def https_server(app, port=0):
    server = make_server("127.0.0.1", port, app, threaded=True, ssl_context="adhoc")
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"https://127.0.0.1:{server.server_port}", server.server_port
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [375, 768, 1440])
def test_identity_survives_browser_and_server_restart(identity_env, width, tmp_path):  # noqa:F811
    from application import create_app

    with sync_playwright() as p, https_server(application.app) as (base, port):
        browser = p.chromium.launch()
        context = browser.new_context(
            ignore_https_errors=True, viewport={"width": width, "height": 900}
        )
        # No external providers, CDNs or notifications participate in this test.
        context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(base + "/") else route.abort()
            ),
        )
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base + "/b/identity/cliente")
        page.locator('select[name="channel"]').select_option("email")
        page.locator('input[name="destination"]').fill("synthetic@example.test")
        page.locator('input[name="display_name"]').fill("Cliente de prueba")
        page.locator("#rememberCustomerDevice").check()
        page.get_by_role("button", name="Enviar código").click()
        expect(page.locator("[data-customer-status]")).to_contain_text("enviado")
        page.locator('input[name="code"]').fill(identity_env.captured["code"])
        page.locator('input[name="consent"]').check()
        page.get_by_role("button", name="Confirmar identidad").click()
        expect(page.locator("[data-customer-greeting]")).to_contain_text("Cliente de prueba")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        cookies = {cookie["name"]: cookie for cookie in context.cookies()}
        for name in ["tb_customer_session", "tb_customer_device"]:
            assert (
                cookies[name]["secure"]
                and cookies[name]["httpOnly"]
                and cookies[name]["expires"] > 0
            )
        assert "tb_customer_session=" not in page.evaluate("document.cookie")

        # First booking consumes OTP in the same transaction as the appointment/legal record.
        def reserve(hour):
            return page.evaluate(
                """async hour => {
                const csrf = window.customerIdentityHeaders();
                const response = await fetch('/b/identity/api/reservar', {
                    method:'POST',headers:{'Content-Type':'application/json',...csrf},
                    body:JSON.stringify({nombre:'Cliente de prueba',telefono:'3838439222',email:'synthetic@example.test',servicio:'Consulta',fecha:'2031-02-05',hora:hour,terms_accepted:true,terms_version:'2026-12-26',idempotency_key:'browser-'+hour})});
                return {status:response.status,body:await response.json()};
            }""",
                hour,
            )

        first = reserve("09:00")
        assert first["status"] == 201, first
        state = context.storage_state()
        context.close()
        # A fresh context has no identity; restored persistent cookies do.
        fresh = browser.new_context(ignore_https_errors=True)
        assert not fresh.request.get(base + "/b/identity/cliente/identidad").json()["authenticated"]
        fresh.close()
        context = browser.new_context(
            ignore_https_errors=True, storage_state=state, viewport={"width": width, "height": 900}
        )
        page = context.new_page()
        page.goto(base + "/b/identity/cliente")
        expect(page.locator("[data-customer-greeting]")).to_contain_text("Cliente de prueba")
        second = reserve("10:00")
        assert second["status"] == 201, second
        expect(page.locator("[data-customer-appointments]")).to_contain_text("Consulta")
        page.add_script_tag(
            path=str(Path(__file__).resolve().parents[2] / "static/vendor/axe.min.js")
        )
        violations = page.evaluate(
            "async()=> (await axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})).violations"
        )
        assert not violations, [(v["id"], v["impact"]) for v in violations]
        assert not errors
        page.goto(base + "/b/identity/reservar")
        expect(page.locator("#email")).to_have_value("synthetic@example.test")
        expect(page.locator("#email")).to_have_attribute("readonly", "")
        expect(page.locator("#otpBox")).to_be_hidden()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        state = context.storage_state()
        context.close()
        browser.close()

    # New Flask instance + HTTP server: DB hashes, not process memory, authenticate.
    with https_server(create_app(), port) as (base, _), sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(ignore_https_errors=True, storage_state=state)
        page = context.new_page()
        page.goto(base + "/b/identity/cliente")
        expect(page.locator("[data-customer-greeting]")).to_contain_text("Cliente de prueba")
        page.get_by_role("button", name="Cancelar", exact=True).first.click()
        expect(page.locator("[data-customer-confirmation]")).to_be_visible()
        page.get_by_role("button", name="Confirmar", exact=True).click()
        expect(page.locator("[data-customer-appointments]")).to_contain_text("cancelled")
        page.get_by_role("button", name="Usar otra identidad").click()
        expect(page.locator("[data-customer-login]")).to_be_visible()
        assert not context.request.get(base + "/b/identity/cliente/identidad").json()[
            "authenticated"
        ]
        browser.close()


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [375, 1440])
def test_superadmin_identity_limits_are_responsive_and_persist(identity_env, width, monkeypatch):  # noqa:F811
    from services import platform
    from services.identity import config

    assert platform.create_superadmin(
        "browser-admin@example.test", "synthetic-browser-password-123"
    )["success"]
    for key, value in [
        ("SMTP_HOST", "smtp.example.test"),
        ("SMTP_USER", "synthetic@example.test"),
        ("SMTP_PASSWORD", "synthetic-not-a-real-credential"),
    ]:
        monkeypatch.setenv(key, value)
    with https_server(application.app) as (base, _), sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/superadmin/login")
        page.locator('input[name="email"]').fill("browser-admin@example.test")
        page.locator('input[name="password"]').fill("synthetic-browser-password-123")
        page.locator('button[type="submit"]').click()
        page.goto(base + "/superadmin/clientes")
        expect(page.get_by_role("heading", name="Identidad de clientes")).to_be_visible()
        limit = page.locator('input[name="absolute_days"]')
        limit.fill("91")
        assert not limit.evaluate("input=>input.checkValidity()")
        limit.fill("90")
        page.locator('input[name="idle_days"]').fill("29")
        page.get_by_role("button", name="Guardar límites").click()
        expect(page.locator('input[name="idle_days"]')).to_have_value("29")
        assert config.load()["idle_days"] == 29
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        browser.close()
