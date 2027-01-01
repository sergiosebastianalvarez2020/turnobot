"""Vista responsive de Domicilio en un servidor local de pruebas."""

from contextlib import closing
from datetime import date, timedelta

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.security import generate_password_hash

import app as application
from database import database as db
from database.seed_auth import provision_owner_from_bootstrap
from services import domicilio, domicilio_booking
from services.identity import sessions
from tests.test_domicilio import _configure_agenda
from tests.test_persistent_identity import (  # noqa: F401
    ORIGIN,
    PHONE,
    db_connect,
    identity_env,
    login,
)
from tests.visual.test_customer_identity_browser import https_server
from tests.visual.test_superadmin_management_browser import assert_no_page_overflow

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width", [320, 390, 1440])
def test_domicilio_responsive(sqlite_temp_db, monkeypatch, width):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    domicilio.set_authorization(1, True, 1)
    provision_owner_from_bootstrap(
        1, "dom-browser@example.test", generate_password_hash("test-password")
    )
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/login")
        page.locator('input[name="email"]').fill("dom-browser@example.test")
        page.locator('input[name="password"]').fill("test-password")
        page.locator('button[type="submit"]').first.click()
        page.goto(base + "/admin/domicilio")
        expect(page.get_by_role("heading", name="TurnoBot Domicilio")).to_be_visible()
        expect(page.get_by_label("Modalidad del comercio")).to_be_visible()
        assert_no_page_overflow(page)
        browser.close()


@pytest.mark.parametrize("width", [320, 1440])
def test_dom03_public_address_and_quote_responsive(sqlite_temp_db, monkeypatch, width):
    _configure_agenda(monkeypatch)
    conn = db.get_connection()
    try:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(1,'Catamarca','Centro',500)"
        )
        slug = conn.execute("SELECT slug FROM businesses WHERE id=1").fetchone()["slug"]
        conn.commit()
    finally:
        conn.close()
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + f"/b/{slug}/reservar")
        page.locator("#nextToStep2").click()
        page.locator('[name="booking_modality"][value="domicilio"]').check()
        page.locator("#domZone").select_option("Centro")
        page.locator("#domReference").fill("Portón azul")
        page.locator("#domResource").select_option(index=1)
        page.locator("#domCheckCoverage").click()
        expect(page.locator("#domQuote")).to_contain_text("total")
        assert_no_page_overflow(page)
        browser.close()


