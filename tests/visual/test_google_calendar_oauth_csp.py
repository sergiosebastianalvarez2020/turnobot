"""Controlled browser OAuth redirect experiment with two isolated local servers."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import urlopen

import pytest
from playwright.sync_api import sync_playwright

from tests.visual.test_admin_responsive import _login_if_needed, _start_flask_app


@pytest.mark.no_pg
def test_oauth_form_redirect_is_blocked_by_form_action_self() -> None:
    results = {}
    for variant in ("A", "B", "production"):
        received: list[str] = []

        class Destination(BaseHTTPRequestHandler):
            events = received

            def do_GET(self):
                self.events.append(self.path.split("?")[0])
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<title>Local authorization destination</title>")

            def log_message(self, *args):
                pass

        destination = ThreadingHTTPServer(("127.0.0.1", 0), Destination)
        thread = threading.Thread(target=destination.serve_forever, daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{destination.server_port}"
        experiment = json.dumps(
            {
                "variant": variant,
                "destination": origin,
                "form_action": "production"
                if variant == "production"
                else "'self'" + (" " + origin if variant == "B" else ""),
            }
        )
        proc, temp, base = _start_flask_app(test_google_oauth=True, oauth_experiment=experiment)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True, args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]
                )
                context = browser.new_context(
                    service_workers="block", viewport={"width": 390, "height": 844}, is_mobile=True
                )
                violations: list[dict[str, str]] = []
                context.expose_binding(
                    "recordViolation", lambda source, data, events=violations: events.append(data)
                )
                context.add_init_script(
                    "addEventListener('securitypolicyviolation', e=>window.recordViolation({directive:e.effectiveDirective, blocked:new URL(e.blockedURI).origin}));"
                )
                page = context.new_page()
                _login_if_needed(page, base)
                response = page.goto(base + "/admin/agenda/configuracion")
                if variant == "production":
                    assert response is not None
                    assert (
                        "form-action 'self' https://accounts.google.com"
                        in response.headers["content-security-policy"]
                    )
                    assert (
                        "accounts.google.com"
                        not in context.request.get(base + "/admin").headers[
                            "content-security-policy"
                        ]
                    )
                origins = page.locator(".google-connect-form").evaluate(
                    "f=>({document:location.origin,action:new URL(f.action).origin})"
                )
                assert origins["document"] == origins["action"] == base
                page.get_by_role("button", name="Conectar con Google Calendar").click()
                page.wait_for_timeout(300)
                with urlopen(base + "/__oauth_evidence") as response:
                    evidence = json.load(response)
                results[variant] = {
                    "flask": evidence,
                    "csp": violations,
                    "destination_get": list(received),
                }
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            temp.cleanup()
            destination.shutdown()
            destination.server_close()
    print(json.dumps(results))
    for variant in ("A", "B", "production"):
        assert results[variant]["flask"][0]["method"] == "POST"
        assert results[variant]["flask"][0]["status"] == 303
    assert results["A"]["csp"]
    assert not results["A"]["destination_get"]
    assert not results["B"]["csp"]
    assert results["B"]["destination_get"] == ["/authorize"]
    assert results["production"]["csp"]
    assert not results["production"]["destination_get"]
