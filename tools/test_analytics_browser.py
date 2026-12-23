"""Exercise synthetic localhost analytics at desktop/mobile sizes with Playwright.

Start tools/preview_analytics.py first. Screenshots and isolated browser artifacts
are written under .test-artifacts; no production database or CSS file is changed.
"""
from pathlib import Path
import json
import sys

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
# Optional port lets the commercial regression checks share a fresh R&D preview.
BASE = f"http://127.0.0.1:{int(sys.argv[1]) if len(sys.argv) > 1 else 8765}"
PERIOD = "?period=custom&start=2026-12-01&end=2026-12-21&group=week"


def main():
    """Exercise the running synthetic preview and return normally on success.

    Input: BASE/PERIOD constants and an existing local Chrome installation;
    tools/preview_analytics.py must already be serving the isolated database.
    Produces console PASS lines and desktop/mobile PNGs in .test-artifacts.
    Creates/harvests synthetic trays through the real UI; assertions raise on
    regressions. It does not log into or connect to the farm's production app.
    """
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe", headless=True,
        )
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        # External Bootstrap is optional; dashboards must work without network CDNs.
        page.route("https://**/*", lambda route: route.abort())
        for width in [1440, 390, 320]:
            page.set_viewport_size({"width": width, "height": 1000})
            for route in ["waste", "analytics"]:
                response = page.goto(f"{BASE}/{route}{PERIOD}")
                assert response.status == 200
                page.wait_for_selector(".insights-chart svg")
                dimensions = page.evaluate("({page:document.documentElement.scrollWidth, viewport:innerWidth})")
                assert dimensions["page"] <= dimensions["viewport"], (route, width, dimensions)
                assert page.locator(".insights [style]").count() == 0
                if width == 1440:
                    assert page.locator(".insights-filters").bounding_box()["height"] < 280
                if route == "waste":
                    assert page.locator(".chart-bar").first.evaluate("node => getComputedStyle(node).fill") != "rgb(0, 0, 0)"
                if route == "analytics":
                    page.get_by_role("tab", name="Historical trends").click()
                    assert page.locator("#historical-trends").is_visible()
                    assert not page.locator("#overview").is_visible()
                    page.get_by_role("tab", name="Crop performance").click()
                    assert page.locator("#crop-performance thead th").count() == 16
                    page.get_by_role("tab", name="Overview").click()
                page.screenshot(path=str(ROOT / ".test-artifacts" / f"{route}-{width}.png"), full_page=True)
                print(f"PASS {route} at {width}px; no page overflow", flush=True)

        page.goto(f"{BASE}/waste{PERIOD}")
        legend = page.locator(".chart-series").first
        legend.click()
        assert legend.get_attribute("aria-pressed") == "false"
        legend.click()
        page.get_by_role("button", name="Wasted trays", exact=True).click()
        assert page.locator("[aria-sort='ascending']").count() == 1
        page.locator(".chart-data summary").first.click()
        page.wait_for_selector(".chart-data[open] table")
        assert page.locator(".chart-data table").first.is_visible()
        page.locator("[name='end']").fill("2026-11-30")
        page.get_by_role("button", name="Apply filters").click()
        page.wait_for_load_state()
        assert "End date must be on or after" in page.content()

        page.goto(BASE)
        # Create a fresh batch through the existing tray form so reruns remain independent.
        page.locator("#myBtn").click()
        creator = page.locator("#myModal form")
        with page.expect_response(lambda response: response.url.endswith("/plants")):
            creator.locator("[name='name']").select_option(index=1)
        creator.locator("[name='medium']").select_option(index=1)
        creator.locator("[name='count']").fill("4")
        creator.locator("[name='seeds_weight']").fill("23")
        creator.locator("[name='medium_weight']").fill("3000")
        creator.locator("[name='start_year']").select_option("2026")
        creator.locator("[name='start_month']").select_option("12")
        creator.locator("[name='start_day']").select_option("20")
        creator.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(BASE + "/")
        page.locator(".harvestbulk").first.click()
        form = page.locator("#Harvestbulkpop form")
        form.locator("[name='Trays']").fill("4")
        form.locator("[name='wasted_trays']").fill("2")
        form.locator("[name='PacksQtt']").fill("4")
        form.locator("[name='MixWeight']").fill("0")
        form.locator("[name='Harvestdate_year']").select_option("2026")
        form.locator("[name='Harvestdate_month']").select_option("12")
        form.locator("[name='Harvestdate_day']").select_option("21")
        form.locator("[data-waste-editor] summary").click()
        for reason in ["mold", "germination"]:
            form.locator("[data-add-waste-reason]").click()
            row = form.locator(".waste-reason-row").last
            row.locator("[data-reason]").select_option(reason)
            row.locator("[data-quantity]").fill("1")
            row.locator("[data-notes]").fill("Synthetic browser check")
        assert "2 of 2" in form.locator("[data-waste-reconciliation]").inner_text()
        allocations = json.loads(form.locator("[name='waste_breakdown']").input_value())
        assert sum(row["quantity"] for row in allocations) == 2
        form.get_by_role("button", name="Harvest", exact=True).click()
        page.wait_for_url(BASE + "/")
        page.goto(f"{BASE}/waste{PERIOD}")
        assert "Synthetic browser check" in page.content()
        assert not errors, errors
        print("PASS chart legends, sorting, chart data, invalid filters, mixed-reason harvest and JavaScript errors", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
