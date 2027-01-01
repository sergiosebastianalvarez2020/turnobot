"""Authenticated customer's visit confirmation, using SQLite and simulated OTP."""

from contextlib import closing

import pytest
from playwright.sync_api import expect, sync_playwright

import app as application
from services import domicilio_confirmation_notices as notices
from services.identity import sessions
from tests.test_persistent_identity import (  # noqa: F401
    ORIGIN,
    booking,
    db_connect,
    identity_env,
    login,
)
from tests.visual.test_customer_identity_browser import https_server

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [390, 1440])
def test_customer_visit_confirmation(identity_env, monkeypatch, width):  # noqa: F811
    env = identity_env
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    login(env)
    booked = booking(env)
    assert booked.status_code == 201
    aid = booked.json["appointment_id"]
    with closing(env.connect()) as db:
        db.execute("UPDATE appointments SET modality='domicilio' WHERE id=?", (aid,))
        cid = db.execute("SELECT customer_id FROM appointments WHERE id=?", (aid,)).fetchone()[0]
        db.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) VALUES(?,1,1,'ambas')",
            (env.bid,),
        )
        db.execute(
            "INSERT INTO domicilio_appointment_details(appointment_id,business_id,zone_name,locality,service_cents,travel_cents,total_cents,currency,duration_minutes,local_to_domicilio,domicilio_to_local,domicilio_to_domicilio,accepted_at) VALUES(?,?,'Centro','Catamarca',0,0,0,'ARS',30,0,0,0,CURRENT_TIMESTAMP)",
            (aid, env.bid),
        )
        db.execute(
            "INSERT INTO domicilio_visit_confirmations(appointment_id,business_id,customer_id,appointment_date,appointment_time) VALUES(?,?,?,'2031-02-05','09:00')",
            (aid, env.bid, cid),
        )
        db.execute(
            "INSERT INTO domicilio_visit_state(appointment_id,business_id,visit_version,appointment_date,appointment_time,state,changed_by) VALUES(?,?,1,'2031-02-05','09:00','en_route',1)",
            (aid, env.bid),
        )
        db.commit()
    with https_server(application.app) as (base, _), sync_playwright() as p:
        monkeypatch.setitem(application.app.config, "PUBLIC_BASE_URL", base)
        monkeypatch.setenv("PUBLIC_BASE_URL", base)
        with closing(env.connect()) as db:
            link = notices.account_url(db, env.bid)
        assert link == base + "/b/identity/cliente"
        browser = p.chromium.launch()
        context = browser.new_context(
            ignore_https_errors=True, viewport={"width": width, "height": 900}
        )
        context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(base + "/") else route.abort()
            ),
        )
        anonymous = context.new_page()
        anonymous.goto(link)
        expect(anonymous.locator("[data-customer-login]")).to_be_visible()
        expect(anonymous.locator("[data-customer-private]")).to_be_hidden()
        anonymous.close()
        for name in (sessions.SESSION_COOKIE, sessions.DEVICE_COOKIE, sessions.CSRF_COOKIE):
            cookie = env.client.get_cookie(name, domain=ORIGIN.removeprefix("https://"))
            assert cookie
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
        page.goto(link)
        section = page.locator(f'[data-visit-confirmation="{aid}"]')
        expect(section).to_contain_text("requiere confirmación previa")
        page.reload()
        expect(section).to_contain_text("tu reserva se conserva")
        with closing(env.connect()) as db:
            assert (
                db.execute("SELECT status FROM appointments WHERE id=?", (aid,)).fetchone()[0]
                == "confirmed"
            )
            assert (
                db.execute(
                    "SELECT status FROM domicilio_visit_confirmations WHERE appointment_id=?",
                    (aid,),
                ).fetchone()[0]
                == "pending"
            )
        expect(page.get_by_role("button", name="Reprogramar", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Cancelar turno", exact=True)).to_be_visible()
        with page.expect_response("**/confirmacion-visita") as pending:
            section.get_by_role("button", name="Confirmar asistencia").click()
        assert pending.value.status == 200
        assert pending.value.request.header_value("x-customer-csrf")
        expect(section).to_contain_text("Asistencia confirmada")
        page.reload()
        expect(section).to_contain_text("Confirmación registrada")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        with closing(env.connect()) as db:
            assert (
                db.execute("SELECT status FROM appointments WHERE id=?", (aid,)).fetchone()[0]
                == "confirmed"
            )
            assert (
                db.execute(
                    "SELECT state FROM domicilio_visit_state WHERE appointment_id=?", (aid,)
                ).fetchone()[0]
                == "en_route"
            )
        assert errors == []
        browser.close()
