"""Real HTTPS browser authentication, persistence and private management (synthetic DB)."""

import os
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

import app as application
from services import appointments as appointment_service
from services.identity import sessions
from tests.test_persistent_identity import (  # noqa: F401
    ORIGIN,
    booking,
    db_connect,
    identity_env,
    login,
)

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
@pytest.mark.parametrize("width", [375, 1440], ids=["mobile", "desktop"])
def test_public_chat_and_inline_booking_send_bound_customer_csrf(
    identity_env,  # noqa: F811
    width,
    monkeypatch,
):
    env = identity_env
    login(env)
    booked = booking(env)
    assert booked.status_code == 201
    owned_id = booked.json["appointment_id"]
    with closing(env.connect()) as db:
        (customer_id,) = db.execute(
            "SELECT customer_id FROM appointments WHERE id=?", (owned_id,)
        ).fetchone()
        other_customer = db.execute(
            "INSERT INTO customers(public_id,display_name) VALUES ('other-chat-customer','Otro cliente')"
        ).lastrowid
        db.executemany(
            """INSERT INTO appointments(business_id,customer_id,customer_name,service,
                   appointment_date,appointment_time,appointment_end,duration)
               VALUES (?,?,?,?,'2031-02-05',?,?,30)""",
            [
                (env.bid, other_customer, "Otro cliente", "Turno ajeno", "10:00", "10:30"),
                (env.other, customer_id, "Cliente Sintético", "Otro comercio", "11:00", "11:30"),
            ],
        )
        db.commit()
    model = Mock(side_effect=AssertionError("Private appointments must stay local"))
    monkeypatch.setattr(application, "ask_ai", model)

    with sync_playwright() as p, https_server(application.app) as (base, _):
        browser = p.chromium.launch()
        context = browser.new_context(
            ignore_https_errors=True,
            viewport={"width": width, "height": 900},
            is_mobile=width == 375,
            has_touch=width == 375,
        )
        context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(base + "/") else route.abort()
            ),
        )
        domain = ORIGIN.removeprefix("https://")
        for name in (sessions.SESSION_COOKIE, sessions.DEVICE_COOKIE, sessions.CSRF_COOKIE):
            cookie = env.client.get_cookie(name, domain=domain)
            assert cookie is not None
            context.add_cookies(
                [
                    {
                        "name": name,
                        "value": cookie.value,
                        "url": base,
                        "secure": True,
                        "httpOnly": cookie.http_only,
                    }
                ]
            )
        csrf = env.client.get_cookie(sessions.CSRF_COOKIE, domain=domain)
        assert csrf is not None
        chat_url = base + "/b/identity/chat"
        message = "Mostrame mis turnos"

        page = context.new_page()
        page.goto(base + "/b/identity")
        expect(page.locator("[data-customer-greeting]")).to_contain_text("Cliente Sintético")
        page.locator("#message").fill(message)
        with page.expect_response(lambda response: response.url == chat_url) as pending:
            page.locator("#send").click()
        response = pending.value
        assert response.request.method == "POST"
        assert response.request.header_value("origin") == base
        matches_csrf = response.request.header_value("x-customer-csrf") == csrf.value
        assert matches_csrf, "The chat POST must send the session's bound CSRF nonce"
        assert response.ok and response.json()["success"]
        reply = response.json()["response"]
        assert f"Turno {owned_id}: Consulta" in reply
        assert "Turno ajeno" not in reply and "Otro comercio" not in reply
        expect(page.locator("#chat")).to_contain_text(reply)

        for headers in (
            {"Origin": base},
            {"Origin": base, "X-Customer-CSRF": "invalid"},
            {"Origin": "https://other.example.test", "X-Customer-CSRF": csrf.value},
        ):
            denied = context.request.post(chat_url, data={"message": message}, headers=headers)
            assert "Verificá nuevamente tu identidad" in denied.json()["response"]
            assert "Consulta" not in denied.json()["response"]

        # The landing's quick action uses its inline form, separate from the booking wizard.
        page.locator('.quick-action[data-message="Quiero reservar un turno"]').click()
        form = page.locator(".reservation-form")
        form.get_by_role("combobox").first.select_option("Consulta")
        # El formulario carga horarios al abrirse. Dejar terminar esa consulta
        # antes de cambiar la fecha evita que sobrescriba la selección posterior.
        expect(form.get_by_role("combobox").nth(1)).to_be_enabled()
        form.get_by_placeholder("Tu nombre y apellido").fill("Cliente Sintético")
        form.get_by_placeholder("Tu teléfono").fill("3838439222")
        form.get_by_placeholder("tu@email.com").fill("browser-booking@example.test")
        form.locator('input[type="date"]').fill("2031-02-05")
        form.get_by_role("combobox").nth(1).select_option("12:00")
        expect(form.get_by_role("combobox").nth(1)).to_have_value("12:00")
        form.get_by_role("checkbox").check()
        with page.expect_response(
            base + "/b/identity/api/reservar", timeout=10000
        ) as pending_booking:
            form.get_by_role("button", name="Confirmar reserva").click()
        reserved = pending_booking.value
        booking_csrf_matches = reserved.request.header_value("x-customer-csrf") == csrf.value
        assert booking_csrf_matches, "The inline reservation must send the bound CSRF nonce"
        assert reserved.status == 201 and reserved.json()["success"]
        page.locator('.quick-action[data-message="Quiero consultar mis turnos"]').click()
        expect(page).to_have_url(base + "/b/identity/cliente")
        expect(page.locator("[data-customer-private]")).to_be_visible()

        model.assert_not_called()
        browser.close()


