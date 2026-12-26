"""A real browser continues a server flow across reload and into the native form."""

from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright

import app as application
from tests.test_conversation_flow import chat_env, db_connect, tenant  # noqa: F401

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [390, 1440])
def test_server_flow_survives_reload_and_preserves_native_selection(chat_env, width):  # noqa: F811
    (_, business, resource, *_), model = chat_env
    client = application.app.test_client()
    base = "http://127.0.0.1"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 900})

        def serve(route):
            url = urlsplit(route.request.url)
            if url.netloc != "127.0.0.1":
                route.abort()
                return
            path = url.path + ("?" + url.query if url.query else "")
            if route.request.method == "POST":
                response = client.post(path, json=route.request.post_data_json)
            else:
                response = client.get(path)
            route.fulfill(
                status=response.status_code, body=response.data, content_type=response.content_type
            )

        page.route("**/*", serve)
        page.goto(base + "/b/hybrid")
        for message in ("Quiero reservar", "Consulta", "A", "2031-02-05"):
            page.evaluate("message => sendMessage(message)", message)
        page.get_by_role("link", name="Continuar en el selector de turnos").last.click()
        page.wait_for_function("window.formData && window.formData.fecha === '2031-02-05'")
        assert page.evaluate("window.formData.resourceId") == str(resource)
        assert page.locator(".calendar-day.selected").inner_text() == "5"
        page.goto(base + "/b/hybrid")
        page.reload()
        page.evaluate("sendMessage('09:00')")
        link = page.get_by_role("link", name="Continuar en el selector de turnos").last
        link.wait_for()
        assert "resource_id=" + str(resource) in link.get_attribute("href")
        link.click()
        page.wait_for_function("window.formData && window.formData.hora === '09:00'")
        assert page.evaluate("window.formData.servicio") == "Consulta"
        assert page.evaluate("window.formData.fecha") == "2031-02-05"
        assert page.evaluate("window.formData.resourceId") == str(resource)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        model.assert_not_called()
        browser.close()
