"""Desktop/mobile browser coverage for the local demo experience."""

import os
import secrets
import threading
from datetime import date, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

pytestmark = pytest.mark.no_pg
VIEWPORTS = (320, 375, 390, 768, 1440)
AXE_PATH = Path(__file__).resolve().parents[2] / "static" / "vendor" / "axe.min.js"


@pytest.fixture
def demo_server(monkeypatch):
    from application import create_app
    from run_demo import _OUTBOUND_SECRET_PREFIXES

    root = Path(__file__).resolve().parents[2] / "var" / "demo"
    root.mkdir(parents=True, exist_ok=True)
    database_path = root / f"browser-{secrets.token_hex(8)}.sqlite3"
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("DB_BACKEND", "sqlite")
    monkeypatch.setenv("FLASK_ENV", "development")
    monkeypatch.setenv("COOKIE_SECURE", "1")
    monkeypatch.setenv("SECRET_KEY", secrets.token_urlsafe(48))
    monkeypatch.setenv("DEMO_DATABASE_PATH", str(database_path))
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)
    for key in list(os.environ):
        if key.startswith(_OUTBOUND_SECRET_PREFIXES):
            monkeypatch.delenv(key, raising=False)
    app = create_app()
    app.testing = True
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=2)
        for suffix in ("", "-wal", "-shm"):
            Path(str(database_path) + suffix).unlink(missing_ok=True)


def _scan_axe(page):
    assert AXE_PATH.is_file(), "The repository's local axe-core asset is required"
    page.add_script_tag(path=str(AXE_PATH))
    result = page.evaluate(
        """async () => {
            const report = await window.axe.run(document, {
                runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}
            });
            return {version: window.axe.version, violations: report.violations};
        }"""
    )
    assert result["version"]
    assert not result["violations"], [
        {"id": item["id"], "impact": item["impact"], "nodes": len(item["nodes"])}
        for item in result["violations"]
    ]


def test_demo_booking_responsive_accessible_and_without_external_requests(demo_server):
    failures = []
    external_requests = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda error: failures.append(str(error)))
        page.on(
            "request",
            lambda item: (
                external_requests.append(item.url) if not item.url.startswith(demo_server) else None
            ),
        )
        page.goto(demo_server + "/", wait_until="networkidle")
        for width in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
        _scan_axe(page)

        page.locator(".marketing-demo-primary").click()
        assert page.locator(".demo-card").count() == 3
        _scan_axe(page)
        page.locator(".demo-card form button").first.click()
        page.locator("#demo-booking-form").wait_for()
        page.locator("#demo-service").select_option(index=1)
        appointment_date = date.today() + timedelta(days=1)
        while appointment_date.weekday() == 6:
            appointment_date += timedelta(days=1)
        page.locator("#demo-date").fill(appointment_date.isoformat())
        page.locator("#demo-resource").select_option(index=1)
        page.wait_for_timeout(250)
        assert page.locator("#demo-time option").count() > 1
        page.locator("#demo-time").select_option(index=1)
        page.locator("#demo-booking-form button[type=submit]").click()
        page.locator(".demo-booking").wait_for()
        for width in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
        _scan_axe(page)
        assert failures == []
        assert external_requests == []
        browser.close()