@pytest.mark.parametrize("width", [390, 1440])
def test_saved_address_selector_responsive(sqlite_temp_db, monkeypatch, width):
    _configure_agenda(monkeypatch)
    conn = db.get_connection()
    try:
        slug = conn.execute("SELECT slug FROM businesses WHERE id=1").fetchone()["slug"]
    finally:
        conn.close()
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.route(
            "**/cliente/domicilios",
            lambda route: route.fulfill(
                json={
                    "success": True,
                    "addresses": [
                        {
                            "id": 7,
                            "label": "Casa",
                            "is_default": True,
                            "location": {
                                "locality": "Catamarca",
                                "zone": "Centro",
                                "street": "Privada 123",
                            },
                        }
                    ],
                }
            ),
        )
        page.goto(base + f"/b/{slug}/reservar")
        page.locator("#nextToStep2").click()
        page.locator('[name="booking_modality"][value="domicilio"]').check()
        expect(page.locator("#domSavedControls")).to_be_visible()
        page.locator("#domSavedAddress").select_option("7")
        expect(page.locator("#domStreet")).to_have_value("Privada 123")
        expect(page.locator("#domSaveConsent")).not_to_be_checked()
        assert_no_page_overflow(page)
        browser.close()


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
def test_saved_address_otp_to_booking_sqlite_playwright(identity_env, monkeypatch):  # noqa: F811
    """OTP real con entrega simulada, domicilio guardado y reserva desde el navegador."""
    import routes.domicilio_saved_addresses as saved_routes
    import routes.public as public_routes

    env = identity_env
    monkeypatch.setenv(
        "DOMICILIO_LOCATION_KEY", "synthetic-browser-location-key-at-least-32-characters"
    )
    monkeypatch.setattr(saved_routes, "get_connection", env.connect)
    monkeypatch.setattr(public_routes, "_send_wizard_confirmation_emails", lambda *_: None)
    provider_calls = []
    monkeypatch.setattr(
        application, "ask_ai", lambda *args, **kwargs: provider_calls.append((args, kwargs))
    )
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    with closing(env.connect()) as conn:
        service = conn.execute(
            "SELECT id,name FROM services WHERE business_id=?", (env.bid,)
        ).fetchone()
        resource_id = conn.execute(
            "INSERT INTO resources(business_id,name,active) VALUES(?,'Profesional de prueba',1)",
            (env.bid,),
        ).lastrowid
        user_id = conn.execute(
            "INSERT INTO users(email,password_hash) VALUES('dom07-browser@example.test','test-hash')"
        ).lastrowid
        role_id = conn.execute("SELECT id FROM roles WHERE name='staff'").fetchone()[0]
        conn.execute(
            "INSERT INTO business_users(user_id,business_id,role_id) VALUES(?,?,?)",
            (user_id, env.bid, role_id),
        )
        conn.commit()
    schedules = {
        (user_id, resource_id, modality, day): [("09:00", "18:00")]
        for modality in ("local", "domicilio")
        for day in range(7)
    }
    domicilio.set_authorization(env.bid, True, 1)
    domicilio.save_settings(
        env.bid,
        True,
        "ambas",
        {service["id"]: "ambas"},
        1,
        agenda_professionals=[{"user_id": user_id, "resource_id": resource_id}],
        weekly_schedules=schedules,
    )
    with closing(env.connect()) as conn:
        conn.execute(
            "INSERT INTO domicilio_saved_address_settings(business_id,enabled) VALUES(?,TRUE)",
            (env.bid,),
        )
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) "
            "VALUES(?,'Catamarca','Centro',500)",
            (env.bid,),
        )
        conn.commit()
    login(env)
    assert env.captured["code"]

    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            ignore_https_errors=True, viewport={"width": 1440, "height": 2000}
        )
        context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(base + "/") else route.abort()
            ),
        )
        for name in (sessions.SESSION_COOKIE, sessions.DEVICE_COOKIE, sessions.CSRF_COOKIE):
            cookie = env.client.get_cookie(name, domain=ORIGIN.removeprefix("https://"))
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
        booking_url = base + "/b/identity/reservar"
        page.goto(booking_url)
        page.locator("#nextToStep2").click()
        page.locator('[name="booking_modality"][value="domicilio"]').check()
        expect(page.locator("#domSavedControls")).to_be_visible()
        page.locator("#domZone").select_option("Centro")
        page.locator("#domStreet").fill("Secreto visual 123")
        page.locator("#domSavedLabel").fill("Casa")
        page.locator("#domSaveConsent").evaluate("element => element.click()")
        with page.expect_response("**/cliente/domicilios") as pending_save:
            page.locator("#domSaveAddress").evaluate("element => element.click()")
        assert pending_save.value.status == 200, pending_save.value.text()
        expect(page.locator("#domSavedStatus")).to_contain_text("guardado")
        with closing(env.connect()) as conn:
            stored = conn.execute(
                "SELECT location_encrypted FROM domicilio_saved_addresses WHERE business_id=?",
                (env.bid,),
            ).fetchone()
            assert stored and "Secreto visual 123" not in stored[0]
            conn.execute("UPDATE domicilio_zones SET fee_cents=900 WHERE business_id=?", (env.bid,))
            conn.commit()

        page.goto(booking_url)
        page.locator("#nextToStep2").click()
        page.locator('[name="booking_modality"][value="domicilio"]').check()
        expect(page.locator("#domSavedAddress option")).to_have_count(2)
        page.locator("#domSavedAddress").select_option(index=1)
        expect(page.locator("#domStreet")).to_have_value("Secreto visual 123")
        page.locator("#domResource").select_option(str(resource_id))
        with page.expect_response("**/api/domicilio/quote") as pending_quote:
            page.locator("#domCheckCoverage").click()
        quoted = pending_quote.value.json()
        assert quoted["success"] and quoted["travel_cents"] == 900
        with closing(env.connect()) as conn:
            authoritative = domicilio_booking.quote(
                conn,
                env.bid,
                service["name"],
                {"locality": "Catamarca", "zone": "Centro", "street": "Secreto visual 123"},
            )
        assert quoted["total_cents"] == authoritative["total_cents"]
        expect(page.locator("#domQuote")).to_contain_text("total")
        booking_day = date.today() + timedelta(days=3)
        page.evaluate("day => selectDate(new Date(day + 'T12:00:00'))", booking_day.isoformat())
        state = page.evaluate(
            "() => ({modality: formData.modality, quote: !!formData.domicilioQuote, resource: formData.resourceId, date: formData.fecha})"
        )
        assert state == {
            "modality": "domicilio",
            "quote": True,
            "resource": str(resource_id),
            "date": booking_day.isoformat(),
        }
        page.locator(".time-option").first.wait_for()
        page.locator(".time-option").first.click()
        page.locator("#nextToStep3").click()
        page.locator("#nombre").fill("Cliente Sintetico")
        assert page.locator("#telefono").input_value().endswith(PHONE)
        page.locator("#nextToStep4").click()
        page.locator("#termsAccepted").check()
        with page.expect_response("**/reservar/confirmar") as pending_booking:
            page.locator("#confirmButton").click()
        booked = pending_booking.value
        assert booked.status == 201
        expect(page).to_have_url(base + "/b/identity?reserva=ok")
        with closing(env.connect()) as conn:
            row = conn.execute(
                "SELECT a.id,d.total_cents,d.location_encrypted "
                "FROM appointments a JOIN domicilio_appointment_details d ON d.appointment_id=a.id "
                "WHERE a.business_id=? AND a.modality='domicilio'",
                (env.bid,),
            ).fetchone()
        assert row and row["total_cents"] == quoted["total_cents"]
        assert "Secreto visual 123" not in row["location_encrypted"]
        assert provider_calls == []
        browser.close()
