"""Visual and accessibility checks for A-15.7 finance pages and forms."""

import datetime as dt
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

import app as application
from services import billing
from services import commercial_plans as plans_svc
from services import subscriptions as subs
from tests.test_superadmin_management import EMAIL, PASSWORD, db_connect, management  # noqa: F401
from tests.visual.test_customer_identity_browser import https_server

pytestmark = pytest.mark.no_pg


def _assert_layout_and_accessibility(page):
    table_regions = page.locator(".sa-table-wrap, .receipt-table-wrap")
    for index in range(table_regions.count()):
        expect(table_regions.nth(index)).to_have_css("overflow-x", "auto")
    dimensions = page.evaluate(
        """() => ({
            width: innerWidth,
            scrollWidth: document.documentElement.scrollWidth,
            outside: [...document.body.querySelectorAll('*')].flatMap(element => {
                const rect = element.getBoundingClientRect();
                if (element.closest('.sa-table-wrap, .receipt-table-wrap')) return [];
                return rect.width && (rect.left < -1 || rect.right > innerWidth + 1)
                    ? [{tag: element.tagName, id: element.id, className: String(element.className),
                        left: rect.left, right: rect.right, width: rect.width}]
                    : [];
            }).slice(0, 8),
            tableRegions: [...document.querySelectorAll('.sa-table-wrap, .receipt-table-wrap')].map(element => ({
                client: element.clientWidth, scroll: element.scrollWidth,
                rect: element.getBoundingClientRect().width,
                overflow: getComputedStyle(element).overflowX,
                parentClass: String(element.parentElement.className),
                parentWidth: element.parentElement.getBoundingClientRect().width
            }))
        })"""
    )
    assert not dimensions["outside"], dimensions
    for region in dimensions["tableRegions"]:
        if region["scroll"] > region["client"]:
            assert region["overflow"] in ("auto", "scroll"), dimensions
    page.add_script_tag(path=str(Path(__file__).resolve().parents[2] / "static/vendor/axe.min.js"))
    violations = page.evaluate(
        """async () => (await axe.run(document, {
            runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}
        })).violations.map(item => [item.id, item.nodes.map(node => node.target)])"""
    )
    assert not violations, violations


@pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)
@pytest.mark.parametrize("width", [320, 375, 390, 768, 1440])
def test_billing_pages_forms_and_receipt_are_responsive(management, width):  # noqa: F811
    business_id, _pending = management
    actor = {"id": 1, "email": EMAIL, "ip": "127.0.0.1"}
    operation_time = dt.datetime.now(dt.UTC).replace(microsecond=0)
    plan = plans_svc.create_plan(
        {
            "code": f"visual-billing-{width}",
            "name": "Plan de prueba visual",
            "status": "active",
            "available_for_new": "1",
            "billing_period": "monthly",
            "price_ars": "1234.50",
            "setup_fee_ars": "0.00",
            "trial_days": "0",
            "service_mode": "self_service",
        },
        actor,
    )
    subscription = subs.create_subscription(
        business_id,
        plan["id"],
        actor,
        at_time=operation_time,
        use_trial=False,
        idempotency_key=f"visual-sub-{width}",
    )
    charge = billing.issue_charges_for_current_period(
        subscription["id"], actor, f"visual-charge-{width}", at_time=operation_time
    )["period_charge"]
    payment = billing.register_and_confirm_payment(
        business_id,
        int(charge["amount_cents"]),
        operation_time,
        "mercado_pago_manual",
        "MP-VISUAL-TEST",
        actor=actor,
        idempotency_key=f"visual-payment-{width}",
        at_time=operation_time,
        allocations=[{"charge_id": charge["id"], "amount_cents": charge["amount_cents"]}],
    )

    with https_server(application.app) as (base, _):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(
                ignore_https_errors=True, viewport={"width": width, "height": 900}
            )
            page.goto(base + "/superadmin/login", wait_until="domcontentloaded")
            page.get_by_label("Email").fill(EMAIL)
            page.get_by_label("Contraseña").fill(PASSWORD)
            page.get_by_role("button", name="Ingresar").click()
            expect(page.get_by_role("link", name="Cobros", exact=True)).to_be_visible()

            targets = (
                ("/superadmin/cobros?business_id=" + str(business_id), "Resumen financiero"),
                ("/superadmin/cobros/configuracion", "Configuración de cobros manuales"),
                (f"/superadmin/cobros/{charge['id']}", f"Cargo #{charge['id']}"),
                (
                    f"/superadmin/cobros/pagos/{payment['payment_id']}",
                    f"Pago #{payment['payment_id']}",
                ),
                (
                    f"/superadmin/cobros/pagos/{payment['payment_id']}/constancia?vista=1",
                    "Constancia interna de pago",
                ),
                (f"/superadmin/suscripciones/{subscription['id']}", "Snapshot contratado"),
            )
            for path, heading in targets:
                page.goto(base + path, wait_until="domcontentloaded")
                expect(page.get_by_role("heading", name=heading, exact=False)).to_be_visible()
                expect(page.locator('link[href$="superadmin_billing.css"]')).to_have_count(1)
                _assert_layout_and_accessibility(page)

            page.goto(base + "/superadmin/cobros?business_id=" + str(business_id))
            method_select = page.get_by_label("Método", exact=True)
            expect(method_select).to_contain_text("Mercado Pago (registro manual)")
            expect(page.get_by_label("Fecha y hora del pago (opcional)")).to_be_visible()
            method_select.select_option("mercado_pago_manual")
            page.get_by_label("Comercio", exact=True).last.select_option(str(business_id))
            page.get_by_placeholder("15000.00").fill("2222.22")
            local_paid_at = billing.datetime_local_value(operation_time)
            page.get_by_label("Fecha y hora del pago (opcional)").fill(local_paid_at)
            page.get_by_role("button", name="Registrar y confirmar", exact=True).click()
            expect(page.get_by_role("heading", name="Cobros manuales", exact=True)).to_be_visible()
            stored_manual = billing.list_payments(
                {"business_id": business_id, "method": "mercado_pago_manual", "limit": 1}
            )[0]
            assert (
                abs(
                    (
                        dt.datetime.fromisoformat(stored_manual["paid_at"]) - operation_time
                    ).total_seconds()
                )
                < 60
            )
            expect(page.get_by_role("link", name="Descargar constancia").first).to_be_visible()
            with page.expect_download() as download_info:
                page.get_by_role("link", name="Descargar constancia").click()
            download = download_info.value
            assert download.suggested_filename.endswith(".html")
            browser.close()
