"""The normal platform sign-in, directory and business sheet in Chrome."""

from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

import app as application
from tests.test_superadmin_management import EMAIL, PASSWORD, db_connect, management  # noqa: F401
from tests.visual.test_customer_identity_browser import https_server

pytestmark = pytest.mark.no_pg


def assert_no_page_overflow(page):
    layout = page.evaluate(
        """() => {
            const width = window.innerWidth;
            const scrollWidth = document.documentElement.scrollWidth;
            const outside = [...document.body.querySelectorAll('*')].flatMap(element => {
                const {left, right, width: elementWidth} = element.getBoundingClientRect();
                if (!elementWidth || (left >= -0.5 && right <= width + 0.5)) return [];
                const tableRegion = element.parentElement.closest('.management-table');
                if (tableRegion && /auto|scroll/.test(getComputedStyle(tableRegion).overflowX)) return [];
                return [{element: element.tagName, id: element.id, className: element.className,
                         left, right, width: elementWidth}];
            });
            return {width, scrollWidth, outside: outside.slice(0, 12)};
        }"""
    )
    assert layout["scrollWidth"] <= layout["width"], layout


def assert_accessible(page):
    page.add_script_tag(path=str(Path(__file__).resolve().parents[2] / "static/vendor/axe.min.js"))
    violations = page.evaluate(
        """async () => (await axe.run(document, {
            runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}
        })).violations.map(v => [v.id, v.nodes.map(n => n.target)])"""
    )
    assert not violations, violations


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [320, 375, 390, 768, 1440])
def test_platform_management_browser(management, width):  # noqa: F811
    active, _ = management
    with https_server(application.app) as (base, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(ignore_https_errors=True, viewport={"width": width, "height": 900})
        page.goto(base + "/superadmin/login", wait_until="commit")
        page.locator('input[name="email"]').fill(EMAIL)
        page.locator('input[name="password"]').fill(PASSWORD)
        page.locator('button[type="submit"]').click()
        expect(page.get_by_role("heading", name="Centro de gestión")).to_be_visible()
        page.get_by_label("Nombre o slug").fill("A151 Alfa")
        page.get_by_role("button", name="Aplicar filtros").click()
        expect(page.get_by_text("1 comercios", exact=False)).to_be_visible()
        assert_no_page_overflow(page)
        assert_accessible(page)
        page.get_by_role("link", name="A151 Alfa", exact=True).click()
        expect(page).to_have_url(f"{base}/superadmin/negocios/{active}")
        expect(page.get_by_role("progressbar", name="Progreso de configuración")).to_be_visible()
        qr = page.get_by_role("img", name="Código QR del enlace público")
        expect(qr).to_be_visible()
        assert_no_page_overflow(page)
        assert_accessible(page)
        # Image sizing must hold even if the QR decodes before the panel CSS applies.
        dimensions = qr.evaluate(
            """async img => {
                await img.decode();
                const css = document.querySelector('link[href$="/superadmin_management.css"]');
                css.disabled = true;
                try {
                    return {intrinsic: img.naturalWidth, rendered: img.getBoundingClientRect().width};
                } finally {
                    css.disabled = false;
                }
            }"""
        )
        assert dimensions["intrinsic"] > 132, dimensions
        assert dimensions["rendered"] <= 132, dimensions
        page.get_by_role("link", name="Editar identidad y bloqueos").click()
        expect(page).to_have_url(f"{base}/superadmin/identidad/{active}")
        page.get_by_role("link", name="Auditoría", exact=True).click()
        expect(page.get_by_role("region", name="Historial de plataforma")).to_be_visible()
        assert_no_page_overflow(page)
        browser.close()
