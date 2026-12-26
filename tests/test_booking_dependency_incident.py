"""Regression for optional identity imports breaking public booking transactions."""

import builtins
import re
from contextlib import closing
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from database.database import get_connection
from services import google_calendar_outbox
from services.legal_acceptance import TERMS_VERSION
from tests._pg_compat import PostgreSQLTestCase


class TestBookingWithoutIdentityDependency(PostgreSQLTestCase):
    @pytest.mark.parametrize("connected", [False, True])
    @pytest.mark.parametrize("surface", ["chatbot", "wizard"])
    def test_public_booking_and_replay_without_optional_identity_import(
        self, connected: bool, surface: str
    ) -> None:
        day = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date() + timedelta(days=1)
        while day.weekday() == 6:
            day += timedelta(days=1)
        with closing(get_connection()) as db:
            db.execute(
                "UPDATE business_settings SET customer_identity_enabled=FALSE WHERE business_id=1"
            )
            if connected:
                db.execute(
                    "INSERT INTO google_calendar_connections (business_id,google_calendar_id,access_token_encrypted,generation,sync_enabled,token_expires_at) VALUES (1,'primary','test-cipher','test-generation',1,'2099-01-01T00:00:00+00:00')"
                )
            db.commit()
        original_import = builtins.__import__

        def missing_identity(name, *args, **kwargs):
            if name.startswith("services.identity"):
                raise ModuleNotFoundError("No module named 'phonenumbers'")
            return original_import(name, *args, **kwargs)

        payload = dict(
            nombre="Cliente Prueba",
            telefono="3838439222",
            servicio="Corte",
            fecha=day.isoformat(),
            hora="09:00",
            terms_accepted=True,
            terms_version=TERMS_VERSION,
            idempotency_key="dependency-incident-replay",
        )
        endpoint = "/b/el-corte/api/reservar"
        if surface == "wizard":
            endpoint = "/b/el-corte/reservar/confirmar"
            page = self.client.get("/b/el-corte/reservar")
            match = re.search(r'name="csrf_token"\s+value="([^"]+)"', page.text)
            assert match
            payload["csrf_token"] = match.group(1)
        with patch("builtins.__import__", side_effect=missing_identity):
            first = self.client.post(endpoint, json=payload)
            repeat = self.client.post(endpoint, json=payload)
        assert first.status_code == 201, first.get_json()
        assert repeat.status_code == 200, repeat.get_json()
        appointment_id = first.get_json()["appointment_id"]
        assert repeat.get_json()["appointment_id"] == appointment_id
        if connected:
            with (
                patch.object(google_calendar_outbox, "decrypt_secret", return_value="test"),
                patch.object(
                    google_calendar_outbox, "_request", return_value=(503, {})
                ) as provider,
            ):
                assert google_calendar_outbox.process_calendar_outbox()
                provider.assert_called()
        with closing(get_connection()) as db:
            assert (
                db.execute(
                    "SELECT count(*) FROM appointments WHERE id=? AND business_id=1",
                    (appointment_id,),
                ).fetchone()[0]
                == 1
            )

    def test_mobile_chatbot_submit_with_postgresql(self) -> None:
        import threading

        from playwright.sync_api import expect, sync_playwright
        from werkzeug.serving import make_server

        day = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date() + timedelta(days=1)
        while day.weekday() == 6:
            day += timedelta(days=1)
        server = make_server("127.0.0.1", 0, self.app, threaded=True)
        base = f"http://127.0.0.1:{server.server_port}"
        self.app.config["PUBLIC_BASE_URL"] = base
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(
                    viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
                )
                page.goto(base + "/b/el-corte")
                page.evaluate(
                    "args => showReservationForm(...args)", [day.isoformat(), "09:00", "Corte"]
                )
                modal = page.locator(".reservation-form")
                expect(modal).to_be_visible()
                modal.locator('input[type="text"]').fill("Cliente Prueba")
                modal.locator('input[type="tel"]').fill("3838439222")
                modal.locator('input[type="checkbox"]').check()
                with page.expect_response(
                    lambda r: "/api/reservar" in r.url and r.request.method == "POST"
                ) as response:
                    modal.get_by_role("button", name="Confirmar reserva").click()
                assert response.value.status == 201, response.value.json()
                expect(
                    page.get_by_text("Tu turno quedó reservado correctamente.", exact=False)
                ).to_be_visible()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


@pytest.mark.no_pg
@pytest.mark.parametrize("verified_customer_id", [None, 42])
def test_optional_import_does_not_bypass_enabled_identity(verified_customer_id: int | None) -> None:
    from services.appointments import _resolve_secondary_identity

    original_import = builtins.__import__

    def missing_identity(name, *args, **kwargs):
        if name.startswith("services.identity"):
            raise ModuleNotFoundError("No module named 'phonenumbers'")
        return original_import(name, *args, **kwargs)

    with (
        patch("database.customer_identity.is_identity_enabled", return_value=True),
        patch("builtins.__import__", side_effect=missing_identity),
    ):
        if verified_customer_id is None:
            with pytest.raises(ModuleNotFoundError, match="phonenumbers"):
                _resolve_secondary_identity(None, 1, None, "3838439222", None)
        else:
            assert _resolve_secondary_identity(
                None, 1, verified_customer_id, "3838439222", None
            ) == (42, None)