@pytest.mark.parametrize("db_connect", ["sqlite", "postgresql"], indirect=True)
@pytest.mark.parametrize("width", [375, 1440], ids=["mobile", "desktop"])
def test_private_appointments_enable_management_for_real_status(identity_env, width, monkeypatch):  # noqa:F811
    env = identity_env
    login(env)
    booked = booking(env)
    assert booked.status_code == 201
    appointment_id = booked.json["appointment_id"]

    with sync_playwright() as p, https_server(application.app) as (base, _):
        browser = p.chromium.launch()
        context = browser.new_context(
            ignore_https_errors=True,
            viewport={"width": width, "height": 900},
            is_mobile=width == 375,
            has_touch=width == 375,
        )
        context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(base + "/") else route.abort()
            ),
        )
        for name in (sessions.SESSION_COOKIE, sessions.DEVICE_COOKIE, sessions.CSRF_COOKIE):
            cookie = env.client.get_cookie(name, domain="turnobot.test")
            assert cookie is not None
            context.add_cookies(
                [
                    {
                        "name": name,
                        "value": cookie.value,
                        "url": base,
                        "secure": True,
                        "httpOnly": cookie.http_only,
                    }
                ]
            )
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base + "/b/identity/cliente")
        appointments = page.locator("[data-customer-appointments]")
        expect(appointments).to_contain_text("Consulta")
        expect(appointments).to_contain_text("Confirmado")
        expect(appointments.get_by_role("button", name="Cancelar turno")).to_have_count(1)
        expect(appointments.get_by_role("button", name="Reprogramar")).to_have_count(1)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert "gradient" in page.locator(".customer-hero").evaluate(
            "node => getComputedStyle(node).backgroundImage"
        )
        capture = Path(__file__).parent / "results" / f"customer_account_{width}.png"
        capture.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(capture), full_page=True)
        appointments.get_by_label("Nueva fecha").fill("2031-02-05")
        appointments.get_by_label("Horarios disponibles").select_option("11:00")
        appointments.get_by_role("button", name="Reprogramar").click()
        confirmation = page.locator("[data-customer-confirmation]")
        expect(confirmation).to_be_visible()
        expect(appointments).to_contain_text("09:00")
        confirmation.get_by_role("button", name="Confirmar").click()
        expect(appointments).to_contain_text("11:00")
        expect(page.locator("[data-customer-status]")).to_have_text("Operación confirmada.")

        with monkeypatch.context() as patcher:
            patcher.setattr(
                appointment_service,
                "reschedule_appointment",
                lambda *args, **kwargs: {"success": False, "reason": "occupied"},
            )
            appointments.get_by_label("Nueva fecha").fill("2031-02-05")
            appointments.get_by_label("Horarios disponibles").select_option("12:00")
            appointments.get_by_role("button", name="Reprogramar").click()
            expect(confirmation).to_be_visible()
            confirmation.get_by_role("button", name="Confirmar").click()
            expect(page.locator("[data-customer-status]")).to_contain_text("acaba de ocuparse")
            expect(page.locator("[data-customer-status]")).to_be_visible()
            expect(appointments).to_contain_text("11:00")

        appointments.get_by_role("button", name="Cancelar turno").click()
        expect(confirmation).to_be_visible()
        expect(confirmation).to_contain_text("cancelar este turno")
        with page.expect_response(
            lambda response: (
                response.url.endswith("/cliente/operacion") and response.request.method == "POST"
            )
        ) as cancelled:
            confirmation.get_by_role("button", name="Confirmar").click()
        assert cancelled.value.status == 200, (cancelled.value.status, errors)
        expect(page.locator("[data-customer-history]")).to_contain_text("Cancelado")
        expect(appointments.get_by_role("button", name="Cancelar turno")).to_have_count(0)
        expect(appointments.get_by_role("button", name="Reprogramar")).to_have_count(0)
        with closing(env.connect()) as db:
            assert (
                db.execute(
                    "SELECT status FROM appointments WHERE id=?", (appointment_id,)
                ).fetchone()[0]
                == "cancelled"
            )
        browser.close()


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
        assert not violations, [
            (v["id"], n["target"], n["failureSummary"]) for v in violations for n in v["nodes"]
        ]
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
        page.get_by_role("button", name="Cancelar turno", exact=True).first.click()
        expect(page.locator("[data-customer-confirmation]")).to_be_visible()
        page.get_by_role("button", name="Confirmar", exact=True).click()
        expect(page.locator("[data-customer-history]")).to_contain_text("Cancelado")
        page.get_by_role("button", name="Usar otra identidad").click()
        expect(page.locator("[data-customer-login]")).to_be_visible()
        assert not context.request.get(base + "/b/identity/cliente/identidad").json()[
            "authenticated"
        ]
        browser.close()


