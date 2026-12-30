"""Native availability and recovered history stay out of subsequent chat requests."""

import json
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright

import app as application

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("width", [390, 1440])
def test_native_and_recovered_availability_not_sent_to_chat(width):
    base = "http://127.0.0.1"
    flask_client = application.app.test_client()
    payloads = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 900})

        def serve(route):
            url = route.request.url
            if not url.startswith(base + "/"):
                route.abort()
            elif url.endswith("/api/conversations/current/messages"):
                route.fulfill(
                    json={
                        "success": True,
                        "messages": [
                            {"role": "assistant", "content": "CALENDAR_RECOVERED_SENTINEL 18:47"}
                        ],
                    }
                )
            elif "/api/disponibilidad/" in url:
                route.fulfill(json={"success": True, "horarios_disponibles": ["11:23"]})
            elif url.endswith("/chat"):
                payloads.append(route.request.post_data_json)
                route.fulfill(json={"success": True, "response": "Respuesta de prueba"})
            else:
                response = flask_client.get(urlsplit(url).path)
                route.fulfill(
                    status=response.status_code,
                    body=response.data,
                    content_type=response.content_type,
                )

        page.route("**/*", serve)
        response = page.goto(base + "/b/el-corte")
        assert response is not None, page.locator("body").inner_text()
        assert response.status == 200, page.locator("body").inner_text()
        page.get_by_text("CALENDAR_RECOVERED_SENTINEL 18:47", exact=True).wait_for()
        page.evaluate("checkAvailability('2031-02-05')")
        page.get_by_role("button", name="11:23 hs", exact=True).wait_for()
        assert payloads == []
        page.evaluate("sendMessage('Una recomendación personalizada, por favor')")
        assert len(payloads) == 1
        assert set(payloads[0]) == {"message"}
        assert "18:47" not in json.dumps(payloads)
        assert "11:23" not in json.dumps(payloads)
        # A recovered conversation, including old local data, is display-only too.
        page.reload()
        page.get_by_text("CALENDAR_RECOVERED_SENTINEL 18:47", exact=True).wait_for()
        page.evaluate("sendMessage('Otra recomendación personalizada, por favor')")
        assert len(payloads) == 2
        assert all(set(payload) == {"message"} for payload in payloads)
        browser.close()