@pytest.mark.parametrize("db_connect", ["sqlite", "postgresql"], indirect=True)
@pytest.mark.parametrize("width", [375, 1440], ids=["mobile", "desktop"])
@pytest.mark.parametrize("late_error", [False, True], ids=["late-anonymous", "late-error"])
def test_identity_message_clears_after_auth_and_ignores_late_anonymous_refresh(
    identity_env,  # noqa: F811
    width,
    request,
    late_error,
):
    """A stale pre-auth error clears; a delayed anonymous refresh cannot undo login."""
    artifacts = Path(os.environ.get("TURNOBOT_A16_ARTIFACT_DIR", "out/acceptance-a16"))
    artifacts.mkdir(parents=True, exist_ok=True)
    backend = request.node.callspec.params["db_connect"]

    with sync_playwright() as p, https_server(application.app) as (base, _):
        browser = p.chromium.launch()
        context = browser.new_context(
            ignore_https_errors=True,
            viewport={"width": width, "height": 900},
            is_mobile=width == 375,
            has_touch=width == 375,
        )
        context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(base + "/") else route.abort()
            ),
        )
        context.tracing.start(screenshots=True, snapshots=True, sources=True)
        page = context.new_page()
        page.add_init_script(
            """(() => {
              const original = window.fetch.bind(window);
              let delayInitialIdentity = true;
              window.fetch = async (...args) => {
                const response = await original(...args);
                const path = new URL(args[0], location.href).pathname;
                if (delayInitialIdentity && path.endsWith('/identidad')) {
                  delayInitialIdentity = false;
                  document.documentElement.dataset.a16IdentityCaptured = 'true';
                  await new Promise(resolve => { window.__releaseInitialIdentity = resolve; });
                  document.documentElement.dataset.a16IdentityDelivered = 'true';
                  if (window.__a16RejectInitialIdentity) {
                    throw new Error('Identidad deshabilitada para comercio 1');
                  }
                }
                return response;
              };
            })();"""
        )
        late_result = "late-error" if late_error else "late-anonymous"
        stem = f"identity-message-{backend}-{width}-{late_result}"
        try:
            page.goto(base + "/b/identity/cliente")
            page.locator("html[data-a16-identity-captured='true']").wait_for()
            page.locator('select[name="channel"]').select_option("email")
            page.locator('input[name="destination"]').fill("synthetic@example.test")
            page.locator('input[name="display_name"]').fill("Cliente de prueba")
            page.locator("[data-customer-request]").click()
            status = page.locator("[data-customer-status]")
            expect(status).to_contain_text("enviado")
            page.locator('input[name="code"]').fill(identity_env.captured["code"])
            page.locator('input[name="consent"]').check()
            page.evaluate(
                "document.querySelector('[data-customer-status]').textContent = "
                "'Identidad deshabilitada para comercio 1'"
            )
            page.get_by_role("button", name="Confirmar identidad").click()
            expect(page.locator("[data-customer-greeting]")).to_contain_text("Cliente de prueba")
            expect(status).to_be_empty()
            expect(page.locator("[data-customer-private]")).to_be_visible()

            # A late anonymous result or failure cannot override successful authentication.
            page.evaluate("window.__a16RejectInitialIdentity = " + str(late_error).lower())
            page.evaluate("window.__releaseInitialIdentity()")
            page.locator("html[data-a16-identity-delivered='true']").wait_for()
            expect(page.locator("[data-customer-greeting]")).to_contain_text("Cliente de prueba")
            expect(status).to_be_empty()
            expect(page.locator("[data-customer-private]")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        finally:
            try:
                page.screenshot(path=str(artifacts / f"{stem}.png"), full_page=True)
            except Exception:
                pass
            context.tracing.stop(path=str(artifacts / f"{stem}.zip"))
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
